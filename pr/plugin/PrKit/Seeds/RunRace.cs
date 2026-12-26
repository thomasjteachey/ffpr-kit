using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;

namespace PrKit.Seeds
{
    // A finished run as a file a player sends to a friend (<mod>_<seed>_<time>.run.json), to race against: which seed it
    // was and when each thing was done, in load-free seconds. No names, no rewards, nothing about the player or the PC.
    // A file that comes back is someone else's: Read takes nothing on trust (its size, depth, counts, lengths, numbers
    // and order are checked, texts are cleaned for the screen), and Refuse says why a run can't be raced.
    public sealed class RunFile
    {
        public const string Format = "ffpr-run", Extension = ".run.json";
        public const int Version = 1;
        public const int MaxBytes = 1 << 20, MaxEvents = 2000;
        const int MaxShort = 128, MaxSeed = 1000, MaxFlags = 20000;   // (a seed is whatever text its player typed)
        const double MaxSeconds = 1000 * 3600.0;

        public sealed class Item
        {
            public string Kind = "", Key = "";
            public double Time;
        }

        public string Mod = "", ModVersion = "", Seed = "", Flags = "", Hash = "", End = "";
        public string Label = "";        // what the player calls it (its file's name): only in our own copy, Write(label: true)
        public double Final;
        public List<Item> Items = new List<Item>();   // by time

        // the finished run a clock holds, or null (not finished, or a practice run)
        public static RunFile From(RunClock c, string mod, string modVersion, string seed, string flags, string hash) =>
            c == null || !c.Finished || c.Practice ? null : new RunFile
            {
                Mod = mod ?? "", ModVersion = modVersion ?? "", Seed = seed ?? "", Flags = flags ?? "", Hash = hash ?? "", End = c.End ?? "",
                Final = Math.Round(c.Final, 3),
                Items = c.Events.Where(e => !e.AtStart).Select(e => new Item { Kind = e.Kind, Key = e.Key, Time = Math.Round(Math.Min(e.Time, c.Final), 3) })
                         .OrderBy(e => e.Time).ToList(),
            };

        public string Write(bool label = false)
        {
            using var ms = new MemoryStream();
            using (var w = new Utf8JsonWriter(ms, new JsonWriterOptions { Indented = true }))
            {
                w.WriteStartObject();
                w.WriteString("format", Format);
                w.WriteNumber("version", Version);
                if (label) w.WriteString("label", Label);
                w.WriteString("mod", Mod);
                w.WriteString("modVersion", ModVersion);
                w.WriteString("seed", Seed);
                w.WriteString("hash", Hash);
                w.WriteString("flags", Flags);
                w.WriteNumber("final", Final);
                if (End != "") w.WriteString("end", End);
                w.WriteStartArray("events");
                foreach (var e in Items)
                {
                    w.WriteStartObject();
                    w.WriteString("kind", e.Kind);
                    w.WriteString("key", e.Key);
                    w.WriteNumber("time", e.Time);
                    w.WriteEndObject();
                }
                w.WriteEndArray();
                w.WriteEndObject();
            }
            return Encoding.UTF8.GetString(ms.ToArray());
        }

        // the run in a file, or null and why not (a sentence for the player)
        public static RunFile ReadFile(string path, out string error)
        {
            try
            {
                using var f = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
                if (f.Length > MaxBytes) { error = "The file is too big to be a run."; return null; }
                // no more than it said, whatever the file grows to meanwhile
                var buf = new byte[(int)f.Length];
                int n = 0, got;
                while (n < buf.Length && (got = f.Read(buf, n, buf.Length - n)) > 0) n += got;
                return Read(new UTF8Encoding(false).GetString(buf, 0, n).TrimStart('\uFEFF'), out error);
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException || e is ArgumentException || e is NotSupportedException)
            {
                error = "The file can't be read (" + e.GetType().Name + ").";
                return null;
            }
        }

