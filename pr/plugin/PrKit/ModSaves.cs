using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using HarmonyLib;

namespace PrKit
{
    // A mod's own saves, apart from the game's and other mods' (2026-11-19: seed mods must be
    // using different save directories than the vanilla ones). The game keeps every file in one folder,
    // Documents/My Games/FINAL FANTASY <n> PR/Steam/<Steam id> (SaveSlotManager.GetSavePath), each named
    // base64(sha256(name + ".sav")) with '/' as '=' (FileOperationUtility.ConvertSha256): slot1..slot20,
    // slot21 (autosave), slot22 (suspend), system_slot (which slots exist), PictureBook (the bestiary),
    // System (the settings). Steam Cloud syncs only that folder (FF6's rule: pattern *, not recursive, at
    // most 100 files), so instead of a subfolder (which wouldn't reach the Deck) a mod's saves get names of
    // their own there: "<Tag>_slot3.sav" and so on (the user chose that over real subfolders). The settings
    // stay shared. On a mod's first start its save list begins as a copy of the shared one (nothing is
    // moved or deleted: the game's own files stay as they are); from then on each list is its own.
    //
    //   ModSaves.Apply(harmony, "MyMod");   in the plugin's Load
    //
    // A mod with a story of its own can't go on from the game's saves: with StartEmpty set before Apply its list begins empty.
    //
    // Lists in folders (a seed mod's saves per seed, 2026-12-11): with ListFolder set, the
    // slots, autosave, quick save and system_slot (which slots exist) live in "<Tag>/<list>/" under the
    // save folder, by the game's own hashed names; the game shows only the current list. Steam Cloud
    // doesn't reach these (the user chose per-seed lists over cloud sync for them). The bestiary stays
    // one per mod. The first start with lists sorts the flat "<Tag>_slotN" saves into their lists
    // (LegacyFolder; nothing is deleted). SwitchList() after the list changes re-reads the game's slots.
    public static class ModSaves
    {
        public const string DefaultList = "Base";
        // the list the game shows now (null: one flat list, the default); a folder name
        public static Func<string> ListFolder;
        // migration from flat names: the list a flat slot belongs to (null: the default list)
        public static Func<int, string> LegacyFolder;
        static readonly HashSet<string> ListNames = new HashSet<string> { "system_slot.sav" };
        static string listOverride;                 // a list's system_slot being written while another is current
        static readonly HashSet<string> ensured = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        public static bool StartEmpty;
        public static string Tag { get; private set; }
        public static string LastNote = "";
        // the mod's headless test runs (they read saves, never write: no first-start copy either)
        public static Func<bool> IsTestRun = () => TestRun.Running;
        // tests: the game's save folder is this one instead (a copy of the player's), so a test run can do a
        // mod's first start for real (the copy, then loading through the mod's names) without touching
        // the player's folder or Steam Cloud; set before the game first looks for a save: by a mod's own
        // request (a mod's probe: savesandbox=<dir>) or the kit's (prkit_test.request savesandbox=<dir>, read
        // here). The test runner's sandbox: pr/build/save_sandbox/<name> (copies of the Deck's saves, 2026-11-20)
        public static string Sandbox;
        static bool sandboxAsked;
        static string SandboxDir
        {
            get
            {
                if (string.IsNullOrEmpty(Sandbox) && !sandboxAsked && TestRun.Running)
                {
                    sandboxAsked = true;
                    if (TestRun.Settings.TryGetValue("savesandbox", out var d) && !string.IsNullOrEmpty(d))
                    {
                        if (Directory.Exists(d)) Sandbox = d;
                        else Kit.Warn($"[saves] savesandbox {d}: no such folder; the game's own saves (read only)");
                    }
                }
                return Sandbox;
            }
        }
        // whether the game's save folder is a test run's sandbox now, not the player's own
        public static bool InSandbox => !string.IsNullOrEmpty(SandboxDir) && SamePath(SandboxDir, SaveDir());

        static bool migrated;
        static readonly HashSet<string> Names = new HashSet<string> { "system_slot.sav", "PictureBook.sav" };

        static ModSaves()
        {
            for (int i = 1; i <= 22; i++) { Names.Add($"slot{i}.sav"); ListNames.Add($"slot{i}.sav"); }
        }

