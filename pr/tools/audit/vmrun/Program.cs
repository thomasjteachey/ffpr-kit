using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using PrKit.Events;

namespace VmRun
{
    // The host offline: every primitive is done at once and recorded; a fight is won, a question gets the job's answer, or
    // its first one ("yes", the name asked for) when the job names none.
    //
    // Beside the VM's trace it keeps, in order, what the game's host (SnesEventPrHost) would do that lasts past the event
    // ("acts"), as the game does it: a command's PR ops under their own conditions, those of an arrival once its warp has
    // run, and before it those that take the party off what it rides. Each is [what, the command's address, ...]:
    //   warp map x y vehicle [people]    (x -1: to where the party left that world, which it never did here; vehicle: the
    //                             one the command says the party rides, 0 none, -1 a warp that names
    //                             none; people: the map's NPCs whose switch is on as it loads)
    //   op mnemonic [i] [s] [r]   one of the package's PR ops
    //   ride transportation       a warp's arrival puts the party on it
    //   bit n on                  a row of the package's writes a story bit
    //   scene script lands        a scene of the remaster's plays; lands: the SNES map it leaves the party on, -1 none
    //   move object dir steps     an object walks (0 up, 1 right, 2 down, 3 left)
    //   show|hide object          an object's action; person slot 1|0: a person shown or hidden by the write of its bit
    //   tint 1|0                  a colour added to the picture, or taken off
    //   fade in|out               the picture; none name: a command the port has nothing for
    //   asked                     a question (its answer is the trace's "choice")
    //   ends                      the remaster's own script takes over, or the game is over (Over): nothing after it counts
    sealed class RecordingHost : ISnesEventHost, ISnesEventMirror, ISnesEventQuantities, ISnesEventScenes
    {
        public readonly PrScriptBuilder Script = new PrScriptBuilder("offline");
        public HashSet<int> Over = new HashSet<int>();      // the commands where the game is over (snes_ff5.over)
        public Queue<int> Answers = new Queue<int>();       // the job's, 0 once they are used up
        public int Gil;
        bool named;                                         // name_check: its first use is behind (the name is kept)
        public readonly List<object[]> Acts = new List<object[]>();
        readonly Dictionary<int, SnesEventPackage.Ops> afterWarp = new Dictionary<int, SnesEventPackage.Ops>();
        int riding;     // the transportation the last arrival put the party on
        bool tinted;

        void Act(string what, SnesEventInstr ins, params object[] rest) => Acts.Add(new object[] { what, ins.Addr }.Concat(rest).ToArray());

        // what the recorder's party is: every one of them can act, on foot
        public int? Quantity(SnesEventVm vm, string name) =>
            name == "gil" ? Gil : name.StartsWith("fit:", StringComparison.Ordinal) ? 1 : (int?)null;

