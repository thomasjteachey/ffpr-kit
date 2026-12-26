using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;

namespace PrKit.Events
{
    // The kit's SNES event VM (docs/one-button-porting.md, phase 1): runs a mod's own SNES field event bytecode on the
    // Pixel Remaster, the way SnesAi runs its AI scripts, instead of translating each scene into PR JSON. It is
    // game-free: the dialect (SnesEventDialect, per game, data) says how each opcode is read and which primitive it
    // calls; the VM runs flow and state itself (calls, returns, repeats, bit tests, switches, choices, event bits,
    // words, battle bits) and hands the rest to a host (ISnesEventHost: SnesEventPrHost is the PR engine's,
    // written once against Last.* for FF IV, V and VI; the offline tests' host records). Tick() runs it as a
    // coroutine on the frame loop: until a primitive waits (a message, a battle, a fade), then again next frame.
    // Everything it does goes into the trace (SnesEventTrace), the record tools/event_vm_compare.py checks
    // against the real SNES running the same script.
    public interface ISnesEventHost
    {
        // a host primitive (message, actor, battle ...): null when it is done at once, else a wait the VM polls
        SnesEventWait Run(SnesEventVm vm, SnesEventInstr ins);
        // DE-E4: the case word (who is in the party, recruited ...), bit n = character n
        int CaseWord(SnesEventVm vm, SnesEventInstr ins);
    }

    // A host that also mirrors story state into the game (optional): event bits and words the VM keeps itself, and
    // commands with no primitive, which a host may still carry out (a package's PR ops). Mirror returns whether it did.
    public interface ISnesEventMirror
    {
        bool Mirror(SnesEventVm vm, SnesEventInstr ins);
    }

    // A host that reads game state for the package's state compares (optional): a named quantity's value now, or null
    // when it can't tell (the compare is then unmet)
    public interface ISnesEventQuantities
    {
        int? Quantity(SnesEventVm vm, string name);
    }

    public sealed class SnesEventWait
    {
        readonly Func<bool> done;
        int frames;
        public int Value;   // a choice's index; a battle's 1 = lost
        public SnesEventWait(Func<bool> done) { this.done = done; }
        public static SnesEventWait Frames(int n) => new SnesEventWait(null) { frames = Math.Max(1, n) };
        public bool Poll() => done != null ? done() : --frames < 0;
    }

    public struct SnesEventAction
    {
        public string Name;   // pose, move, diag, or a named action (face_up, wait, show, hide, pos, back, end ...)
        public int[] Args;
        public override string ToString() => Args == null || Args.Length == 0 ? Name : $"{Name}({string.Join(",", Args)})";
    }

    public sealed class SnesEventInstr
    {
        public int Addr, Code, Size;
        public SnesEventOp Op;                // null for an object queue
        public string Prim = "unsupported";
        public readonly Dictionary<string, int> Args = new Dictionary<string, int>();
        public readonly List<int> Targets = new List<int>();
        public readonly List<(int Bit, bool Set)> Bits = new List<(int, bool)>();   // cond
        public readonly List<(int CaseBit, int Target)> Cases = new List<(int, int)>();   // switch
        public int Object = -1;
        public bool Wait;                     // a queue the script waits for
        public SnesEventAction[] Actions;
        public string Name => Op?.Name ?? "obj";
        public int Arg(string key, int fallback = 0) => Args.TryGetValue(key, out var v) ? v : fallback;
        public override string ToString()
        {
            var sb = new StringBuilder($"{Addr:X6} {Name}");
            foreach (var kv in Args) sb.Append($" {kv.Key}={kv.Value:X}");
            if (Actions != null) sb.Append(" [" + string.Join(" ", Actions) + "]");
            if (Bits.Count > 0) sb.Append(" bits " + string.Join(" ", Bits.Select(b => (b.Set ? "+" : "-") + b.Bit.ToString("X3"))));
            if (Targets.Count > 0) sb.Append(" -> " + string.Join(",", Targets.Select(t => t.ToString("X6"))));
            return sb.ToString();
        }
    }

    // What a run did, in order: "<kind> <text>" lines. Kinds the comparison reads: line, choice, bit, bbit, word,
    // item, gil, esper, battle, warp, party; the rest (actor, song, sound, wait, fade, pr, unsupported, error) are
    // presentation and diagnostics.
    public sealed class SnesEventTrace
    {
        public readonly List<string> Lines = new List<string>();
        public Action<string> Echo;   // the log, line by line
        public void Add(string kind, string text)
        {
            var l = kind + " " + text;
            Lines.Add(l);
            Echo?.Invoke(l);
        }
        public void Clear() => Lines.Clear();
        public override string ToString() => string.Join(" | ", Lines);
    }

