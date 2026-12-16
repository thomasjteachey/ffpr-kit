#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Last.Management;

namespace PrKit.Events
{
    // A port's Track pages (a randomizer's tracker in the field menu: a mod shows them, e.g. FieldMenuEntry +
    // SeedScreen.ShowPages): read
    // from track.json beside the port's event package (the porter's write_track), shown as the game is now.
    //  Progress   counts: checks taken, key items, jobs
    //  Key Items  each key item (dim once owned) and the places whose locks it opens
    //  Worlds     each world map, "here" on it, the key items that bring its vehicles
    //  Checks     each reward slot by place: what the seed put there (dim once taken; "?" where the game can't tell)
    // A check is taken when its reward shows in the game: a job released, a content the party has (an item held or
    // worn, a spell or ability known: PartyContent), every content of a chain; gil and the like can't tell.
    public static class PortTrack
    {
        public const string File = "track.json";

        public sealed class Place { public string Key, Text; }
        public sealed class KeyItem { public string Key, Text; public int Content; public List<Place> Locks = new List<Place>(); }
        public sealed class Check
        {
            public int Slot; public Place Place; public string Reward, RewardText, Kind;
            public int Job = -1, Content = -1; public int[] LearnAll;
        }
        public sealed class World { public string Name; public int PrMap = -1; public List<string> KeyItems = new List<string>(); }
        // a page's row: a header, or a label and value (Dim: done; Help: what A on it says)
        public sealed class Row { public string Label, Value = "", Help = ""; public bool Header, Dim; }
        public sealed class Page { public string Title; public Func<List<Row>> Rows; }

        public static readonly List<KeyItem> KeyItems = new List<KeyItem>();
        public static readonly List<Check> Checks = new List<Check>();
        public static readonly List<World> Worlds = new List<World>();
        public static string State { get; private set; } = "not read";
        static string readFrom;

        // track.json from the hosted port's folder (again when the port changed)
        public static bool Load()
        {
            var dir = SnesEventHost.Folder;
            if (dir == null) { State = "no port hosted"; return false; }
            var path = Path.Combine(dir, File);
            if (readFrom == path) return KeyItems.Count + Checks.Count > 0;
            readFrom = path;
            KeyItems.Clear(); Checks.Clear(); Worlds.Clear();
            if (!System.IO.File.Exists(path)) { State = "no " + File + " in " + dir; return false; }
            try
            {
                using var doc = JsonDocument.Parse(System.IO.File.ReadAllText(path));
                var root = doc.RootElement;
                foreach (var k in Arr(root, "key_items"))
                {
                    var ki = new KeyItem { Key = Str(k, "key"), Text = Str(k, "text"), Content = Int(k, "content") };
                    foreach (var l in Arr(k, "locks")) ki.Locks.Add(new Place { Key = Str(l, "key"), Text = Str(l, "text") });
                    KeyItems.Add(ki);
                }
                foreach (var c in Arr(root, "checks"))
                {
                    var ch = new Check
                    {
                        Slot = Int(c, "slot"), Place = new Place { Key = Str(c, "place"), Text = Str(c, "place_text") },
                        Reward = Str(c, "reward"), RewardText = Str(c, "reward_text"), Kind = Str(c, "kind"),
                    };
                    if (c.TryGetProperty("done", out var d) && d.ValueKind == JsonValueKind.Object)
                    {
                        ch.Job = Int(d, "job");
                        ch.Content = Int(d, "content");
                        if (d.TryGetProperty("learn_all", out var la) && la.ValueKind == JsonValueKind.Array)
                            ch.LearnAll = la.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.Number).Select(x => x.GetInt32()).ToArray();
                    }
                    Checks.Add(ch);
                }
                foreach (var w in Arr(root, "worlds"))
                {
                    var wd = new World { Name = Str(w, "name"), PrMap = Int(w, "pr_map") };
                    foreach (var k in Arr(w, "key_items")) if (k.ValueKind == JsonValueKind.String) wd.KeyItems.Add(k.GetString());
                    Worlds.Add(wd);
                }
                State = $"{KeyItems.Count} key items, {Checks.Count} checks, {Worlds.Count} worlds";
                return true;
            }
            catch (Exception e) { State = "unreadable: " + e.Message; return false; }
        }

        static IEnumerable<JsonElement> Arr(JsonElement e, string name) =>
            e.TryGetProperty(name, out var a) && a.ValueKind == JsonValueKind.Array ? a.EnumerateArray() : Enumerable.Empty<JsonElement>();
        static string Str(JsonElement e, string name) =>
            e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
        static int Int(JsonElement e, string name) =>
            e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : -1;

        // --- the game as it is now ---------------------------------------------------------------------------