        public static bool Apply(Harmony h, string tag)
        {
            if (string.IsNullOrEmpty(tag) || tag.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) return false;
            // Il2CppInterop renames namespaces starting with "System": the game's Systems.Files is Il2CppSystems.Files
            var util = Hooks.TypeByName("Il2CppSystems.Files.FileOperationUtility") ?? Hooks.TypeByName("Systems.Files.FileOperationUtility");
            var m = util == null ? null : AccessTools.Method(util, "ConvertSha256");
            if (m == null)
            {
                Kit.Warn("[saves] FileOperationUtility.ConvertSha256 not found: this mod shares the game's saves");
                return false;
            }
            Tag = tag;
            // every kit copy's save tag, for whichever copy makes a bug report (BugReport finds the tagged saves by it)
            lock (AppDomain.CurrentDomain)
            {
                if (AppDomain.CurrentDomain.GetData(BugReport.SaveTagsKey) is not List<string> tags)
                    AppDomain.CurrentDomain.SetData(BugReport.SaveTagsKey, tags = new List<string>());
                if (!tags.Contains(tag)) tags.Add(tag);
            }
            h.Patch(m, prefix: new HarmonyMethod(typeof(ModSaves), nameof(ConvertSha256_Prefix)));
            var path = AccessTools.Method(typeof(Last.Management.SaveSlotManager), "GetSavePath");
            if (path != null) h.Patch(path, postfix: new HarmonyMethod(typeof(ModSaves), nameof(GetSavePath_Postfix)));
            Kit.Info($"[saves] {tag}'s own saves: slots, autosave and bestiary as \"{tag}_<name>.sav\" in the game's save folder (Steam Cloud syncs them; settings shared)");
            return true;
        }

        // the game's own file name hash (ConvertSha256)
        public static string FileName(string name)
        {
            using var sha = SHA256.Create();
            return Convert.ToBase64String(sha.ComputeHash(Encoding.UTF8.GetBytes(name))).Replace("/", "=");
        }

        public static void GetSavePath_Postfix(ref string __result)
        {
            var sandbox = SandboxDir;
            if (string.IsNullOrEmpty(sandbox)) return;
            var real = __result;
            if (SamePath(sandbox, real))
            {
                // never the player's own folder: a sandboxed run copies files into it (a mod's first start)
                Kit.Warn($"[saves] the sandbox {sandbox} is the game's own save folder: ignored (the run reads the shared saves)");
                Sandbox = null;
                return;
            }
            Hooks.NoteOnce("saves-sandbox", () => $"[saves] test sandbox: {sandbox} instead of {real}");
            __result = sandbox.TrimEnd('/', '\\') + "/";
        }

        static bool SamePath(string a, string b)
        {
            try
            {
                return string.Equals(Path.GetFullPath(a).TrimEnd('/', '\\'), Path.GetFullPath(b).TrimEnd('/', '\\'), StringComparison.OrdinalIgnoreCase);
            }
            catch (Exception) { return false; }
        }

        static bool Testing => string.IsNullOrEmpty(SandboxDir) && IsTestRun();

        // A save's time: its TimeStamp is text in the format of the machine that wrote it ("03/15/2022 21:39:57",
        // "6/11/2022 11:07:07 AM"), so compared as text a 2022 save can pass for newer than a 2026 one
        public static DateTime When(Last.Management.SaveSlotData sd)
        {
            var s = sd?.TimeStamp;
            if (string.IsNullOrEmpty(s)) return DateTime.MinValue;
            foreach (var c in new[] { System.Globalization.CultureInfo.InvariantCulture, System.Globalization.CultureInfo.CurrentCulture })
                if (DateTime.TryParse(s, c, System.Globalization.DateTimeStyles.AllowWhiteSpaces, out var t)) return t;
            return DateTime.MinValue;
        }

        // the newest save with at least `members` in its party (test runs: a real party, not the opening's), not
        // on a world map when another will do: a mod's probe battle started on the world map right after loading
        // (the PC's slot 11, map 1) ended with a second game process, twice on 2026-11-20 (cause still open)
        public static Last.Management.SaveSlotData NewestWithParty(int members = 3)
        {
            Last.Management.SaveSlotData best = null, bestWorld = null;
            var all = Last.Management.SaveSlotManager.Instance()?.SaveSlotDataList;
            if (all == null) return null;
            foreach (var sd in all)
            {
                if (sd == null || string.IsNullOrEmpty(sd.TimeStamp)) continue;
                int n = 0;
                if (sd.PartyList != null) foreach (var pc in sd.PartyList) if (pc != null) n++;
                if (n < members) continue;
                if (IsWorldMap(MapId(sd))) { if (bestWorld == null || When(sd) > When(bestWorld)) bestWorld = sd; }
                else if (best == null || When(sd) > When(best)) best = sd;
            }
            return best ?? bestWorld;
        }