    public sealed class SnesEventVm
    {
        // a repeat (Loop): Start..its end; End >= 0: a block of End - Start bytes (a game whose repeats give a length)
        sealed class Frame { public int Ret, Start, Count, End = -1; public bool Loop; }

        public readonly SnesEventDialect Dialect;
        public readonly SnesEventPackage Package;
        public readonly SnesEventState State;
        public readonly ISnesEventHost Host;
        public readonly SnesEventTrace Trace = new SnesEventTrace();
        public int SnesMap = -1;              // the SNES map the script runs on (actors' entities, warps)
        public int Pc { get; private set; }
        public bool Running { get; private set; }
        public string Error { get; private set; }
        public int Steps { get; private set; }
        public int LastDialog = -1;
        public int MaxSteps = 200000;
        public bool TraceSteps;               // every instruction into the trace ("step ...")
        public System.Random Rng = new System.Random(1);     // the same draws every run, for the offline ones: a game gives its own
        // choices the run takes without asking the host (tests): consumed in order; empty = the host's
        public readonly Queue<int> Answers = new Queue<int>();
        // the texts of the NPC whose case list started this run (SnesEventPackage.Entry.NpcList; SnesEventArg.NpcList)
        public int[] NpcList = Array.Empty<int>();
        // a mod's own reward command ran, for this slot of its reward table, at this address (a randomizer's checks: PortTrack)
        public Action<int, int> Rewarded;
        // a dialogue line is shown (its number in the package's Dialog)
        public Action<int> Said;
        readonly Stack<Frame> stack = new Stack<Frame>();
        readonly HashSet<int> toggledOff = new HashSet<int>();   // objects a "toggle" action hid in this run
        public Action<int> Began;             // an event begins, by its number: a trigger's, or one another event calls
        bool dark;                                               // a "fade_toggle" faded the screen out
        SnesEventWait wait;
        SnesEventInstr waitFor;

        public SnesEventVm(SnesEventDialect dialect, SnesEventPackage package, SnesEventState state, ISnesEventHost host)
        {
            Dialect = dialect; Package = package; State = state; Host = host;
        }

        // The game cleared these bits itself (the dialect's step_clears or load_clears): each one that was set, as a write
        public void Cleared(int[] bits)
        {
            foreach (int b in bits)
                if (State.SetBit(b, false)) Trace.Add("bit", "-" + b.ToString("X3"));
        }

        public void Start(int addr)
        {
            stack.Clear();
            wait = null; waitFor = null;
            Pc = addr; Steps = 0; Error = null; Running = true; LastDialog = -1;
            NpcList = Array.Empty<int>();
            toggledOff.Clear();
            dark = false;
            Trace.Add("start", $"{addr:X6} map {SnesMap}");
        }

        public void Stop(string why)
        {
            if (!Running) return;
            Running = false;
            Trace.Add("end", why);
        }

        void Fail(string why)
        {
            Error = why;
            Trace.Add("error", why);
            Running = false;
        }

        // --- decode -------------------------------------------------------------------------------------------
        int B(int a)
        {
            int v = Package.Byte(a);
            if (v < 0) throw new IndexOutOfRangeException($"event address {a:X6} is past the code");
            return v;
        }
        int W(int a) => B(a) | B(a + 1) << 8;
        int A3(int a) => B(a) | B(a + 1) << 8 | B(a + 2) << 16;