        public SnesEventWait Run(SnesEventVm vm, SnesEventInstr ins)
        {
            switch (ins.Prim)
            {
                case "gil":
                    Gil = Math.Max(0, Gil + (ins.Name.EndsWith("remove", StringComparison.Ordinal) ? -1 : 1) * ins.Arg("gil"));
                    return null;
                case "name_check":
                    // kept aside, then compared (SnesEventPrHost)
                    if (!(named = !named) && vm.Package.TryOps(ins.Addr, -1, out var asked))
                    {
                        int other = Answer(ins);
                        vm.Trace.Add("choice", $"{other} of 2");
                        if (other == 0) Write(vm, ins, asked);
                    }
                    return null;
                case "battle": return new SnesEventWait(() => true) { Value = 0 };
                case "choice": return new SnesEventWait(() => true) { Value = Answer(ins) };
                case "actor":
                    foreach (var a in ins.Actions ?? Array.Empty<SnesEventAction>())
                        if (a.Name == "show" || a.Name == "hide") Act(a.Name, ins, ins.Object);
                        else if (a.Name == "move") Act("move", ins, ins.Object, a.Args[0], a.Args[1]);
                    return null;
                case "actor_show":
                case "actor_hide": Act(ins.Prim.Substring(6), ins, ins.Arg("obj")); return null;
                case "fade": Act("fade", ins, ins.Name.Contains("in") ? "in" : "out"); return null;
                case "warp":
                    if (!vm.Package.TryWarp(ins.Addr, vm.SnesMap, -1, out _)) { Act("none", ins, ins.Name); return null; }
                    if (riding > 0 && vm.Package.RideOff.TryGetValue(riding, out var down)) Play(ins, down);
                    riding = 0;
                    var own = Row(vm, ins);
                    var (x, y) = own?.Left != true ? (ins.Arg("x"), ins.Arg("y")) : vm.State.Left is { } was && was.SnesMap == ins.Arg("map") ? (was.X, was.Y) : (-1, -1);
                    Act("warp", ins, ins.Arg("map"), x, y, ins.Arg("vehicle", -1), Shown(vm, ins.Arg("map")));
                    if (own != null)
                    {
                        if (own.Ride > 0) Act("ride", ins, riding = vm.Package.Vehicle(vm.State, own.Ride));
                        else riding = own.Main.Where(o => o.Mnemonic == "SetVehicle").Select(o => Convert.ToInt32(o.I[0])).LastOrDefault();
                        Play(ins, own);
                        if (own.Scenes.Count > 0) Scene(vm, ins);
                    }
                    if (afterWarp.Remove(ins.Addr, out var ops)) Play(ins, ops);
                    return null;
                // the host's own work, nothing of it lasting (or, for what is given, in the trace)
                case "message": case "message_close": case "message_wait": case "actor_wait": case "wait": case "fade_wait":
                case "item": case "song": case "song_stop": case "song_resume": case "sound": case "shake":
                case "flash": case "actor_event": case "party_pos": case "object_pos": case "status":
                case "party_restore": case "party_status": case "mosaic": case "open_door": return null;
                case "tint_toggle":     // a colour over the picture, or whatever lies there off
                    tinted = !tinted && ins.Arg("level") > 0 && (ins.Arg("red") | ins.Arg("green") | ins.Arg("blue")) != 0;     // (as FieldTint)
                    Act("tint", ins, tinted ? 1 : 0);
                    return null;
                case "item_ask": return new SnesEventWait(() => true) { Value = Answer(ins) == 0 ? ins.Arg("item") : -1 };
                default: Splice(vm, ins); return null;
            }
        }

        // a command's row whatever room it runs in, as the story is now
        static SnesEventPackage.Ops Row(SnesEventVm vm, SnesEventInstr ins) => vm.Package.TryOps(ins.Addr, -1, out var row) ? row.For(vm.State) : null;

        public SnesEventWait Before(SnesEventVm vm, SnesEventInstr ins) => null;

        public SnesEventWait Scene(SnesEventVm vm, SnesEventInstr ins)
        {
            if (Row(vm, ins) is not { } row || row.Scenes.Count == 0) return null;
            foreach (var s in row.Scenes) Act("scene", ins, s.Script, s.Lands);
            int lands = row.Scenes[^1].Lands;
            if (lands >= 0) { vm.Moved(lands); vm.Trace.Add("warp", $"{lands} 0 0"); }
            if (ins.Prim != "warp")
            {
                Play(ins, row);
                Act("fade", ins, lands < 0 && vm.DarkAfter(ins) ? "out" : "in");
            }
            Write(vm, ins, row);
            return new SnesEventWait(() => true) { Value = lands >= 0 ? 1 : 0 };
        }

        int Answer(SnesEventInstr ins)
        {
            Act("asked", ins);
            return Answers.Count > 0 ? Answers.Dequeue() : 0;
        }

        // the NPCs a map's load leaves on the field (SnesEventRouter.Settle: a show bit below the first switch is none)
        static int[] Shown(SnesEventVm vm, int map) =>
            !vm.Package.Maps.TryGetValue(map, out var m) ? Array.Empty<int>()
            : m.Npcs.Where(n => n.ShowBit < Math.Max(0, vm.Package.InitFirst) || vm.State.Bit(n.ShowBit)).Select(n => n.Index).ToArray();

        // the package's PR ops for a command, as SnesEventPrHost.Splice plays them
        void Splice(SnesEventVm vm, SnesEventInstr ins)
        {
            if (!vm.Package.TryOps(ins.Addr, -1, out _)) { Act("none", ins, ins.Name); return; }
            if (Row(vm, ins) is not { } ops) return;
            if (ops.AfterWarp >= 0) afterWarp[ops.AfterWarp] = ops;
            else Play(ins, ops);
            Write(vm, ins, ops);
        }

        void Write(SnesEventVm vm, SnesEventInstr ins, SnesEventPackage.Ops ops)
        {
            foreach (var (bit, on) in ops.Bits) Act("bit", ins, bit, on ? 1 : 0);
            foreach (var (bit, on) in ops.Bits)
                if (vm.State.SetBit(bit, on)) vm.Trace.Add("bit", (on ? "+" : "-") + bit.ToString("X3"));
        }

