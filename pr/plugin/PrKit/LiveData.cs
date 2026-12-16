using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using Last.Data.Master;
using Last.Management;
using UnityEngine;

namespace PrKit
{
    // Applies a Magicite-format folder's master rows and text to the running game, no restart (the
    // way a seed mod can switch seeds in game; moved into the kit from a mod's plugin, 2026-11):
    //  * master/.../Master/<table>.csv (header + rows): each row rebuilt with the table type's own
    //    CreateMaster(line) (columns by position: the game's column order) and set in
    //    MasterManager.GetList<T>()[id]
    //  * message/.../Message/*_en.txt ("key<TAB>text"): MessageManager's dictionary
    // Rows and texts this process already set to the same value are skipped, so switching between
    // folders only touches what differs. Map scripts and other assets aren't applied (the game reads
    // those when a map loads: Magicite's folder must hold them before the game starts).
    public static class LiveData
    {
        public const string MasterDir = "master/Assets/GameAssets/Serial/Data/Master";
        public const string MessageDir = "message/Assets/GameAssets/Serial/Data/Message";

        static readonly Dictionary<string, Dictionary<int, string>> appliedRows = new Dictionary<string, Dictionary<int, string>>();
        static readonly Dictionary<string, string> appliedText = new Dictionary<string, string>();

        // Lookups the game builds once from a table's rows and keeps (it holds the row objects it saw
        // first, and a table set here gets new ones): dropped after rows of their table are set, so the
        // game builds them again from the new rows. GameConstantIntUtility's key -> row dictionary is
        // where every cap comes from (MAX_ATTACK, MAX_LV, MAX_STRNGTH...): without this a table set in
        // game kept the caps of the tables the game started with.
        public static readonly Dictionary<string, System.Action> Caches = new Dictionary<string, System.Action>
        {
            ["game_constant_int"] = () => Last.Systems.GameConstantIntUtility.gameConstantIntsDic = null,
        };

        public struct Result
        {
            public int Tables, Rows, Skipped, Failed, Messages, Restored;
            public double Seconds;
            public override string ToString() =>
                $"{Rows} rows set in {Tables} tables ({Skipped} unchanged, {Failed} failed), {Messages} texts" +
                (Restored > 0 ? $", {Restored} back to the game's own" : "") + $", {Seconds:0.00} s";
        }

        public static bool Ready => Master.Ready;

        public static Result Apply(string dir) => Apply(dir, null);

        // `dir`'s rows and texts; with `vanillaDir` (the game's own tables and texts in the same layout) also the
        // vanilla row or text for each one an earlier folder set (applied here, or noted: put in the game some other
        // way, Magicite at startup) that `dir` doesn't have: switching between partial folders (a seed's changed rows
        // only) leaves nothing of the earlier one. A row an earlier folder added that the game doesn't have stays.
        public static Result Apply(string dir, string vanillaDir)
        {
            var r = new Result();
            var t0 = Time.realtimeSinceStartup;
            var mm = MasterManager.Instance;
            if (mm == null || !Master.Ready) { r.Failed = -1; return r; }
            var master = Path.Combine(dir, MasterDir);
            var tables = new SortedSet<string>(StringComparer.Ordinal);
            if (Directory.Exists(master))
                foreach (var csv in Directory.GetFiles(master, "*.csv")) tables.Add(Path.GetFileNameWithoutExtension(csv));
            if (vanillaDir != null)
            {
                foreach (var kv in appliedRows) if (kv.Value.Count > 0) tables.Add(kv.Key);
                foreach (var kv in notedRows) if (kv.Value.Count > 0) tables.Add(kv.Key);
            }
            foreach (var table in tables)
            {
                var rows = ReadRows(Path.Combine(master, table + ".csv"));
                if (vanillaDir != null)
                {
                    var earlier = new HashSet<int>(appliedRows.TryGetValue(table, out var a) ? a.Keys : Enumerable.Empty<int>());
                    if (notedRows.TryGetValue(table, out var n)) earlier.UnionWith(n);
                    earlier.ExceptWith(rows.Keys);
                    if (earlier.Count > 0)
                    {
                        var vanilla = ReadRows(Path.Combine(vanillaDir, MasterDir, table + ".csv"));
                        foreach (var id in earlier)
                            if (vanilla.TryGetValue(id, out var line)) { rows[id] = line; r.Restored++; }
                    }
                }
                ApplyTable(mm, table, rows.Values, ref r);
            }
            var text = Path.Combine(dir, MessageDir);
            if (MessageManager.Instance != null)
            {
                var files = new SortedSet<string>(StringComparer.Ordinal);
                if (Directory.Exists(text))
                    foreach (var file in Directory.GetFiles(text, "*_en.txt")) files.Add(Path.GetFileName(file));
                if (vanillaDir != null)
                {
                    foreach (var f in textFile.Values) files.Add(f);
                    foreach (var kv in notedText) if (kv.Value.Count > 0) files.Add(kv.Key);
                }
                foreach (var name in files)
                {
                    var texts = ReadTexts(Path.Combine(text, name));
                    if (vanillaDir != null)
                    {
                        var earlier = new HashSet<string>(textFile.Where(kv => kv.Value == name)
                            .Select(kv => kv.Key.StartsWith("cha:", StringComparison.Ordinal) ? kv.Key.Substring(4) : kv.Key));
                        if (notedText.TryGetValue(name, out var n)) earlier.UnionWith(n);
                        earlier.ExceptWith(texts.Keys);
                        if (earlier.Count > 0)
                        {
                            var vanilla = ReadTexts(Path.Combine(vanillaDir, MessageDir, name));
                            foreach (var key in earlier)
                                if (vanilla.TryGetValue(key, out var v)) { texts[key] = v; r.Restored++; }
                        }
                    }
                    ApplyTexts(name, texts, ref r);
                }
            }
            if (vanillaDir != null) { notedRows.Clear(); notedText.Clear(); }
            r.Seconds = Time.realtimeSinceStartup - t0;
            return r;
        }