        public SnesEventInstr Decode(int addr)
        {
            var d = Dialect;
            int op = B(addr);
            var ins = new SnesEventInstr { Addr = addr, Code = op };
            if (d.ByteActions.Has(op) || d.ByteActions.HasOperand(op))
            {
                var ba = d.ByteActions;
                bool operand = ba.HasOperand(op);
                int obj = operand ? op - ba.OperandFirst + ba.OperandObjAdd : (op >> ba.ObjShift) + ba.ObjAdd;
                var (name, args) = ba.Action(obj, operand ? B(addr + 1) : op & ba.ActionMask);
                ins.Size = operand ? 2 : 1;
                ins.Object = obj;
                ins.Prim = "actor";
                ins.Actions = new[] { new SnesEventAction { Name = name, Args = args } };
                ins.Args["obj"] = obj;
                // inside a block, actions run together: only the block's last one (or one before a command) is waited for
                int end = BlockEnd();
                int nx = addr + ins.Size;
                ins.Wait = !(end >= 0 && nx < end && (ba.Has(B(nx)) || ba.HasOperand(B(nx))));
                return ins;
            }
            if (d.IsQueue(op))
            {
                int b1 = B(addr + 1), n = b1 & d.QueueLengthMask;
                ins.Size = 2 + n;
                ins.Object = op;
                ins.Wait = (b1 & d.QueueWaitBit) != 0;
                ins.Prim = "actor";
                ins.Actions = Actions(addr + 2, n);
                ins.Args["obj"] = op;
                return ins;
            }
            var spec = d.Ops[op];
            if (spec == null) return null;
            ins.Op = spec;
            ins.Prim = spec.Prim;
            switch (spec.SizeKind)
            {
                case "":
                    {
                        ins.Size = spec.Size;
                        int k = addr + 1;
                        for (int i = 0; i < spec.Args.Length; i++)
                        {
                            var (key, kind) = spec.Args[i];
                            var mod = i < spec.Mods.Length ? spec.Mods[i] : null;
                            if (mod != null && (kind == "b" || kind == "w" || kind == "W"))
                            {
                                int at = mod.At >= 0 ? addr + mod.At : k;
                                int v = kind == "b" ? B(at) : kind == "w" ? W(at) : B(at) << 8 | B(at + 1);
                                if (mod.At < 0) k += kind == "b" ? 1 : 2;
                                ins.Args[key] = Adjust(mod, v, addr);
                                continue;
                            }
                            switch (kind)
                            {
                                case "b": ins.Args[key] = B(k); k += 1; break;
                                case "w": ins.Args[key] = W(k); k += 2; break;
                                case "W": ins.Args[key] = B(k) << 8 | B(k + 1); k += 2; break;
                                case "m":
                                    {
                                        int w = W(k);
                                        ins.Args[key] = w & 0x1FF; ins.Args["dir"] = w >> 12 & 3; ins.Args["mapflags"] = w & 0xE00;
                                        k += 2; break;
                                    }
                                case "a": { int t = A3(k); ins.Args[key] = t; ins.Targets.Add(t); k += 3; break; }
                                case "e":
                                    {
                                        // an event index (a game whose events call each other by index): its address
                                        int ev = W(k);
                                        ins.Args[key] = ev;
                                        ins.Targets.Add(Package.Events.TryGetValue(ev, out var ea) ? ea : -1);
                                        k += 2; break;
                                    }
                                case "t":
                                    {
                                        int t = A3(k);
                                        ins.Args["timer_flags"] = t >> 18; ins.Args[key] = t & 0x3FFFF; ins.Targets.Add(t & 0x3FFFF);
                                        k += 3; break;
                                    }
                                default:
                                    if (kind.Length > 1 && kind[0] == 'r') { ins.Args["bit"] = int.Parse(kind.Substring(1)) << 8 | B(k); k += 1; }
                                    else return null;
                                    break;
                            }
                        }
                        break;
                    }
                case "cond":
                    {
                        int n = spec.Bits;
                        for (int j = 0; j < n; j++)
                        {
                            int v = W(addr + 1 + 2 * j);
                            ins.Bits.Add((v & d.CondBitMask, (v & d.CondSetFlag) != 0));
                        }
                        int t = A3(addr + 1 + 2 * n);
                        ins.Targets.Add(t);
                        ins.Size = 1 + 2 * n + 3;
                        break;
                    }
                case "switch":
                    {
                        int n = B(addr + 1);
                        for (int j = 0; j < n; j++)
                        {
                            int v = A3(addr + 2 + 3 * j);
                            ins.Cases.Add((v >> 20, v & 0xFFFFF));
                            ins.Targets.Add(v & 0xFFFFF);
                        }
                        ins.Size = 2 + 3 * n;
                        break;
                    }
                case "choice":
                    {
                        int n = 0;
                        if (LastDialog >= 0 && Package.Dialog.TryGetValue(LastDialog, out var line)) n = line.Choices;
                        if (n <= 0) n = 2;
                        for (int j = 0; j < n; j++) ins.Targets.Add(A3(addr + 1 + 3 * j));
                        ins.Size = 1 + 3 * n;
                        ins.Args["n"] = n;
                        break;
                    }
                case "tiles_nib":
                    {
                        // x (low 6 bits; layer in the top 2), y, then the size's nibbles (w - 1, h - 1), then w * h tiles
                        int b1 = B(addr + 1), wh = B(addr + 3);
                        ins.Args["x"] = b1 & 0x3F; ins.Args["layer"] = b1 >> 6; ins.Args["y"] = B(addr + 2);
                        ins.Args["w"] = (wh & 0x0F) + 1; ins.Args["h"] = (wh >> 4) + 1;
                        ins.Size = 4 + ins.Args["w"] * ins.Args["h"];
                        break;
                    }
                case "tiles":
                    ins.Args["x"] = B(addr + 1); ins.Args["y"] = B(addr + 2); ins.Args["w"] = B(addr + 3); ins.Args["h"] = B(addr + 4);
                    ins.Size = 5 + ins.Args["w"] * ins.Args["h"];
                    break;
                default:
                    return null;
            }
            return ins;
        }

