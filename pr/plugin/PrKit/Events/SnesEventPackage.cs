using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace PrKit.Events
{
    // What one VM run needs besides the dialect (tools/event_vm_data.py "package"): the event code, the dialogue
    // (the SNES text and the PR's own key where it has one), choice counts, and id maps from the SNES's numbers to
    // the PR's (items, packs -> PR monster parties, songs, sounds, characters, maps and their NPCs -> PR entities).
    // A mod's package carries the mod's own bytes, as its AI data does; players never need a ROM.
    public sealed class SnesEventPackage
    {
        public sealed class Line { public string Text, Key; public string[] Keys; public int Choices; public string[] ChoiceKeys; }
        // where a New Game of the port starts (package "start"; PortStart): the event it runs first, on the SNES map it
        // stands on, and the PR map and arrival point the game starts on (the port's initialize_data rows say the same)
        public sealed class StartInfo { public int Event, SnesMap = -1, Map = -1, Point = -1, Warp = -1; }
        public StartInfo Start;
        // the story bits a new game starts with (package "init_bits": the game's own initial switch table as the mod
        // left it, e.g. NPC switches): bit InitFirst + i is bit i of InitBits
        public int InitFirst = -1;
        public byte[] InitBits;
        // PR scenario flags the remaster's own scripts check for scenes the VM plays (package "native_flags", the game's
        // rows of data/snes_native_flags.json): (segment, flag index) -> SNES event bit; NativeStoryFlags reads them
        public readonly Dictionary<(int Segment, int Index), int> NativeFlags = new Dictionary<(int, int), int>();
        // the rows whose scene the mod cut (a row's fourth column, 1: the mod's version of the scene's SNES event plays
        // none): NativeStoryFlags reads these flags as set from the start, so the remaster's own scene stays cut too
        public readonly HashSet<(int Segment, int Index)> NativeCut = new HashSet<(int, int)>();
        // items whose use from the field item menu runs a trigger (package "item_events"; ItemEvents): by the PR content
        // the port made for the item, the VM entry, the SNES maps where the item is refused and whether it stays owned
        public sealed class ItemEvent { public int Content, Entry = -1, SnesItem = -1; public bool Keep; public readonly HashSet<int> Deny = new HashSet<int>(); }
        public readonly Dictionary<int, ItemEvent> ItemEvents = new Dictionary<int, ItemEvent>();
        // NPC objects the port added to a host room (package "added", by PR map): a map no PR room stands for borrows
        // another's room; its NPCs show only while that room stands for their SNES map and their show bit is set
        public sealed class AddedNpc { public int SnesMap, Npc, ShowBit, Entity; }
        public readonly Dictionary<int, List<AddedNpc>> Added = new Dictionary<int, List<AddedNpc>>();
        public bool IsAdded(int prMap, int entity) => Added.TryGetValue(prMap, out var l) && l.Exists(a => a.Entity == entity);
        // one PR room an SNES map is drawn as: PR cell = SNES cell + (Dx, Dy); Entities: SNES object -> PR entity
        public sealed class PrRoom
        {
            public int Id = -1, Dx, Dy; public string Name; public readonly Dictionary<int, int> Entities = new Dictionary<int, int>();
            // another place's lookalike or the other world's copy of this SNES map (snes_maps' match): the room's own map wins
            public bool Copy;
            // the PR objects that stand for the SNES map's tile and NPC triggers in this room
            public readonly List<Trigger> Triggers = new List<Trigger>();
            // the PR objects (entity ids) whose own script must not run here: the SNES map has nothing on their cell
            public readonly HashSet<int> Cut = new HashSet<int>();
            // the PR's people (entity ids) who stand for an NPC the mod took off the SNES map: not here (SnesEventRouter.Settle)
            public readonly HashSet<int> Gone = new HashSet<int>();
            // the PR objects whose SNES event changes the map's tiles (a wall opens, a switch turns), which the PR's room
            // shows with a script of its own: entity id -> the script, and the events that make the change
            public readonly Dictionary<int, (string Script, HashSet<int> Events)> Shows = new Dictionary<int, (string, HashSet<int>)>();
            // a room that holds several parts of the SNES map moved apart: the SNES cells each takes (inclusive) and its offset
            public readonly List<(int Dx, int Dy, int X0, int Y0, int X1, int Y1)> Parts = new List<(int, int, int, int, int, int)>();
            // the PR cell of an SNES cell of the map
            public (int X, int Y) Cell(int x, int y)
            {
                foreach (var p in Parts)
                    if (x >= p.X0 && x <= p.X1 && y >= p.Y0 && y <= p.Y1) return (x + p.Dx, y + p.Dy);
                return (x + Dx, y + Dy);
            }
            // the SNES cell of a PR cell (Cell backwards)
            public (int X, int Y) SnesCell(int x, int y)
            {
                foreach (var p in Parts)
                {
                    int sx = x - p.Dx, sy = y - p.Dy;
                    if (sx >= p.X0 && sx <= p.X1 && sy >= p.Y0 && sy <= p.Y1 && Cell(sx, sy) == (x, y)) return (sx, sy);
                }
                return (x - Dx, y - Dy);
            }
            // the SNES map's step triggers no PR object stands for, or only one that can be missing (the room's
            // "steps"): SNES cell -> its entry. The router starts one when the party steps on the cell
            // (SnesEventRouter.Stepped)
            public readonly Dictionary<(int X, int Y), int> Steps = new Dictionary<(int, int), int>();
        }
        // kind "tile" or "npc", the SNES cell, its event, and the PR object (its id, object_id and entity_id properties).
        // A trigger row's eighth column: what the remaster's object is to the SNES trigger it is tied to.
        //   Plain    the object is the trigger: its action starts the entry
        //   Pass     a door on a step trigger's cell: it gives way to the entry's event and opens when the case list
        //            runs none (the SNES checks a cell's event before its exit)
        //   Gated    a scene actor's stand-in for an SNES NPC: the entry while that NPC's own switch is set, the
        //            remaster's own action otherwise
        //   StandIn  a scripted object in an SNES NPC's place: the entry while that NPC's switch is set, nothing once
        //            it is off (the object's own script never runs)
        //   Beside   next to a step trigger's cell: it shows the entry's change of the room. An action on it starts the
        //            entry, and so does the cell itself (the room's Steps)
        public enum TriggerRole { Plain = 0, Pass = 1, Gated = 2, StandIn = 3, Beside = 4 }
        public sealed class Trigger
        {
            public string Kind; public int X, Y, Event, ObjectId = -1, PropObjectId = -1, EntityId = -1;
            public TriggerRole Role;
            public bool Pass => Role == TriggerRole.Pass;
            public bool Gated => Role == TriggerRole.Gated;
            public bool StandIn => Role == TriggerRole.StandIn;
        }
        public sealed class Npc { public int Index, X, Y, Event, ShowBit; }
        // an SNES map: its first PR room (PrMap, PrName, Entities: phase 1's form), all its PR rooms, and its own
        // triggers from the ROM's tables (entrance event, tile events, NPC talk events)
        public sealed class Room
        {
            public int PrMap = -1; public string PrName; public readonly Dictionary<int, int> Entities = new Dictionary<int, int>();
            public int Entrance = -1;
            public int Song = -1;       // the SNES song the map starts when it loads ("song"); -1: the PR's own business
            public readonly List<PrRoom> PrRooms = new List<PrRoom>();
            public readonly Dictionary<(int X, int Y), int> Tiles = new Dictionary<(int, int), int>();
            public readonly List<Npc> Npcs = new List<Npc>();
        }
        // A trigger that names a case list instead of an event (a game whose trigger and NPC tables point at short lists:
        // each case is event bits that must all hold, then the event id to run; the first case that holds runs, id 0 =
        // nothing). NpcList: the talking NPC's own texts, which its events' NPC-line commands index (SnesEventArg.NpcList).
        public sealed class Entry
        {
            public readonly List<((int Bit, bool Set)[] Conds, int Event)> Cases = new List<((int, bool)[], int)>();
            // each case's state compares (beside its bits; empty for most): game state the VM doesn't keep, which the
            // host reads (ISnesEventQuantities: gil, the vehicle ridden ...); a compare the host can't read is unmet
            public readonly List<Compare[]> Compares = new List<Compare[]>();
            // an entry's writes per case ("sets"): the bits the first holding case sets or clears (a bit-case entry's whole
            // effect, or a trigger's whose own code writes them before its event)
            public readonly List<(int Bit, bool Set)[]> Sets = new List<(int, bool)[]>();
            public int[] NpcList = Array.Empty<int>();
        }
        // a quantity the host reads, an operator ("==": any of the values, ">=", "<": the first) and the values
        public sealed class Compare
        {
            public string Quantity = "";
            public string Op = "==";
            public int[] Values = Array.Empty<int>();
            public bool Holds(int v)
            {
                if (Values.Length == 0) return false;
                switch (Op)
                {
                    case ">=": return v >= Values[0];
                    case "<": return v < Values[0];
                    default: return Array.IndexOf(Values, v) >= 0;
                }
            }
            public override string ToString() => $"{Quantity} {Op} {string.Join("|", Values)}";
        }
        public readonly Dictionary<int, Entry> Entries = new Dictionary<int, Entry>();   // entry address -> its cases
        public readonly Dictionary<int, int> Events = new Dictionary<int, int>();         // event id -> its address

        // the PR's own ops for one command the host has no primitive of its own for (the porter's translation)
        // a command's PR ops, and the VM bits it sets or clears too ("bits": [[bit, 1|0], ...]: a mod command whose
        // effect is story flags the VM's own conditions read, beside what the PR shows)
        public sealed class Ops
        {
            // the command does all this only while these story bits are so ("when": [[bit, 1|0], ...]): a mod's command
            // behind a test of its own
            public List<(int Bit, bool Set)> When = new List<(int, bool)>();
            public Offer Offer;        // "offer": the VM's offer command
            // "name": the VM's name_check command, by its first use in an event and its second: a character's name is kept
            // aside, then (the player named them in between) compared with Text; the same: Bits are written. The name
            // kept aside comes back.
            public (int Character, string Text)? Name;
            // "ends": the last of these ops start a script of the remaster's own that takes over (its credits): the event ends
            // with them, and nothing of the SNES's after them runs
            public bool Ends;
            public int AfterWarp = -1; // run the PR instructions after this warp if the VM executes both commands
            public int[] StartingJobs = Array.Empty<int>();
            // fade the playing BGM, or the sounds, to this volume (0-1; sounds at 0 stop) over these seconds ("bgm_fade",
            // "se_fade": a sound-driver command)
            public (float Volume, float Seconds)? BgmFade, SeFade;
            public List<PrScriptBuilder.Op> Main = new List<PrScriptBuilder.Op>();
            public List<(string Label, List<PrScriptBuilder.Op> Ops)> Blocks = new List<(string, List<PrScriptBuilder.Op>)>();
            public List<(int Bit, bool On)> Bits = new List<(int, bool)>();
        }

        // A yes/no line with a price (an inn's): "no" ends the event; "yes" with too little gil says Poor and ends it;
        // else Paid is said, the price paid (not when Free: the event charges it itself) and the event goes on
        public sealed class Offer { public int Price, Ask = -1, Paid = -1, Poor = -1; public bool Free; }

        // On these SNES maps a step trigger answers only while the party rides one of these transportations (0: on foot);
        // a cell may take more ("step_riding": {"maps", "riding", "cells": [[map, x, y, [transportation, ...]]]})
        readonly HashSet<int> ridingMaps = new HashSet<int>(), riding = new HashSet<int>();
        readonly Dictionary<(int Map, int X, int Y), HashSet<int>> ridingCells = new Dictionary<(int, int, int), HashSet<int>>();
        public bool HasRidingRule(int snesMap) => ridingMaps.Contains(snesMap);
        public bool Answers(int snesMap, int x, int y, int transportation) =>
            !ridingMaps.Contains(snesMap) || riding.Contains(transportation)
            || ridingCells.TryGetValue((snesMap, x, y), out var more) && more.Contains(transportation);

        // An event battle: the SNES formation and its PR monster party (-1: none); a group's second formation, fought
        // Odds times in 256 (0: the group has one)
        public sealed class Pack
        {
            public int Formation, Party = -1, RareParty = -1, Odds;
            public int Choose(Random rng) => Odds > 0 && RareParty > 0 && rng.Next(256) < Odds ? RareParty : Party;
        }

        public string Name = "", Game = "";
        public string Dialect = "";   // the dialect's file beside the package (a port's: event_dialect.json; SnesEventHost)
        public int CodeBase;
        public byte[] Code = Array.Empty<byte>();
        public readonly Dictionary<int, Line> Dialog = new Dictionary<int, Line>();
        public readonly Dictionary<int, int> Items = new Dictionary<int, int>(), Songs = new Dictionary<int, int>(),
            Sounds = new Dictionary<int, int>(), Ambience = new Dictionary<int, int>(), Characters = new Dictionary<int, int>();
        public readonly Dictionary<int, Pack> Packs = new Dictionary<int, Pack>();
        public readonly Dictionary<int, Room> Maps = new Dictionary<int, Room>();
        public readonly HashSet<int> Owned = new HashSet<int>();                 // SNES maps whose triggers the VM runs
        public readonly Dictionary<int, Ops> PrOps = new Dictionary<int, Ops>(); // command address -> PR ops
        // "ride_off": the transportation the party rides as an event warps it -> the PR ops that take it off first
        public readonly Dictionary<int, Ops> RideOff = new Dictionary<int, Ops>();
        // command address -> a bit-case entry (bit_cases): a mod's own command whose whole effect is "by these
        // conditions, set or clear these bits" (the VM runs the entry's first holding case's sets, then goes on)
        public readonly Dictionary<int, int> BitCases = new Dictionary<int, int>();
        public readonly Dictionary<(int Addr, int PrRoom), Ops> PrOpsRoom = new Dictionary<(int, int), Ops>();   // a room's own
        public readonly Dictionary<int, (int PrMap, int Point, int SnesMap)> Warps = new Dictionary<int, (int, int, int)>();
        // warps back to the parent map (their addresses) land by the SNES map the event runs in: that map's parent arrival
        public readonly HashSet<int> ParentWarps = new HashSet<int>();
        public readonly Dictionary<int, (int PrMap, int Point, int SnesMap)> Parents = new Dictionary<int, (int, int, int)>();

        // world map (SNES) -> its arrival points: the SNES cell each stands on, its PR map and point (WorldReturn)
        public readonly Dictionary<int, List<(int X, int Y, int PrMap, int Point)>> WorldArrivals = new Dictionary<int, List<(int, int, int, int)>>();

        // cells: how far from the spot it left an arrival point can be (further off, water or mountains can lie between)
        const int ArrivalReach = 8;

        // the arrival point for a party back at a world map's cell: the nearest to the tile below it (a door's own way
        // out), null with none in reach
        public (int PrMap, int Point)? WorldArrival(int snesMap, int x, int y)
        {
            if (!WorldArrivals.TryGetValue(snesMap, out var all) || all.Count == 0) return null;
            int Off((int X, int Y, int PrMap, int Point) p) => Math.Abs(p.X - x) + Math.Abs(p.Y - (y + 1));
            var at = all.OrderBy(Off).First();
            return Off(at) <= ArrivalReach ? (at.PrMap, at.Point) : null;
        }

        public bool TryWarp(int addr, int snesMap, out (int PrMap, int Point, int SnesMap) w)
        {
            if (ParentWarps.Contains(addr)) return Parents.TryGetValue(snesMap, out w);
            return Warps.TryGetValue(addr, out w);
        }
        // SNES map -> its ways out: the ROM's exits (cell, the SNES map each leads to) and the step triggers whose events
        // can warp (cell, To -1, the trigger's entry); Lands: event -> the SNES maps its warps lead to
        public readonly Dictionary<int, List<(int X, int Y, int To, int Entry)>> Exits = new Dictionary<int, List<(int, int, int, int)>>();
        public readonly Dictionary<int, int[]> Lands = new Dictionary<int, int[]>();
        // cells: how far from an SNES door the remaster put its own
        const int DoorReach = 1;

        // Which of the SNES maps `among` the party can have walked into from SNES map `from`, last seen on its cell `at`:
        // the one the SNES door there leads to. A cell's trigger comes before its exit, as on the SNES: its case list
        // answers from the state as it is (eventOf: the event an entry would run, 0 for none), which is how the SNES
        // picks a place's story copy. Without a door there (a scene's warp; the cell unknown), every map a way out of
        // `from` leads to, and `from` itself (a room the remaster cut from the same map). Empty: none of them.
        public HashSet<int> LeadsTo(int from, (int X, int Y)? at, ICollection<int> among, Func<int, int> eventOf)
        {
            var any = new HashSet<int>();
            if (among.Contains(from)) any.Add(from);
            if (!Exits.TryGetValue(from, out var ways)) return any;
            int[] To((int X, int Y, int To, int Entry) w, bool now)
            {
                if (w.To >= 0) return new[] { w.To };
                if (!Entries.TryGetValue(w.Entry, out var en)) return Array.Empty<int>();
                var events = now ? new[] { eventOf(w.Entry) } : en.Cases.Select(c => c.Event);
                return events.SelectMany(e => Lands.TryGetValue(e, out var to) ? to : Array.Empty<int>()).ToArray();
            }
            if (at is { } c)
                foreach (var spot in ways.Where(w => Math.Abs(w.X - c.X) <= DoorReach && Math.Abs(w.Y - c.Y) <= DoorReach)
                                         .GroupBy(w => (w.X, w.Y)).OrderBy(g => Math.Abs(g.Key.X - c.X) + Math.Abs(g.Key.Y - c.Y)))
                    foreach (var w in spot.OrderBy(w => w.To >= 0))
                    {
                        var here = To(w, true).Where(among.Contains).ToHashSet();
                        if (here.Count > 0) return here;
                    }
            foreach (var w in ways) any.UnionWith(To(w, false).Where(among.Contains));
            return any;
        }

        // every SNES map drawn as this PR room
        public IEnumerable<(int SnesMap, Room Room, PrRoom Pr)> Candidates(int prMap)
        {
            foreach (var kv in Maps)
                foreach (var r in kv.Value.PrRooms)
                    if (r.Id == prMap) yield return (kv.Key, kv.Value, r);
        }

        // how likely a candidate is the room, by its tables alone: the SNES map a warp named (0), an owned map whose own
        // room this is (1), an owned lookalike or the other world's copy (2), any (3)
        public int Rank((int SnesMap, Room Room, PrRoom Pr) c, int prefer = -1)
        {
            bool owned = Owned.Contains(c.SnesMap);
            return c.SnesMap == prefer ? 0 : owned && !c.Pr.Copy ? 1 : owned ? 2 : 3;
        }

        // the SNES map a PR room stands for, by the tables alone (the router also reads the field: SnesEventRouter.Choose).
        // Several SNES maps can share one PR room (story copies, lookalikes, the other world's twin): the best Rank
        public (int SnesMap, Room Room, PrRoom Pr)? ByPrMap(int prMap, int prefer = -1)
        {
            (int, Room, PrRoom)? best = null;
            int bestRank = int.MaxValue;
            foreach (var c in Candidates(prMap))
            {
                int rank = Rank(c, prefer);
                if (rank < bestRank) { best = c; bestRank = rank; }
            }
            return best;
        }

        // the byte at an event address, or -1 past the code
        public int Byte(int addr)
        {
            int i = addr - CodeBase;
            return i >= 0 && i < Code.Length ? Code[i] : -1;
        }

        public static SnesEventPackage Load(string path)
        {
            using var doc = JsonDocument.Parse(File.ReadAllBytes(path));
            return Parse(doc.RootElement);
        }

        static void Ints(JsonElement o, string key, Dictionary<int, int> into)
        {
            if (o.TryGetProperty(key, out var m) && m.ValueKind == JsonValueKind.Object)
                foreach (var p in m.EnumerateObject())
                    if (p.Value.ValueKind == JsonValueKind.Number) into[int.Parse(p.Name)] = p.Value.GetInt32();
        }

        public static SnesEventPackage Parse(JsonElement e)
        {
            var p = new SnesEventPackage
            {
                Name = e.TryGetProperty("name", out var n) ? n.GetString() ?? "" : "",
                Game = e.TryGetProperty("game", out var g) ? g.GetString() ?? "" : "",
                Dialect = e.TryGetProperty("dialect", out var dn) && dn.ValueKind == JsonValueKind.String ? dn.GetString() ?? "" : "",
                CodeBase = e.TryGetProperty("code_base", out var cb) ? cb.GetInt32() : 0,
                Code = Convert.FromBase64String(e.GetProperty("code").GetString() ?? ""),
            };
            if (e.TryGetProperty("dialog", out var dl))
                foreach (var x in dl.EnumerateObject())
                {
                    var v = x.Value;
                    var line = new Line
                    {
                        // a port may write its own lines in the message files' form (line breaks as a literal \n, which
                        // the game's loader turns into line breaks); the VM sets them straight into the game's text
                        Text = v.TryGetProperty("text", out var t) ? t.GetString()?.Replace("\\n", "\n") : null,
                        Key = v.TryGetProperty("key", out var k) ? k.GetString() : null,
                        Choices = v.TryGetProperty("choices", out var c) ? c.GetInt32() : 0,
                    };
                    if (v.TryGetProperty("keys", out var ks))
                    {
                        var l = new List<string>();
                        foreach (var s in ks.EnumerateArray()) l.Add(s.GetString());
                        line.Keys = l.ToArray();
                    }
                    if (v.TryGetProperty("choice_keys", out var ck))
                    {
                        var l = new List<string>();
                        foreach (var s in ck.EnumerateArray()) l.Add(s.GetString());
                        line.ChoiceKeys = l.ToArray();
                    }
                    p.Dialog[int.Parse(x.Name)] = line;
                }
            Ints(e, "items", p.Items);
            Ints(e, "songs", p.Songs);
            Ints(e, "ambience", p.Ambience);      // a song that is a place's sound: the PR SE its ambient channel plays
            Ints(e, "sounds", p.Sounds);
            Ints(e, "characters", p.Characters);
            if (e.TryGetProperty("packs", out var pk))
                foreach (var x in pk.EnumerateObject())
                {
                    int Num(JsonElement of, string key, int none) =>
                        of.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : none;
                    var pack = new Pack { Formation = x.Value.GetProperty("formation").GetInt32(), Party = Num(x.Value, "party", -1) };
                    if (x.Value.TryGetProperty("rare", out var rare)) { pack.RareParty = Num(rare, "party", -1); pack.Odds = Num(rare, "odds", 0); }
                    p.Packs[int.Parse(x.Name)] = pack;
                }
            if (e.TryGetProperty("maps", out var mp))
                foreach (var x in mp.EnumerateObject())
                {
                    var room = new Room();
                    if (x.Value.TryGetProperty("pr", out var pr) && pr.ValueKind == JsonValueKind.Object)
                    {
                        if (pr.TryGetProperty("id", out var id) && id.ValueKind == JsonValueKind.Number) room.PrMap = id.GetInt32();
                        if (pr.TryGetProperty("name", out var nm)) room.PrName = nm.GetString();
                    }
                    if (x.Value.TryGetProperty("entities", out var ents))
                        foreach (var en in ents.EnumerateObject()) room.Entities[Convert.ToInt32(en.Name, 16)] = en.Value.GetInt32();
                    if (x.Value.TryGetProperty("entrance", out var ent) && ent.ValueKind == JsonValueKind.Number) room.Entrance = ent.GetInt32();
                    if (x.Value.TryGetProperty("song", out var song) && song.ValueKind == JsonValueKind.Number) room.Song = song.GetInt32();
                    if (x.Value.TryGetProperty("tiles", out var tl))
                        foreach (var t in tl.EnumerateArray()) room.Tiles[(t[0].GetInt32(), t[1].GetInt32())] = t[2].GetInt32();
                    if (x.Value.TryGetProperty("npcs", out var np))
                        foreach (var t in np.EnumerateArray())
                            room.Npcs.Add(new Npc { Index = t[0].GetInt32(), X = t[1].GetInt32(), Y = t[2].GetInt32(), Event = t[3].GetInt32(), ShowBit = t[4].GetInt32() });
                    if (x.Value.TryGetProperty("rooms", out var rs))
                        foreach (var r in rs.EnumerateArray())
                        {
                            var pr2 = new PrRoom
                            {
                                Id = r.TryGetProperty("id", out var rid) && rid.ValueKind == JsonValueKind.Number ? rid.GetInt32() : -1,
                                Name = r.TryGetProperty("name", out var rn) ? rn.GetString() : null,
                                Dx = r.GetProperty("dx").GetInt32(), Dy = r.GetProperty("dy").GetInt32(),
                                Copy = r.TryGetProperty("copy", out var rc) && rc.ValueKind == JsonValueKind.True,
                            };
                            if (r.TryGetProperty("entities", out var re))
                                foreach (var en in re.EnumerateObject()) pr2.Entities[Convert.ToInt32(en.Name, 16)] = en.Value.GetInt32();
                            if (r.TryGetProperty("triggers", out var tr))
                                foreach (var t in tr.EnumerateArray())
                                    pr2.Triggers.Add(new Trigger
                                    {
                                        Kind = t[0].GetString(), X = t[1].GetInt32(), Y = t[2].GetInt32(), Event = t[3].GetInt32(),
                                        ObjectId = t[4].GetInt32(), PropObjectId = t[5].GetInt32(), EntityId = t[6].GetInt32(),
                                        Role = t.GetArrayLength() > 7 && t[7].ValueKind == JsonValueKind.Number && Enum.IsDefined(typeof(TriggerRole), t[7].GetInt32())
                                            ? (TriggerRole)t[7].GetInt32() : TriggerRole.Plain,
                                    });
                            if (r.TryGetProperty("cut", out var cu))
                                foreach (var v in cu.EnumerateArray()) pr2.Cut.Add(v.GetInt32());
                            if (r.TryGetProperty("gone", out var gn))
                                foreach (var v in gn.EnumerateArray()) pr2.Gone.Add(v.GetInt32());
                            if (r.TryGetProperty("shows", out var sh))
                                foreach (var v in sh.EnumerateObject())
                                    pr2.Shows[int.Parse(v.Name)] = (v.Value[0].GetString(), v.Value[1].EnumerateArray().Select(n => n.GetInt32()).ToHashSet());
                            if (r.TryGetProperty("parts", out var pts))
                                foreach (var t in pts.EnumerateArray())
                                    pr2.Parts.Add((t[0].GetInt32(), t[1].GetInt32(), t[2].GetInt32(), t[3].GetInt32(), t[4].GetInt32(), t[5].GetInt32()));
                            if (r.TryGetProperty("steps", out var stepRows))
                                foreach (var t in stepRows.EnumerateArray())
                                    pr2.Steps[(t[0].GetInt32(), t[1].GetInt32())] = t[2].GetInt32();
                            room.PrRooms.Add(pr2);
                        }
                    p.Maps[int.Parse(x.Name)] = room;
                }
            if (e.TryGetProperty("owned", out var ow))
                foreach (var v in ow.EnumerateArray()) p.Owned.Add(v.GetInt32());
            if (e.TryGetProperty("exits", out var ex))
                foreach (var x in ex.EnumerateObject())
                {
                    var ways = p.Exits[int.Parse(x.Name)] = new List<(int, int, int, int)>();
                    foreach (var v in x.Value.EnumerateArray())
                        // (a package written before the exits had cells: the maps alone)
                        ways.Add(v.ValueKind == JsonValueKind.Number ? (int.MinValue / 2, int.MinValue / 2, v.GetInt32(), -1)
                            : (v[0].GetInt32(), v[1].GetInt32(), v[2].GetInt32(), v.GetArrayLength() > 3 ? v[3].GetInt32() : -1));
                }
            if (e.TryGetProperty("world_arrivals", out var wa))
                foreach (var x in wa.EnumerateObject())
                    p.WorldArrivals[int.Parse(x.Name)] = x.Value.EnumerateArray()
                        .Select(v => (v[0].GetInt32(), v[1].GetInt32(), v[2].GetInt32(), v[3].GetInt32())).ToList();
            if (e.TryGetProperty("lands", out var la))
                foreach (var x in la.EnumerateObject())
                    p.Lands[int.Parse(x.Name)] = x.Value.EnumerateArray().Select(v => v.GetInt32()).ToArray();
            if (e.TryGetProperty("warps", out var wp))
                foreach (var x in wp.EnumerateObject())
                    p.Warps[int.Parse(x.Name)] = (x.Value[0].GetInt32(), x.Value[1].GetInt32(), x.Value[2].GetInt32());
            if (e.TryGetProperty("parents", out var pa) && pa.ValueKind == JsonValueKind.Object)
            {
                if (pa.TryGetProperty("warps", out var pw))
                    foreach (var v in pw.EnumerateArray()) p.ParentWarps.Add(v.GetInt32());
                if (pa.TryGetProperty("maps", out var pm))
                    foreach (var x in pm.EnumerateObject())
                        p.Parents[int.Parse(x.Name)] = (x.Value[0].GetInt32(), x.Value[1].GetInt32(), x.Value[2].GetInt32());
            }
            if (e.TryGetProperty("start", out var st) && st.ValueKind == JsonValueKind.Object && st.TryGetProperty("event", out var se))
            {
                int Int(string k) => st.TryGetProperty(k, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : -1;
                p.Start = new StartInfo { Event = se.GetInt32(), SnesMap = Int("snes_map"), Map = Int("map"), Point = Int("point"), Warp = Int("warp") };
            }
            if (e.TryGetProperty("native_flags", out var nf) && nf.ValueKind == JsonValueKind.Array)
                foreach (var r in nf.EnumerateArray())
                    if (r.ValueKind == JsonValueKind.Array && r.GetArrayLength() >= 3)
                    {
                        p.NativeFlags[(r[0].GetInt32(), r[1].GetInt32())] = r[2].GetInt32();
                        if (r.GetArrayLength() >= 4 && r[3].ValueKind == JsonValueKind.Number && r[3].GetInt32() == 1)
                            p.NativeCut.Add((r[0].GetInt32(), r[1].GetInt32()));
                    }
            if (e.TryGetProperty("init_bits", out var ib) && ib.ValueKind == JsonValueKind.Object &&
                ib.TryGetProperty("first", out var ibf) && ib.TryGetProperty("hex", out var ibh))
            {
                var hex = ibh.GetString() ?? "";
                p.InitFirst = ibf.GetInt32();
                p.InitBits = new byte[hex.Length / 2];
                for (int i = 0; i < p.InitBits.Length; i++) p.InitBits[i] = Convert.ToByte(hex.Substring(i * 2, 2), 16);
            }
            if (e.TryGetProperty("added", out var ad) && ad.ValueKind == JsonValueKind.Object)
                foreach (var x in ad.EnumerateObject())
                {
                    var l = new List<AddedNpc>();
                    foreach (var v in x.Value.EnumerateArray())
                        l.Add(new AddedNpc { SnesMap = v.GetProperty("snes_map").GetInt32(), Npc = v.GetProperty("npc").GetInt32(),
                                             ShowBit = v.GetProperty("show_bit").GetInt32(), Entity = v.GetProperty("entity").GetInt32() });
                    p.Added[int.Parse(x.Name)] = l;
                }
            if (e.TryGetProperty("item_events", out var ie) && ie.ValueKind == JsonValueKind.Object)
                foreach (var x in ie.EnumerateObject())
                {
                    var it = new ItemEvent { Content = int.Parse(x.Name) };
                    if (x.Value.TryGetProperty("entry", out var en)) it.Entry = en.GetInt32();
                    if (x.Value.TryGetProperty("snes_item", out var si)) it.SnesItem = si.GetInt32();
                    if (x.Value.TryGetProperty("keep", out var kp)) it.Keep = kp.ValueKind == JsonValueKind.True;
                    if (x.Value.TryGetProperty("deny_snes_maps", out var deny))
                        foreach (var v in deny.EnumerateArray()) it.Deny.Add(v.GetInt32());
                    p.ItemEvents[it.Content] = it;
                }
            if (e.TryGetProperty("events", out var evs) && evs.ValueKind == JsonValueKind.Array)
            {
                int id = 0;
                foreach (var v in evs.EnumerateArray()) { if (v.ValueKind == JsonValueKind.Number && v.GetInt32() >= 0) p.Events[id] = v.GetInt32(); id++; }
            }
            if (e.TryGetProperty("entries", out var ens))
                foreach (var x in ens.EnumerateObject())
                {
                    var en = new Entry();
                    foreach (var c in x.Value.GetProperty("cases").EnumerateArray())
                    {
                        var conds = new List<(int, bool)>();
                        var cmps = new List<Compare>();
                        foreach (var b in c[0].EnumerateArray())
                        {
                            // [bit, 1|0], or a state compare [quantity, op, [values]]
                            if (b[0].ValueKind == JsonValueKind.String)
                            {
                                var vals = new List<int>();
                                foreach (var v in b[2].EnumerateArray()) vals.Add(v.GetInt32());
                                cmps.Add(new Compare { Quantity = b[0].GetString(), Op = b[1].GetString(), Values = vals.ToArray() });
                            }
                            else conds.Add((b[0].GetInt32(), b[1].GetInt32() != 0));
                        }
                        en.Cases.Add((conds.ToArray(), c[1].GetInt32()));
                        en.Compares.Add(cmps.ToArray());
                    }
                    if (x.Value.TryGetProperty("sets", out var setsEl))
                        foreach (var c in setsEl.EnumerateArray())
                        {
                            var w = new List<(int, bool)>();
                            foreach (var b in c.EnumerateArray()) w.Add((b[0].GetInt32(), b[1].GetInt32() != 0));
                            en.Sets.Add(w.ToArray());
                        }
                    if (x.Value.TryGetProperty("npc_list", out var nl))
                    {
                        var l = new List<int>();
                        foreach (var v in nl.EnumerateArray()) l.Add(v.GetInt32());
                        en.NpcList = l.ToArray();
                    }
                    p.Entries[int.Parse(x.Name)] = en;
                }
            if (e.TryGetProperty("step_riding", out var sr) && sr.ValueKind == JsonValueKind.Object)
            {
                foreach (var v in sr.GetProperty("maps").EnumerateArray()) p.ridingMaps.Add(v.GetInt32());
                foreach (var v in sr.GetProperty("riding").EnumerateArray()) p.riding.Add(v.GetInt32());
                if (sr.TryGetProperty("cells", out var cells))
                    foreach (var c in cells.EnumerateArray())
                        p.ridingCells[(c[0].GetInt32(), c[1].GetInt32(), c[2].GetInt32())] = c[3].EnumerateArray().Select(v => v.GetInt32()).ToHashSet();
            }
            if (e.TryGetProperty("ride_off", out var ro) && ro.ValueKind == JsonValueKind.Object)
                foreach (var x in ro.EnumerateObject()) p.RideOff[int.Parse(x.Name)] = ReadOps(x.Value);
            if (e.TryGetProperty("bit_cases", out var bc))
                foreach (var x in bc.EnumerateObject()) p.BitCases[int.Parse(x.Name)] = x.Value.GetInt32();
            if (e.TryGetProperty("pr_ops", out var po))
                foreach (var x in po.EnumerateObject()) p.PrOps[int.Parse(x.Name)] = ReadOps(x.Value);
            if (e.TryGetProperty("pr_ops_room", out var pr3))
                foreach (var x in pr3.EnumerateObject())
                    foreach (var r in x.Value.EnumerateObject())
                        p.PrOpsRoom[(int.Parse(x.Name), int.Parse(r.Name))] = ReadOps(r.Value);
            return p;
        }

        // one command's PR ops: {"ops": [...], "blocks": [[label, [ops]]]}; no ops = done, nothing for the PR to do
        static Ops ReadOps(JsonElement v)
        {
            var ops = new Ops();
            if (v.TryGetProperty("after_warp", out var warp)) ops.AfterWarp = warp.GetInt32();
            if (v.TryGetProperty("starting_jobs", out var jobs))
                ops.StartingJobs = jobs.EnumerateArray().Select(j => j.GetInt32()).ToArray();
            (float, float)? Fade(string key) => v.TryGetProperty(key, out var f) && f.GetArrayLength() == 2
                ? ((float)f[0].GetDouble(), (float)f[1].GetDouble()) : null;
            ops.BgmFade = Fade("bgm_fade");
            ops.SeFade = Fade("se_fade");
            foreach (var o in v.GetProperty("ops").EnumerateArray()) ops.Main.Add(ReadOp(o));
            if (v.TryGetProperty("blocks", out var bl))
                foreach (var b in bl.EnumerateArray())
                {
                    var l = new List<PrScriptBuilder.Op>();
                    foreach (var o in b[1].EnumerateArray()) l.Add(ReadOp(o));
                    ops.Blocks.Add((b[0].GetString(), l));
                }
            void Bits(string key, List<(int, bool)> into)
            {
                if (v.TryGetProperty(key, out var bits))
                    foreach (var b in bits.EnumerateArray()) into.Add((b[0].GetInt32(), b[1].GetInt32() != 0));
            }
            Bits("bits", ops.Bits);
            Bits("when", ops.When);
            if (v.TryGetProperty("offer", out var offer))
                ops.Offer = new Offer
                {
                    Price = offer.GetProperty("price").GetInt32(), Ask = offer.GetProperty("ask").GetInt32(),
                    Paid = offer.GetProperty("paid").GetInt32(), Poor = offer.GetProperty("poor").GetInt32(),
                    Free = offer.TryGetProperty("free", out var free) && free.ValueKind == JsonValueKind.True,
                };
            ops.Ends = v.TryGetProperty("ends", out var ends) && ends.ValueKind == JsonValueKind.True;
            if (v.TryGetProperty("name", out var name)) ops.Name = (name[0].GetInt32(), name[1].GetString() ?? "");
            return ops;
        }

        // a command's PR ops in the PR room the event runs in: the room's own (pr_ops_room), else the command's
        public bool TryOps(int addr, int prRoom, out Ops ops) =>
            prRoom >= 0 && PrOpsRoom.TryGetValue((addr, prRoom), out ops) || PrOps.TryGetValue(addr, out ops);

        // one op in the PR's script format (tools/pr_script.py): label, mnemonic, operands {iValues, rValues, sValues}, type
        public static PrScriptBuilder.Op ReadOp(JsonElement o)
        {
            var op = new PrScriptBuilder.Op
            {
                Label = o.TryGetProperty("label", out var l) ? l.GetString() ?? "" : "",
                Mnemonic = o.GetProperty("mnemonic").GetString(),
                Comment = o.TryGetProperty("comment", out var c) ? c.GetString() ?? "" : "",
                Kind = o.TryGetProperty("type", out var t) ? t.GetInt32() : 1,
            };
            var opr = o.GetProperty("operands");
            var iv = new List<object>();
            foreach (var v in opr.GetProperty("iValues").EnumerateArray())
                iv.Add(v.ValueKind == JsonValueKind.String ? (object)v.GetString() : v.ValueKind == JsonValueKind.Number ? (object)(int)v.GetDouble() : 0);
            var sv = new List<string>();
            foreach (var v in opr.GetProperty("sValues").EnumerateArray()) sv.Add(v.GetString() ?? "");
            var rv = new List<double>();
            foreach (var v in opr.GetProperty("rValues").EnumerateArray()) rv.Add(v.ValueKind == JsonValueKind.Number ? v.GetDouble() : 0);
            op.I = iv.ToArray(); op.S = sv.ToArray(); op.R = rv.ToArray();
            return op;
        }
    }
}