        // A folder whose rows and texts the game already has some other way (Magicite read it at startup): the next
        // Apply with a vanilla folder puts back what it changed and the new folder doesn't.
        public static void Note(string dir)
        {
            var master = Path.Combine(dir, MasterDir);
            if (Directory.Exists(master))
                foreach (var csv in Directory.GetFiles(master, "*.csv"))
                {
                    var table = Path.GetFileNameWithoutExtension(csv);
                    if (!notedRows.TryGetValue(table, out var ids)) notedRows[table] = ids = new HashSet<int>();
                    ids.UnionWith(ReadRows(csv).Keys);
                }
            var text = Path.Combine(dir, MessageDir);
            if (Directory.Exists(text))
                foreach (var file in Directory.GetFiles(text, "*_en.txt"))
                {
                    var name = Path.GetFileName(file);
                    if (!notedText.TryGetValue(name, out var keys)) notedText[name] = keys = new HashSet<string>();
                    keys.UnionWith(ReadTexts(file).Keys);
                }
        }

        static readonly Dictionary<string, HashSet<int>> notedRows = new Dictionary<string, HashSet<int>>();
        static readonly Dictionary<string, HashSet<string>> notedText = new Dictionary<string, HashSet<string>>();
        static readonly Dictionary<string, string> textFile = new Dictionary<string, string>();   // applied key ("cha:" key for a name box) -> its file

        // a table file's rows by id, in file order (none: no file)
        static Dictionary<int, string> ReadRows(string csv)
        {
            var rows = new Dictionary<int, string>();
            if (!File.Exists(csv)) return rows;
            var lines = File.ReadAllLines(csv);
            for (int i = 1; i < lines.Length; i++)
            {
                var line = lines[i];
                int comma = line.IndexOf(',');
                if (comma <= 0 || !int.TryParse(line.Substring(0, comma), out int id)) continue;
                rows[id] = line;
            }
            return rows;
        }

        static Dictionary<string, string> ReadTexts(string file)
        {
            var texts = new Dictionary<string, string>();
            if (!File.Exists(file)) return texts;
            foreach (var line in File.ReadAllLines(file))
            {
                int tab = line.IndexOf('\t');
                if (tab <= 0) continue;
                texts[line.Substring(0, tab)] = Unescape(line.Substring(tab + 1));
            }
            return texts;
        }

