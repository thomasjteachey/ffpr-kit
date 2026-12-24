using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;

namespace PrKit.Events
{
    // One game's SNES event command set, as data (docs/one-button-porting.md: "per-game front end, data, not code").
    // tools/event_vm_data.py writes it: FF6's from tools/snes_events.py (sizes from the ROM's own command table), a
    // mod's as the same table with its own rows; FF IV and FF V will come from their disassemblies. The VM
    // (SnesEventVm) decodes with it and calls the primitive each row names; nothing here knows a game.
    public sealed class SnesEventOp
    {
        public int Code;
        public string Name = "", Flow = "next", Cls = "", Prim = "unsupported";
        public int Size;              // fixed size in bytes (0: SizeKind says how it's read)
        public string SizeKind = "";  // "cond" (bit words + target), "switch", "choice", "tiles" (5 + w*h)
        public (string Key, string Kind)[] Args = Array.Empty<(string, string)>();
        // each arg's placement and adjustments (a row's optional third element; null: read in order, as is)
        public SnesEventArg[] Mods = Array.Empty<SnesEventArg>();
        public int Stride;            // random_skip, fit_skip: bytes per option
        public (int Character, int Bit)[] Fit = Array.Empty<(int, int)>();   // fit_skip: PR character -> its bit
        // restore, status: the PR characters each of the SNES's character numbers stands for (the one in the party counts)
        public int[][] Characters = Array.Empty<int[]>();
        public int Full = -1;         // restore: the amount that means all of it
        public int[] Statuses = Array.Empty<int>();   // status: the PR condition of each bit of the mask, lowest first (0: none)
        public int Bits;              // cond: how many bit words
        public bool Any;              // cond: any of them (else all)
        public override string ToString() => $"{Code:X2} {Name}";
    }

    // How one operand is read when it isn't simply the next byte(s): a set byte and bit field, a constant added, bits of
    // other bytes that add to it, and adjustments by the map the script runs on (a game whose maps come in banks numbers
    // its battles, NPCs and map texts per bank). All optional; a dialect row's third element: {"at", "mask", "shift",
    // "mul", "mul_if": [mask, factor] (another factor when the operand has that bit), "add", "plus": [[at, mask, add]], "map_bank": [first map, add], "map_shift": n (adds map << n), "npc_list": true
    // (the byte indexes the talking NPC's own list, SnesEventVm.NpcList)}.
    public sealed class SnesEventArg
    {
        public int At = -1, Mask = -1, Shift, Add, MapBankFirst = -1, MapBankAdd, MapShift = -1, Mul = 1;
        public int MulIfMask, MulIf = 1;
        public int Signed;      // a field this many bits wide, two's complement (a relative step: 4 bits, -8..7)
        public bool NpcList;
        public (int At, int Mask, int Add)[] Plus = Array.Empty<(int, int, int)>();

        public static SnesEventArg Parse(JsonElement o)
        {
            static int I(JsonElement e, string k, int f) => e.TryGetProperty(k, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : f;
            var a = new SnesEventArg { At = I(o, "at", -1), Mask = I(o, "mask", -1), Shift = I(o, "shift", 0), Add = I(o, "add", 0), MapShift = I(o, "map_shift", -1), Mul = I(o, "mul", 1), Signed = I(o, "signed", 0) };
            a.NpcList = o.TryGetProperty("npc_list", out var nl) && nl.ValueKind == JsonValueKind.True;
            if (o.TryGetProperty("mul_if", out var mi) && mi.ValueKind == JsonValueKind.Array) { a.MulIfMask = mi[0].GetInt32(); a.MulIf = mi[1].GetInt32(); }
            if (o.TryGetProperty("map_bank", out var mb) && mb.ValueKind == JsonValueKind.Array) { a.MapBankFirst = mb[0].GetInt32(); a.MapBankAdd = mb[1].GetInt32(); }
            if (o.TryGetProperty("plus", out var pl) && pl.ValueKind == JsonValueKind.Array)
            {
                var l = new List<(int, int, int)>();
                foreach (var x in pl.EnumerateArray()) l.Add((x[0].GetInt32(), x[1].GetInt32(), x[2].GetInt32()));
                a.Plus = l.ToArray();
            }
            return a;
        }
    }

