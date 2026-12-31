using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using HarmonyLib;
using UnityEngine;

namespace PrKit
{
    // Headless test runs: the game started with no window and no sound by tools/kit.py run, never
    // while someone plays, never writing a save. The kit's request is BepInEx/prkit_test.request:
    //   harness=1 [port=47811]   the command harness (Harness.cs; client tools/game_harness.py)
    //   minutes=N                quit after N minutes (default 30)
    //   anything else            for the mod: TestRun.Settings["mykey"]
    // Every run blocks all saves (slots, autosaves, the bestiary, the config) and mutes the game
    // every frame; if the save hooks can't be installed the run quits instead of risking a save.
    //   savesandbox=DIR writesaves=1   a run that plays on from its own saves: slots and autosaves are written, into
    //                            that folder only (ModSaves.Sandbox); the bestiary and the config still aren't. A mod
    //                            whose own request starts its runs says it with a file "writesaves" in that folder
    // FeatureHost.ApplyAll starts it and FeatureHost.Update ticks it.
    public static class TestRun
    {
        public const string RequestName = "prkit_test";
        public static bool Running { get; private set; }
        public static Dictionary<string, string> Settings { get; private set; } = new Dictionary<string, string>();
        static float quitAt = -1;

        public static bool Headless
        {
            get
            {
                try { return Application.isBatchMode; }
                catch (Exception) { return false; }
            }
        }

        public static string RequestPath(string name) => System.IO.Path.Combine(Game.BepInExDir, name + ".request");

        // Another request file of the mod's own (read and deleted): null when there is none.
        public static Dictionary<string, string> TakeRequest(string name) => RequestFile.Take(RequestPath(name));

        public static bool StartIfRequested(Harmony h)
        {
            if (Running) return true;
            var req = TakeRequest(RequestName);
            if (req == null) return JoinIfRunning(h);
            Settings = req;
            Kit.Info($"[test] run requested: {string.Join(", ", req.Select(kv => kv.Key + "=" + kv.Value))}");
            if (BlockSaves(h) == 0)
            {
                Kit.Error("[test] saves couldn't be blocked: quitting rather than risk writing one");
                Application.Quit();
                return false;
            }
            Running = true;
            Publish(req);
            quitAt = Time.realtimeSinceStartup + 60f * Math.Max(1, RequestFile.Int(req, "minutes", 30));
            Mute();
            if (RequestFile.Flag(req, "harness")) Harness.Start(h, RequestFile.Int(req, "port", Harness.DefaultPort));
            return true;
        }

        // One test run per process, whichever plugin's request started it (2026-12-10). Each plugin compiles its own copy
        // of the kit, and only the copy whose request file was there used to be in a test run: a plugin beside it kept
        // its test-only commands unregistered ("unknown command") and its own saves unblocked. The copy that starts a
        // run (or a harness: Harness.Start) publishes it in AppDomain data; a copy with no request of its own joins it,
        // at its load (FeatureHost.ApplyAll) or, when it loads first, on a request file of another plugin's that asks
        // for the harness (BepInEx/*.request with harness=1, read, not taken). A joined copy blocks saves, mutes and
        // registers its commands (the listening harness answers them: Harness.Register), but listens on no port and
        // never quits the game: the run's owner does.
        public const string RunKey = "prkit.testrun";
        public static bool Joined { get; private set; }

        internal static void Publish(Dictionary<string, string> settings)
        {
            try
            {
                if (AppDomain.CurrentDomain.GetData(RunKey) == null)
                    AppDomain.CurrentDomain.SetData(RunKey, new Dictionary<string, string>(settings ?? new Dictionary<string, string>(), StringComparer.OrdinalIgnoreCase));
            }
            catch (Exception e) { Hooks.WarnOnce("testrun-publish", e); }
        }