        // a system-text key in the game's language, else the porter's English
        public static string Text(string key, string fallback)
        {
            if (!string.IsNullOrEmpty(key))
                try
                {
                    var s = MessageManager.Instance?.GetMessage(key, false);
                    if (!string.IsNullOrEmpty(s) && s != key) return System.Text.RegularExpressions.Regex.Replace(s, "<[^>]*>", "").Trim();
                }
                catch (Exception) { }
            return fallback ?? "";
        }

        // the party has the content, whatever its kind: an item held or worn, a spell or ability known (PartyContent)
        public static bool Owned(int content) => content >= 0 && PartyContent.Has(content);

        public static bool JobReleased(int job)
        {
            if (job < 0) return false;
            try
            {
                foreach (var j in UserDataManager.Instance().ReleasedJobs) if (j != null && j.Id == job) return true;
            }
            catch (Exception) { }
            return false;
        }

        // taken (true), not yet (false), or the game can't tell (null)
        public static bool? Taken(Check c)
        {
            if (c.Job >= 0) return JobReleased(c.Job);
            if (c.Content >= 0) return Owned(c.Content);
            if (c.LearnAll != null && c.LearnAll.Length > 0) return c.LearnAll.All(PartyContent.Has);
            return null;
        }

        static int CurrentMap()
        {
            try { return UserDataManager.Instance()?.CurrentMapId ?? -1; }
            catch (Exception) { return -1; }
        }

        // --- the pages ------------------------------------------------------------------------------------------

        static Row Header(string label) => new Row { Label = label, Header = true };
        static Row Line(string label, string value, bool dim, string help = "") =>
            new Row { Label = label, Value = value ?? "", Dim = dim, Help = help };

        public static List<Row> ProgressRows()
        {
            var rows = new List<Row>();
            var told = Checks.Where(c => Taken(c) != null).ToList();
            rows.Add(Line("Checks taken", $"{told.Count(c => Taken(c) == true)} / {told.Count}", false,
                         $"{Checks.Count} reward places in all; {Checks.Count - told.Count} can't be told taken (gil and the like)."));
            rows.Add(Line("Key items", $"{KeyItems.Count(k => Owned(k.Content))} / {KeyItems.Count}", false));
            int jobs = 0;
            try { jobs = UserDataManager.Instance()?.ReleasedJobs?.Count ?? 0; } catch (Exception) { }
            rows.Add(Line("Jobs released", jobs.ToString(), false));
            int locks = KeyItems.Sum(k => k.Locks.Count), open = KeyItems.Where(k => Owned(k.Content)).Sum(k => k.Locks.Count);
            rows.Add(Line("Locks opened", $"{open} / {locks}", false));
            return rows;
        }

        public static List<Row> KeyItemRows()
        {
            var rows = new List<Row>();
            foreach (var k in KeyItems)
            {
                bool owned = Owned(k.Content);
                var locks = string.Join(", ", k.Locks.Select(l => Text(l.Key, l.Text)).Where(s => s != "").Distinct());
                rows.Add(Line(Text(k.Key, k.Text), owned ? "owned" + (locks != "" ? ": " + locks : "") : locks, owned,
                             locks != "" ? "Opens: " + locks : "Opens no lock on its own."));
            }
            return rows;
        }

        public static List<Row> WorldRows()
        {
            var rows = new List<Row>();
            int here = CurrentMap();
            foreach (var w in Worlds)
            {
                var value = (w.PrMap >= 0 && w.PrMap == here ? "you are here" : "") +
                            (w.KeyItems.Count > 0 ? (here == w.PrMap ? "; " : "") + "vehicles: " + string.Join(", ", w.KeyItems) : "");
                rows.Add(Line(w.Name, value, false));
            }
            return rows;
        }

        public static List<Row> CheckRows()
        {
            var rows = new List<Row>();
            foreach (var g in Checks.GroupBy(c => Text(c.Place.Key, c.Place.Text)).OrderBy(g => g.Key == "" ? "~" : g.Key))
            {
                rows.Add(Header(g.Key == "" ? "Elsewhere" : g.Key));
                foreach (var c in g)
                {
                    var t = Taken(c);
                    rows.Add(Line(Text(c.Reward, c.RewardText), t == true ? "taken" : t == null ? "?" : "", t == true,
                                 t == null ? "The game can't show this one taken." : ""));
                }
            }
            return rows;
        }

        // Progress, Key Items, Worlds, Checks; a mod adds its own (its seed) after
        public static List<Page> Pages()
        {
            Load();
            return new List<Page>
            {
                new Page { Title = "Progress", Rows = ProgressRows },
                new Page { Title = "Key Items", Rows = KeyItemRows },
                new Page { Title = "Worlds", Rows = WorldRows },
                new Page { Title = "Checks", Rows = CheckRows },
            };
        }
    }
}
#endif