    // One-byte actor commands (a game whose event code moves an object with one byte: object in the high bits, action in
    // the low): codes First..Last; object = code >> ObjShift, action = code & ActionMask, named by the object's own table
    // (Tables[object], else Tables[-1]): [name, args...] in the forms SnesEventPrHost's actors read (move dir n, face_up,
    // show, hide, toggle ...).
    public sealed class SnesEventByteActions
    {
        public int First = -1, Last = -1, ObjShift = 4, ActionMask = 0x0F, ObjAdd;
        // two-byte object actions (a game whose action is the next byte): object = code - OperandFirst + OperandObjAdd
        public int OperandFirst = -1, OperandLast = -1, OperandObjAdd;
        public bool HasOperand(int op) => op >= OperandFirst && op <= OperandLast;
        public readonly Dictionary<int, (string Name, int[] Args)[]> Tables = new Dictionary<int, (string, int[])[]>();
        public bool Has(int op) => op >= First && op <= Last;
        public (string Name, int[] Args) Action(int obj, int action)
        {
            if (!Tables.TryGetValue(obj, out var t) && !Tables.TryGetValue(-1, out t)) return ($"?{action:X}", Array.Empty<int>());
            return action < t.Length && t[action].Name != null ? t[action] : ($"?{action:X}", Array.Empty<int>());
        }
    }

    public sealed class SnesEventDialect
    {
        public string Game = "";
        public int Version, AddressBank, DialogMask = 0xFFFF, BitCount, CondBitMask = 0x7FFF, CondSetFlag = 0x8000;
        public int CaseFirstBit = -1, WordCount, BattleLostBit = -1;
        public double FrameRate = 60.0988;
        // object queues: opcodes QueueFirst..QueueLast are "<object> <length | wait bit> <actions>"
        public int QueueFirst = -1, QueueLast = -1, QueueLengthMask = 0x7F, QueueWaitBit = 0x80;
        public int PartyFirst = -1, Camera = -1, NpcFirst = -1;
        // a queue's action bytes: < PoseBelow a pose, < MoveBelow a step, < DiagBelow a diagonal, else Named
        public int PoseBelow = 0x80, MoveBelow = 0xA0, DiagBelow = 0xC0;
        public string[] Dirs = { "up", "right", "down", "left" };
        public readonly Dictionary<int, (string Name, int Args)> Actions = new Dictionary<int, (string, int)>();
        // a diagonal's byte -> where it ends, in cells (x right, y down)
        public readonly Dictionary<int, (int Dx, int Dy)> Diagonals = new Dictionary<int, (int, int)>();
        public readonly SnesEventOp[] Ops = new SnesEventOp[256];
        public readonly SnesEventByteActions ByteActions = new SnesEventByteActions();

        // Bits the game itself clears, with no event command: when the party starts a step (the player's or an event's:
        // FF V's 1FC and 1FD, which an event sets to keep the trigger it stands on quiet until the party walks on), and
        // when a map loads. The VM clears them for an event's own steps and warps, the router for the player's.
        public int[] StepClears = Array.Empty<int>(), LoadClears = Array.Empty<int>();

        public bool IsQueue(int op) => op >= QueueFirst && op <= QueueLast;
        // one of the party's own objects (its figure on the field, or a party slot)
        public bool IsParty(int obj) => PartyFirst >= 0 && obj >= PartyFirst && obj < PartyFirst + 4;

        // A map that loads plays its own song (the package's Room.Song) unless this bit is set: the one that plays goes on.
        public int KeepSongBit = -1;

        static int Int(JsonElement o, string key, int fallback)
        {
            return o.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : fallback;
        }

