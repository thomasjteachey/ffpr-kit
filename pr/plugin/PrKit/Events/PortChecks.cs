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
    //  WayTo          whether it can be reached with the key items held and the worlds open, and what is missing
    //  MayShowReward  whether its reward (RewardText) may be shown: only once it is known taken
    //  Heard          whether the player was told a hint: only then may its text be shown
    // A null Taken says nothing of the reward either: it depends on the save and the check's place, never on what the
    // seed put there (a job, an item the party has from elsewhere, gil). WayTo goes by the mod's own rules for the place
    // and says Unknown where they have none.
    public enum Reach { Unknown, Blocked, Open }

    public sealed class PortChecks
    {
        public sealed class Place { public string Key, Text; }
        public sealed class KeyItem
        {
            public string Key, Text;
            public int Id, Content;                          // Id: the mod's own number, which the rules use
            public int[] Bits = Array.Empty<int>();          // the story bits it sets for itself
            public List<Place> Locks = new List<Place>();
        }
        public sealed class Check
        {
            public int Slot;                   // the reward command's own slot number: the same in every seed
            public Place Place;
            public string Name;                // the mod's name for it, else "Check n" by its order in its place
            public string Reward, RewardText;  // what the seed put there: ask MayShowReward first
            public (int Bit, bool On)[] Marks = Array.Empty<(int, bool)>();   // story bits only the taking of it writes
            public int Address = -1;                       // where its reward is in the SNES mod: what other tools call the check
            public int[] Flags = Array.Empty<int>();       // the treasure flags of the chest the game keeps it in, if it does
            public int[] Needs;                              // the key items its place takes; null: no rule tells
            public int[] Worlds = Array.Empty<int>();        // where it is (Worlds' numbers, 1 up); none: not known
        }
        // a chest of the SNES game the port has too: no row of the pages, for a reader that counts every place (a multiworld)
        public sealed class Chest { public int Index, Address = -1; public int[] Flags = Array.Empty<int>(); public Place Place; }
        public sealed class World
        {
            public string Name;
            public int PrMap = -1;
            public List<string> KeyItems = new List<string>();   // the key items that bring its vehicles
            public int OpenBit = -1;                         // the story bit set while it can be entered; -1: always
            public int[] Needs = Array.Empty<int>();         // the key items it takes to open it
            public string Then;                              // and what else ("beat the boss there"), or null
            public string Never;                             // why it stays shut in this seed, or null
        }
        // checks that take a turn each from the same key items: each item held is good for Each of them
        public sealed class Share { public int[] Slots, Items; public int Each; public string First, Next; }
        // somebody who tells where a reward is: Lines, the dialogue lines that say it (the first is its number, the same in
        // every seed); Keys, the game's own messages that do, where its scripts and people speak and not the event VM;
        // Text, what the seed has them say: ask Heard first
        public sealed class Hint { public int[] Lines; public string[] Keys; public string Who, Text; public Place Place; public int Id => Lines[0]; }
        // what WayTo answers: Missing names the key items, Shut the world that has to open first (or null)
        public sealed class Way { public Reach Reach; public List<string> Missing = new List<string>(); public World Shut; }

        public readonly List<KeyItem> KeyItems = new List<KeyItem>();
        public readonly List<Check> Checks = new List<Check>();
        public readonly List<World> Worlds = new List<World>();
        public readonly List<Chest> Chests = new List<Chest>();
        public readonly List<Share> Shares = new List<Share>();
        public readonly List<Hint> Hints = new List<Hint>();     // none: the seed gives no hints
        // where the event code hands out some other check's reward (a choice of key items, say): that takes no check
        public readonly HashSet<int> Copies = new HashSet<int>();
        public TrackRecord Record = new TrackRecord();
        public Func<int, bool> Bit = b => false;     // the story bits as they are now
        public Func<int, bool> Flag = f => false;    // the treasure flags
        public Func<int, bool> Holds = content => false;     // the party has the content, wherever it came from
        public Func<string, string, string> TextOf = (key, english) => english ?? "";    // a system-text key's words, else the English

        public static PortChecks Parse(string json)
        {
            var p = new PortChecks();
            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            foreach (var k in Arr(root, "key_items"))
            {
                var ki = new KeyItem { Id = Int(k, "id"), Key = Str(k, "key"), Text = Str(k, "text"), Content = Int(k, "content"), Bits = Ints(k, "bits") };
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
                    Needs = c.TryGetProperty("needs", out var n) && n.ValueKind == JsonValueKind.Array ? Ints(c, "needs") : null,
                    Worlds = Ints(c, "worlds"),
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
                var wd = new World { Name = Str(w, "name"), PrMap = Int(w, "pr_map"), OpenBit = Int(w, "open"), Needs = Ints(w, "needs"), Then = Str(w, "then"), Never = Str(w, "never") };
                foreach (var k in Arr(w, "key_items")) if (k.ValueKind == JsonValueKind.String) wd.KeyItems.Add(k.GetString());
                p.Worlds.Add(wd);
            }
            foreach (var x in Arr(root, "hints"))
                if (Ints(x, "lines") is { Length: > 0 } lines)
                    p.Hints.Add(new Hint
                    {
                        Lines = lines, Keys = Arr(x, "keys").Where(k => k.ValueKind == JsonValueKind.String).Select(k => k.GetString()).ToArray(),
                        Who = Str(x, "who"), Text = Str(x, "text"), Place = new Place { Key = Str(x, "place"), Text = Str(x, "place_text") },
                    });
            foreach (var x in Arr(root, "shares"))
                p.Shares.Add(new Share { Slots = Ints(x, "slots"), Items = Ints(x, "items"), Each = Int(x, "each"), First = Str(x, "first"), Next = Str(x, "next") });
            return p;
        }

        public Check BySlot(int slot) => Checks.FirstOrDefault(c => c.Slot == slot);

        // the event VM gave this slot's reward, by the command at this address: the check just taken, or null (a copy of
        // its reward, one taken before, or no check of this port's)
        public Check Give(int slot, int at) => !Copies.Contains(at) && Record.Taken.Add(slot) ? BySlot(slot) : null;

        // the event VM showed this line, or the game this message of its own: the hint just heard, or null (another line,
        // or a hint heard before)
        public Hint Hear(int line) => Hear(h => h.Lines.Contains(line));
        public Hint Hear(string key) => Hear(h => h.Keys.Contains(key));
        Hint Hear(Func<Hint, bool> told) => Hints.FirstOrDefault(told) is { } h && Record.Heard.Add(h.Id) ? h : null;
        public bool Heard(Hint h) => Record.Heard.Contains(h.Id);

        // Taken: the event VM gave it in this game (Record), or a story bit only its event writes says so (a game begun
        // before the record was kept). A whole record answers "not yet" too; without one, only the marks can.
        public bool? Taken(Check c)
        {
            if (Record.Taken.Contains(c.Slot)) return true;
            if (c.Marks.Any(m => Bit(m.Bit) == m.On) || c.Flags.Any(Flag)) return true;
            return Record.Whole || c.Marks.Length > 0 ? false : (bool?)null;
        }

        public bool Opened(Chest c) => c.Flags.Any(Flag);
        // the key item was got: its own story bit (it stays when the item is used up), or the party holds it
        public bool Has(KeyItem k) => k.Bits.Any(Bit) || Holds(k.Content);
        public bool IsOpen(World w) => w.OpenBit < 0 || Bit(w.OpenBit);
        public string NameOf(KeyItem k) => TextOf(k.Key, k.Text);

        IEnumerable<string> Lacking(IEnumerable<int> ids) => KeyItems.Where(k => ids.Contains(k.Id) && !Has(k)).Select(NameOf);

        // WayTo: Blocked while something is missing: a key item its place takes, a turn of a share, or every world it is in
        // is shut (then what opens the first of them is missing too). Open: a rule tells what it takes, and all of that is
        // there. Unknown: nothing is known to be missing, and no rule tells.
        public Way WayTo(Check c)
        {
            var way = new Way();
            var at = c.Worlds.Where(n => n >= 1 && n <= Worlds.Count).Select(n => Worlds[n - 1]).ToList();
            if (at.Count > 0 && !at.Any(IsOpen)) way.Shut = at[0];
            way.Missing.AddRange(Lacking((way.Shut?.Needs ?? Array.Empty<int>()).Concat(c.Needs ?? Array.Empty<int>())));
            foreach (var s in Shares.Where(s => s.Slots.Contains(c.Slot)))
            {
                int held = KeyItems.Count(k => s.Items.Contains(k.Id) && Has(k)), used = Checks.Count(o => s.Slots.Contains(o.Slot) && Taken(o) == true);
                if (held < s.Items.Length && used >= held * s.Each) way.Missing.Add(held == 0 ? s.First : s.Next);
            }
            way.Reach = way.Missing.Count > 0 || way.Shut != null ? Reach.Blocked : c.Needs == null ? Reach.Unknown : Reach.Open;
            return way;
        }

        // the way in a row's words: "in reach", "needs Tower Key", "World 2 is shut", "no rule"
        public static string WayText(Way w) => w.Reach switch
        {
            Reach.Open => "in reach",
            Reach.Unknown => "no rule",
            _ => w.Shut?.Never != null ? $"{w.Shut.Name} stays shut" : w.Missing.Count == 0 ? $"{w.Shut.Name} is shut" : "needs " + w.Missing[0] + (w.Missing.Count > 1 ? $" and {w.Missing.Count - 1} more" : ""),
        };

        // and in whole sentences, for the help line
        public string WayHelp(Check c, Way w)
        {
            var s = "";
            if (w.Shut?.Never != null) return $"{w.Shut.Name} stays shut: {w.Shut.Never}.";
            if (w.Shut != null) s = WorldHelp(w.Shut) + " ";
            var place = w.Shut == null ? w.Missing : w.Missing.Except(Lacking(w.Shut.Needs)).ToList();
            if (place.Count > 0) s += $"{(w.Shut == null ? "Missing" : "Missing there")}: {string.Join(", ", place)}. ";
            if (c.Needs == null)
                s += "The seed's rules don't say what this one takes" + (c.Worlds.Length == 0 || c.Worlds.Length >= Worlds.Count ? "." : $"; it is in World {string.Join(" or ", c.Worlds)}.");
            else if (w.Reach == Reach.Open)
                s += c.Needs.Length == 0 ? "It takes no key item." : $"You have what it takes: {string.Join(", ", KeyItems.Where(k => c.Needs.Contains(k.Id)).Select(NameOf))}.";
            return s.Trim();
        }

        // what opens a shut world, in a sentence
        public string WorldHelp(World w)
        {
            if (w.Never != null) return $"{w.Name} stays shut: {w.Never}.";
            var steps = new List<string>();
            if (Lacking(w.Needs).ToList() is { Count: > 0 } lacking) steps.Add("get " + string.Join(", ", lacking));
            if (w.Then != null) steps.Add(w.Then);
            return $"{w.Name} isn't open yet" + (steps.Count > 0 ? ": " + string.Join(", then ", steps) : "") + ".";
        }

        public bool MayShowReward(Check c) => Taken(c) == true;
        public string RewardText(Check c) => TextOf(c.Reward, c.RewardText);
        public string PlaceText(Check c) => TextOf(c.Place.Key, c.Place.Text);     // "": no place known

        // the Checks page: each place, and under it its checks by their neutral names: with the reward once it is taken, else
        // whether it can be reached ("?" before it: this save can't tell whether it was taken)
        public List<TrackRow> CheckRows() => ByPlace(Checks, c =>
        {
            var t = Taken(c);
            var way = t == true ? null : WayTo(c);
            return new TrackRow
            {
                Label = c.Name, Dim = t == true, Value = MayShowReward(c) ? RewardText(c) : (t == null ? "?, " : "") + WayText(way),
                Help = t == true ? "Taken." : (t == false ? "Not taken yet. "
                    : "This save is older than Track's record of the checks: it can't tell whether this one was taken. ") + WayHelp(c, way),
            };
        });

        // the In Reach page: the checks left that a rule says can be had now, by place, and how many the rules don't tell
        public List<TrackRow> ReachRows()
        {
            var left = Checks.Where(c => Taken(c) != true).ToList();
            var rows = ByPlace(left.Where(c => WayTo(c).Reach == Reach.Open), c =>
                new TrackRow { Label = c.Name, Value = Taken(c) == null ? "?" : "", Help = WayHelp(c, WayTo(c)) });
            if (rows.Count == 0) rows.Add(new TrackRow { Label = "Nothing the seed's rules know of" });
            int untold = left.Count(c => WayTo(c).Reach == Reach.Unknown);
            if (untold > 0)
                rows.Add(new TrackRow { Label = $"And {untold} the rules don't tell", Help = "The seed's rules don't say what these take: Checks lists them as \"no rule\"." });
            return rows;
        }

        // the Hints page: the hints heard, each under who told it and where, and how many there are to hear
        public List<TrackRow> HintRows()
        {
            var heard = Hints.Where(Heard).ToList();
            var rows = new List<TrackRow>
            {
                new TrackRow
                {
                    Label = "Hints heard", Value = $"{heard.Count} / {Hints.Count}",
                    Help = "Some people tell where a reward is. Each hint is kept here once you have heard it." +
                           (Record.Whole ? "" : " This save is older than Track's record of them: those heard before are missing until you hear them again."),
                },
            };
            foreach (var h in heard.OrderBy(h => TextOf(h.Place.Key, h.Place.Text)))
            {
                rows.Add(new TrackRow { Label = $"{TextOf(h.Place.Key, h.Place.Text)}: {h.Who}", Header = true });
                rows.Add(new TrackRow { Label = h.Text, Help = $"{h.Who}, {TextOf(h.Place.Key, h.Place.Text)}." });
            }
            return rows;
        }

        List<TrackRow> ByPlace(IEnumerable<Check> checks, Func<Check, TrackRow> row)
        {
            var rows = new List<TrackRow>();
            foreach (var g in checks.GroupBy(PlaceText).OrderBy(g => g.Key == "").ThenBy(g => g.Key))
            {
                rows.Add(new TrackRow { Label = g.Key == "" ? "Elsewhere" : g.Key, Header = true });
                rows.AddRange(g.Select(row));
            }
            return rows;
        }

        static IEnumerable<JsonElement> Arr(JsonElement e, string name) =>
            e.TryGetProperty(name, out var a) && a.ValueKind == JsonValueKind.Array ? a.EnumerateArray() : Enumerable.Empty<JsonElement>();
        static string Str(JsonElement e, string name) =>
            e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
        static int[] Ints(JsonElement e, string name) =>
            Arr(e, name).Where(x => x.ValueKind == JsonValueKind.Number).Select(x => x.GetInt32()).ToArray();
        static int Int(JsonElement e, string name) =>
            e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : -1;
    }

    // What Track remembers of one game, kept beside each of its saves (PortTrack's sidecar): the reward slots the event VM
    // gave, and the hints it showed (Hint.Id). Whole: from New Game on (a save made before the record was kept isn't).
    public sealed class TrackRecord
    {
        public readonly SortedSet<int> Taken = new SortedSet<int>(), Heard = new SortedSet<int>();
        public bool Whole;

        // text, one "word values" a line, so a later kit can add words and an older one passes over them
        public string Serialize()
        {
            var sb = new StringBuilder("track 1\n");
            sb.Append("whole ").Append(Whole ? 1 : 0).Append('\n');
            sb.Append("taken ").Append(string.Join(" ", Taken)).Append('\n');
            sb.Append("heard ").Append(string.Join(" ", Heard)).Append('\n');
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
                else if (w[0] == "taken" || w[0] == "heard")
                    foreach (var x in w.Skip(1)) if (int.TryParse(x, out int n)) (w[0] == "taken" ? r.Taken : r.Heard).Add(n);
            }
            return r;
        }
    }
}
