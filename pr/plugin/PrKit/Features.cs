using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using BepInEx.Configuration;
using HarmonyLib;

namespace PrKit
{
    // One thing a mod changes: its config switch, its hooks, its per-frame work, its self-check.
    // A new feature is one class (plugin/<Mod>Plugin/<Feature>.cs) added to the plugin's host:
    //
    //   class FasterBattles : Feature
    //   {
    //       public FasterBattles() : base("Battle", "FasterBattles", true, "Battle speed x2 at the fastest setting.") { }
    //       ConfigEntry<float> factor;
    //       public override void Bind() => factor = Setting("Factor", 2f, "How much faster.");
    //       public override void Apply(Harmony h) =>
    //           Hooks.Patch(h, typeof(SomeGameClass), "SomeMethod", typeof(FasterBattles), postfix: nameof(SomeMethod_Postfix));
    //       public static void SomeMethod_Postfix(SomeGameClass __instance, ref float __result)
    //       {
    //           if (!Hooks.IsA<SomeGameClass>(__instance)) return;
    //           ...
    //       }
    //       public override string Check() => Master.Ready ? "battle speed table seen" : null;
    //   }
    //
    // Hooks are static methods (Harmony calls them); keep the feature's state static too, or reach
    // the instance through a static field the constructor sets.
    public abstract class Feature
    {
        protected Feature(string section, string key, bool defaultOn, string description)
        {
            Section = section;
            Key = key;
            DefaultOn = defaultOn;
            Description = description;
        }

        // No switch: always on (what the mod's other features need).
        protected Feature() : this(null, null, true, null) { }

        public string Section { get; }
        public string Key { get; }
        public bool DefaultOn { get; }
        public string Description { get; }
        public bool Enabled { get; internal set; }
        public string Name => Key ?? GetType().Name;
        public FeatureHost Host { get; internal set; }

        // One more setting in this feature's config section.
        protected ConfigEntry<T> Setting<T>(string key, T value, string description) =>
            Host.Config.Bind(Section ?? "General", key, value, description);

        public virtual void Bind() { }                  // read its Setting()s; before Apply
        public virtual void Apply(Harmony harmony) { }  // install its hooks (once, at load)
        public virtual void Update() { }                // every frame
        public virtual void OnGUI() { }                 // Unity's IMGUI pass, every frame

        // Once the game's master data has loaded (Master.Ready): a line for the log saying what the
        // feature found (its data in place, a table's size...), "" for nothing, or null to be asked
        // again half a second later. The log line is how a headless run proves the feature works.
        public virtual string Check() => "";
    }

    // The plugin's features: binds their switches, applies the enabled ones (one failing doesn't
    // stop the others), ticks them from the plugin's runner, runs their checks, times them.
    public sealed partial class FeatureHost
    {
        public ConfigFile Config { get; }
        public Harmony Harmony { get; }
        public IReadOnlyList<Feature> All => features;
        public bool TestRuns = true;   // ApplyAll picks up a test-run request (TestRun.cs)

        readonly List<Feature> features = new List<Feature>();
        readonly HashSet<Feature> checkedOnes = new HashSet<Feature>();
        // perf: ticks spent and the worst single call, per feature and pass ("EnemyAtb", "EnemyAtb gui")
        readonly Dictionary<string, (long Total, long Worst)> cost = new Dictionary<string, (long, long)>();
        readonly bool perfLog;
        readonly bool padWithoutFocus;
        readonly Stopwatch clock = Stopwatch.StartNew();
        long perfSince, frames, lastFrameAt, worstFrame;
        int frame;
        bool padApplied;

        public FeatureHost(ConfigFile config, Harmony harmony)
        {
            Config = config;
            Harmony = harmony;
            perfLog = config.Bind("Kit", "PerfLog", false,
                "Log what the plugin's features cost per frame, every 2 minutes ([perf] lines).").Value;
            padWithoutFocus = config.Bind("Input", "PadWithoutFocus", true,
                "Keep the controller working when the game's window loses focus (Steam Deck / Proton: a helper window " +
                "can take focus while the game is on screen, and the controller stops until the game is focused again).").Value;
#if PRKIT_PORTS
            if (PortData.Present) CombatRules.Bind(config);
#endif
            // the battle ledger and the bug report key: every kit plugin has their config keys, one copy runs them
            BattleLedger.Bind(config);
            BugReport.Bind(config);
        }

        public T Add<T>(T feature) where T : Feature
        {
            feature.Host = this;
            feature.Enabled = feature.Key == null ||
                              Config.Bind(feature.Section ?? "General", feature.Key, feature.DefaultOn, feature.Description ?? "").Value;
            features.Add(feature);
            return feature;
        }

        public T Get<T>() where T : Feature => features.OfType<T>().FirstOrDefault();

