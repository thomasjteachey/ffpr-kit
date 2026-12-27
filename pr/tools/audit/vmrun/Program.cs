using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using PrKit.Events;

namespace VmRun
{
    // The host offline: every primitive is done at once and recorded; a fight is won, a question answered "yes".
    //
    // Beside the VM's trace it keeps, in order, what the game's host (SnesEventPrHost) would do that lasts past the event
    // ("acts"), as the game does it: a command's PR ops under their own conditions, those of an arrival once its warp has
    // run, and before it those that take the party off what it rides. Each is [what, the command's address, ...]:
    //   warp map x y vehicle [people]    (vehicle: the one the command says the party rides, 0 none, -1 a warp that names
    //                             none; people: the map's NPCs whose switch is on as it loads)
    //   op mnemonic [i] [s] [r]   one of the package's PR ops
    //   show|hide object          an object's action; person slot 1|0: a person shown or hidden by the write of its bit
    //   fade in|out               the picture; none name: a command the port has nothing for
    //   ends                      the remaster's own script takes over: nothing after it counts
    sealed class RecordingHost : ISnesEventHost, ISnesEventMirror
    {
        public readonly PrScriptBuilder Script = new PrScriptBuilder("offline");
        public readonly List<object[]> Acts = new List<object[]>();
        readonly Dictionary<int, SnesEventPackage.Ops> afterWarp = new Dictionary<int, SnesEventPackage.Ops>();
        int riding;     // the transportation the last arrival put the party on

        void Act(string what, SnesEventInstr ins, params object[] rest) => Acts.Add(new object[] { what, ins.Addr }.Concat(rest).ToArray());

        public SnesEventWait Run(SnesEventVm vm, SnesEventInstr ins)
        {
            switch (ins.Prim)
            {
                case "battle":
                case "choice": return new SnesEventWait(() => true) { Value = 0 };
                case "actor":
                    foreach (var a in ins.Actions ?? Array.Empty<SnesEventAction>())
                        if (a.Name == "show" || a.Name == "hide") Act(a.Name, ins, ins.Object);
                    return null;
                case "actor_show":
                case "actor_hide": Act(ins.Prim.Substring(6), ins, ins.Arg("obj")); return null;
                case "fade": Act("fade", ins, ins.Name.Contains("in") ? "in" : "out"); return null;
                case "warp":
                    if (!vm.Package.TryWarp(ins.Addr, vm.SnesMap, out _)) { Act("none", ins, ins.Name); return null; }
                    if (riding > 0 && vm.Package.RideOff.TryGetValue(riding, out var down)) Play(ins, down);
                    riding = 0;
                    Act("warp", ins, ins.Arg("map"), ins.Arg("x"), ins.Arg("y"), ins.Arg("vehicle", -1), Shown(vm, ins.Arg("map")));
                    if (vm.Package.TryOps(ins.Addr, -1, out var own))
                    {
                        Play(ins, own);
                        riding = own.Main.Where(o => o.Mnemonic == "SetVehicle").Select(o => Convert.ToInt32(o.I[0])).LastOrDefault();
                    }
                    if (afterWarp.Remove(ins.Addr, out var ops)) Play(ins, ops);
                    return null;
                // the host's own work, nothing of it lasting (or, for what is given, in the trace)
                case "message": case "message_close": case "message_wait": case "actor_wait": case "wait": case "fade_wait":
                case "item": case "gil": case "song": case "song_stop": case "song_resume": case "sound": case "shake":
                case "flash": case "actor_event": case "party_pos": case "object_pos": case "status": return null;
                default: Splice(vm, ins); return null;
            }
        }

        // the NPCs a map's load leaves on the field (SnesEventRouter.Settle: a show bit below the first switch is none)
        static int[] Shown(SnesEventVm vm, int map) =>
            !vm.Package.Maps.TryGetValue(map, out var m) ? Array.Empty<int>()
            : m.Npcs.Where(n => n.ShowBit < Math.Max(0, vm.Package.InitFirst) || vm.State.Bit(n.ShowBit)).Select(n => n.Index).ToArray();

        // the package's PR ops for a command, as SnesEventPrHost.Splice plays them
        void Splice(SnesEventVm vm, SnesEventInstr ins)
        {
            if (!vm.Package.TryOps(ins.Addr, -1, out var ops)) { Act("none", ins, ins.Name); return; }
            foreach (var (bit, set) in ops.When)
                if (vm.State.Bit(bit) != set) return;
            if (ops.AfterWarp >= 0) afterWarp[ops.AfterWarp] = ops;
            else Play(ins, ops);
            foreach (var (bit, on) in ops.Bits)
                if (vm.State.SetBit(bit, on)) vm.Trace.Add("bit", (on ? "+" : "-") + bit.ToString("X3"));
            if (ops.Ends) Act("ends", ins);
        }

        void Play(SnesEventInstr ins, SnesEventPackage.Ops ops)
        {
            foreach (var o in ops.Main.Concat(ops.Blocks.SelectMany(b => b.Ops)))
                Act("op", ins, o.Mnemonic, o.I.Select(v => v is string ? 0 : Convert.ToInt32(v)).ToArray(), o.S, o.R);
        }

        // (false always: the trace names the command, and compare.py reads its flags and rewards by that line)
        public bool Mirror(SnesEventVm vm, SnesEventInstr ins)
        {
            if (ins.Prim != "event_bit") { Splice(vm, ins); return false; }
            if (vm.Package.TryOps(ins.Addr, -1, out _)) Splice(vm, ins);
            int bit = ins.Arg("bit");
            if (vm.SnesMap >= 0 && vm.Package.Maps.TryGetValue(vm.SnesMap, out var m))
                foreach (var npc in m.Npcs)
                    if (npc.ShowBit == bit) Act("person", ins, npc.Index, ins.Name.EndsWith("clear", StringComparison.Ordinal) ? 0 : 1);
            return false;
        }

        public int CaseWord(SnesEventVm vm, SnesEventInstr ins) => 1;
    }

    static class Program
    {
        // vmrun <dialect.json> <package.json> <jobs.json> <out.json>
        //   jobs: [{"id": "...", "event": N, "map": M, "bits": "hex"}]  ->  {"id": {"trace": [...], "error": null, "running": false, "acts": [...]}}
        static int Main(string[] args)
        {
            if (args.Length < 4) { Console.Error.WriteLine("vmrun <dialect.json> <package.json> <jobs.json> <out.json>"); return 2; }
            SnesEventDialect dialect;
            using (var doc = JsonDocument.Parse(File.ReadAllBytes(args[0]))) dialect = SnesEventDialect.Parse(doc.RootElement);
            var package = SnesEventPackage.Load(args[1]);
            var result = new Dictionary<string, object>();
            using (var jobs = JsonDocument.Parse(File.ReadAllBytes(args[2])))
            {
                foreach (var job in jobs.RootElement.EnumerateArray())
                {
                    string id = job.GetProperty("id").GetString();
                    int ev = job.GetProperty("event").GetInt32();
                    var state = new SnesEventState(dialect.BitCount, dialect.WordCount);
                    if (job.TryGetProperty("bits", out var bits) && bits.ValueKind == JsonValueKind.String) state.LoadBitsHex(bits.GetString());
                    var host = new RecordingHost();
                    var vm = new SnesEventVm(dialect, package, state, host);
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
                    result[id] = new { trace = vm.Trace.Lines.ToList(), error, running = vm.Running, acts = host.Acts };
                }
            }
            File.WriteAllText(args[3], JsonSerializer.Serialize(result));
            return 0;
        }
    }
}