        // the map a save stands on (its mapData's "mapId"), -1 when unknown
        public static int MapId(Last.Management.SaveSlotData sd)
        {
            var m = System.Text.RegularExpressions.Regex.Match(sd?.mapData ?? "", @"""mapId""\s*:\s*(\d+)");
            return m.Success ? int.Parse(m.Groups[1].Value) : -1;
        }

        // FF6's world maps (map.csv: Map_10010 the World of Balance, Map_10020 the World of Ruin, Map_10010_1)
        public static bool IsWorldMap(int mapId) => Game.Current == PrGame.FF6 && (mapId == 1 || mapId == 2 || mapId == 575);

        // --- loading a save at the title (headless test runs: the kit harness's "load", a mod's probe) ----------
        // As the title's Load window does it (LoadGameWindowController's confirm, decompiled in tools/decomp/load
        // and tools/decomp/titleload): a fade-out, the slot read (SaveSlotManager.LoadAsync), LoadData
        // .RestoreSaveData, MapLoadProcessor.Start, then the title's SubSceneLoadingWait(false), which loads the
        // field's scene and switches to it only once the screen has faded out (FadeManager.IsStateFadeOut: with
        // useFade false the caller fades). The harness and a mod's test left the fade out, so the switch never came:
        // "the title's load reads the save and stalls" (2026-11-07..20), and the title's idle demo (map 609) later
        // passed for a loaded field. The in-game load (GotoLoadSaveData) does nothing at the title.
        // The rest of the Load window's part, also missing until then: its slot read (SaveListController
        // .LoadSlotAsync) runs UserDataManager.Initialize first and OwnedCharacterClient.UpdateChracterName after,
        // and while it waits for the switch its UpdateWait runs MapLoadProcessor.Update every frame (the map's
        // load tasks; tools/ghidra/callers.py: only the Load/New Game windows and the field's own LoadMap do).
        // With the fade alone the switch came in ~1 s headless, then the field never got ready (scene other, map 0).
        // Returns null once the load has started, else why it can't.
        public static string LoadAtTitle(Last.Management.SaveSlotData slot)
        {
            var mgr = Last.Management.SaveSlotManager.Instance();
            var tw = UnityEngine.Object.FindObjectOfType<Last.UI.KeyInput.TitleWindowController>();
            if (slot == null || mgr == null) return "no such save";
            if (tw == null) return "not at the title";
            var fade = Il2CppSystem.Fade.FadeManager.Instance;
            if (fade == null) return "no fade manager";
            if (titleHooks == null)
            {
                var upd = AccessTools.Method(typeof(Last.UI.KeyInput.TitleWindowController), "Update");
                if (upd == null) return "no TitleWindowController.Update to run the map load from";
                titleHooks = new Harmony("prkit.modsaves.titleload");
                titleHooks.Patch(upd, postfix: new HarmonyMethod(typeof(ModSaves), nameof(TitleUpdate_Postfix)));
            }
            pumpTitle = IntPtr.Zero;
            int id = slot.Id;
            var black = new UnityEngine.Color(0, 0, 0, 1);
            fade.FadeOut(0.5f, black);   // the Load window's own fade (0.5 s)
            Last.Management.UserDataManager.Instance()?.Initialize();
            Action<bool> loaded = ok =>
            {
                try
                {
                    if (!ok)
                    {
                        fade.FadeIn(0.5f, black);
                        Kit.Warn($"[saves] save {id} didn't load");
                        return;
                    }
                    var ld = new Last.Map.LoadData();
                    ld.RestoreSaveData();
                    Last.Map.MapLoadProcessor.Instance.Start(ld, true, false);
                    pumpTitle = tw.Pointer;   // from now on the title's Update runs the map load, until the switch
                    tw.StartCoroutine(tw.SubSceneLoadingWait(false));
                    new Last.Management.OwnedCharacterClient().UpdateChracterName();
                    Kit.Info($"[saves] save {id} read; loading its map {ld.MapId}");
                }
                catch (Exception e) { Kit.Warn($"[saves] save {id}: {e.Message}"); }
            };
            tw.StartCoroutine(mgr.LoadAsync(id, loaded, false));
            return null;
        }

        static Harmony titleHooks;
        static IntPtr pumpTitle = IntPtr.Zero;   // the title whose Update runs the map load (its Load window's UpdateWait)

        public static void TitleUpdate_Postfix(Last.UI.KeyInput.TitleWindowController __instance)
        {
            if (pumpTitle == IntPtr.Zero || __instance == null || __instance.Pointer != pumpTitle) return;
            try { Last.Map.MapLoadProcessor.Instance?.Update(); }
            catch (Exception e)
            {
                pumpTitle = IntPtr.Zero;
                Kit.Warn($"[saves] the title's map load: {e.Message}");
            }
        }

        public static bool ConvertSha256_Prefix(ref string targetName, ref string __result)
        {
            try
            {
                if (Tag == null || targetName == null || !Names.Contains(targetName)) return true;
                if (!migrated) Migrate();
                if (!mineExist && Testing) return true;   // a test run before the mod's first real start: the shared list, read only
                var list = CurrentList();
                if (list != null && ListNames.Contains(targetName))
                {
                    var dir = ListDir(list);
                    // a test run reads a list only once a real start has made it (else the flat names)
                    if (dir != null && (!Testing || Directory.Exists(dir)))
                    {
                        if (!Testing) EnsureList(list);
                        __result = $"{Tag}/{list}/{FileName(targetName)}";
                        return false;
                    }
                }
                targetName = $"{Tag}_{targetName}";
            }
            catch (Exception e) { Hooks.WarnOnce("saves-name", e); }
            return true;
        }

        // --- lists in folders ------------------------------------------------------------

        public static bool Lists => ListFolder != null;

        public static string CurrentList()
        {
            if (listOverride != null) return listOverride;
            if (ListFolder == null) return null;
            string f = null;
            try { f = ListFolder(); } catch (Exception e) { Hooks.WarnOnce("saves-list", e); }
            return ValidList(f) ? f : DefaultList;
        }

        static bool ValidList(string f) => !string.IsNullOrEmpty(f) && f.IndexOfAny(Path.GetInvalidFileNameChars()) < 0 && f != "." && f != "..";

        static string SaveDir()
        {
            try { return Last.Management.SaveSlotManager.Instance()?.GetSavePath(); } catch (Exception) { return null; }
        }

        // the mod's folder beside the game's saves ("<save folder>/<Tag>"), null before the game knows it
        public static string ModFolder()
        {
            var d = SaveDir();
            return string.IsNullOrEmpty(d) || Tag == null ? null : Path.Combine(d, Tag);
        }

        public static string ListDir(string list)
        {
            var m = ModFolder();
            return m == null || !ValidList(list) ? null : Path.Combine(m, list);
        }

        // how many saves (slots, autosave, quick save) a list holds
        public static int CountSaves(string list)
        {
            var dir = ListDir(list);
            if (dir == null || !Directory.Exists(dir)) return 0;
            int n = 0;
            for (int i = 1; i <= 22; i++) if (File.Exists(Path.Combine(dir, FileName($"slot{i}.sav")))) n++;
            return n;
        }

        // tests: the current list gets another list's saves, as if they had been made on it (a test run never saves).
        // Only in a sandbox: never in the player's folder
        public static string TakeSaves(string from)
        {
            var list = CurrentList();
            string source = ListDir(from), target = ListDir(list);
            if (string.IsNullOrEmpty(SandboxDir)) return "error: only in a test run with a savesandbox";
            if (source == null || target == null || !Directory.Exists(source) || from == list) return $"error: no other list {from}";
            Directory.CreateDirectory(target);
            foreach (var file in Directory.GetFiles(source)) File.Copy(file, Path.Combine(target, Path.GetFileName(file)), true);
            SwitchList();
            return $"save list {list}: {CountSaves(list)} saves, taken from {from}";
        }

        // a list's folder goes (its seed was deleted); never the current one, never in a test run
        public static string DeleteList(string list)
        {
            if (Testing) return null;
            if (list == CurrentList()) return "it's the list the game shows now";
            var dir = ListDir(list);
            if (dir == null || !Directory.Exists(dir)) return null;
            try { Directory.Delete(dir, true); ensured.Remove(list); Kit.Info($"[saves] deleted the save list {list}"); return null; }
            catch (Exception e) { return e.Message; }
        }

        // The list changed (a seed was applied): the game reads its slots again, as at startup
        // (SaveSlotManager.CreateSlotListUniTask clears the list, reads the autosave, the quick save,
        // slots 1-20 and system_slot: tools/decomp/seed_saves)
        public static void SwitchList()
        {
            if (!Lists || Tag == null) return;
            var mgr = Last.Management.SaveSlotManager.Instance();
            if (mgr == null) return;
            var list = CurrentList();
            try
            {
                if (!Testing) EnsureList(list);
                mgr.CreateSlotListUniTask();
                Kit.Info($"[saves] save list {list}: {CountSaves(list)} saves");
            }
            catch (Exception e) { Kit.Warn($"[saves] switching to the save list {list}: {e.Message}"); }
        }

        // A list's folder exists, and its system_slot says which of its slots hold a save: a migrated
        // list's slots came without one (the game lists only the slots system_slot names)
        static void EnsureList(string list)
        {
            if (ensured.Contains(list)) return;
            var dir = ListDir(list);
            if (dir == null) return;
            ensured.Add(list);
            Directory.CreateDirectory(dir);
            if (File.Exists(Path.Combine(dir, FileName("system_slot.sav")))) return;
            if (CountSaves(list) == 0) return;   // no saves: no system_slot is what the game expects
            WriteSystemSlot(list, dir);
        }

        // the game's own SaveSlot writes ExistenceSaveSlots as system_slot into the list being written
        static void WriteSystemSlot(string list, string dir)
        {
            var mgr = Last.Management.SaveSlotManager.Instance();
            var have = mgr?.ExistenceSaveSlots;
            if (have == null) return;
            var old = new Dictionary<int, bool>();
            foreach (var kv in have) old[kv.Key] = kv.Value;
            var prev = listOverride;
            try
            {
                listOverride = list;
                for (int i = 1; i <= 22; i++) have[i] = File.Exists(Path.Combine(dir, FileName($"slot{i}.sav")));
                mgr.SaveSlot();
                Kit.Info($"[saves] save list {list}: system_slot written ({CountSaves(list)} saves)");
            }
            finally
            {
                listOverride = prev;
                foreach (var kv in old) have[kv.Key] = kv.Value;
            }
        }

        // the first start with lists: each flat-named save into its list's folder (copied: the flat files stay)
        static void MigrateToLists(string dir)
        {
            var mod = Path.Combine(dir, Tag);
            if (Directory.Exists(mod)) return;
            Directory.CreateDirectory(Path.Combine(mod, DefaultList));
            int copied = 0;
            var lists = new HashSet<string>();
            for (int i = 1; i <= 22; i++)
            {
                var from = Path.Combine(dir, FileName($"{Tag}_slot{i}.sav"));
                if (!File.Exists(from)) continue;
                string list = null;
                try { list = LegacyFolder?.Invoke(i); } catch (Exception e) { Hooks.WarnOnce("saves-legacy", e); }
                if (!ValidList(list)) list = DefaultList;
                var to = Path.Combine(mod, list, FileName($"slot{i}.sav"));
                Directory.CreateDirectory(Path.GetDirectoryName(to));
                if (!File.Exists(to)) { File.Copy(from, to); copied++; lists.Add(list); }
            }
            Kit.Info($"[saves] {Tag}'s saves now in a list per seed under {mod}: {copied} saves copied into {lists.Count} lists ({string.Join(", ", lists)}); the flat files stay as they were");
        }

        static bool mineExist;

        // the first time the game looks for a save: the mod's list is the shared one copied, unless it has its own
        static void Migrate()
        {
            migrated = true;
            string dir = null;
            try { dir = Last.Management.SaveSlotManager.Instance()?.GetSavePath(); } catch (Exception) { }
            if (string.IsNullOrEmpty(dir) || !Directory.Exists(dir)) { migrated = false; return; }   // not yet known: next time
            Kit.Info($"[saves] save folder {dir}");
            mineExist = File.Exists(Path.Combine(dir, FileName($"{Tag}_system_slot.sav"))) || Lists && Directory.Exists(Path.Combine(dir, Tag));
            if (mineExist)
            {
                LastNote = "own saves found";
                if (Lists && !Testing) MigrateToLists(dir);
                return;
            }
            if (Testing) { LastNote = "test run: the shared saves, not copied"; Kit.Info($"[saves] {LastNote}"); return; }
            if (StartEmpty)
            {
                mineExist = true;
                LastNote = $"first start: {Tag}'s own save list begins empty";
                Kit.Info($"[saves] {LastNote}");
                return;
            }
            int copied = 0;
            foreach (var name in Names)
            {
                var from = Path.Combine(dir, FileName(name));
                var to = Path.Combine(dir, FileName($"{Tag}_{name}"));
                if (!File.Exists(from) || File.Exists(to)) continue;
                File.Copy(from, to);
                copied++;
            }
            mineExist = true;
            LastNote = $"first start: the shared save list copied as {Tag}'s own ({copied} files; the game's own files untouched)";
            Kit.Info($"[saves] {LastNote}");
            if (Lists) MigrateToLists(dir);   // ... into the default list (no seed recorded for the game's own saves)
        }
    }
}
