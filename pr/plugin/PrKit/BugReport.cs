using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text.Json;
using BepInEx.Configuration;
using HarmonyLib;
using Last.Battle;
using Last.Management;
using UnityEngine;

namespace PrKit
{
    // One key press makes a zip a player can attach to a bug report: <game>/BepInEx/bugreports/<timestamp>.zip.
    // Nothing is uploaded and nothing but that zip is written; saves and the log are only read.
    //
    //   report.json          the game, the scene (map, position, the battle under way), every BepInEx plugin with its
    //                        version and file hash, the kit, the Magicite folders, what mods said about themselves
    //                        (AddInfo: a seed's text and flags), which saves were copied
    //   ledger.csv           the battle ledger's rows (BattleLedger.cs)
    //   LogOutput.tail.log   the end of BepInEx's log
    //   saves/               the current slot's save, the newest saves beside it and their sidecars
    //   whatever mods added with AddFile (a seed's json)
    //
    // The key: [Kit] BugReportKey in any kit plugin's config (default F11; "None" turns it off). On a Steam Deck, map a
    // back button to that key in Steam Input. Harness: `bugreport [reason]` answers with the zip's path.
    // FeatureHost binds, starts and ticks it; a plugin without one calls Bind(Config), Start(harmony), Update() and,
    // for the on-screen line, OnGUI(). The first copy of the kit to start owns it for the process.
    public static class BugReport
    {
        public const string DefaultKey = "F11";
        public const string FolderName = "bugreports";
        const long LogTailBytes = 512 * 1024;
        const int MaxSaves = 4, MaxSidecars = 16;
        const float ToastSeconds = 7f, RepeatSeconds = 2f;

        const string ServiceKey = "prkit.bug-report.v1";
        const string HotkeyKey = "prkit.bug-report.key";
        const string InfoKey = "prkit.bug-report.info";
        const string FilesKey = "prkit.bug-report.files";
        const string DrawerKey = "prkit.bug-report.drawer";
        public const string SaveTagsKey = "prkit.modsaves.tags";   // ModSaves.Apply adds its tag (a List<string>)

        static Func<string, object[], object> service;
        static bool started, owner;
        static int key;   // a UnityEngine.KeyCode (0: none); an int so the class loads without the game (PrKit.Tests)
        static string toast;
        static float toastUntil, lastMade = -100f;

        public static string Folder => Path.Combine(Game.BepInExDir, FolderName);

        // --- config and start ------------------------------------------------------------------------------------

        // Every plugin's config has the key; the first one that names another key decides for the process.
        public static void Bind(ConfigFile config)
        {
            if (config == null) return;
            string value = config.Bind("Kit", "BugReportKey", DefaultKey,
                "The key that saves a bug report zip to BepInEx/" + FolderName + " (the last battles' actions and hits, the " +
                "plugins and their versions, the end of the BepInEx log, a copy of the current save). Nothing is uploaded. " +
                "A Unity key name such as F11 or Pause; None turns the key off.").Value;
            if (string.IsNullOrWhiteSpace(value) || string.Equals(value.Trim(), DefaultKey, StringComparison.OrdinalIgnoreCase)) return;
            var d = AppDomain.CurrentDomain;
            lock (d) { if (d.GetData(HotkeyKey) == null) d.SetData(HotkeyKey, value.Trim()); }
        }

        public static void Start(Harmony harmony)
        {
            if (started || harmony == null) return;
            started = true;
            Install();
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Install()
        {
#if !PRKIT_PORTS
            // FF I-III builds: not compiled against their save and scene types yet, so no report is made there
            started = false;
#else
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                if (d.GetData(ServiceKey) is Func<string, object[], object> other) { service = other; return; }
                owner = true;
                service = Serve;
                d.SetData(ServiceKey, service);
            }
            ReadKey();
            Harness.Register("bugreport", a => Make(a.Length > 0 ? string.Join(" ", a) : "harness") is string path
                ? "bugreport: " + path : "bugreport: failed (see the log)",
                "bugreport [reason]: save a bug report zip to BepInEx/" + FolderName + " (BugReport)");
            Kit.Info($"[bugreport] {(key == 0 ? "no key saves" : (KeyCode)key + " saves")} a bug report to {Folder} (in {Kit.ModName})");
#endif
        }

#if PRKIT_PORTS
        static void ReadKey()
        {
            string name = AppDomain.CurrentDomain.GetData(HotkeyKey) as string ?? DefaultKey;
            if (!Enum.TryParse(name, true, out KeyCode parsed) || !Enum.IsDefined(typeof(KeyCode), parsed))
            {
                Hooks.NoteOnce("bugreport-key-" + name, () => $"[bugreport] [Kit] BugReportKey = {name}: not a Unity key name; {DefaultKey} it is");
                Enum.TryParse(DefaultKey, true, out parsed);
            }
            key = (int)parsed;
        }
#endif