        public void ApplyAll()
        {
            var on = new List<string>();
            var off = new List<string>();
            var failed = new List<string>();
            var ms = new List<string>();
            var watch = new Stopwatch();
            foreach (var f in features)
            {
                if (!f.Enabled) { off.Add(f.Name); continue; }
                try
                {
                    watch.Restart();
                    f.Bind();
                    f.Apply(Harmony);
                    on.Add(f.Name);
                    ms.Add($"{f.Name} {watch.ElapsedMilliseconds}");
                }
                catch (Exception e)
                {
                    f.Enabled = false;
                    failed.Add(f.Name);
                    Kit.Error($"[kit] {f.Name} didn't start, so it stays off: {e}");
                }
            }
            Kit.Info($"[kit] features on: {List(on)}; off in the config: {List(off)}" +
                     (failed.Count > 0 ? $"; failed: {List(failed)}" : "") +
                     (ms.Count > 0 ? $" (ms: {string.Join(", ", ms)})" : ""));
#if PRKIT_PORTS
            if (PortData.Present) StartPortHosts();
            else Kit.Info("[kit] port hosts off: no port package installed");
            // a port's pictures of SNES layers the PR has no tiles for (a BG3 a mod added): their own file, no port host
            // needed (one kit copy per process draws them)
            try { Events.RoomOverlays.Start(); }
            catch (Exception e) { Kit.Error($"[overlay] start: {e}"); }
#endif
            try { BattleLedger.Start(Harmony); }
            catch (Exception e) { Kit.Error($"[ledger] start: {e}"); }
            try { BugReport.Start(Harmony); }
            catch (Exception e) { Kit.Error($"[bugreport] start: {e}"); }
            if (TestRuns)
            {
                try { TestRun.StartIfRequested(Harmony); }
                catch (Exception e) { Kit.Error($"[test] request: {e}"); }
            }
            else
            {
                // no runs of its own: still part of another plugin's (no saves, its harness commands answered)
                try { TestRun.JoinIfRunning(Harmony); }
                catch (Exception e) { Kit.Error($"[test] join: {e}"); }
            }
        }

#if PRKIT_PORTS
        // what one game's build adds to the port hosts: that game's folder fills these in (Ff4, Ff5, Ff6: PortHosts.cs)
        partial void RegisterGameAi();
        partial void RegisterGameEngine();
        partial void RegisterGameRewards();     // PortRewards.Install
        partial void StartGameHosts();
        partial void UpdateGameHosts();   // every frame, with a port installed

        // the kit's port hosts, only when an installed mod's data has a port package (PortData): off for every other plugin
        bool portHostsStarted;

        // A port's Magicite folder changed while the game runs (a new seed's port copied in, between games; Magicite's
        // registry and the tables are the caller's: MagiciteLive, LiveData): the hosts look again. Ones that found no
        // port at load start now, the event VM reads its package again, combat.json is read again. An AI or engine
        // package a host already runs stays the one it read at load (a changed one needs a restart). Null: done.
        public string ReloadPort()
        {
            PortData.Rescan();
            try { Events.RoomOverlays.Start(); }
            catch (Exception e) { Kit.Error($"[overlay] reload: {e}"); }
            if (!PortData.Present) return "no port package installed";
            CombatRules.Bind(Config);
            CombatRules.Reread();
            if (!portHostsStarted)
            {
                StartPortHosts();
                return Events.SnesEventHost.Hosting || Events.SnesEventHost.Other != null ? null : Events.SnesEventHost.State;
            }
            string error = null;
            try { error = Events.SnesEventHost.Reload(); }
            catch (Exception e) { error = e.Message; Kit.Error($"[snesev] reload: {e}"); }
            try { Ai.SnesAiPort.Start(Harmony); }
            catch (Exception e) { Kit.Error($"[snesai] host: {e}"); }
            try { Engine.SnesEnginePort.Start(Harmony); }
            catch (Exception e) { Kit.Error($"[snesengine] host: {e}"); }
            StartGameHosts();
            StartPortRules();
            return error;
        }

        void StartPortHosts()
        {
            portHostsStarted = true;
            Kit.Info("[kit] port hosts on: " + PortData.Found);
            // an installed port's SNES events on the kit's VM (one plugin hosts it per process)
            try { Events.SnesEventHost.Start(Harmony); }
            catch (Exception e) { Kit.Error($"[snesev] host: {e}"); }
            // the kit's script commands any port may write, whatever runs its events (a reward's KIT:learn)
            try { LearnAbility.Enable(Harmony); }
            catch (Exception e) { Kit.Error($"[kit] {LearnAbility.Command}: {e}"); }
            try { GiveFirst.Enable(Harmony); }
            catch (Exception e) { Kit.Error($"[kit] {GiveFirst.Command}: {e}"); }
            try { ShopRewards.Enable(Harmony); }
            catch (Exception e) { Kit.Error($"[kit] {ShopRewards.Command}: {e}"); }
            // an installed port's SNES monster AI (each game's dialect registers itself; nothing installed: idle)
            try
            {
                RegisterGameAi();
                Ai.SnesAiPort.Start(Harmony);
            }
            catch (Exception e) { Kit.Error($"[snesai] host: {e}"); }
            // an installed port's own battle-engine routines on the kit's 65816 core (each game binds its hooks)
            try
            {
                RegisterGameEngine();
                Engine.SnesEnginePort.Start(Harmony);
            }
            catch (Exception e) { Kit.Error($"[snesengine] host: {e}"); }
            StartGameHosts();
            StartPortRules();
        }