        static void ApplyTable(MasterManager mm, string table, IEnumerable<string> lines, ref Result r)
        {
            var type = typeof(Monster).Assembly.GetType("Last.Data.Master." + Pascal(table));
            if (type == null) { Kit.Warn($"[live] {table}: no master type"); r.Failed++; return; }
            if (!appliedRows.TryGetValue(table, out var done)) appliedRows[table] = done = new Dictionary<int, string>();
            try
            {
                var getListOpen = typeof(MasterManager).GetMethod("GetList", BindingFlags.Public | BindingFlags.Instance);
                var live = getListOpen.MakeGenericMethod(type).Invoke(mm, null);
                var setItem = live.GetType().GetMethod("set_Item");
                var template = Activator.CreateInstance(type);
                var create = type.GetMethod("CreateMaster", new[] { typeof(string) });
                var cast = template.GetType().GetMethod("TryCast").MakeGenericMethod(type);
                int before = r.Rows;
                foreach (var line in lines)
                {
                    int comma = line.IndexOf(',');
                    if (comma <= 0 || !int.TryParse(line.Substring(0, comma), out int id)) continue;
                    if (done.TryGetValue(id, out var was) && was == line) { r.Skipped++; continue; }
                    var row = cast.Invoke(create.Invoke(template, new object[] { line }), null);
                    if (row == null) { r.Failed++; continue; }
                    setItem.Invoke(live, new[] { (object)id, row });
                    done[id] = line;
                    r.Rows++;
                }
                r.Tables++;
                if (r.Rows > before && Caches.TryGetValue(table, out var drop))
                {
                    drop();
                    Kit.Info($"[live] {table}: the game's lookup of it rebuilt ({r.Rows - before} rows)");
                }
            }
            catch (Exception e)
            {
                r.Failed++;
                Kit.Warn($"[live] {table}: {(e.InnerException ?? e).Message}");
            }
        }

        static void ApplyTexts(string name, Dictionary<string, string> texts, ref Result r)
        {
            // story_cha_<lang>: each story line's name box (key -> the speaker's name, the game's own format), set in
            // the speaker table rather than as texts
            bool cha = name.StartsWith("story_cha_", StringComparison.Ordinal);
            var speakers = cha ? MessageManager.Instance.speakerDictionary : null;
            if (cha && speakers == null) return;
            foreach (var kv in texts)
            {
                var key = kv.Key;
                var value = kv.Value;
                var mark = cha ? "cha:" + key : key;
                if (appliedText.TryGetValue(mark, out var was) && was == value) continue;
                if (cha) { if (!speakers.ContainsKey(key) || speakers[key] != value) speakers[key] = value; }
                else if (GameText.Get(key) != value) GameText.Set(key, value);
                appliedText[mark] = value;
                textFile[mark] = name;
                r.Messages++;
            }
        }

        // What the game's own loader (MessageManager.Parse) does to each text before storing it:
        // the files write line breaks as a literal "\n". Without it a menu text like the magicite
        // swap prompt (MSG_SYSTEM_183) shows the "\n" on screen.
        public static string Unescape(string text) => text.Replace("\\n", Environment.NewLine);

        // --- headless self-test: BepInEx/live_apply.request holds a folder path; the next launch
        // applies it once master data has loaded, logs a few rows before/after, and quits
        // (tools/probe_headless.ps1 -Live <dir>). The plugin calls InitSelfTest() in Load and
        // UpdateSelfTest() every frame.

        static string testDir;
        static bool tested;
        static float since = -1;

        public static void InitSelfTest()
        {
            var req = Path.Combine(Game.BepInExDir, "live_apply.request");
            if (!File.Exists(req)) return;
            testDir = File.ReadAllText(req).Trim();
            try { File.Delete(req); }
            catch (Exception) { }
            Kit.Info($"[live] test requested: {testDir}");
        }

        public static void UpdateSelfTest()
        {
            if (testDir == null || tested || !Ready) return;
            if (since < 0) since = Time.realtimeSinceStartup;
            if (Time.realtimeSinceStartup - since < 3) return;
            tested = true;
            var mm = MasterManager.Instance;
            try
            {
                string Show() => $"monster 1 hp {mm.GetData<Monster>(1)?.Hp} / monster 2 hp {mm.GetData<Monster>(2)?.Hp} / " +
                                 $"item 1 buy {mm.GetData<Item>(1)?.Buy} / character 1 str {mm.GetData<CharacterStatus>(1)?.Strength}";
                Kit.Info($"[live] before: {Show()}");
                Kit.Info($"[live] applied: {Apply(testDir)}");
                Kit.Info($"[live] after:  {Show()}");
            }
            catch (Exception e) { Kit.Warn($"[live] test failed: {e}"); }
            Kit.Info("[live] done; quitting");
            Application.Quit();
        }

        // monster_party -> MonsterParty (the master type's name)
        public static string Pascal(string snake)
        {
            var parts = snake.Split('_');
            for (int i = 0; i < parts.Length; i++)
                if (parts[i].Length > 0) parts[i] = char.ToUpperInvariant(parts[i][0]) + parts[i].Substring(1);
            return string.Join("", parts);
        }
    }
}