        // Every frame, from the plugin's runner (FeatureHost.Update does it).
        public static void Update()
        {
#if PRKIT_PORTS
            if (owner) Tick();
#endif
        }

#if PRKIT_PORTS
        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Tick()
        {
            try
            {
                if (Time.frameCount % 120 == 0) ReadKey();   // a plugin loaded after this one may have named the key
                if (key != 0 && !noLegacyInput && Input.GetKeyDown((KeyCode)key)) Pressed();
            }
            catch (Exception e)
            {
                // a game without Unity's old Input class: the key still arrives through IMGUI (OnGUI)
                noLegacyInput = true;
                Hooks.WarnOnce("BugReport.Update", e);
            }
        }

        static bool noLegacyInput;

        static void Pressed()
        {
            if (Time.unscaledTime - lastMade < RepeatSeconds) return;
            Make("hotkey");
        }
#endif

        // --- what mods call (any copy of the kit) --------------------------------------------------------------------

        static object Call(string op, params object[] args)
        {
            try
            {
                service ??= AppDomain.CurrentDomain.GetData(ServiceKey) as Func<string, object[], object>;
                return service?.Invoke(op, args);
            }
            catch (Exception e) { Hooks.WarnOnce("BugReport." + op, e); return null; }
        }

        // Saves a report now; the zip's path, or null when it failed (the log says why). Never throws.
        public static string Create(string reason = null) => Call("create", reason) as string;

        // A fact about the mod for report.json, asked when a report is made (a seed's text, a data version).
        public static void AddInfo(string name, Func<string> value) => Register(InfoKey, name, value);

        // A file of the mod's to copy into the zip (its path asked when a report is made; null: none now).
        public static void AddFile(string zipName, Func<string> path) => Register(FilesKey, zipName, path);

        static void Register(string listKey, string name, Func<string> value)
        {
            if (string.IsNullOrWhiteSpace(name) || value == null) return;
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                if (d.GetData(listKey) is not List<object[]> list) d.SetData(listKey, list = new List<object[]>());
                list.RemoveAll(x => (string)x[0] == Kit.ModName && (string)x[1] == name);
                list.Add(new object[] { Kit.ModName, name, value });
            }
        }

        static object[][] Registered(string listKey)
        {
            var d = AppDomain.CurrentDomain;
            lock (d) return d.GetData(listKey) is List<object[]> list ? list.ToArray() : new object[0][];
        }

#if PRKIT_PORTS
        static object Serve(string op, object[] a)
        {
            switch (op)
            {
                case "create": return Make(a.Length > 0 ? a[0] as string : null);
                case "pressed": Pressed(); return null;
                case "toast": return toast != null && Time.unscaledTime < toastUntil ? toast : null;
                case "key": return key;
                default: return null;
            }
        }

        // --- the report ----------------------------------------------------------------------------------------------