        void Play(SnesEventInstr ins, SnesEventPackage.Ops ops)
        {
            foreach (var o in ops.Main.Concat(ops.Blocks.SelectMany(b => b.Ops)))
                Act("op", ins, o.Mnemonic, o.I.Select(v => v is string ? 0 : Convert.ToInt32(v)).ToArray(), o.S, o.R);
        }

        // (false always: the trace names the command, and compare.py reads its flags and rewards by that line)
        public bool Mirror(SnesEventVm vm, SnesEventInstr ins)
        {
            if (ins.Prim != "event_bit")
            {
                Splice(vm, ins);
                if (Over.Contains(ins.Addr) && vm.Package.TryOps(ins.Addr, -1, out _)) { Act("ends", ins); vm.Trace.Add("over", ins.Name); vm.Stop("over"); }
                return false;
            }
            if (vm.Package.TryOps(ins.Addr, -1, out _)) Splice(vm, ins);
            int bit = ins.Arg("bit");
            if (!vm.Dialect.NpcSwitchesAtLoad && vm.SnesMap >= 0 && vm.Package.Maps.TryGetValue(vm.SnesMap, out var m))
                foreach (var npc in m.Npcs)
                    if (npc.ShowBit == bit) Act("person", ins, npc.Index, ins.Name.EndsWith("clear", StringComparison.Ordinal) ? 0 : 1);
            return false;
        }

        public int CaseWord(SnesEventVm vm, SnesEventInstr ins) => 1;
    }

    // A draw that always gives the same number (a job's "draw")
    sealed class Fixed : Random
    {
        readonly int n;
        public Fixed(int n) { this.n = n; }
        public override int Next(int max) => n;
    }

    static class Program
    {
        // vmrun <dialect.json> <package.json> <jobs.json> <out.json>
        //   jobs: {"over": [address, ...], "jobs": [{"id": "...", "event": N, "map": M, "bits": "hex", "answers": [0, 1], "gil": N, "draw": N}]}
        //     ->  {"id": {"trace": [...], "error": null, "running": false, "acts": [...], "gil": the party's gil at the end less at the start}}
        static int Main(string[] args)
        {
            if (args.Length < 4) { Console.Error.WriteLine("vmrun <dialect.json> <package.json> <jobs.json> <out.json>"); return 2; }
            SnesEventDialect dialect;
            using (var doc = JsonDocument.Parse(File.ReadAllBytes(args[0]))) dialect = SnesEventDialect.Parse(doc.RootElement);
            var package = SnesEventPackage.Load(args[1]);
            var result = new Dictionary<string, object>();
            using (var jobs = JsonDocument.Parse(File.ReadAllBytes(args[2])))
            {
                var over = jobs.RootElement.GetProperty("over").EnumerateArray().Select(v => v.GetInt32()).ToHashSet();
                foreach (var job in jobs.RootElement.GetProperty("jobs").EnumerateArray())
                {
                    string id = job.GetProperty("id").GetString();
                    int ev = job.GetProperty("event").GetInt32();
                    var state = new SnesEventState(dialect.BitCount, dialect.WordCount);
                    if (job.TryGetProperty("bits", out var bits) && bits.ValueKind == JsonValueKind.String) state.LoadBitsHex(bits.GetString());
                    var host = new RecordingHost
                    {
                        Over = over, Gil = job.GetProperty("gil").GetInt32(),
                        Answers = new Queue<int>(job.GetProperty("answers").EnumerateArray().Select(v => v.GetInt32())),
                    };
                    var vm = new SnesEventVm(dialect, package, state, host);
                    if (job.TryGetProperty("draw", out var draw)) vm.Rng = new Fixed(draw.GetInt32());
                    if (job.TryGetProperty("map", out var map)) vm.SnesMap = map.GetInt32();
                    string error = null;
                    try
                    {
                        if (!package.Events.TryGetValue(ev, out int addr)) throw new InvalidOperationException($"no event {ev}");
                        vm.Start(addr);
                        for (int frame = 0; frame < 100000 && vm.Running; frame++) vm.Tick();
                        error = vm.Error;
                    }
                    catch (Exception ex) { error = ex.GetType().Name + ": " + ex.Message; }
                    result[id] = new { trace = vm.Trace.Lines.ToList(), error, running = vm.Running, acts = host.Acts, gil = host.Gil - job.GetProperty("gil").GetInt32() };
                }
            }
            File.WriteAllText(args[3], JsonSerializer.Serialize(result));
            return 0;
        }
    }
}