        public static bool JoinIfRunning(Harmony h)
        {
            if (Running) return true;
            Dictionary<string, string> run = null;
            string from = null;
            try
            {
                if (AppDomain.CurrentDomain.GetData(RunKey) is Dictionary<string, string> shared) { run = shared; from = "another plugin's run"; }
                // a request file only in a headless launch and only a fresh one: a leftover request (a plugin that's no
                // longer installed never takes its own) must never put a player's game in a test run with saves blocked
                else if (Headless && System.IO.Directory.Exists(Game.BepInExDir))
                    foreach (var f in System.IO.Directory.GetFiles(Game.BepInExDir, "*.request"))
                    {
                        if (DateTime.UtcNow - System.IO.File.GetLastWriteTimeUtc(f) > TimeSpan.FromMinutes(10)) continue;
                        var r = RequestFile.Parse(System.IO.File.ReadAllText(f));
                        if (RequestFile.Flag(r, "harness")) { run = r; from = System.IO.Path.GetFileName(f); break; }
                    }
            }
            catch (Exception e) { Hooks.WarnOnce("testrun-join", e); }
            if (run == null) return false;
            if (BlockSaves(h) == 0)
            {
                Kit.Error("[test] joining a test run: saves couldn't be blocked: quitting rather than risk writing one");
                Application.Quit();
                return false;
            }
            Settings = new Dictionary<string, string>(run, StringComparer.OrdinalIgnoreCase);
            Running = Joined = true;
            Mute();
            Kit.Info($"[test] joined the test run ({from}): saves blocked, this plugin's harness commands answered by the listening harness");
            return true;
        }

        public static void Update()
        {
            if (!Running) return;
            Mute();
            Harness.Update();
            if (quitAt > 0 && Time.realtimeSinceStartup > quitAt)
            {
                quitAt = -1;
                Quit("the run's time is up");
            }
        }

        public static void Quit(string why)
        {
            Kit.Info($"[test] done: {why}; quitting");
            Application.Quit();
        }

        // --- sound off: the game's own engine (SEAD) and Unity's, every frame (the game sets its
        // volume from the config while loading); the config itself is untouched -----------------------

