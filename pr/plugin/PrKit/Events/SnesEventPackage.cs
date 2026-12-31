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
        // Song: the SNES song the text starts (-1: none), Jingle: the text waits until it ends; Frames: the line closes by
        // itself after so many (0: the button does)
        public sealed class Line
        {
            public string Text, Key; public string[] Keys; public int Choices; public string[] ChoiceKeys;
            public int Song = -1, Frames; public bool Jingle;
        }
        // Seconds each page of `text` stays when a line of `letters` letters closes by itself after `seconds`: the game's Msg
        // takes the time of one page, and the line can be several messages (one a speaker) of several pages
        public static double PageSeconds(double seconds, string text, int letters)
        {
            if (string.IsNullOrEmpty(text) || letters <= 0) return seconds;
            int pages = 1;
            for (int at = text.IndexOf("<P>", StringComparison.Ordinal); at >= 0; at = text.IndexOf("<P>", at + 3, StringComparison.Ordinal)) pages++;
            return seconds * text.Length / letters / pages;
        }
        // where a New Game of the port starts (package "start"; PortStart): the event it runs first, on the SNES map it
        // stands on, and the PR map and arrival point the game starts on (the port's initialize_data rows say the same)
        // (Again: the story bit an event sets to have it run once more, for a New Game+; Ff4/StoryAgain)
        public sealed class StartInfo { public int Event, SnesMap = -1, Map = -1, Point = -1, Warp = -1, Again = -1; }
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
        // (a game whose port places all its people says more of them, for SnesPeople: Rank and Member: one look of an NPC who is
        // the Rank-th of those with the party, shown while that one is `People` row Member, -1 nobody; Follows: a picture that is
        // there while that entity is, or with Tiles the room's own at X, Y, played to its end while it is; Pose: the animation it holds; Ground, Speed: a wanderer's cells and pace; Thing: it has no sides, only its
        // picture; Facing: the SNES game's number of the way it faces all the same)
        public sealed class AddedNpc
        {
            public int SnesMap, Npc, ShowBit, Entity, Rank = -1, Member = -1, Follows, Ground = -1, Speed, X, Y, Facing;
            public bool Tiles, Unseen, Thing;
            public bool Off;        // beside the PR room: its cell is out of the room's map
            public string Pose;
        }
        // package "people": the event flag of each one who can be with the party, in the order the game counts them, and the wanderers'
        // grounds: the cells of a PR room, rows of bits from its corner
        public int[] Members = Array.Empty<int>();
        public sealed class Ground
        {
            public int X, Y; public long[] Rows = Array.Empty<long>();
            public bool Has(int x, int y) => y >= Y && y < Y + Rows.Length && x >= X && x < X + 63 && (Rows[y - Y] >> (x - X) & 1) != 0;
        }
        public readonly List<Ground> Grounds = new List<Ground>();
        // who the rank-th one with the party is: its place in Members; -1: fewer are
        public int BodyOf(int rank, SnesEventState s)
        {
            for (int k = 0; k < Members.Length; k++)
                if (s != null && s.Bit(Members[k]) && rank-- == 0) return k;
            return -1;
        }
        public readonly Dictionary<int, List<AddedNpc>> Added = new Dictionary<int, List<AddedNpc>>();
        public bool IsAdded(int prMap, int entity) => Added.TryGetValue(prMap, out var l) && l.Exists(a => a.Entity == entity);
        // an SNES map's exit at (X, Y) that a PR room answers with a scripted door: the PR's script ("": the kit changes the
        // map itself, that script does more), and the PR map and arrival point it leads to
        public sealed class WayOut
        {
            public string Script = "";
            public int PrMap, Point, X, Y;
            // the way the party faces going there from a cell (0 up, 1 right, 2 down, 3 left)
            public int From(int x, int y) => Math.Abs(X - x) > Math.Abs(Y - y) ? (X > x ? 1 : 3) : (Y > y ? 2 : 0);
        }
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
            // the PR objects that are none of its people and stand in an SNES NPC's place (a boss's figure, a wall beside it,
            // a fire): entity id -> the NPCs' slots. There as long as one of them is (SnesEventRouter.Settle, SnesEventPrHost.Mirror)
            public readonly Dictionary<int, int[]> Stands = new Dictionary<int, int[]>();
            // the PR objects whose SNES event changes the map's tiles (a wall opens, a switch turns), which the PR's room
            // shows with a script of its own: entity id -> the script, and the events that make the change
            public readonly Dictionary<int, (string Script, HashSet<int> Events)> Shows = new Dictionary<int, (string, HashSet<int>)>();
            // the PR's gates (OpenTrigger objects) an SNES trigger is tied to: entity id -> the events that are that gate
            // opening and no more. Until the PR's own action has opened it, a gate lets nobody off its cell
            public readonly Dictionary<int, HashSet<int>> Gates = new Dictionary<int, HashSet<int>>();
            // the PR's scripted doors an SNES trigger is tied to: entity id -> the room's switches the door's own script sets
            // on the way (a wall beyond it stands open: story flag segment from 0, index, value), and the SNES map's exit on
            // the cell beside the trigger that the PR made one object with it (null: none)
            public readonly Dictionary<int, (List<(int Segment, int Index, int Value)> Switches, WayOut Exit)> ScriptedDoors = new Dictionary<int, (List<(int, int, int)>, WayOut)>();
            // the shut doors an event can open here: the SNES cell, the room's own script that opens it, and the flag that
            // keeps it open (null: none)
            public readonly List<(int X, int Y, string Script, string Category, int Flag)> Doors = new List<(int, int, string, string, int)>();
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
            // A conditional step immediately before a door. A scripted walk onto the next tile
            // does not fire the remaster's door object.
            public readonly Dictionary<(int X, int Y), WayOut> StepDoors = new Dictionary<(int, int), WayOut>();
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
        public sealed class Npc { public int Index, X, Y, Event, ShowBit, Speed; }      // (Speed: its pace, 0 the slowest)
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
            // one of its cases asks for the button ("button"): the player answers it, the cell alone doesn't
            public bool Button;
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
            // "else": what the command does instead while `when` isn't so
            public Ops Else;
            // "scenes": what the remaster shows for the command first, one after the other: scripts of the remaster's (the
            // porter's cuts of them), each on its own map (SnesEventScenes.cs)
            public List<Scene> Scenes = new List<Scene>();
            public bool Lit;            // "lit": the last of them ends with the picture on
            // "ahead": a warp whose next picture is a scene's: its room is loaded only when the event goes on there
            public bool Ahead;
            public bool Skip;           // "skip": one of the scenes before it shows this too
            // "ride": a warp the party comes on this transportation with; "left": to where it left that world from
            public int Ride;
            // "view": the ViewType that warp's map opens in (1: the party is in the air at once, no take-off seen)
            public int View;
            public bool Left;
            public int Fight = -1;      // "fight": the command begins with this battle pack's fight
            // this row, or the one that holds instead by the story state (null: none does)
            public Ops For(SnesEventState state)
            {
                for (var ops = this; ops != null; ops = ops.Else)
                    if (ops.When.TrueForAll(w => state.Bit(w.Bit) == w.Set)) return ops;
                return null;
            }
        }

        // A scene of a command's: the PR map and the point it opens on (-1: where the party is), and the script that plays it
        // ("{riding}" in its name: the transportation the party rode). Lands: that script leaves the party there, on this SNES
        // map, and the event goes on from it (-1: the party is where it was). View: the map opens in the game's ViewType (1:
        // from an airship; 0: from right above).
        public sealed class Scene { public int Map = -1, Point, Lands = -1, View; public string Script; }

        // A yes/no line with a price (an inn's): "no" ends the event; "yes" with too little gil says Poor and ends it;
        // else Paid is said, the price paid (not when Free: the event charges it itself) and the event goes on
        public sealed class Offer { public int Price, Ask = -1, Paid = -1, Poor = -1, Refused = -1; public bool Free; }

        // the transportation a vehicle's first one is now (VehicleRows)
        public int Vehicle(SnesEventState s, int row)
        {
            int now = row;
            foreach (var (first, bit, then) in VehicleRows)
                if (first == row && s.Bit(bit)) now = then;
            return now;
        }

        // an op that names a vehicle, with the transportation it is now; any other as it is
        public PrScriptBuilder.Op Meant(SnesEventState s, PrScriptBuilder.Op op)
        {
            if (op.Mnemonic is not ("SetVehicle" or "LoseVehicle" or "OnTheVehicle") || op.I.Length == 0 || op.I[0] is not int row) return op;
            int now = Vehicle(s, row);
            if (now == row) return op;
            var ints = (object[])op.I.Clone();
            ints[0] = now;
            return PrScriptBuilder.Make(op.Mnemonic, ints, op.S, op.R, op.Kind, op.Label, op.Comment);
        }

        // On these SNES maps a step trigger answers only while the party rides one of these transportations (0: on foot);
        // a cell may take more ("step_riding": {"maps", "riding", "cells": [[map, x, y, [transportation, ...]]]})
        readonly HashSet<int> ridingMaps = new HashSet<int>(), riding = new HashSet<int>();
        readonly Dictionary<(int Map, int X, int Y), HashSet<int>> ridingCells = new Dictionary<(int, int, int), HashSet<int>>();
        public bool HasRidingRule(int snesMap) => ridingMaps.Contains(snesMap);
        public bool Answers(int snesMap, int x, int y, int transportation) =>
            !ridingMaps.Contains(snesMap) || riding.Contains(transportation)
            || ridingCells.TryGetValue((snesMap, x, y), out var more) && more.Contains(transportation);

        // SNES map and cell -> the way the party faces as a door puts it there (0 up, 1 right, 2 down, 3 left), for the
        // cells whose step trigger goes by it ("arrival_facing": {SNES map: [[x, y, way]]})
        public readonly Dictionary<(int Map, int X, int Y), int> ArrivalFacing = new Dictionary<(int, int, int), int>();

        // An event battle: the SNES formation and its PR monster party (-1: none); a group's second formation, fought
        // Odds times in 256 (0: the group has one)
        public sealed class Pack
        {
            public int Formation, Party = -1, RareParty = -1, Odds;
            public Ops Before;              // "ops": the PR's commands before the fight (who stands in it); SnesEventPrHost.FightOver ends it
            public static bool? Second;     // a test's choice (harness `fights second`): always or never the rarer one; null: the draw
            public int Choose(Random rng) => Odds > 0 && RareParty > 0 && (Second ?? rng.Next(256) < Odds) ? RareParty : Party;
        }

        public string Name = "", Game = "";
        public string Dialect = "";   // the dialect's file beside the package (a port's: event_dialect.json; SnesEventHost)
        public int CodeBase;
        public byte[] Code = Array.Empty<byte>();
        public bool SaveRoom;
        public readonly Dictionary<(int Segment, int Index), Dictionary<int, int>> RoomFlags = new();
        public readonly Dictionary<int, Line> Dialog = new Dictionary<int, Line>();
        // a world map's song goes by one event bit ("world_songs": SNES map -> the bit, the song without it, with it)
        public readonly Dictionary<int, (int Bit, int Without, int With)> WorldSongs = new Dictionary<int, (int, int, int)>();
        public readonly Dictionary<int, int> Items = new Dictionary<int, int>(), Songs = new Dictionary<int, int>(),
            Sounds = new Dictionary<int, int>(), Ambience = new Dictionary<int, int>(), Characters = new Dictionary<int, int>();
        public readonly Dictionary<int, Pack> Packs = new Dictionary<int, Pack>();
        public readonly Dictionary<int, Room> Maps = new Dictionary<int, Room>();
        // named sets of SNES maps the dialect's operands go by ("map_set": the maps whose NPCs are numbered in a second bank)
        public readonly Dictionary<string, HashSet<int>> MapSets = new Dictionary<string, HashSet<int>>();
        public readonly HashSet<int> Owned = new HashSet<int>();                 // SNES maps whose triggers the VM runs
        public readonly Dictionary<int, Ops> PrOps = new Dictionary<int, Ops>(); // command address -> PR ops
        // "save_mark": the words the save list puts beside a file with any of these switches on (SaveMarks)
        public (int[] Switches, string Says)? SaveMark;
        // "ride_off": the transportation the party rides as an event warps it -> the PR ops that take it off first
        public readonly Dictionary<int, Ops> RideOff = new Dictionary<int, Ops>();
        // "vehicle_calls": {transportation: the game's own SysCall that puts the party on it, from the cell they share}
        public readonly Dictionary<int, string> VehicleCalls = new Dictionary<int, string>();
        // "vehicles_stay": the transportations that wait where the party left them, though the game has them go
        public readonly HashSet<int> VehiclesStay = new HashSet<int>();
        // "scene_back": a PR map -> a point of it, where the party's room is loaded again after a scene on another map
        public readonly Dictionary<int, int> SceneBack = new Dictionary<int, int>();
        // SNES map -> (base transportation, trigger entry) on taking flight.
        public readonly Dictionary<int, (int Row, int Entry)> FlightEntries = new Dictionary<int, (int, int)>();
        // "vehicle_rows": [[transportation, story bit, the transportation it is once that is set], ...]: one vehicle of the
        // SNES's that the remaster has several of, as the story fits it out (VehicleRows). The last that holds counts.
        public readonly List<(int Row, int Bit, int Then)> VehicleRows = new List<(int, int, int)>();
        // command address -> a bit-case entry (bit_cases): a mod's own command whose whole effect is "by these
        // conditions, set or clear these bits" (the VM runs the entry's first holding case's sets, then goes on)
        public readonly Dictionary<int, int> BitCases = new Dictionary<int, int>();
        public readonly Dictionary<(int Addr, int PrRoom), Ops> PrOpsRoom = new Dictionary<(int, int), Ops>();   // a room's own
        public readonly Dictionary<int, (int PrMap, int Point, int SnesMap)> Warps = new Dictionary<int, (int, int, int)>();
        // warps back to the parent map (their addresses) land by the SNES map the event runs in: that map's parent arrival
        public readonly HashSet<int> ParentWarps = new HashSet<int>();
        public readonly Dictionary<int, (int PrMap, int Point, int SnesMap)> Parents = new Dictionary<int, (int, int, int)>();
        // a party step that ends off the room's edge (its command's address): once the event is over the SNES game takes the
        // party back to where the event's warp took it from -> that SNES map's PR map and point by the event's own trigger
        public readonly Dictionary<int, Dictionary<int, (int PrMap, int Point)>> Returns = new Dictionary<int, Dictionary<int, (int, int)>>();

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

        // a warp to an SNES map the remaster draws as several rooms (a save room in every dungeon, a ship in each world):
        // the PR map its scene starts in -> where it goes on ("warp_rooms": {command: {PR map: [PR map, point]}})
        public readonly Dictionary<(int Addr, int Start), (int PrMap, int Point)> WarpRooms = new Dictionary<(int, int), (int, int)>();

        // startMap: the PR map the running event started in (-1: not known)
        public bool TryWarp(int addr, int snesMap, int startMap, out (int PrMap, int Point, int SnesMap) w)
        {
            if (ParentWarps.Contains(addr)) return Parents.TryGetValue(snesMap, out w);
            if (!Warps.TryGetValue(addr, out w)) return false;
            if (WarpRooms.TryGetValue((addr, startMap), out var own)) w = (own.PrMap, own.Point, w.SnesMap);
            return true;
        }
        // SNES map -> its ways out: the ROM's exits (cell, the SNES map each leads to) and the step triggers whose events
        // can warp (cell, To -1, the trigger's entry); Lands: event -> the SNES maps its warps lead to
        public readonly Dictionary<int, List<(int X, int Y, int To, int Entry)>> Exits = new Dictionary<int, List<(int, int, int, int)>>();
        public readonly Dictionary<int, int[]> Lands = new Dictionary<int, int[]>();
        public bool IsExit(int snesMap, int x, int y) => Exits.TryGetValue(snesMap, out var ways) && ways.Exists(w => w.To >= 0 && (w.X, w.Y) == (x, y));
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
                        Song = v.TryGetProperty("song", out var sg) ? sg.GetInt32() : -1,
                        Jingle = v.TryGetProperty("jingle", out var jg) && jg.ValueKind == JsonValueKind.True,
                        Frames = v.TryGetProperty("frames", out var fr) ? fr.GetInt32() : 0,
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
            p.SaveRoom = e.TryGetProperty("save_room", out var keepRoom) && keepRoom.GetBoolean();
            if (e.TryGetProperty("world_songs", out var ws))
                foreach (var x in ws.EnumerateObject())
                    p.WorldSongs[int.Parse(x.Name)] = (x.Value[0].GetInt32(), x.Value[1].GetInt32(), x.Value[2].GetInt32());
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
                    if (x.Value.TryGetProperty("ops", out var before)) pack.Before = ReadOps(before);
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
                            room.Npcs.Add(new Npc { Index = t[0].GetInt32(), X = t[1].GetInt32(), Y = t[2].GetInt32(), Event = t[3].GetInt32(), ShowBit = t[4].GetInt32(),
                                                    Speed = t.GetArrayLength() > 5 ? t[5].GetInt32() : 0 });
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
                            if (r.TryGetProperty("stands", out var sd))
                                foreach (var v in sd.EnumerateObject()) pr2.Stands[int.Parse(v.Name)] = v.Value.EnumerateArray().Select(n => n.GetInt32()).ToArray();
                            if (r.TryGetProperty("shows", out var sh))
                                foreach (var v in sh.EnumerateObject())
                                    pr2.Shows[int.Parse(v.Name)] = (v.Value[0].GetString(), v.Value[1].EnumerateArray().Select(n => n.GetInt32()).ToHashSet());
                            if (r.TryGetProperty("gates", out var gt))
                                foreach (var v in gt.EnumerateObject())
                                    pr2.Gates[int.Parse(v.Name)] = v.Value.EnumerateArray().Select(n => n.GetInt32()).ToHashSet();
                            if (r.TryGetProperty("scripted_doors", out var scripted))
                                foreach (var v in scripted.EnumerateObject())
                                    pr2.ScriptedDoors[int.Parse(v.Name)] = (v.Value[0].EnumerateArray().Select(n => (n[0].GetInt32(), n[1].GetInt32(), n[2].GetInt32())).ToList(),
                                        v.Value[1].ValueKind != JsonValueKind.Array ? null : new WayOut
                                        {
                                            Script = v.Value[1][0].GetString(), PrMap = v.Value[1][1].GetInt32(), Point = v.Value[1][2].GetInt32(),
                                            X = v.Value[1][3].GetInt32(), Y = v.Value[1][4].GetInt32()
                                        });
                            if (r.TryGetProperty("doors", out var drs))
                                foreach (var t in drs.EnumerateArray())
                                    pr2.Doors.Add((t[0].GetInt32(), t[1].GetInt32(), t[2].GetString(), t[3].GetString(), t[4].GetInt32()));
                            if (r.TryGetProperty("parts", out var pts))
                                foreach (var t in pts.EnumerateArray())
                                    pr2.Parts.Add((t[0].GetInt32(), t[1].GetInt32(), t[2].GetInt32(), t[3].GetInt32(), t[4].GetInt32(), t[5].GetInt32()));
                            if (r.TryGetProperty("steps", out var stepRows))
                                foreach (var t in stepRows.EnumerateArray())
                                    pr2.Steps[(t[0].GetInt32(), t[1].GetInt32())] = t[2].GetInt32();
                            if (r.TryGetProperty("step_doors", out var doorsOnStep))
                                foreach (var t in doorsOnStep.EnumerateArray())
                                    pr2.StepDoors[(t[0].GetInt32(), t[1].GetInt32())] = new WayOut
                                    {
                                        X = t[2].GetInt32(), Y = t[3].GetInt32(),
                                        PrMap = t[4].GetInt32(), Point = t[5].GetInt32()
                                    };
                            room.PrRooms.Add(pr2);
                        }
                    p.Maps[int.Parse(x.Name)] = room;
                }
            if (e.TryGetProperty("map_sets", out var sets))
                foreach (var x in sets.EnumerateObject()) p.MapSets[x.Name] = x.Value.EnumerateArray().Select(v => v.GetInt32()).ToHashSet();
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
            if (e.TryGetProperty("warp_rooms", out var wr))
                foreach (var x in wr.EnumerateObject())
                    foreach (var y in x.Value.EnumerateObject())
                        p.WarpRooms[(int.Parse(x.Name), int.Parse(y.Name))] = (y.Value[0].GetInt32(), y.Value[1].GetInt32());
            if (e.TryGetProperty("returns", out var rt))
                foreach (var x in rt.EnumerateObject())
                    p.Returns[int.Parse(x.Name)] = x.Value.EnumerateObject()
                        .ToDictionary(v => int.Parse(v.Name), v => (v.Value[0].GetInt32(), v.Value[1].GetInt32()));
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
                p.Start = new StartInfo { Event = se.GetInt32(), SnesMap = Int("snes_map"), Map = Int("map"), Point = Int("point"), Warp = Int("warp"), Again = Int("again") };
            }
            if (e.TryGetProperty("room_flags", out var rf))
                foreach (var r in rf.EnumerateArray())
                {
                    var key = (r[1].GetInt32(), r[2].GetInt32());
                    if (!p.RoomFlags.TryGetValue(key, out var rooms))
                        p.RoomFlags[key] = rooms = new Dictionary<int, int>();
                    rooms[r[0].GetInt32()] = r[3].GetInt32();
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
                    {
                        int Int(string k, int none) => v.TryGetProperty(k, out var i) ? i.GetInt32() : none;
                        l.Add(new AddedNpc { SnesMap = v.GetProperty("snes_map").GetInt32(), Npc = v.GetProperty("npc").GetInt32(),
                                             ShowBit = v.GetProperty("show_bit").GetInt32(), Entity = v.GetProperty("entity").GetInt32(),
                                             Rank = Int("rank", -1), Member = Int("member", -1), Follows = Int("follows", 0), Ground = Int("ground", -1),
                                             Speed = Int("speed", 0), X = Int("x", 0), Y = Int("y", 0), Facing = Int("facing", 2),
                                             Thing = v.TryGetProperty("thing", out var th) && th.ValueKind == JsonValueKind.True,
                                             Off = v.TryGetProperty("off", out var beside) && beside.ValueKind == JsonValueKind.True,
                                             Tiles = v.TryGetProperty("body", out var body) && body.GetString() == "tiles", Unseen = body.ValueKind == JsonValueKind.String && body.GetString() == "spot",
                                             Pose = v.TryGetProperty("pose", out var pose) ? pose.GetString() : null });
                    }
                    p.Added[int.Parse(x.Name)] = l;
                }
            if (e.TryGetProperty("people", out var pe) && pe.ValueKind == JsonValueKind.Object)
            {
                if (pe.TryGetProperty("members", out var aw)) p.Members = aw.EnumerateArray().Select(v => v.GetInt32()).ToArray();
                if (pe.TryGetProperty("grounds", out var gs))
                    foreach (var area in gs.EnumerateArray())
                        p.Grounds.Add(new Ground { X = area[0].GetInt32(), Y = area[1].GetInt32(), Rows = area[2].EnumerateArray().Select(v => v.GetInt64()).ToArray() });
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
                    en.Button = x.Value.TryGetProperty("button", out var bt) && bt.ValueKind == JsonValueKind.True;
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
            if (e.TryGetProperty("arrival_facing", out var af) && af.ValueKind == JsonValueKind.Object)
                foreach (var x in af.EnumerateObject())
                    foreach (var c in x.Value.EnumerateArray())
                        p.ArrivalFacing[(int.Parse(x.Name), c[0].GetInt32(), c[1].GetInt32())] = c[2].GetInt32();
            if (e.TryGetProperty("save_mark", out var sm) && sm.ValueKind == JsonValueKind.Object)
                p.SaveMark = (sm.GetProperty("switches").EnumerateArray().Select(x => x.GetInt32()).ToArray(), sm.GetProperty("says").GetString());
            if (e.TryGetProperty("ride_off", out var ro) && ro.ValueKind == JsonValueKind.Object)
                foreach (var x in ro.EnumerateObject()) p.RideOff[int.Parse(x.Name)] = ReadOps(x.Value);
            if (e.TryGetProperty("scene_back", out var sb) && sb.ValueKind == JsonValueKind.Object)
                foreach (var x in sb.EnumerateObject()) p.SceneBack[int.Parse(x.Name)] = x.Value.GetInt32();
            if (e.TryGetProperty("vehicle_calls", out var vc) && vc.ValueKind == JsonValueKind.Object)
                foreach (var x in vc.EnumerateObject()) p.VehicleCalls[int.Parse(x.Name)] = x.Value.GetString();
            if (e.TryGetProperty("vehicles_stay", out var vs) && vs.ValueKind == JsonValueKind.Array)
                foreach (var x in vs.EnumerateArray()) p.VehiclesStay.Add(x.GetInt32());
            if (e.TryGetProperty("flight_entries", out var flights))
                foreach (var x in flights.EnumerateArray())
                    p.FlightEntries.Add(x[0].GetInt32(), (x[1].GetInt32(), x[2].GetInt32()));
            if (e.TryGetProperty("vehicle_rows", out var vr) && vr.ValueKind == JsonValueKind.Array)
                foreach (var x in vr.EnumerateArray()) p.VehicleRows.Add((x[0].GetInt32(), x[1].GetInt32(), x[2].GetInt32()));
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
            if (v.TryGetProperty("ops", out var own))
                foreach (var o in own.EnumerateArray()) ops.Main.Add(ReadOp(o));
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
                    Refused = offer.TryGetProperty("refused", out var refused) ? refused.GetInt32() : -1,
                    Free = offer.TryGetProperty("free", out var free) && free.ValueKind == JsonValueKind.True,
                };
            ops.Ends = v.TryGetProperty("ends", out var ends) && ends.ValueKind == JsonValueKind.True;
            if (v.TryGetProperty("name", out var name)) ops.Name = (name[0].GetInt32(), name[1].GetString() ?? "");
            bool Is(string key) => v.TryGetProperty(key, out var b) && b.ValueKind == JsonValueKind.True;
            ops.Lit = Is("lit");
            ops.Ahead = Is("ahead");
            ops.Skip = Is("skip");
            ops.Left = Is("left");
            if (v.TryGetProperty("ride", out var ride)) ops.Ride = ride.GetInt32();
            if (v.TryGetProperty("view", out var view)) ops.View = view.GetInt32();
            if (v.TryGetProperty("fight", out var fight)) ops.Fight = fight.GetInt32();
            if (v.TryGetProperty("else", out var other)) ops.Else = ReadOps(other);
            if (v.TryGetProperty("scenes", out var scenes))
                foreach (var s in scenes.EnumerateArray())
                {
                    int Of(string key, int none) => s.TryGetProperty(key, out var n) ? n.GetInt32() : none;
                    ops.Scenes.Add(new Scene { Map = Of("map", -1), Point = Of("point", 1), Lands = Of("lands", -1), View = Of("view", 0), Script = s.GetProperty("script").GetString() });
                }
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