        // an operand's placement and adjustments (SnesEventArg)
        int Adjust(SnesEventArg m, int v, int addr)
        {
            int raw = v;
            if (m.Mask >= 0) v &= m.Mask;
            v >>= m.Shift;
            if (m.Signed > 0 && (v & 1 << (m.Signed - 1)) != 0) v -= 1 << m.Signed;
            v *= m.MulIfMask != 0 && (raw & m.MulIfMask) != 0 ? m.MulIf : m.Mul;
            if (m.NpcList) v = v < NpcList.Length ? NpcList[v] : v;
            foreach (var (at, mask, add) in m.Plus)
                if ((B(addr + at) & mask) != 0) v += add;
            if (m.MapBankFirst >= 0 && SnesMap >= m.MapBankFirst) v += m.MapBankAdd;
            if (m.MapShift >= 0) v += Math.Max(0, SnesMap) << m.MapShift;
            return v + m.Add;
        }

        // the end of the innermost block being run (a length-bounded repeat), or -1
        int BlockEnd() => stack.Count > 0 && stack.Peek().Loop && stack.Peek().End >= 0 ? stack.Peek().End : -1;

        // the event an address would run from the state as it is, with nothing started: an entry's first holding case's
        // event (0: its case list runs none), or -1 for an address that is no entry (an event's own). The router asks
        // before it takes a step or a door's action for a trigger
        public int EventOf(int addr)
        {
            if (!Package.Entries.TryGetValue(addr, out var en)) return -1;
            int k = Case(en);
            return k < 0 ? 0 : Math.Max(0, en.Cases[k].Event);
        }

        // an entry's first case whose bits and compares hold, or -1
        int Case(SnesEventPackage.Entry en)
        {
            for (int k = 0; k < en.Cases.Count; k++)
            {
                bool ok = true;
                foreach (var (bit, set) in en.Cases[k].Conds)
                    if (State.Bit(bit) != set) { ok = false; break; }
                if (ok && k < en.Compares.Count)
                    ok = Holds(en.Compares[k]);
                if (ok) return k;
            }
            return -1;
        }

        // a trigger's case list (SnesEventPackage.Entry): the first case whose bits all hold names the event to run
        void RunEntry(int at, SnesEventPackage.Entry en)
        {
            NpcList = en.NpcList;
            int k = Case(en);
            if (k < 0)
            {
                Trace.Add("entry", $"{at:X6} no case holds");
                Stop("no event");
                return;
            }
            int ev = en.Cases[k].Event;
            Trace.Add("entry", $"{at:X6} case {k} -> event {ev}");
            if (ev <= 0) { Stop("no event"); return; }
            if (!Package.Events.TryGetValue(ev, out var a)) { Fail($"event {ev} isn't in the package"); return; }
            Write(en, k);
            Pc = a;
            Began?.Invoke(ev);
        }

        // the bits an entry's case writes (its "sets")
        void Write(SnesEventPackage.Entry en, int k)
        {
            if (k < en.Sets.Count)
                foreach (var (bit, on) in en.Sets[k])
                    if (State.SetBit(bit, on)) Trace.Add("bit", (on ? "+" : "-") + bit.ToString("X3"));
        }

        // a named quantity: the VM's own ("snes_map": the SNES map the event runs on; "word:<n>": an event word), else the
        // host's
        int? Quantity(string name)
        {
            if (name == "snes_map") return SnesMap;
            if (name.StartsWith("word:", StringComparison.Ordinal) && int.TryParse(name.Substring(5), out int w))
                return w >= 0 && w < State.Words.Length ? State.Words[w] : (int?)null;
            return (Host as ISnesEventQuantities)?.Quantity(this, name);
        }

        // a case's state compares
        bool Holds(SnesEventPackage.Compare[] cmps)
        {
            foreach (var c in cmps)
            {
                int? v = Quantity(c.Quantity);
                Trace.Add("compare", $"{c} ({(v.HasValue ? v.Value.ToString() : "unread")})");
                if (v == null || !c.Holds(v.Value)) return false;
            }
            return true;
        }

