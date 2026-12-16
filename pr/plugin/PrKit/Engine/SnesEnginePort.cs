using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace PrKit.Engine
{
    // A port's own battle-engine routines for players, game-free half (docs/one-button-porting.md, "Battle engine
    // code"): the Magicite folder holding engine_vm.json (written at port time, tools/engine_package.py) and its dialect
    // (named in the package, copied beside it). Each game's module binds the PR calculation points it knows
    // (Bind: dialect hook name -> install); a routine whose hook no module binds stays the PR's,
    // and every binding gives the PR's own result while CombatRules says PR.
    // Harness: `snesengine` (state; load <folder>; run <routine> name=value ...).
    public static class SnesEnginePort
    {
        public const string PackageFile = "engine_vm.json";
        public static string State { get; private set; } = "not started";
        public static SnesEngine Engine { get; private set; }
        public static readonly List<string> Bound = new List<string>();
        public static readonly Dictionary<string, int> Runs = new Dictionary<string, int>();
        public static string Last = "";
        // Per battle: what a binding keeps between runs in one battle (a monster's emptied steal slots ...); cleared
        // when the PR creates a battle (InstantiateManager.Create).
        public static readonly Dictionary<string, int> Memory = new Dictionary<string, int>();
        public static int BattleSerial { get; private set; }
        static readonly Dictionary<string, Func<HarmonyLib.Harmony, SnesEngine, string, bool>> binders =
            new Dictionary<string, Func<HarmonyLib.Harmony, SnesEngine, string, bool>>();
        static HarmonyLib.Harmony harmony;
        static bool started;

        // A game's module: install the PR hook named `hook` in the dialect, running `routine` on the engine.
        public static void Bind(string hook, Func<HarmonyLib.Harmony, SnesEngine, string, bool> install) => binders[hook] = install;

        public static void Start(HarmonyLib.Harmony h)
        {
            if (started) return;
            started = true;
            harmony = h;
            Harness.Register("snesengine", Command,
                "snesengine [status] | load <folder> | run <routine> name=value ... : the port's own battle-engine routines on the kit's 65816 core");
            var dir = MagiciteDir.ImportDir;
            var found = Directory.Exists(dir)
                ? Directory.GetDirectories(dir).Where(f => File.Exists(Path.Combine(f, PackageFile))).OrderBy(f => f).ToArray()
                : Array.Empty<string>();
            if (found.Length == 0) { State = "no port engine package in " + dir; started = false; return; }   // Start may look again
            if (found.Length > 1) { State = "several ports' engine packages, none run"; Kit.Warn("[snesengine] " + State); return; }
            // the plugin that ships the port hosts it (PortClaim); another copy only when none does
            var turn = PortClaim.Check(found[0], () => Start(h), out string why);
            if (turn != PortClaim.Turn.Claim)
            {
                State = why;
                if (turn == PortClaim.Turn.Wait) started = false;   // the retry starts it again on the first frame
                return;
            }
            Load(found[0]);
        }

        static bool battleHooked;
        static void HookBattleStart()
        {
            if (battleHooked || harmony == null) return;
            battleHooked = true;
            try
            {
                var create = HarmonyLib.AccessTools.Method(typeof(Last.Battle.InstantiateManager), "Create");
                if (create != null) harmony.Patch(create, postfix: new HarmonyLib.HarmonyMethod(typeof(SnesEnginePort), nameof(Create_Postfix)));
            }
            catch (Exception e) { Kit.Warn("[snesengine] no battle-start hook: " + e.Message); }
        }

        public static void Create_Postfix()
        {
            BattleSerial++;
            Memory.Clear();
        }

        public static string Load(string folder)
        {
            // one plugin hosts per process (each kit plugin compiles this host), like the event and AI hosts
            const string claimKey = "prkit.engine.port";
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                var by = d.GetData(claimKey) as string;
                if (by != null && by != Kit.ModName) { State = PortClaim.Taken("snesengine", by, folder); return State; }
                d.SetData(claimKey, Kit.ModName);
            }
            try
            {
                var package = SnesEnginePackage.Load(Path.Combine(folder, PackageFile));
                var dialect = SnesEngineDialect.Load(Path.Combine(folder, package.Dialect));
                if (!string.IsNullOrEmpty(dialect.Game) && !string.Equals(dialect.Game, Game.Current.ToString(), StringComparison.OrdinalIgnoreCase))
                {
                    State = $"the package is for {dialect.Game}";
                    return State;
                }
                Engine = new SnesEngine(dialect, package);
                HookBattleStart();
                Bound.Clear();
                foreach (var name in package.Entries.Keys)
                {
                    if (!dialect.Routines.TryGetValue(name, out var r)) continue;
                    if (binders.TryGetValue(r.Hook, out var install) && install(harmony, Engine, name)) Bound.Add(name);
                }
                State = $"{Path.GetFileName(folder)}: {package.Entries.Count} routines, bound: {(Bound.Count == 0 ? "none" : string.Join(", ", Bound))}";
                Kit.Info("[snesengine] " + State);
                Kit.Info("[combat] " + CombatRules.Status());   // the bindings run their routines only under SNES rules
            }
            catch (Exception e)
            {
                State = $"error: {e.GetType().Name}: {e.Message}";
                Kit.Warn("[snesengine] " + State);
            }
            return State;
        }

        // From a binding, after each run: counts and the last result, for the harness.
        public static void Note(string routine, SnesEngineRun run, string outcome)
        {
            Runs[routine] = Runs.TryGetValue(routine, out int n) ? n + 1 : 1;
            Last = $"{routine}: {(run.Ok ? string.Join(" ", run.Outputs.Where(o => o.Key.Length > 1).Select(o => $"{o.Key}={o.Value}")) : "error " + run.Error)}" +
                   $" ({run.Steps} steps) -> {outcome}";
        }

        static string Command(string[] a)
        {
            if (a.Length >= 2 && a[0] == "load")
            {
                string path = string.Join(" ", a.Skip(1));
                return Load(Path.IsPathRooted(path) ? path : Path.Combine(Game.BepInExDir, path));
            }
            if (a.Length >= 2 && a[0] == "run")
            {
                if (Engine == null) return "no package";
                var values = new Dictionary<string, int>();
                foreach (var kv in a.Skip(2))
                {
                    int eq = kv.IndexOf('=');
                    if (eq > 0 && int.TryParse(kv.Substring(eq + 1), out int v)) values[kv.Substring(0, eq)] = v;
                }
                var run = Engine.Run(a[1], values);
                return run.Ok ? string.Join(" ", run.Outputs.Select(o => $"{o.Key}={o.Value}")) + $" ({run.Steps} steps)" : "error: " + run.Error;
            }
            return $"{State}; {CombatRules.Status()}; runs: {(Runs.Count == 0 ? "none" : string.Join(", ", Runs.Select(r => $"{r.Key} {r.Value}")))}" +
                   (Last.Length > 0 ? "; last: " + Last : "");
        }
    }
}
