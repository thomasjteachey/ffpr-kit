using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text.Json;

namespace PrKit.Seeds
{
    // What a player has done with a seed (seed text + flags), kept apart from the seed and its saves:
    // deleting a seed's saves, or the seed, and making it again doesn't make it look unplayed (an async
    // race's honesty; WC issue 13, 2026-12-11). One json beside the mod's saves (SeedLibrary sets the
    // path): first and last New Game, how many New Games, how many finishes and the best time.
    // Test runs never write it.
    public sealed class SeedRuns
    {
        public sealed class Record
        {
            public string Seed { get; set; } = "";
            public string Flags { get; set; } = "";
            public string Hash { get; set; } = "";
            public string First { get; set; } = "";
            public string Last { get; set; } = "";
            public int NewGames { get; set; }
            public int Finished { get; set; }
            public double Best { get; set; }
        }

        public Func<string> PathFor = () => null;
        public Func<bool> Testing = () => TestRun.Running;

        Dictionary<string, Record> records;
        string loadedFrom;

        static string Key(SeedInfo s) => $"{s.SeedText}|{s.Flags}";

        Dictionary<string, Record> All()
        {
            string path = null;
            try { path = PathFor(); } catch (Exception) { }
            if (records != null && path == loadedFrom) return records;
            records = new Dictionary<string, Record>();
            loadedFrom = path;
            try
            {
                if (path != null && File.Exists(path))
                    records = JsonSerializer.Deserialize<Dictionary<string, Record>>(File.ReadAllText(path)) ?? records;
            }
            catch (Exception e) { Kit.Warn($"[seed runs] {path}: {e.Message}"); }
            return records;
        }

        public Record Find(SeedInfo s) => s != null && All().TryGetValue(Key(s), out var r) ? r : null;

        // a New Game with this seed
        public void NewGame(SeedInfo s) => Change(s, r => { r.NewGames++; if (r.First == "") r.First = Now(); r.Last = Now(); });

        // the seed's game was finished in `seconds` (0: no time)
        public void Finish(SeedInfo s, double seconds) => Change(s, r =>
        {
            r.Finished++;
            if (seconds > 0 && (r.Best <= 0 || seconds < r.Best)) r.Best = seconds;
        });

        void Change(SeedInfo s, Action<Record> f)
        {
            if (s == null || Testing()) return;
            var all = All();
            if (!all.TryGetValue(Key(s), out var r)) all[Key(s)] = r = new Record { Seed = s.SeedText, Flags = s.Flags };
            r.Hash = s.Hash ?? "";
            f(r);
            var path = loadedFrom;
            if (path == null) return;
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                var tmp = path + ".tmp";
                File.WriteAllText(tmp, JsonSerializer.Serialize(all, new JsonSerializerOptions { WriteIndented = true }));
                if (File.Exists(path)) File.Replace(tmp, path, null);
                else File.Move(tmp, path);
            }
            catch (Exception e) { Kit.Warn($"[seed runs] {path}: {e.Message}"); }
        }

        static string Now() => DateTime.Now.ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture);

        // one line for the player ("" when the seed was never started)
        public string Describe(SeedInfo s, Func<double, string> time = null)
        {
            var r = Find(s);
            if (r == null || r.NewGames == 0) return "";
            var line = $"Started {Times(r.NewGames)} (first {r.First}, last {r.Last})";
            if (r.Finished > 0)
                line += $"; finished {Times(r.Finished)}" + (r.Best > 0 && time != null ? $", best {time(r.Best)}" : "");
            return line + ".";
        }

        static string Times(int n) => n == 1 ? "once" : n == 2 ? "twice" : $"{n} times";
    }
}