        [MethodImpl(MethodImplOptions.NoInlining)]
        static string Make(string reason)
        {
            try
            {
                lastMade = Time.unscaledTime;
                var now = DateTime.Now;
                string folder = Folder;
                string name = BugReportBundle.FileName(now, n => File.Exists(Path.Combine(folder, n)));
                string path = Path.Combine(folder, name);
                var notes = new List<string>();
                var report = new Dictionary<string, object>
                {
                    ["format"] = 1,
                    ["created"] = now.ToString("yyyy-MM-dd'T'HH:mm:sszzz"),
                    ["reason"] = string.IsNullOrWhiteSpace(reason) ? "api" : reason,
                };
                var items = new List<BundleItem> { BundleItem.OfText("report.json", "") };

                Part(report, "game", notes, GameInfo);
                Part(report, "kit", notes, KitInfo);
                Part(report, "scene", notes, SceneInfo);
                Part(report, "plugins", notes, Plugins);
                Part(report, "data", notes, DataInfo);
                Part(report, "info", notes, ModInfo);

                string csv = null;
                try { csv = BattleLedger.Csv(); }
                catch (Exception e) { notes.Add($"ledger: {e.GetType().Name}: {e.Message}"); }
                report["ledger"] = new Dictionary<string, object>
                {
                    ["running"] = BattleLedger.Running,
                    ["rows_this_session"] = BattleLedger.Total,
                    ["rows_kept"] = BattleLedger.Capacity,
                };
                items.Add(BundleItem.OfText("ledger.csv", csv ?? LedgerCsv.Header() + "\r\n"));
                if (csv == null) notes.Add("ledger.csv is empty: no battle ledger runs ([Kit] BattleLedger is off, or no plugin started it)");
                items.Add(BundleItem.OfTail("LogOutput.tail.log", Path.Combine(Game.BepInExDir, "LogOutput.log"), LogTailBytes));
                Part(report, "saves", notes, () => Saves(items));
                foreach (var file in Registered(FilesKey))
                {
                    try
                    {
                        string source = ((Func<string>)file[2])();
                        if (!string.IsNullOrEmpty(source)) items.Add(BundleItem.OfFile($"mods/{file[0]}/{file[1]}", source));
                    }
                    catch (Exception e) { notes.Add($"{file[0]}'s file {file[1]}: {e.GetType().Name}: {e.Message}"); }
                }

                var plan = BugReportBundle.Plan(items, notes);
                report["files"] = plan.Select(i => i.Name).ToList();
                if (notes.Count > 0) report["notes"] = new List<string>(notes);
                plan[0].Text = JsonSerializer.Serialize(report, new JsonSerializerOptions { WriteIndented = true });
                var written = BugReportBundle.Write(path, plan, notes);
                Kit.Info($"[bugreport] saved {path} ({written.Count} files, {new FileInfo(path).Length} bytes; {reason ?? "api"})");
                Toast($"Bug report saved: BepInEx/{FolderName}/{name}");
                return path;
            }
            catch (Exception e)
            {
                try { Kit.Error($"[bugreport] not saved: {e}"); Toast("Bug report not saved (see the BepInEx log)"); }
                catch (Exception) { }
                return null;
            }
        }

        // one part of report.json; a part that can't be read becomes a note instead of stopping the report
        static void Part(Dictionary<string, object> report, string name, List<string> notes, Func<object> read)
        {
            try { report[name] = read(); }
            catch (Exception e) { notes.Add($"{name}: {e.GetType().Name}: {e.Message}"); }
        }

        static void Field(Dictionary<string, object> part, string name, Func<object> read)
        {
            try { part[name] = read(); }
            catch (Exception e) { part[name + "_error"] = e.GetType().Name; }
        }

        static object GameInfo()
        {
            var part = new Dictionary<string, object>
            {
                ["id"] = Game.Current.ToString(),
                ["title"] = Game.Title(Game.Current),
                ["steam_app"] = Game.SteamAppId(Game.Current),
            };
            Field(part, "process", () => BepInEx.Paths.ProcessName);
            Field(part, "version", () => Application.version);
            Field(part, "unity", () => Application.unityVersion);
            Field(part, "platform", () => Application.platform.ToString());
            Field(part, "screen", () => $"{Screen.width}x{Screen.height}");
            Field(part, "bepinex", () => typeof(BepInEx.Paths).Assembly.GetName().Version?.ToString());
            Field(part, "headless", () => TestRun.Headless);
            Field(part, "test_run", () => TestRun.Running);
            return part;
        }

        static object KitInfo() => new Dictionary<string, object>
        {
            ["version"] = Kit.Version,
            ["commit"] = Commit(typeof(BugReport).Assembly),
            ["reporting_plugin"] = Kit.ModName,
        };

        // a build that was told its kit commit (-p:PrKitCommit=<sha>, PrKit.props) carries it as assembly metadata
        static string Commit(Assembly assembly)
        {
            try
            {
                foreach (var a in assembly.GetCustomAttributes<AssemblyMetadataAttribute>())
                    if (a.Key == "PrKitCommit" && !string.IsNullOrEmpty(a.Value)) return a.Value;
            }
            catch (Exception) { }
            return null;
        }

