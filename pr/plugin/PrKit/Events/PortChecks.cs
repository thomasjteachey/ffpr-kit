using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.Json;

namespace PrKit.Events
{
    // a Track page's row: a header, or a label and value (Dim: done; Help: what A on it says)
    public sealed class TrackRow { public string Label, Value = "", Help = ""; public bool Header, Dim; }

    // A port's reward places ("checks", track.json beside its event package) and what may be said about each. Nothing
    // here asks the game: PortTrack gives it the story bits (Bit), the game's words (TextOf) and what the event VM gave
    // (Record), so the offline tests run all of it. Kept apart, for every reader (Track's pages, a stream tracker, a multiworld):
    //  Name           what to call a check: never what it holds
    //  Taken          taken (true), not yet (false), or nothing tells (null)
    //  MayShowReward  whether its reward (RewardText) may be shown: only once it is known taken
    // A null Taken says nothing of the reward either: it depends on the save and the check's place, never on what the
    // seed put there (a job, an item the party has from elsewhere, gil).
    public sealed class PortChecks
    {
        public sealed class Place { public string Key, Text; }
        public sealed class KeyItem { public string Key, Text; public int Content; public List<Place> Locks = new List<Place>(); }
        public sealed class Check
        {
            public int Slot;                   // the reward command's own slot number: the same in every seed
            public Place Place;
            public string Name;                // the mod's name for it, else "Check n" by its order in its place
            public string Reward, RewardText;  // what the seed put there: ask MayShowReward first
            public (int Bit, bool On)[] Marks = Array.Empty<(int, bool)>();   // story bits only the taking of it writes
            public int Address = -1;                       // where its reward is in the SNES mod: what other tools call the check
            public int[] Flags = Array.Empty<int>();       // the treasure flags of the chest the game keeps it in, if it does
        }
        // a chest of the SNES game the port has too: no row of the pages, for a reader that counts every place (a multiworld)
        public sealed class Chest { public int Index, Address = -1; public int[] Flags = Array.Empty<int>(); public Place Place; }
        public sealed class World { public string Name; public int PrMap = -1; public List<string> KeyItems = new List<string>(); }

        public readonly List<KeyItem> KeyItems = new List<KeyItem>();
        public readonly List<Check> Checks = new List<Check>();
        public readonly List<World> Worlds = new List<World>();
        public readonly List<Chest> Chests = new List<Chest>();
        // where the event code hands out some other check's reward (a choice of key items, say): that takes no check
        public readonly HashSet<int> Copies = new HashSet<int>();
        public TrackRecord Record = new TrackRecord();
        public Func<int, bool> Bit = b => false;     // the story bits as they are now
        public Func<int, bool> Flag = f => false;    // the treasure flags
        public Func<string, string, string> TextOf = (key, english) => english ?? "";    // a system-text key's words, else the English

        public static PortChecks Parse(string json)
        {
            var p = new PortChecks();
            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            foreach (var k in Arr(root, "key_items"))
            {
                var ki = new KeyItem { Key = Str(k, "key"), Text = Str(k, "text"), Content = Int(k, "content") };
                foreach (var l in Arr(k, "locks")) ki.Locks.Add(new Place { Key = Str(l, "key"), Text = Str(l, "text") });
                p.KeyItems.Add(ki);
            }
            foreach (var c in Arr(root, "checks"))
                p.Checks.Add(new Check
                {
                    Slot = Int(c, "slot"), Place = new Place { Key = Str(c, "place"), Text = Str(c, "place_text") },
                    Name = Str(c, "name"), Reward = Str(c, "reward"), RewardText = Str(c, "reward_text"),
                    Marks = Arr(c, "marks").Where(m => m.ValueKind == JsonValueKind.Array && m.GetArrayLength() == 2)
                                           .Select(m => (m[0].GetInt32(), m[1].GetInt32() != 0)).ToArray(),
                    Address = Int(c, "address"), Flags = Arr(c, "flags").Select(f => f.GetInt32()).ToArray(),
                });
            foreach (var c in Arr(root, "chests"))
                p.Chests.Add(new Chest
                {
                    Index = Int(c, "chest"), Address = Int(c, "address"), Flags = Arr(c, "flags").Select(f => f.GetInt32()).ToArray(),
                    Place = new Place { Key = Str(c, "place"), Text = Str(c, "place_text") },
                });
            // no name of its own (a port that gives none, or one made before they had any): by its order in the place
            foreach (var place in p.Checks.GroupBy(c => c.Place.Key ?? c.Place.Text ?? ""))
            {
                int n = 0;
                foreach (var c in place.OrderBy(c => c.Slot))
                {
                    n++;
                    if (string.IsNullOrEmpty(c.Name)) c.Name = $"Check {n}";
                }
            }
            foreach (var at in Arr(root, "copies")) p.Copies.Add(at.GetInt32());
            foreach (var w in Arr(root, "worlds"))
            {
                var wd = new World { Name = Str(w, "name"), PrMap = Int(w, "pr_map") };
                foreach (var k in Arr(w, "key_items")) if (k.ValueKind == JsonValueKind.String) wd.KeyItems.Add(k.GetString());
                p.Worlds.Add(wd);
            }
            return p;
        }