        public static void Mute()
        {
            try { MuteSead(); }
            catch (Exception) { }
            try { AudioListener.volume = 0f; }
            catch (Exception) { }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void MuteSead() => SEAD.API.seadSetMasterVolume(0f, 0f);

        // --- no saves -------------------------------------------------------------------------------
        // A test run may load the player's latest save and must never write one: a warp's map change
        // autosaves (a mod's shop check wrote the PC's slot 21 on 2026-11-07), a won battle writes the
        // bestiary. Every SaveSlotManager.Save(slot, ...) overload, a script's AutoSave, and the
        // bestiary's and config's own Save are skipped. Types by name: the same in every PR.

        static int saveHooks = -1;
        public static bool SavesBlocked => saveHooks > 0;

        // This run writes its own slots and autosaves, in its sandbox (never while the save folder is the player's)
        public static bool WritesSaves => ModSaves.InSandbox && (Running && Settings.TryGetValue("writesaves", out var v) && v == "1" || SandboxSays);

        static bool SandboxSays => !string.IsNullOrEmpty(ModSaves.Sandbox) && System.IO.File.Exists(System.IO.Path.Combine(ModSaves.Sandbox, "writesaves"));

        // What the other plugins' copies of the kit are told of this run (their save blocks are hooked too): its settings, or
        // the sandbox of a run a mod's own request started
        internal static Dictionary<string, string> Shared => Running || !SandboxSays ? Settings
            : new Dictionary<string, string>(Settings, StringComparer.OrdinalIgnoreCase) { ["savesandbox"] = ModSaves.Sandbox, ["writesaves"] = "1" };

        // The number of save methods hooked (0: the slot saves couldn't be, so nothing is safe).
        public static int BlockSaves(Harmony h)
        {
            if (saveHooks >= 0) return saveHooks;
            int slotHooks = 0, n = 0;
            var slots = Hooks.TypeByName("Last.Management.SaveSlotManager");
            if (slots != null)
                foreach (var m in slots.GetMethods().Where(m => m.Name == "Save" && m.GetParameters().FirstOrDefault()?.ParameterType == typeof(int)))
                {
                    bool withCallback = m.GetParameters().Any(p => p.Name == "callback");
                    if (TryPatch(h, m, withCallback ? nameof(NoSaveCallback) : nameof(NoSave))) slotHooks++;
                }
            n = slotHooks;
            // a nested type: its runtime name has "+" (the dotted name finds nothing, and AutoSave went unblocked)
            var misc = Hooks.TypeByName("Last.Interpreter.Instructions.External+Misc");
            var auto = misc == null ? null : AccessTools.Method(misc, "AutoSave");
            if (auto != null && TryPatch(h, auto, nameof(NoAutoSave))) n++;
            foreach (var name in new[] { "Last.Management.PictureBookSaveManager", "Last.Management.SystemConfigManager" })
            {
                var t = Hooks.TypeByName(name);
                if (t == null) continue;
                foreach (var m in t.GetMethods().Where(m => m.Name == "Save"))
                    if (TryPatch(h, m, m.ReturnType == typeof(bool) ? nameof(NoDataSaveBool) : nameof(NoDataSave))) n++;
            }
            // the bestiary's updates write it without its Save: a battle script's registration SysCall
            // (図鑑登録) rewrote the PC's bestiary in a seed mod's test, 2026-11-12 (seed mods block them too)
            var book = Hooks.TypeByName("Last.Management.PictureBookSaveManager");
            if (book != null)
                foreach (var m in book.GetMethods().Where(m => m.Name is "Registration" or "UpdateDefeatCount" or "AddTotalSubjugationCount" or "UpdateScenarioFlags"))
                    if (TryPatch(h, m, m.ReturnType == typeof(bool) ? nameof(NoDataSaveBool) : nameof(NoDataSave))) n++;
            saveHooks = slotHooks == 0 ? 0 : n;
            Kit.Info($"[test] saves blocked for this run ({n} save methods hooked, {slotHooks} of them slot saves)");
            return saveHooks;
        }

        // A run that writes its own saves beside a plugin with an older copy of the kit, whose block can't tell: that copy's
        // blocks of the slot saves come off. Only while the game's save folder is the run's sandbox.
        internal static void LiftOtherBlocks()
        {
            if (!WritesSaves || Hooks.TypeByName("Last.Management.SaveSlotManager") is not { } slots) return;
            foreach (var m in slots.GetMethods().Where(m => m.Name == "Save"))
                foreach (var p in Harmony.GetPatchInfo(m)?.Prefixes.ToArray() ?? Array.Empty<Patch>())
                    if (p.PatchMethod.DeclaringType is { } t && t.FullName == typeof(TestRun).FullName && t != typeof(TestRun))
                    {
                        new Harmony(p.owner).Unpatch(m, p.PatchMethod);
                        Kit.Info($"[test] {t.Assembly.GetName().Name}'s block of the slot saves lifted: this run writes into its sandbox");
                    }
        }

        static bool TryPatch(Harmony h, MethodInfo m, string prefix)
        {
            try
            {
                h.Patch(m, prefix: new HarmonyMethod(typeof(TestRun), prefix));
                return true;
            }
            catch (Exception e)
            {
                Kit.Warn($"[test] {m.DeclaringType?.Name}.{m.Name} not hooked: {e.Message}");
                return false;
            }
        }

        public static bool NoSave(int slotId)
        {
            if (WritesSaves) return true;
            Kit.Info($"[test] save to slot {slotId} skipped (test run)");
            return false;
        }

        public static bool NoSaveCallback(int slotId, Il2CppSystem.Action<bool> callback)
        {
            if (WritesSaves) return true;
            Kit.Info($"[test] save to slot {slotId} skipped (test run), reported done");
            try { callback?.Invoke(true); }
            catch (Exception e) { Kit.Warn($"[test] save callback: {e.Message}"); }
            return false;
        }

        static readonly HashSet<string> dataSaveNoted = new HashSet<string>();

        public static bool NoDataSave(MethodBase __originalMethod)
        {
            lock (dataSaveNoted)
                if (dataSaveNoted.Add($"{__originalMethod.DeclaringType?.Name}.{__originalMethod.Name}"))
                    Kit.Info($"[test] {__originalMethod.DeclaringType?.Name}.{__originalMethod.Name} skipped (test run)");
            return false;
        }

        public static bool NoDataSaveBool(MethodBase __originalMethod, ref bool __result)
        {
            NoDataSave(__originalMethod);
            __result = true;
            return false;
        }

        public static bool NoAutoSave(ref int __result)
        {
            if (WritesSaves) return true;
            Kit.Info("[test] a script's autosave skipped (test run)");
            __result = 0;
            return false;
        }
    }
}