        static object SceneInfo()
        {
            var part = new Dictionary<string, object>();
            Field(part, "scene", () => Harness.Scene());
            Field(part, "map", () => UserDataManager.Instance()?.CurrentMapId);
            Field(part, "area", () => UserDataManager.Instance()?.CurrentArea);
            Field(part, "position", () =>
            {
                var controller = FieldMaps.Controller;
                var player = controller?.player;
                if (player == null) return null;
                var cell = controller.ConvertWorldPositionToCellPosition(player.transform.position);
                return new Dictionary<string, object> { ["x"] = Mathf.RoundToInt(cell.x), ["y"] = Mathf.RoundToInt(cell.y) };
            });
            Field(part, "script", () =>
            {
                var script = Last.Interpreter.Integrator.Instance;
                return MapScripts.MainCoreAlive(script) ? script.scriptName : null;
            });
            Field(part, "play_time_seconds", () => (object)UserDataManager.Instance()?.PlayTime);
            Field(part, "gil", () => UserDataManager.Instance()?.OwendGil);
            Field(part, "battle", () =>
            {
                var manager = BattlePlugManager.Instance();
                if (manager == null || !manager.IsBattle()) return null;
                var battle = new Dictionary<string, object>();
                Field(battle, "monster_party", () => BattleLedger.PartyId(manager));
                Field(battle, "players", () => (manager.GetPlayerUnits() ?? new BattlePlayerData[0]).Select(u => $"{Harness.Who(u)} {Harness.Hp(u)}").ToList());
                Field(battle, "enemies", () => (manager.GetEnemyUnits() ?? new BattleEnemyData[0]).Select(u => $"{Harness.Who(u)} {Harness.Hp(u)}").ToList());
                return battle;
            });
            return part;
        }

        // every BepInEx plugin: what a reader needs to know which build ran
        static object Plugins()
        {
            var list = new List<object>();
            foreach (var kv in BepInEx.Unity.IL2CPP.IL2CPPChainloader.Instance.Plugins.OrderBy(p => p.Key, StringComparer.Ordinal))
            {
                var info = kv.Value;
                var part = new Dictionary<string, object> { ["guid"] = kv.Key };
                Field(part, "name", () => info.Metadata?.Name);
                // (by reflection: the version's type is in an assembly the kit's builds don't reference)
                Field(part, "version", () => info.Metadata?.GetType().GetProperty("Version")?.GetValue(info.Metadata)?.ToString());
                Field(part, "file", () => Relative(Game.BepInExDir, info.Location));
                Field(part, "bytes", () => new FileInfo(info.Location).Length);
                Field(part, "modified", () => File.GetLastWriteTime(info.Location).ToString("yyyy-MM-dd'T'HH:mm:ss"));
                Field(part, "sha256", () => Sha256(info.Location));
                try
                {
                    var assembly = info.Instance?.GetType().Assembly;
                    if (assembly != null)
                    {
                        // a plugin built on the kit has its own copy of it
                        var kit = assembly.GetType("PrKit.Kit");
                        if (kit?.GetField("Version")?.GetRawConstantValue() is string version) part["kit_version"] = version;
                        if (Commit(assembly) is string commit) part["kit_commit"] = commit;
                    }
                }
                catch (Exception) { }
                list.Add(part);
            }
            return list;
        }

        static string Sha256(string path)
        {
            using var sha = SHA256.Create();
            using var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            return BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
        }

        static string Relative(string root, string path)
        {
            try { return Path.GetRelativePath(root, path).Replace('\\', '/'); }
            catch (Exception) { return Path.GetFileName(path); }
        }