        public Check BySlot(int slot) => Checks.FirstOrDefault(c => c.Slot == slot);

        // the event VM gave this slot's reward, by the command at this address: the check just taken, or null (a copy of
        // its reward, one taken before, or no check of this port's)
        public Check Give(int slot, int at) => !Copies.Contains(at) && Record.Taken.Add(slot) ? BySlot(slot) : null;

        // Taken: the event VM gave it in this game (Record), or a story bit only its event writes says so (a game begun
        // before the record was kept). A whole record answers "not yet" too; without one, only the marks can.
        public bool? Taken(Check c)
        {
            if (Record.Taken.Contains(c.Slot)) return true;
            if (c.Marks.Any(m => Bit(m.Bit) == m.On) || c.Flags.Any(Flag)) return true;
            return Record.Whole || c.Marks.Length > 0 ? false : (bool?)null;
        }

        public bool Opened(Chest c) => c.Flags.Any(Flag);

        public bool MayShowReward(Check c) => Taken(c) == true;
        public string RewardText(Check c) => TextOf(c.Reward, c.RewardText);
        public string PlaceText(Check c) => TextOf(c.Place.Key, c.Place.Text);     // "": no place known

        // the Checks page: each place, and under it its checks by their neutral names, with the reward once it is taken
        public List<TrackRow> CheckRows()
        {
            var rows = new List<TrackRow>();
            foreach (var g in Checks.GroupBy(PlaceText).OrderBy(g => g.Key == "").ThenBy(g => g.Key))
            {
                rows.Add(new TrackRow { Label = g.Key == "" ? "Elsewhere" : g.Key, Header = true });
                foreach (var c in g)
                {
                    var t = Taken(c);
                    rows.Add(new TrackRow
                    {
                        Label = c.Name, Dim = t == true, Value = MayShowReward(c) ? RewardText(c) : t == null ? "?" : "",
                        Help = t == true ? "Taken." : t == false ? "Not taken yet."
                            : "This save is older than Track's record of the checks: it can't tell whether this one was taken.",
                    });
                }
            }
            return rows;
        }

        static IEnumerable<JsonElement> Arr(JsonElement e, string name) =>
            e.TryGetProperty(name, out var a) && a.ValueKind == JsonValueKind.Array ? a.EnumerateArray() : Enumerable.Empty<JsonElement>();
        static string Str(JsonElement e, string name) =>
            e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
        static int Int(JsonElement e, string name) =>
            e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : -1;
    }

    // What Track remembers of one game, kept beside each of its saves (PortTrack's sidecar): the reward slots the event VM
    // gave. Whole: from New Game on (a save made before the record was kept isn't).
    public sealed class TrackRecord
    {
        public readonly SortedSet<int> Taken = new SortedSet<int>();
        public bool Whole;

        // text, one "word values" a line, so a later kit can add words and an older one passes over them
        public string Serialize()
        {
            var sb = new StringBuilder("track 1\n");
            sb.Append("whole ").Append(Whole ? 1 : 0).Append('\n');
            sb.Append("taken ").Append(string.Join(" ", Taken)).Append('\n');
            return sb.ToString();
        }

        // null (a save with no record) or a text that isn't one: an empty record that isn't whole
        public static TrackRecord Parse(string text)
        {
            var r = new TrackRecord();
            var lines = (text ?? "").Split('\n');
            if (lines[0].Trim() != "track 1") return r;
            foreach (var line in lines.Skip(1))
            {
                var w = line.Split(new[] { ' ', '\r' }, StringSplitOptions.RemoveEmptyEntries);
                if (w.Length == 0) continue;
                if (w[0] == "whole") r.Whole = w.Length > 1 && w[1] == "1";
                else if (w[0] == "taken") foreach (var x in w.Skip(1)) if (int.TryParse(x, out int slot)) r.Taken.Add(slot);
            }
            return r;
        }
    }
}