        // a bit-case command (the package's bit_cases): the entry's first case whose bits and compares hold sets its bits
        void RunBitCases(int id, SnesEventPackage.Entry en)
        {
            int k = Case(en);
            Trace.Add("bitcase", $"{id:X6} {(k < 0 ? "no case holds" : "case " + k)}");
            if (k >= 0) Write(en, k);
        }

        SnesEventAction[] Actions(int at, int n)
        {
            var d = Dialect;
            var l = new List<SnesEventAction>();
            int k = 0;
            while (k < n)
            {
                int c = B(at + k);
                if (c < d.PoseBelow) { l.Add(new SnesEventAction { Name = "pose", Args = new[] { c } }); k++; }
                else if (c < d.MoveBelow)
                {
                    int dir = c & 3, steps = ((c - d.PoseBelow) >> 2) + 1;
                    l.Add(new SnesEventAction { Name = "move", Args = new[] { dir, steps } });
                    k++;
                }
                else if (c < d.DiagBelow) { l.Add(new SnesEventAction { Name = "diag", Args = new[] { c } }); k++; }
                else
                {
                    var (name, argc) = d.Actions.TryGetValue(c, out var a) ? a : ($"?{c:X2}", 0);
                    var args = new int[argc];
                    for (int j = 0; j < argc && k + 1 + j < n; j++) args[j] = B(at + k + 1 + j);
                    l.Add(new SnesEventAction { Name = name, Args = args });
                    k += 1 + argc;
                }
            }
            return l.ToArray();
        }

        // --- run ------------------------------------------------------------------------------------------------
        // Runs until a primitive waits or the script ends; call once a frame.
        public void Tick(int budget = 4096)
        {
            if (!Running) return;
            try
            {
                if (wait != null)
                {
                    if (!wait.Poll()) return;
                    var (w, ins) = (wait, waitFor);
                    wait = null; waitFor = null;
                    After(ins, w);
                }
                while (Running && wait == null && budget-- > 0)
                {
                    if (++Steps > MaxSteps) { Fail($"more than {MaxSteps} instructions (a loop that never waits?)"); return; }
                    if (Package.Entries.TryGetValue(Pc, out var entry)) { RunEntry(Pc, entry); continue; }
                    // the end of a block: again, or on past it
                    int end = BlockEnd();
                    if (end >= 0 && Pc >= end)
                    {
                        var top = stack.Peek();
                        // a block a command runs across (a mod that cut bytes out of one and left its length: Career
                        // Day's event 1677, whose block ends inside its battle command) is run once on the SNES: the
                        // game repeats only when a command ends on the block's last byte (the SNES's record of that
                        // event: one fight, not twenty)
                        if (Pc == end && --top.Count > 0) Pc = top.Start; else stack.Pop();
                        continue;
                    }
                    var ins = Decode(Pc);
                    if (ins == null) { Fail($"unknown command {Package.Byte(Pc):X2} at {Pc:X6}"); return; }
                    if (TraceSteps) Trace.Add("step", ins.ToString());
                    Exec(ins);
                }
            }
            catch (Exception e) { Fail($"{e.GetType().Name} at {Pc:X6}: {e.Message}"); }
        }

        void Next(SnesEventInstr ins) => Pc = ins.Addr + ins.Size;

        void Return()
        {
            if (stack.Count == 0) { Stop("return"); return; }
            var top = stack.Peek();
            if (top.Loop) { Fail($"return inside a repeat at {Pc:X6}"); return; }
            if (--top.Count > 0) { Pc = top.Start; return; }
            stack.Pop();
            Pc = top.Ret;
        }

        bool Cond(SnesEventInstr ins)
        {
            bool any = ins.Op.Any;
            foreach (var (bit, set) in ins.Bits)
            {
                bool ok = State.Bit(bit) == set;
                if (any && ok) return true;
                if (!any && !ok) return false;
            }
            return !any;
        }

