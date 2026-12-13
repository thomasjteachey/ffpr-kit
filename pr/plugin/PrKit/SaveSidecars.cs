#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using HarmonyLib;
using Last.Management;
using Last.Map;

namespace PrKit
{
    // A mod's own data beside each save slot (any PR): a sidecar is text the mod writes when the game saves a slot and
    // gets back when that slot loads; a new game starts it fresh. The file sits next to the slot in the game's save
    // folder as "<mod tag>_<name>_<slot>.txt" (ModSaves.Tag; Steam Cloud syncs the folder), so it travels with the save.
    // Test runs never write the save folder: their sidecars go to BepInEx/test-sidecars, and the harness's
    // `sidecar save|load <slot>` drives the same code (the game's own saves are blocked there).
    public static class SaveSidecars
    {
        sealed class Sidecar { public string Name; public Func<string> Write; public Action<string> Read; public Action Fresh; }

        static readonly List<Sidecar> sidecars = new List<Sidecar>();
        static bool patched;
        static int loadingSlot = -1;
        public static string LastNote = "";

        // name: a file-name-safe word; write: the text to keep (null: nothing); read: the slot's text (null when the slot
        // has none: a save from before the mod kept any); fresh: a new game
        public static void Add(Harmony h, string name, Func<string> write, Action<string> read, Action fresh)
        {
            if (string.IsNullOrEmpty(name) || name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) throw new ArgumentException("sidecar name");
            sidecars.RemoveAll(s => s.Name == name);
            sidecars.Add(new Sidecar { Name = name, Write = write, Read = read, Fresh = fresh });
            if (patched) return;
            patched = true;
            var t = typeof(SaveSlotManager);
            foreach (var m in t.GetMethods().Where(m => m.Name == "Save" && m.GetParameters().FirstOrDefault()?.ParameterType == typeof(int)))
                h.Patch(m, postfix: new HarmonyMethod(typeof(SaveSidecars), nameof(Saved)));
            var load = t.GetMethod("GotoLoadSaveData");
            if (load != null) h.Patch(load, prefix: new HarmonyMethod(typeof(SaveSidecars), nameof(Loading)));
            foreach (var m in t.GetMethods().Where(m => m.Name == "LoadAsync"))
                h.Patch(m, prefix: new HarmonyMethod(typeof(SaveSidecars), nameof(LoadingAsync)));
            var init = AccessTools.Method(typeof(UserDataManager), "Initialize", Type.EmptyTypes);
            if (init != null) h.Patch(init, postfix: new HarmonyMethod(typeof(SaveSidecars), nameof(Initialized)));
            var restore = AccessTools.Method(typeof(LoadData), "RestoreSaveData", Type.EmptyTypes);
            if (restore != null) h.Patch(restore, postfix: new HarmonyMethod(typeof(SaveSidecars), nameof(Restored)));
            Harness.Register("sidecar", Command, "sidecar save|load <slot> | list: the mods' save sidecars (test runs: BepInEx/test-sidecars)");
        }

        public static string Folder()
        {
            if (TestRun.Running || ModSaves.IsTestRun()) return Path.Combine(Game.BepInExDir, "test-sidecars");
            try { return SaveSlotManager.Instance()?.GetSavePath(); } catch (Exception) { return null; }
        }

        public static string PathFor(string name, int slot)
        {
            var dir = Folder();
            return string.IsNullOrEmpty(dir) ? null : Path.Combine(dir, $"{ModSaves.Tag ?? "game"}_{name}_{slot}.txt");
        }

        public static int WriteAll(int slot)
        {
            int n = 0;
            foreach (var s in sidecars)
            {
                try
                {
                    var text = s.Write?.Invoke();
                    var path = PathFor(s.Name, slot);
                    if (text == null || path == null) continue;
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    File.WriteAllText(path + ".tmp", text);
                    File.Copy(path + ".tmp", path, true);
                    File.Delete(path + ".tmp");
                    n++;
                }
                catch (Exception e) { Hooks.WarnOnce("sidecar-write-" + s.Name, e); }
            }
            LastNote = $"slot {slot}: {n} sidecars written";
            return n;
        }

        public static int ReadAll(int slot)
        {
            int n = 0;
            foreach (var s in sidecars)
            {
                try
                {
                    var path = PathFor(s.Name, slot);
                    string text = path != null && File.Exists(path) ? File.ReadAllText(path) : null;
                    s.Read?.Invoke(text);
                    if (text != null) n++;
                }
                catch (Exception e) { Hooks.WarnOnce("sidecar-read-" + s.Name, e); }
            }
            LastNote = $"slot {slot}: {n} sidecars read";
            return n;
        }

        public static void Saved(int __0, bool __runOriginal)
        {
            if (!__runOriginal || TestRun.Running) return;   // a save the test run blocked wrote nothing: neither do its sidecars
            WriteAll(__0);
            Kit.Info($"[sidecar] {LastNote}");
        }

        public static void Loading(SaveSlotData __0)
        {
            try { loadingSlot = __0?.Id ?? -1; } catch (Exception) { loadingSlot = -1; }
        }

        public static void LoadingAsync(object[] __args)
        {
            loadingSlot = __args != null && __args.Length > 0 && __args[0] is int slot ? slot : loadingSlot;
        }

        public static void Initialized()
        {
            foreach (var s in sidecars)
                try { s.Fresh?.Invoke(); } catch (Exception e) { Hooks.WarnOnce("sidecar-fresh-" + s.Name, e); }
        }

        public static void Restored()
        {
            if (loadingSlot < 0) return;
            int slot = loadingSlot;
            loadingSlot = -1;
            ReadAll(slot);
            Kit.Info($"[sidecar] {LastNote}");
        }

        static string Command(string[] a)
        {
            string sub = a.Length > 0 ? a[0] : "list";
            int slot = a.Length > 1 && int.TryParse(a[1], out var v) ? v : 0;
            if (sub == "save") { WriteAll(slot); return "sidecar " + LastNote + $" ({Folder()})"; }
            if (sub == "load") { ReadAll(slot); return "sidecar " + LastNote; }
            return $"sidecars: {string.Join(", ", sidecars.Select(s => s.Name))}; folder {Folder()}";
        }
    }
}
#endif
