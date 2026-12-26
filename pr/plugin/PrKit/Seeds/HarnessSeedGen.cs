using System;
using System.IO;
using UnityEngine;

namespace PrKit.Seeds
{
    // A seed made in the game by a harness command, for a mod's test runs: Start answers at once (a seed can take longer than the
    // harness gives one command), Update takes the finished seed, loads it and applies it as the mod's screen does, and State says
    // how it went. A test waits with `until <word>: (seed|error) 900 check <the mod's status command> every 5`.
    // The mod registers its own command, with its own arguments, and shows State in its status command.
    public sealed class HarnessSeedGen
    {
        public string Tag = "[seed]", Command = "gen";   // log lines: "<Tag> <Command>: <State>"
        public SeedGenerator Gen;
        public SeedLibrary Lib;
        public string Unreadable = "";                   // what the mod can add when a made seed can't be read
        public Func<SeedInfo, string> Made = s => $"seed {s.SeedText} made in {s.Seconds:0.0} s";

        string id, state = "none yet";
        float started;

        public string State => id != null ? $"generating {id} ({Time.realtimeSinceStartup - started:0} s)" : state;

        // null when a seed can be started, else why not
        public string Busy => id != null ? "error: a seed is being made (" + State + ")" : null;

        // what: the mode or the like, for the answer; status: the command that says when it is done; extra: the generator's own
        // arguments
        public string Start(string seed, string flags, string what, string status, params (string Name, string Value)[] extra)
        {
            if (Busy is string busy) return busy;
            var folder = SeedLibrary.NewId(seed) + "-test";
            var error = Gen.Start(seed, flags, Lib.DirFor(folder), extra);
            if (error != null) return state = "error: " + error;
            id = folder;
            started = Time.realtimeSinceStartup;
            return $"generating {id}{(string.IsNullOrEmpty(what) ? "" : $" ({what})")}; `{status}` reports when it is done";
        }

        // every frame
        public void Update()
        {
            if (id == null || !Gen.TakeResult(out bool ok, out string error, out string dir)) return;
            id = null;
            try
            {
                if (!ok) { state = $"error: {error}"; return; }
                var seed = Lib.Load(Path.GetFileName(dir));
                if (seed == null) { state = "error: the seed was made but can't be read" + Unreadable; return; }
                var failed = Lib.Apply(seed);
                state = failed != null ? "error: apply: " + failed : Made(seed);
            }
            catch (Exception e) { state = $"error: {e.GetType().Name}: {e.Message}"; }
            finally { Kit.Info($"{Tag} {Command}: {state}"); }
        }
    }
}
