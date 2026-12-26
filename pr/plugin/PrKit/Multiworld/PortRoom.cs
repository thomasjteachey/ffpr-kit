using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.Json;
using PrKit.Events;

namespace PrKit.Multiworld
{
    // A port's seed for one slot of a room, as its generator leaves it beside the port ("room.json", beside track.json): the
    // room's locations as places of the SNES game, and each item of the world as the port's own commands (Events/PortGift).
    // Game-free: the story bits and treasure flags are asked of the port's checks (PortChecks) and Bit.
    //  Taken   the place's reward was taken in this save: its check, its chest, or a story bit of its own ("bit": a place
    //          that gives nothing by itself, which the seed's game sends for and gives by the plugin)
    //  Closed  the place can't be reached any more ("gone": a story bit) and wasn't taken. What it held is sent all the
    //          same, or whoever waits for it would wait for ever; an item of this game's own is given by the plugin
    public sealed class PortRoom
    {
        public const string File = "room.json";

        public sealed class Place
        {
            public string Key;                 // the room's number for the location, as text
            public long Location, Item;
            public int Address = -1, Bit = -1, Gone = -1;
            public string Line = "", Name;     // what it holds, as its line says; what to call the place
            public bool Own, ByPlugin;         // this slot's own item; one the place doesn't give by itself
            internal readonly List<PortChecks.Check> Checks = new List<PortChecks.Check>();
            internal readonly List<PortChecks.Chest> Chests = new List<PortChecks.Chest>();
            public bool Known => Bit >= 0 || Checks.Count + Chests.Count > 0;    // something tells when it is taken
        }
        public sealed class Thing { public long Id; public string Name, Kind; public JsonElement Gift; }

        public string Game, Seed, Slot, Goal;
        public int Player;
        public readonly List<int> Pianos = new List<int>();        // the story bits of a goal that is a set of them
        public readonly Dictionary<string, Place> Places = new Dictionary<string, Place>();
        public readonly Dictionary<long, Thing> Items = new Dictionary<long, Thing>();
        public readonly Dictionary<int, string> ClosedBy = new Dictionary<int, string>();     // a "gone" bit: what closed
        public Func<int, bool> Bit = b => false;
        PortChecks track = new PortChecks();

        public static PortRoom Parse(string json, PortChecks track)
        {
            using var doc = JsonDocument.Parse(json);
            var r = doc.RootElement;
            var room = new PortRoom
            {
                Game = Text(r, "game"), Seed = Text(r, "seed"), Slot = Text(r, "slot"), Goal = Text(r, "goal"), Player = Number(r, "player"), track = track,
            };
            if (r.TryGetProperty("pianos", out var pianos)) room.Pianos.AddRange(pianos.EnumerateArray().Select(b => b.GetInt32()));
            if (r.TryGetProperty("closed", out var closed))
                foreach (var c in closed.EnumerateObject()) room.ClosedBy[int.Parse(c.Name)] = c.Value.GetString();
            foreach (var l in r.GetProperty("locations").EnumerateObject())
                room.Places[l.Name] = new Place
                {
                    Key = l.Name, Location = long.Parse(l.Name), Address = Number(l.Value, "address"), Bit = Number(l.Value, "bit"), Gone = Number(l.Value, "gone"),
                    Item = l.Value.TryGetProperty("item", out var i) ? i.GetInt64() : -1, Line = Text(l.Value, "line") ?? "", Name = Text(l.Value, "name"),
                    Own = Is(l.Value, "own"), ByPlugin = Is(l.Value, "by_plugin"),
                };
            foreach (var i in r.GetProperty("items").EnumerateObject())
                room.Items[long.Parse(i.Name)] = new Thing { Id = long.Parse(i.Name), Name = Text(i.Value, "name"), Kind = Text(i.Value, "kind"), Gift = i.Value.Clone() };
            // the port's checks and chests by the address of their reward; "also": an address that is another's place too
            var at = room.Places.Values.Where(p => p.Address >= 0).ToDictionary(p => Rom(p.Address));
            if (r.TryGetProperty("also", out var also))
                foreach (var a in also.EnumerateObject())
                    if (at.TryGetValue(Rom(a.Value.GetInt32()), out var same)) at[Rom(int.Parse(a.Name))] = same;
            foreach (var c in track.Checks) if (c.Address >= 0 && at.TryGetValue(Rom(c.Address), out var p)) p.Checks.Add(c);
            foreach (var c in track.Chests) if (c.Address >= 0 && at.TryGetValue(Rom(c.Address), out var p)) p.Chests.Add(c);
            return room;
        }

        static int Rom(int address) => address & 0x3FFFFF;

        public bool Taken(Place p) =>
            p.Bit >= 0 && Bit(p.Bit) || p.Checks.Any(c => track.Taken(c) == true) || p.Chests.Any(track.Opened);

        public bool Closed(Place p) => p.Gone >= 0 && Bit(p.Gone) && !Taken(p);

        // this slot's own item that no place gives by itself: one of a place that has none (once taken), or one left behind
        public bool PluginGives(Place p) => p.Own && (p.ByPlugin && Taken(p) || Closed(p));

        public bool PianosDone => Pianos.Count > 0 && Pianos.All(b => Bit(b));

        static string Text(JsonElement e, string name) => e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
        static int Number(JsonElement e, string name) => e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : -1;
        static bool Is(JsonElement e, string name) => e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.True;
    }

    // What one game remembers of its room, kept beside each of its saves: how many of the server's items it was given, and
    // the places whose own item the plugin gave (PortRoom.PluginGives). A record of another room counts for nothing.
    public sealed class RoomRecord
    {
        public string Room = "";
        public int Applied;
        public readonly SortedSet<string> Given = new SortedSet<string>(StringComparer.Ordinal);

        public string Serialize()
        {
            var sb = new StringBuilder("room 1\n");
            sb.Append("of ").Append(Room).Append('\n');
            sb.Append("applied ").Append(Applied).Append('\n');
            sb.Append("given ").Append(string.Join(" ", Given)).Append('\n');
            return sb.ToString();
        }

        public static RoomRecord Parse(string text)
        {
            var r = new RoomRecord();
            var lines = (text ?? "").Replace("\r", "").Split('\n');
            if (lines[0] != "room 1") return r;
            foreach (var line in lines.Skip(1))
            {
                int cut = line.IndexOf(' ');
                if (cut < 0) continue;
                string word = line.Substring(0, cut), rest = line.Substring(cut + 1);
                if (word == "of") r.Room = rest;
                else if (word == "applied" && int.TryParse(rest, out int n) && n >= 0) r.Applied = n;
                else if (word == "given") r.Given.UnionWith(rest.Split(' ', StringSplitOptions.RemoveEmptyEntries));
            }
            return r;
        }

        // this record if it is of that room, else a new one of it
        public RoomRecord For(string room) => Room == room ? this : new RoomRecord { Room = room };
    }
}
