using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace PrKit.Seeds
{
    // What a seed holds (who is where, what each shop sells, what is in each chest), to read in the game: a randomizer's
    // spoiler log or game guide, sorted by the mod's generator into a file in the seed's folder:
    //   [{"title": "Shops", "entries": [{"title": "Vector weapons", "value": "", "lines": ["Sword\t7400", "a line"]}]}]
    // (value and lines may be missing; a line with a tab is a label and its value). The seed screen shows it
    // (SeedScreen.OpenContents): a page a section, a row an entry, A opens an entry's lines under it. The names and the
    // words are the generator's work.
    public sealed class SeedContents
    {
        public sealed class Entry
        {
            public string Title = "", Value = "";
            public string[] Lines = Array.Empty<string>();
            public bool Open;
        }

        public sealed class Section
        {
            public string Title = "";
            public List<Entry> Entries = new List<Entry>();
        }

        public const string FileName = "contents.json";
        public readonly List<Section> Sections = new List<Section>();

        // the seed folder's contents, or null (a seed made before its generator wrote them)
        public static SeedContents Load(string dir)
        {
            var path = Path.Combine(dir ?? "", FileName);
            return File.Exists(path) ? Parse(File.ReadAllText(path)) : null;
        }

        public static SeedContents Parse(string json)
        {
            static string Str(JsonElement e, string name) =>
                e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : "";
            using var doc = JsonDocument.Parse(json);
            var all = new SeedContents();
            foreach (var s in doc.RootElement.EnumerateArray())
            {
                var section = new Section { Title = Str(s, "title") };
                foreach (var e in s.GetProperty("entries").EnumerateArray())
                    section.Entries.Add(new Entry
                    {
                        Title = Str(e, "title"),
                        Value = Str(e, "value"),
                        Lines = e.TryGetProperty("lines", out var lines) && lines.ValueKind == JsonValueKind.Array
                            ? lines.EnumerateArray().Select(x => x.GetString() ?? "").ToArray() : Array.Empty<string>(),
                    });
                all.Sections.Add(section);
            }
            return all;
        }

        // a section as the screen lists it: its entries, and under an open one its lines (Entry null)
        public static List<(string Label, string Value, Entry Entry)> List(Section s)
        {
            var rows = new List<(string, string, Entry)>();
            foreach (var e in s.Entries)
            {
                rows.Add((e.Title, e.Value, e));
                if (!e.Open) continue;
                foreach (var line in e.Lines)
                {
                    int tab = line.IndexOf('\t');
                    rows.Add(tab < 0 ? (line, "", null) : (line.Substring(0, tab), line.Substring(tab + 1), null));
                }
            }
            return rows;
        }
    }
}