        public static SnesEventDialect Parse(JsonElement e)
        {
            var d = new SnesEventDialect
            {
                Game = e.TryGetProperty("game", out var g) ? g.GetString() ?? "" : "",
                Version = Int(e, "version", 0),
                AddressBank = Int(e, "address_bank", 0),
                DialogMask = Int(e, "dialog_mask", 0xFFFF),
                BitCount = Int(e, "bit_count", 0x800),
                CondBitMask = Int(e, "cond_bit_mask", 0x7FFF),
                CondSetFlag = Int(e, "cond_set_flag", 0x8000),
                CaseFirstBit = Int(e, "case_first_bit", -1),
                WordCount = Int(e, "word_count", 0),
                BattleLostBit = Int(e, "battle_lost_bit", -1),
                KeepSongBit = Int(e, "keep_song_bit", -1),
            };
            if (e.TryGetProperty("frame_rate", out var fr) && fr.ValueKind == JsonValueKind.Number) d.FrameRate = fr.GetDouble();
            if (e.TryGetProperty("step_clears", out var sc)) d.StepClears = sc.EnumerateArray().Select(v => v.GetInt32()).ToArray();
            if (e.TryGetProperty("load_clears", out var lc)) d.LoadClears = lc.EnumerateArray().Select(v => v.GetInt32()).ToArray();
            if (e.TryGetProperty("queue", out var q))
            {
                d.QueueFirst = Int(q, "first", -1); d.QueueLast = Int(q, "last", -1);
                d.QueueLengthMask = Int(q, "length_mask", 0x7F); d.QueueWaitBit = Int(q, "wait_bit", 0x80);
                d.PartyFirst = Int(q, "party_first", -1); d.Camera = Int(q, "camera", -1); d.NpcFirst = Int(q, "npc_first", -1);
            }
            if (e.TryGetProperty("actions", out var a))
            {
                d.PoseBelow = Int(a, "pose_below", 0x80); d.MoveBelow = Int(a, "move_below", 0xA0); d.DiagBelow = Int(a, "diag_below", 0xC0);
                if (a.TryGetProperty("dirs", out var dirs))
                {
                    var l = new List<string>();
                    foreach (var x in dirs.EnumerateArray()) l.Add(x.GetString());
                    d.Dirs = l.ToArray();
                }
                if (a.TryGetProperty("named", out var named))
                    foreach (var p in named.EnumerateObject())
                        d.Actions[Convert.ToInt32(p.Name, 16)] = (p.Value[0].GetString(), p.Value[1].GetInt32());
                if (a.TryGetProperty("diag", out var dg))
                    foreach (var p in dg.EnumerateObject())
                        d.Diagonals[Convert.ToInt32(p.Name, 16)] = (p.Value[0].GetInt32(), p.Value[1].GetInt32());
            }
            foreach (var p in e.GetProperty("ops").EnumerateObject())
            {
                var o = p.Value;
                var op = new SnesEventOp
                {
                    Code = Convert.ToInt32(p.Name, 16),
                    Name = o.TryGetProperty("name", out var n) ? n.GetString() : p.Name,
                    Flow = o.TryGetProperty("flow", out var f) ? f.GetString() : "next",
                    Cls = o.TryGetProperty("cls", out var c) ? c.GetString() : "",
                    Prim = o.TryGetProperty("prim", out var pr) ? pr.GetString() : "unsupported",
                    Bits = Int(o, "bits", 0),
                    Stride = Int(o, "stride", 0),
                    Any = o.TryGetProperty("any", out var any) && any.ValueKind == JsonValueKind.True,
                };
                if (o.TryGetProperty("characters", out var who)) op.Characters = who.EnumerateArray().Select(x => x.EnumerateArray().Select(v => v.GetInt32()).ToArray()).ToArray();
                if (o.TryGetProperty("statuses", out var states)) op.Statuses = states.EnumerateArray().Select(v => v.GetInt32()).ToArray();
                op.Full = Int(o, "full", -1);
                if (o.TryGetProperty("fit", out var fit)) op.Fit = fit.EnumerateArray().Select(x => (x[0].GetInt32(), x[1].GetInt32())).ToArray();
                var size = o.GetProperty("size");
                if (size.ValueKind == JsonValueKind.Number) op.Size = size.GetInt32();
                else op.SizeKind = size.GetString();
                if (o.TryGetProperty("args", out var args))
                {
                    var l = new List<(string, string)>();
                    var mods = new List<SnesEventArg>();
                    bool anyMod = false;
                    foreach (var x in args.EnumerateArray())
                    {
                        l.Add((x[0].GetString(), x[1].GetString()));
                        bool has = x.GetArrayLength() > 2 && x[2].ValueKind == JsonValueKind.Object;
                        mods.Add(has ? SnesEventArg.Parse(x[2]) : null);
                        anyMod |= has;
                    }
                    op.Args = l.ToArray();
                    if (anyMod) op.Mods = mods.ToArray();
                }
                d.Ops[op.Code] = op;
            }
            if (e.TryGetProperty("byte_actions", out var ba))
            {
                var b = d.ByteActions;
                b.First = Int(ba, "first", -1); b.Last = Int(ba, "last", -1);
                b.ObjShift = Int(ba, "obj_shift", 4); b.ActionMask = Int(ba, "action_mask", 0x0F); b.ObjAdd = Int(ba, "obj_add", 0);
                if (ba.TryGetProperty("tables", out var tables))
                    foreach (var t in tables.EnumerateObject())
                    {
                        var rows = new List<(string, int[])>();
                        foreach (var r in t.Value.EnumerateArray())
                        {
                            if (r.ValueKind != JsonValueKind.Array || r.GetArrayLength() == 0) { rows.Add((null, Array.Empty<int>())); continue; }
                            var rargs = new int[r.GetArrayLength() - 1];
                            for (int k = 0; k < rargs.Length; k++) rargs[k] = r[k + 1].GetInt32();
                            rows.Add((r[0].GetString(), rargs));
                        }
                        b.Tables[t.Name == "default" ? -1 : int.Parse(t.Name)] = rows.ToArray();
                    }
            }
            if (e.TryGetProperty("operand_actions", out var oa))
            {
                var b = d.ByteActions;
                b.OperandFirst = Int(oa, "first", -1); b.OperandLast = Int(oa, "last", -1); b.OperandObjAdd = Int(oa, "obj_add", 0);
            }
            return d;
        }
    }
}