        public static RunFile Read(string text, out string error)
        {
            error = null;
            if (string.IsNullOrWhiteSpace(text)) { error = "The file is empty."; return null; }
            if (text.Length > MaxBytes) { error = "The file is too big to be a run."; return null; }
            try
            {
                using var doc = JsonDocument.Parse(text, new JsonDocumentOptions { MaxDepth = 8 });
                var r = doc.RootElement;
                if (r.ValueKind != JsonValueKind.Object || Text(r, "format", MaxShort) != Format) { error = "This isn't a run file."; return null; }
                if (!Number(r, "version", out var version) || version < 1) return Bad("no version", out error);
                if (version > Version) { error = "This run was saved by a newer version of the mod: update yours to race it."; return null; }
                var run = new RunFile
                {
                    Mod = Text(r, "mod", MaxShort), ModVersion = Text(r, "modVersion", MaxShort), Seed = Text(r, "seed", MaxSeed),
                    Hash = Text(r, "hash", MaxShort), Flags = Text(r, "flags", MaxFlags), End = Text(r, "end", MaxShort) ?? "",
                    Label = Text(r, "label", 48) ?? "",
                };
                if (string.IsNullOrEmpty(run.Mod) || string.IsNullOrEmpty(run.Seed) || run.Flags == null || run.Hash == null || run.ModVersion == null)
                    return Bad("its seed is missing", out error);
                if (!Number(r, "final", out run.Final) || run.Final <= 0 || run.Final > MaxSeconds) return Bad("no final time", out error);
                if (!r.TryGetProperty("events", out var evs) || evs.ValueKind != JsonValueKind.Array) return Bad("no events", out error);
                if (evs.GetArrayLength() > MaxEvents) return Bad("too many events", out error);
                var had = new HashSet<string>();
                foreach (var e in evs.EnumerateArray())
                {
                    if (e.ValueKind != JsonValueKind.Object) return Bad("an event isn't one", out error);
                    var item = new Item { Kind = Text(e, "kind", 32), Key = Text(e, "key", MaxShort) };
                    if (string.IsNullOrEmpty(item.Kind) || item.Key == null) return Bad("an event has no name", out error);
                    // (a thousandth over: the file's times are rounded)
                    if (!Number(e, "time", out item.Time) || item.Time < 0 || item.Time > run.Final + 0.002) return Bad("an event's time is wrong", out error);
                    if (!had.Add(item.Kind + "\n" + item.Key)) return Bad("an event is there twice", out error);
                    item.Time = Math.Min(item.Time, run.Final);
                    run.Items.Add(item);
                }
                run.Items = run.Items.OrderBy(i => i.Time).ToList();
                return run;
            }
            catch (JsonException) { error = "This isn't a run file, or it's damaged."; return null; }
            catch (Exception e) when (e is InvalidOperationException || e is FormatException || e is ArgumentException)
            {
                error = "This isn't a run file, or it's damaged.";
                return null;
            }
        }

        static RunFile Bad(string why, out string error) { error = $"The run file is damaged ({why})."; return null; }

        // a text field as it may be shown: null when it's missing, not text or too long
        static string Text(JsonElement o, string name, int max)
        {
            if (!o.TryGetProperty(name, out var v) || v.ValueKind != JsonValueKind.String) return null;
            var s = v.GetString() ?? "";
            return s.Length > max ? null : Clean(s);
        }

        static bool Number(JsonElement o, string name, out double value)
        {
            value = 0;
            return o.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetDouble(out value) &&
                   !double.IsNaN(value) && !double.IsInfinity(value);
        }

        // text from elsewhere, for the game's screen and a Discord code block: no control or formatting characters, no
        // rich-text tags, no backticks
        public static string Clean(string s, int max = int.MaxValue)
        {
            var sb = new StringBuilder();
            foreach (char c in s ?? "")
            {
                if (sb.Length >= max) break;
                var cat = CharUnicodeInfo.GetUnicodeCategory(c);
                if (char.IsControl(c) || cat == UnicodeCategory.Format || cat == UnicodeCategory.LineSeparator ||
                    cat == UnicodeCategory.ParagraphSeparator || cat == UnicodeCategory.Surrogate || cat == UnicodeCategory.PrivateUse ||
                    cat == UnicodeCategory.OtherNotAssigned || c == '<' || c == '>' || c == '`') continue;
                sb.Append(c);
            }
            return sb.ToString();
        }

        static string Brief(string s) => s.Length <= 48 ? s : s.Substring(0, 45) + "...";

        static string Plain(string s) => string.Join(" ", Clean(s ?? "").Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries));

        // why this run can't be raced on that seed (a sentence), or null. sameFlags: the mod's own way to compare options
        // (null: the same text, spaces aside)
        public string Refuse(string mod, string seed, string flags, string hash, Func<string, string> plainFlags = null)
        {
            plainFlags ??= Plain;
            if (Mod != mod) return $"This run is from another mod ({Mod}).";
            if (Seed != Clean(seed)) return $"This run is on another seed: {Brief(Seed)}. Yours is {Brief(Clean(seed))}.";
            if (plainFlags(Flags) != plainFlags(Clean(flags))) return "This run has the same seed text but other options, so it's another game.";
            if (Hash != Clean(hash))
                return $"This run's seed and options are the same, but its hash isn't ({(Hash == "" ? "none" : Hash)}; yours {Clean(hash)}): " +
                       "it was made by another version of the mod, so the game may differ.";
            return null;
        }

        // the name a run is saved under
        public static string FileName(string mod, string seed, double final)
        {
            string Safe(string s, int max)
            {
                var t = new string((s ?? "").Trim().Select(c => c < 128 && (char.IsLetterOrDigit(c) || c == '-' || c == '_') ? c : '-').ToArray()).Trim('-');
                return t.Length > max ? t.Substring(0, max) : t;
            }
            var time = RunClock.Format(final, false).Replace(':', '-');
            return $"{Safe(mod, 32)}_{Safe(seed, 48)}_{time}{Extension}";
        }