        // the Magicite folders (the mods' game data): each one's own files at its top, with sizes and dates
        static object DataInfo()
        {
            var part = new Dictionary<string, object>();
            string dir = MagiciteDir.ImportDir;
            part["magicite_setting"] = MagiciteDir.Setting;
            var folders = new List<object>();
            if (Directory.Exists(dir))
                foreach (var folder in Directory.GetDirectories(dir).OrderBy(x => x, StringComparer.OrdinalIgnoreCase))
                {
                    var entry = new Dictionary<string, object> { ["name"] = Path.GetFileName(folder) };
                    Field(entry, "files", () => new DirectoryInfo(folder).GetFiles().OrderBy(f => f.Name, StringComparer.OrdinalIgnoreCase).Take(40)
                        .Select(f => (object)new Dictionary<string, object>
                        {
                            ["name"] = f.Name, ["bytes"] = f.Length, ["modified"] = f.LastWriteTime.ToString("yyyy-MM-dd'T'HH:mm:ss"),
                        }).ToList());
                    Field(entry, "folders", () => Directory.GetDirectories(folder).Select(Path.GetFileName).OrderBy(x => x).Take(40).ToList());
                    folders.Add(entry);
                }
            part["folders"] = folders;
            return part;
        }

        static object ModInfo()
        {
            var part = new Dictionary<string, object>();
            foreach (var entry in Registered(InfoKey))
            {
                string mod = (string)entry[0], name = (string)entry[1];
                if (!part.TryGetValue(mod, out var facts)) part[mod] = facts = new Dictionary<string, object>();
                Field((Dictionary<string, object>)facts, name, () => ((Func<string>)entry[2])());
            }
            return part;
        }

        // --- saves (read only) -----------------------------------------------------------------------------------------

        sealed class SaveFile { public string Path, Zip, Where, Why; public int Slot; public DateTime Modified; public long Bytes; }

        // The save the player is on and the newest ones beside it. The game names a slot's file by a hash
        // (ModSaves.FileName): its own "slot<n>.sav", a mod's "<tag>_slot<n>.sav" in the same folder, or "slot<n>.sav"
        // in a mod's list folder (<tag>/<list>/). Only files that are one of those are copied.
        static object Saves(List<BundleItem> items)
        {
            var part = new Dictionary<string, object>();
            var manager = SaveSlotManager.Instance();
            string dir = manager?.GetSavePath();
            if (string.IsNullOrEmpty(dir) || !Directory.Exists(dir)) { part["found"] = false; return part; }
            int current = manager.CurrentSlotId;
            part["current_slot"] = current;

            var tags = new List<string>();
            if (!string.IsNullOrEmpty(ModSaves.Tag)) tags.Add(ModSaves.Tag);
            lock (AppDomain.CurrentDomain)
                if (AppDomain.CurrentDomain.GetData(SaveTagsKey) is List<string> published)
                    foreach (var tag in published) if (!tags.Contains(tag)) tags.Add(tag);
            var lists = new List<string>();   // every <folder>/<folder> under the save folder
            foreach (var mod in Directory.GetDirectories(dir))
                foreach (var list in Directory.GetDirectories(mod))
                    lists.Add(list);

            var found = new List<SaveFile>();
            void Look(string folder, string hashed, int slot, string where)
            {
                string path = Path.Combine(folder, ModSaves.FileName(hashed));
                if (!File.Exists(path)) return;
                var file = new FileInfo(path);
                found.Add(new SaveFile { Path = path, Slot = slot, Where = where, Modified = file.LastWriteTime, Bytes = file.Length });
            }
            for (int slot = 1; slot <= 22; slot++)
            {
                Look(dir, $"slot{slot}.sav", slot, "the game's own");
                foreach (var tag in tags) Look(dir, $"{tag}_slot{slot}.sav", slot, tag);
                foreach (var list in lists) Look(list, $"slot{slot}.sav", slot, Relative(dir, list));
            }

            var chosen = new List<SaveFile>();
            var mine = found.Where(f => f.Slot == current).OrderByDescending(f => f.Modified).FirstOrDefault();
            if (mine != null) { mine.Why = "the current slot"; chosen.Add(mine); }
            foreach (var file in found.OrderByDescending(f => f.Modified))
            {
                if (chosen.Count >= MaxSaves) break;
                if (chosen.Contains(file)) continue;
                file.Why = "one of the newest saves";
                chosen.Add(file);
            }