        void Exec(SnesEventInstr ins)
        {
            var d = Dialect;
            if (Package.BitCases.TryGetValue(ins.Addr, out int bcId) && Package.Entries.TryGetValue(bcId, out var bcEn))
            {
                RunBitCases(bcId, bcEn);
                Next(ins);
                return;
            }
            switch (ins.Prim)
            {
                case "call":
                    if (ins.Targets.Count == 0 || ins.Targets[0] < 0) { Trace.Add("unsupported", $"{ins.Code:X2} {ins.Name}: no event {ins.Arg("event")}"); Next(ins); return; }
                    stack.Push(new Frame { Ret = ins.Addr + ins.Size, Start = ins.Targets[0], Count = 1 });
                    Pc = ins.Targets[0];
                    if (ins.Args.TryGetValue("event", out int called)) Began?.Invoke(called);
                    return;
                case "call_times":
                    stack.Push(new Frame { Ret = ins.Addr + ins.Size, Start = ins.Targets[0], Count = Math.Max(1, ins.Arg("count", 1)) });
                    Pc = ins.Targets[0];
                    return;
                case "return":
                    Return();
                    return;
                case "end":
                    Stop("end");
                    return;
                case "repeat":
                    stack.Push(new Frame { Start = ins.Addr + ins.Size, Count = ins.Arg("count", 1), Loop = true });
                    Next(ins);
                    return;
                case "block":
                    {
                        // count (0 = 256) runs of the next `length` bytes
                        int n = ins.Arg("count", 1), len = ins.Arg("length", 0);
                        if (len <= 0) { Next(ins); return; }
                        int start = ins.Addr + ins.Size;
                        stack.Push(new Frame { Start = start, End = start + len, Count = n == 0 ? 256 : n, Loop = true });
                        Pc = start;
                        return;
                    }
                case "repeat_end":
                    {
                        if (stack.Count == 0 || !stack.Peek().Loop) { Fail($"repeat end without a repeat at {ins.Addr:X6}"); return; }
                        var top = stack.Peek();
                        if (--top.Count > 0) Pc = top.Start;
                        else { stack.Pop(); Next(ins); }
                        return;
                    }
                case "if_bits":
                    if (Cond(ins)) Pc = ins.Targets[0]; else Next(ins);
                    return;
                case "skip_if":
                    // skip `skip` bytes past the command when the bit is as `set` says (a game whose events branch forward)
                    if (State.Bit(ins.Arg("bit")) == (ins.Arg("set") != 0)) { Trace.Add("skip", $"{ins.Arg("bit"):X3} -> {ins.Addr + ins.Size + ins.Arg("skip"):X6}"); Pc = ins.Addr + ins.Size + ins.Arg("skip"); }
                    else Next(ins);
                    return;
                case "if_battle_bit_clear":
                    if (!State.BattleBit(ins.Arg("bit"))) Pc = ins.Targets[0]; else Next(ins);
                    return;
                case "switch":
                    foreach (var (caseBit, target) in ins.Cases)
                        if (State.Bit(d.CaseFirstBit + caseBit)) { Pc = target; return; }
                    Next(ins);
                    return;
                case "random_skip":
                    {
                        // jump forward past the command by stride * (random & mask) bytes
                        int k = Rng.Next(256) & ins.Arg("mask");
                        int stride = ins.Op?.Stride ?? 0;
                        Trace.Add("random", k.ToString());
                        Pc = ins.Addr + ins.Size + stride * k;
                        return;
                    }
                case "fit_skip":
                    {
                        // jump forward past the command by stride * (n - 1) bytes, n = the bits of the party's fit members
                        // (a table with an entry for every set of them)
                        int n = 0;
                        foreach (var (who, bit) in ins.Op?.Fit ?? Array.Empty<(int, int)>())
                            if (Quantity("fit:" + who) == 1) n |= bit;
                        Trace.Add("fit", n.ToString("X"));
                        Pc = ins.Addr + ins.Size + (ins.Op?.Stride ?? 0) * Math.Max(0, n - 1);
                        return;
                    }
                case "random_jump":
                    {
                        bool jump = Rng.Next(2) == 0;
                        Trace.Add("random", jump ? "jump" : "stay");
                        if (jump) Pc = ins.Targets[0]; else Next(ins);
                        return;
                    }
                case "case":
                    {
                        int word = Host.CaseWord(this, ins);
                        for (int b = 0; b < 16; b++) State.SetBit(d.CaseFirstBit + b, (word >> b & 1) != 0);
                        Trace.Add("case", $"{ins.Name} {word:X4}");
                        Next(ins);
                        return;
                    }
                case "event_bit":
                    {
                        int bit = ins.Arg("bit");
                        bool on = !ins.Name.EndsWith("clear", StringComparison.Ordinal);
                        if (State.SetBit(bit, on)) Trace.Add("bit", (on ? "+" : "-") + bit.ToString("X3"));
                        (Host as ISnesEventMirror)?.Mirror(this, ins);
                        Next(ins);
                        return;
                    }
                case "battle_bit":
                    {
                        int bit = ins.Arg("bit");
                        bool on = !ins.Name.EndsWith("clear", StringComparison.Ordinal);
                        if (State.SetBattleBit(bit, on)) Trace.Add("bbit", (on ? "+" : "-") + bit.ToString("X2"));
                        Next(ins);
                        return;
                    }
                case "word":
                    {
                        int w = ins.Arg("word"), v = ins.Arg("value");
                        if (w >= 0 && w < State.Words.Length)
                        {
                            int old = State.Words[w];
                            int now = ins.Name.EndsWith("add") ? old + v : ins.Name.EndsWith("sub") ? old - v : v;
                            now = Math.Max(0, Math.Min(0xFFFF, now));
                            State.Words[w] = (ushort)now;
                            if (now != old) Trace.Add("word", $"{w} {now}");
                        }
                        (Host as ISnesEventMirror)?.Mirror(this, ins);
                        Next(ins);
                        return;
                    }
                case "word_cmp":
                    {
                        int w = ins.Arg("word"), v = ins.Arg("value");
                        int cur = w >= 0 && w < State.Words.Length ? State.Words[w] : 0;
                        State.SetBit(d.CaseFirstBit, cur == v);
                        State.SetBit(d.CaseFirstBit + 1, cur > v);
                        State.SetBit(d.CaseFirstBit + 2, cur < v);
                        Next(ins);
                        return;
                    }
                case "nop":
                case "player_control":
                    Next(ins);
                    return;
                case "unsupported":
                    if ((Host as ISnesEventMirror)?.Mirror(this, ins) == true) Trace.Add("pr", $"{ins.Name} at {ins.Addr:X6}");
                    else Trace.Add("unsupported", $"{ins.Code:X2} {ins.Name} at {ins.Addr:X6}");
                    if (ins.Name == "reward") Rewarded?.Invoke(ins.Arg("slot"), ins.Addr);
                    Next(ins);
                    return;
                case "yield":
                    Next(ins);
                    wait = SnesEventWait.Frames(1);
                    return;
                case "offer":
                    {
                        // a yes/no line with a price (SnesEventPackage.Offer)
                        if (!Package.TryOps(ins.Addr, -1, out var ops) || ops.Offer == null)
                        {
                            Trace.Add("unsupported", $"{ins.Code:X2} {ins.Name} at {ins.Addr:X6}");
                            Next(ins);
                            return;
                        }
                        Host.Run(this, ins);        // (what the line needs first: the command's PR ops)
                        Say(ins, ops.Offer.Ask);
                        ins.Prim = "choice";
                        var answer = Answers.Count > 0 ? null : Host.Run(this, ins);
                        ins.Prim = "offer";
                        if (Answers.Count > 0) Settle(ins, ops.Offer, Answers.Dequeue());
                        else if (answer != null) { wait = answer; waitFor = ins; }
                        else Settle(ins, ops.Offer, 0);
                        return;
                    }
                case "ask":
                    {
                        // a line with a yes/no answer in one command: "no" (1) ends the event (a game whose events have no
                        // branches of their own); the host shows the line, then reads the answer as a choice's
                        Say(ins, ins.Arg("dlg"));
                        ins.Prim = "choice";
                        Next(ins);
                        ins.Targets.Add(Pc);
                        // "no": past `no_skip` more bytes (a game whose yes branch is the next command), else the end
                        int noSkip = ins.Arg("no_skip", 0);
                        ins.Targets.Add(noSkip > 0 ? Pc + noSkip : -1);
                        if (Answers.Count > 0) { Choose(ins, Answers.Dequeue()); return; }
                        var wa = Host.Run(this, ins);
                        if (wa != null) { wait = wa; waitFor = ins; }
                        else After(ins, null);
                        return;
                    }
                case "fade_toggle":
                    {
                        // a fade that goes the other way each time; the screen is lit as an event starts
                        ins.Op = new SnesEventOp { Code = ins.Code, Name = dark ? "fade_in" : "fade_out", Prim = "fade", Cls = ins.Op?.Cls ?? "", Size = ins.Size };
                        ins.Prim = "fade";
                        dark = !dark;
                        break;
                    }
            }
            // the host's primitives; the VM writes the story-relevant record first
            switch (ins.Prim)
            {
                case "message":
                    Told(ins.Arg("dlg"));
                    break;
                case "item": Trace.Add("item", (ins.Name.EndsWith("remove") ? "-" : "+") + ins.Arg("item")); break;
                case "gil": Trace.Add("gil", (ins.Name.EndsWith("remove") ? "-" : "+") + ins.Arg("gil")); break;
                case "esper": Trace.Add("esper", (ins.Name.EndsWith("remove") ? "-" : "+") + ins.Arg("esper")); break;
                case "battle": Trace.Add("battle", ins.Arg("pack").ToString()); break;
                case "warp": Trace.Add("warp", $"{ins.Arg("map")} {ins.Arg("x")} {ins.Arg("y")}"); break;
                case "party_set": Trace.Add("party", $"set {ins.Arg("c1"):X2} {ins.Arg("c2"):X2} {ins.Arg("c3"):X2} {ins.Arg("c4"):X2}"); break;
                case "party_char": Trace.Add("party", $"char {ins.Arg("char")} -> {ins.Arg("party")}"); break;
                case "party_active": Trace.Add("party", $"active {ins.Arg("party")}"); break;
                case "song": Trace.Add("song", ins.Arg("song").ToString()); break;
                case "sound": Trace.Add("sound", ins.Arg("sound").ToString()); break;
                case "shop": Trace.Add("shop", ins.Arg("shop").ToString()); break;
                case "party_add": Trace.Add("party", $"+{ins.Arg("char")}"); break;
                case "party_remove": Trace.Add("party", $"-{ins.Arg("char")}"); break;
            }
            Next(ins);
            // the party starts a step: the game's own clears (the player's steps: SnesEventRouter.Walked)
            if (ins.Prim == "actor" && ins.Actions != null && d.StepClears.Length > 0 && d.IsParty(ins.Object) &&
                ins.Actions.Any(a => a.Name == "move" || a.Name == "diag")) Cleared(d.StepClears);
            if (ins.Prim == "actor" && ins.Actions != null)
                for (int i = 0; i < ins.Actions.Length; i++)
                    if (ins.Actions[i].Name == "toggle")
                    {
                        // a visibility toggle: the object is on the field as the run starts, so the first hides it
                        bool hide = toggledOff.Add(ins.Object);
                        if (!hide) toggledOff.Remove(ins.Object);
                        ins.Actions[i] = new SnesEventAction { Name = hide ? "hide" : "show", Args = Array.Empty<int>() };
                    }
            if (ins.Prim == "choice" && Answers.Count > 0)
            {
                Choose(ins, Answers.Dequeue());
                return;
            }
            var w2 = Host.Run(this, ins);
            if (w2 != null) { wait = w2; waitFor = ins; }
            else After(ins, null);
        }