        // the battle rules a port may ask for in its combat.json, each only when it does (PortRule)
        void StartPortRules()
        {
            try
            {
                RegisterGameRewards();
                PortRewards.Start(Harmony);
                PortEncounters.Start(Harmony);
                SwitchRows.Start();
                CommandLists.Start();
                BattleTally.Start();
                AnyGear.Start(Harmony);
                ScanEntries.Start(Harmony);
                WideNumbers.Start(Harmony);
                LostFights.Start(Harmony);
            }
            catch (Exception e) { Kit.Error($"[port] rules: {e}"); }
        }
#endif

        static string List(List<string> names) => names.Count == 0 ? "none" : string.Join(", ", names);

        // From the plugin's runner (a MonoBehaviour's Update).
        public void Update()
        {
            frame++;
            if (!padApplied) padApplied = PadFocus.Apply(padWithoutFocus);
            if (TestRuns || TestRun.Running) Safe("test run", TestRun.Update);
            Safe("battle ledger", BattleLedger.Update);
            Safe("bug report", BugReport.Update);
#if PRKIT_PORTS
            Safe("port claims", PortClaim.Update);   // the first frame: hosts that waited for every plugin start
            if (PortData.Present)
            {
                Safe("event host", Events.SnesEventHost.Update);
                Safe("ai host", Ai.SnesAiPort.Update);
                Safe("switch rows", SwitchRows.Update);
                Safe("command lists", CommandLists.Update);
                Safe("battle tally", BattleTally.Update);
                Safe("wide numbers", WideNumbers.Update);
                UpdateGameHosts();
            }
            Safe("room overlays", Events.RoomOverlays.Update);
#endif
            foreach (var f in features)
            {
                if (!f.Enabled) continue;
                long t0 = perfLog ? clock.ElapsedTicks : 0;
                try { f.Update(); }
                catch (Exception e) { Hooks.WarnOnce(f.Name + " update", e); }
                if (perfLog) Cost(f.Name, t0);
            }
            if (frame % 30 == 0 && checkedOnes.Count < features.Count) RunChecks();
            if (perfLog) Perf();
        }

        public void OnGUI()
        {
            try { BugReport.OnGUI(); }
            catch (Exception e) { Hooks.WarnOnce("bug report gui", e); }
            try { FieldTimers.OnGUI(); }
            catch (Exception e) { Hooks.WarnOnce("field timers gui", e); }
            foreach (var f in features)
            {
                if (!f.Enabled) continue;
                long t0 = perfLog ? clock.ElapsedTicks : 0;
                try { f.OnGUI(); }
                catch (Exception e) { Hooks.WarnOnce(f.Name + " gui", e); }
                if (perfLog) Cost(f.Name + " gui", t0);
            }
        }

        void RunChecks()
        {
            bool ready;
            try { ready = Master.Ready; }
            catch (Exception) { ready = false; }
            if (!ready) return;
            foreach (var f in features)
            {
                if (checkedOnes.Contains(f)) continue;
                if (!f.Enabled) { checkedOnes.Add(f); continue; }
                string line;
                try { line = f.Check(); }
                catch (Exception e) { line = $"check failed: {e.GetType().Name}: {e.Message}"; }
                if (line == null) continue;
                checkedOnes.Add(f);
                if (line.Length > 0) Kit.Info($"[check] {f.Name}: {line}");
            }
        }

        void Cost(string key, long t0)
        {
            long spent = clock.ElapsedTicks - t0;
            var c = cost.TryGetValue(key, out var v) ? v : (0L, 0L);
            cost[key] = (c.Item1 + spent, Math.Max(c.Item2, spent));
        }

        // a [perf] line every 2 minutes: fps, the longest frame, each feature's cost per second and its worst call
        void Perf()
        {
            frames++;
            long now = clock.ElapsedTicks;
            if (lastFrameAt > 0) worstFrame = Math.Max(worstFrame, now - lastFrameAt);
            lastFrameAt = now;
            double seconds = (now - perfSince) / (double)Stopwatch.Frequency;
            if (seconds < 120) return;
            double ms = 1000.0 / Stopwatch.Frequency;
            var parts = cost.OrderByDescending(kv => kv.Value.Total)
                .Select(kv => $"{kv.Key} {kv.Value.Total * ms / seconds:0.00} ms/s (worst {kv.Value.Worst * ms:0.0} ms)");
            Kit.Info($"[perf] {seconds:0} s, {frames / seconds:0.0} fps, worst frame {worstFrame * ms:0} ms; {string.Join(", ", parts)}");
            cost.Clear();
            frames = 0;
            worstFrame = 0;
            perfSince = now;
        }

        static void Safe(string where, Action a)
        {
            try { a(); }
            catch (Exception e) { Hooks.WarnOnce(where, e); }
        }
    }
}
