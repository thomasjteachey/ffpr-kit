using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using PrKit.Events;

namespace VmRun
{
    // The host offline: every primitive is done at once and recorded; a fight is won, a question answered "yes".
    sealed class RecordingHost : ISnesEventHost
    {
        public readonly PrScriptBuilder Script = new PrScriptBuilder("offline");

        public SnesEventWait Run(SnesEventVm vm, SnesEventInstr ins)
        {
            if (ins.Prim == "battle") return new SnesEventWait(() => true) { Value = 0 };
            if (ins.Prim == "choice") return new SnesEventWait(() => true) { Value = 0 };
            return null;
        }

        public int CaseWord(SnesEventVm vm, SnesEventInstr ins) => 1;
    }

    static class Program
    {
        // vmrun <dialect.json> <package.json> <jobs.json> <out.json>
        //   jobs: [{"id": "...", "event": N, "map": M, "bits": "hex"}]  ->  {"id": {"trace": [...], "error": null, "running": false}}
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
                    var vm = new SnesEventVm(dialect, package, state, new RecordingHost());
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
                    result[id] = new { trace = vm.Trace.Lines.ToList(), error, running = vm.Running };
                }
            }
            File.WriteAllText(args[3], JsonSerializer.Serialize(result));
            return 0;
        }
    }
}