            var listed = new List<object>();
            var sidecarSlots = new HashSet<int>();
            foreach (var file in chosen)
            {
                string label = file.Slot == 21 ? "autosave" : file.Slot == 22 ? "quicksave" : "slot" + file.Slot;
                file.Zip = $"saves/{(file.Where == "the game's own" ? "" : file.Where + "/")}{label}/{Path.GetFileName(file.Path)}";
                items.Add(BundleItem.OfFile(file.Zip, file.Path));
                sidecarSlots.Add(file.Slot);
                listed.Add(new Dictionary<string, object>
                {
                    ["zip"] = file.Zip, ["slot"] = file.Slot, ["list"] = file.Where, ["why"] = file.Why,
                    ["modified"] = file.Modified.ToString("yyyy-MM-dd'T'HH:mm:ss"), ["bytes"] = file.Bytes,
                });
            }
            part["found"] = found.Count;
            part["copied"] = listed;

            // the mods' sidecars for those slots: "<tag>_<name>_<slot>.txt" beside the saves (SaveSidecars)
            var sidecars = new List<string>();
            var folders = new List<string> { dir, Path.Combine(Game.BepInExDir, "test-sidecars") };
            foreach (var folder in folders)
            {
                if (!Directory.Exists(folder)) continue;
                foreach (int slot in sidecarSlots)
                    foreach (var path in Directory.GetFiles(folder, $"*_{slot}.txt"))
                    {
                        if (sidecars.Count >= MaxSidecars) break;
                        string zip = $"saves/sidecars/{(folder == dir ? "" : "test-sidecars/")}{Path.GetFileName(path)}";
                        items.Add(BundleItem.OfFile(zip, path, 1024 * 1024));
                        sidecars.Add(zip);
                    }
            }
            part["sidecars"] = sidecars;
            return part;
        }

#endif
        // --- the on-screen line --------------------------------------------------------------------------------------

#if PRKIT_PORTS
        static void Toast(string text)
        {
            toast = text;
            toastUntil = Time.unscaledTime + ToastSeconds;
        }
#endif

        static GUIStyle panel, words;
        static GUIContent content;
        static Font font;
        static bool drawer, drawerAsked;

        // Unity's IMGUI pass, from the plugin's runner (FeatureHost.OnGUI does it): the confirmation line, and the key
        // for games where only IMGUI sees the keyboard. One copy of the kit draws per process.
        public static void OnGUI()
        {
            if (!drawerAsked)
            {
                drawerAsked = true;
                var d = AppDomain.CurrentDomain;
                lock (d)
                {
                    if (d.GetData(DrawerKey) == null) { d.SetData(DrawerKey, Kit.ModName); drawer = true; }
                }
            }
            if (drawer) Draw();
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Draw()
        {
            try
            {
                var e = Event.current;
                if (e != null && e.type == EventType.KeyDown && e.keyCode != KeyCode.None &&
                    Call("key") is int code && code != 0 && (int)e.keyCode == code)
                    Call("pressed");
                if (Call("toast") is not string text) return;
                if (panel == null)
                {
                    var dark = new Texture2D(1, 1);
                    dark.SetPixel(0, 0, new Color(0.02f, 0.03f, 0.14f, 0.88f));
                    dark.Apply();
                    dark.hideFlags = HideFlags.HideAndDontSave;
                    panel = new GUIStyle();
                    panel.normal.background = dark;
                    content = new GUIContent("");
                }
                if (font == null)
                {
                    foreach (var t in UnityEngine.Object.FindObjectsOfType<UnityEngine.UI.Text>())
                        if (t != null && t.font != null) { font = t.font; break; }
                    words = null;
                }
                float scale = Mathf.Max(0.5f, Screen.height / 1080f);
                if (words == null)
                {
                    words = new GUIStyle();
                    if (font != null) words.font = font;
                    words.fontSize = Mathf.Max(10, Mathf.RoundToInt(22 * scale));
                    words.normal.textColor = Color.white;
                    words.alignment = TextAnchor.MiddleCenter;
                    words.clipping = TextClipping.Clip;
                }
                float width = Mathf.Min(Screen.width - 40f * scale, 1100f * scale), height = 48f * scale;
                var box = new Rect((Screen.width - width) / 2f, 24f * scale, width, height);
                content.text = "";
                GUI.Box(box, content, panel);
                content.text = text;
                GUI.Label(box, content, words);
            }
            catch (Exception e) { Hooks.WarnOnce("BugReport.OnGUI", e); }
        }
    }
}