        void Told(int line)
        {
            LastDialog = line & Dialect.DialogMask;
            Trace.Add("line", LastDialog.ToString());
            Said?.Invoke(LastDialog);
        }

        // a line by a command that isn't a message's own
        void Say(SnesEventInstr ins, int line)
        {
            Told(line);
            ins.Args["dlg"] = line;
            ins.Prim = "message";
            Host.Run(this, ins);
        }

        // an offer answered (0: yes)
        void Settle(SnesEventInstr ins, SnesEventPackage.Offer offer, int answer)
        {
            Trace.Add("choice", $"{answer} of 2");
            if (answer != 0) { Stop("answer " + answer); return; }
            if (Quantity("gil") is { } gil && gil < offer.Price) { Say(ins, offer.Poor); Stop($"{gil} gil of {offer.Price}"); return; }
            Say(ins, offer.Paid);
            Next(ins);
            if (offer.Free) return;
            ins.Op = new SnesEventOp { Code = ins.Code, Name = "gil_remove", Prim = "gil", Size = ins.Size };
            ins.Prim = "gil";
            ins.Args["gil"] = offer.Price;
            Trace.Add("gil", "-" + offer.Price);
            if (Host.Run(this, ins) is { } paid) { wait = paid; waitFor = ins; }
        }

        void Choose(SnesEventInstr ins, int k)
        {
            k = Math.Max(0, Math.Min(ins.Targets.Count - 1, k));
            Trace.Add("choice", $"{k} of {ins.Targets.Count}");
            if (ins.Targets[k] < 0) { Stop("answer " + k); return; }
            Pc = ins.Targets[k];
        }

        // a host primitive is done (at once or after its wait)
        void After(SnesEventInstr ins, SnesEventWait w)
        {
            if (!Running) return;
            switch (ins.Prim)
            {
                case "choice":
                    Choose(ins, w?.Value ?? 0);
                    break;
                case "offer":
                    if (Package.TryOps(ins.Addr, -1, out var ops)) Settle(ins, ops.Offer, w?.Value ?? 0);
                    break;
                case "battle":
                    {
                        bool lost = w != null && w.Value == 1;
                        Trace.Add("result", lost ? "lost" : "won");
                        if (Dialect.BattleLostBit >= 0) State.SetBattleBit(Dialect.BattleLostBit, lost);
                        break;
                    }
                case "warp":
                    SnesMap = ins.Arg("map");
                    Cleared(Dialect.LoadClears);
                    break;
            }
        }
    }
}