        // what a file is called on the screen: its name, without the endings
        public static string LabelFor(string path)
        {
            var n = Path.GetFileName(path ?? "");
            if (n.EndsWith(".json", StringComparison.OrdinalIgnoreCase)) n = n.Substring(0, n.Length - 5);
            if (n.EndsWith(".run", StringComparison.OrdinalIgnoreCase)) n = n.Substring(0, n.Length - 4);
            n = Clean(n, 48).Trim();
            return n == "" ? "run" : n;
        }
    }

    // Racing a friend's finished run (RunFile) on the same seed: the run in play against theirs, in load-free time. In a
    // randomizer everyone takes their own way round, so what's compared is progress: your 5th split against their 5th
    // split, whatever each was (as LiveSplit does), and the finish against the finish. Between splits the gap grows once
    // you're past the time they had their next one.
    public sealed class RunRace
    {
        public readonly RunFile Rival;
        public string Label => Rival.Label != "" ? Rival.Label : "your friend's run";

        public RunRace(RunFile rival, string label = null)
        {
            Rival = rival;
            if (label != null) Rival.Label = RunFile.Clean(label, 48);
        }

        public struct Line
        {
            public string Name;         // your split's
            public double Mine;
            public double? Theirs;      // null: they had finished with fewer splits
            public double? Gap;         // below zero: you're ahead
            public string Kind, Key;
        }

        static List<double> Times(IEnumerable<RunFile.Item> items, ICollection<string> kinds) =>
            items.Where(i => kinds.Contains(i.Kind)).OrderBy(i => i.Time).Select(i => i.Time).ToList();

        // your splits (what counts as one: kinds) beside theirs, then the finish
        public List<Line> Lines(RunClock clock, ICollection<string> kinds, string endName)
        {
            var theirs = Times(Rival.Items, kinds);
            var lines = new List<Line>();
            var mine = clock.Events.Where(e => !e.AtStart && kinds.Contains(e.Kind)).OrderBy(e => e.Time).ToList();
            for (int i = 0; i < mine.Count; i++)
            {
                double? t = i < theirs.Count ? theirs[i] : null;
                lines.Add(new Line { Name = mine[i].Name, Kind = mine[i].Kind, Key = mine[i].Key, Mine = mine[i].Time, Theirs = t, Gap = mine[i].Time - t });
            }
            if (clock.Finished)
                lines.Add(new Line { Name = endName, Kind = "", Key = "final", Mine = clock.Final, Theirs = Rival.Final, Gap = clock.Final - Rival.Final });
            return lines;
        }

        // the gap right now (below zero: you're ahead), or null while there's nothing to compare yet
        public double? Gap(RunClock clock, ICollection<string> kinds)
        {
            if (!clock.Started || clock.Practice) return null;
            var lines = Lines(clock, kinds, "");
            double? last = null;
            foreach (var l in lines) if (l.Gap != null) last = l.Gap;
            if (clock.Finished) return last;
            var (next, _) = Next(clock, kinds);
            double late = clock.Seconds - next;
            return late > 0 && (last == null || late > last) ? late : last;
        }

        // when they had the split you're on the way to (its number), or their finish (0)
        public (double Time, int Number) Next(RunClock clock, ICollection<string> kinds)
        {
            var theirs = Times(Rival.Items, kinds);
            int n = clock.Events.Count(e => !e.AtStart && kinds.Contains(e.Kind));
            return n < theirs.Count ? (theirs[n], n + 1) : (Rival.Final, 0);
        }

        // when they did the same thing, or null (they didn't, or it isn't known)
        public double? Same(string kind, string key) =>
            kind == "" ? Rival.Final : Rival.Items.FirstOrDefault(i => i.Kind == kind && i.Key == key)?.Time;

        // "0:12.3 ahead", "1:05.0 behind", "even"
        public static string Describe(double gap)
        {
            double a = Math.Abs(gap);
            if (a < 0.05) return "even";
            var t = RunClock.Format(Math.Round(a, 1));
            return t.Substring(0, t.Length - 1) + (gap < 0 ? " ahead" : " behind");
        }

        // the summary's lines: how the race went, and the gap at each split
        public RunClock.RaceText Summary(RunClock clock, ICollection<string> kinds, string endName)
        {
            if (clock.Practice || !clock.Started) return null;
            var gap = Gap(clock, kinds);
            var text = new RunClock.RaceText
            {
                Head = $"Race against {Label} ({RunClock.Format(Rival.Final)}): " +
                       (clock.Finished ? (Math.Abs(gap ?? 0) < 0.05 ? "a tie" : gap < 0 ? "won, " + Describe(gap.Value) : "lost, " + Describe(gap ?? 0))
                                       : gap == null ? "nothing to compare yet" : Describe(gap.Value)),
            };
            foreach (var l in Lines(clock, kinds, endName))
                text.Lines.Add($"{RunClock.Format(l.Mine, false),8}  {(l.Gap is double g ? Describe(g) : "-"),-16}  {l.Name}");
            text.Title = "Splits against " + Label;
            return text;
        }
    }
}
