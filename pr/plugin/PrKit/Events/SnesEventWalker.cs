#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Last.Entity.Field;
using Last.Interpreter;
using Last.Management;
using UnityEngine;

namespace PrKit.Events
{
    // The port audit's walker (tools/audit/walker.py; docs/port-audit.md "The walker"): one audit candidate played in
    // the game, and what the game did written down in the lines the audit's SNES records use, so the SNES, the
    // offline VM and the game compare by the same rules.
    //
    //   snesev walk base                      the story state every case starts from: the remaster's story and chest
    //                                         flags and the VM's bits as they are now (a new game's, past its opening)
    //   snesev walk start ID MAP POINT SNESMAP TARGET [bits=HEX] [set=+N,-N] [face=D] [gil=N] [secs=N] [near=X,Y] [fight=own]
    //                                         [party=ID,ID,...] [down=ID,...] [leader=ID] [keep] [then] [stand=X,Y] [hold=N]
    //                                         [draw=N,N,...]
    //                                         TARGET: e<entity id> (its action asked, as talking to it or stepping on it
    //                                         asks; e<id>/<id>: the first of them that is there), or `enter` (only the room entered). SNESMAP: the SNES map the
    //                                         room stands for (-1: the router chooses). bits: the VM's bits for the case
    //                                         (default: the base's), then set: bits set (+) and cleared (-), the
    //                                         trigger's own conditions. face: the way the party is taken to face (0 up,
    //                                         1 right, 2 down, 3 left: a case list's "facing"; a cell is
    //                                         stepped onto that way). gil: what the party carries. near: a room cell whose
    //                                         objects are listed. fight=own: the request's steps fight a battle to its end
    //                                         (by default the walker ends it).
    //                                         party: who is there when the case starts, in this order (character status
    //                                         ids; default the base's); down: who of them is knocked out; leader: who
    //                                         walks for the party (FF V). keep: nothing is put back: the case starts from
    //                                         what the case before it left (only its own set/party/down/leader applied).
    //                                         then: what the cell under the party starts once the case's event is over is
    //                                         played too (a scene in parts). stand: the room cell the party talks from
    //                                         (default: the one of whom it talks to). hold: frames the step's direction is
    //                                         held (8; a player's thumb stays on it when the scene starts). draw: what the events'
    //                                         random draws give, in order (then the game draws)
    //   snesev walk status                    "walk ID: <phase>" while it runs; "walk done ID | line; line; ..." after
    //   snesev walk stop                      the case ended where it is (its record says stuck)
    //
    // A case: the game put back (a fight ended, a scene ended, the base's flags, party, bag and gil), the room loaded, the first picture
    // of the state taken once the field is the player's (`enter`: before the room loads), the object's action asked,
    // the scene and its fights run to their end (messages skipped, fights ended, action pressed for windows), the
    // second picture taken; the record is what differs.
    //
    // Lines of a record ("bit", "item", "job", "spell", "ability", "gil", "battle", "stuck" as the SNES recorder's):
    //   routed <what the router said> | own <action started|no action> | absent | hidden | entered
    //   bit +1F / bit -1F          a VM bit set / cleared
    //   prflag +2:17 / -2:17       a story flag of the remaster's (segment 1-4 : index); chest +N / -N a chest flag
    //   item C N                   content C's count changed by N (key items too)
    //   gil N                      the party's gil changed by N
    //   job +J | spell +S | ability +A | taught +C (an ability by content id, LearnAbility's) | party +C / -C
    //   members A,B,C              who is in the party at the end, in its order (a "party" line: who came and went)
    //   cell X,Y                   where the party stands at the end
    //   down A | up A              knocked out at the end and not at the start / the other way round
    //   placeless A                with the player by the game's own list, and in none of the party's places
    //   map M X Y                  the party ended on PR map M at room cell X, Y (only when the map changed)
    //   battle                     once per fight started
    //   script NAME                each script of the remaster's seen running
    //   stuck <where>              it didn't end in its time: ended by the walker
    //   ends at the title          the event ended the game: no case after it runs in the same launch
    //   near e<entity>/<type>@x,y [hidden] ...   the objects within 2 cells of `near`
    //   here N owned|unowned       the SNES map the room it ended in stands for, and whether the VM runs its triggers
    public static class SnesEventWalker
    {
        const int Segment = 256, Segments = 4;

        internal sealed class Picture
        {
            public byte[] Bits;
            public int[] Story = new int[Segment * Segments], Chests = new int[Segment * Segments];
            public Dictionary<int, int> Items = new Dictionary<int, int>();
            public HashSet<int> Jobs = new HashSet<int>(), Spells = new HashSet<int>(), Abilities = new HashSet<int>(), Taught = new HashSet<int>(), Party = new HashSet<int>(), Down = new HashSet<int>(), Placeless = new HashSet<int>();
            public List<int> Members = new List<int>();
            public int Gil, Map;
            public (int X, int Y) Cell;
        }

        enum Phase { Idle, Settle, Warp, Arrive, Act, Walk, Run, Done }

        static Phase phase = Phase.Idle;
        static Picture basePicture, before;
        static string id = "", result = "", target = "", bitsHex;
        static int prMap, point, snesMap, quiet, fights, frames;
        static int[] entities = Array.Empty<int>();
        static (int X, int Y)? near;
        static (int X, int Y)? stand;        // where the party stands while it talks (null: on the cell of the one it talks to)
        static int purse;               // the gil the case's party carries (0: the base's)
        // a step case (target c<x>,<y>: a PR cell): the cell, the key that walks onto it and the router's count before
        static (int X, int Y)? cell;
        static string walkKey;
        static int walkRouted, walkTaps, walkHold;      // walkHold: frames a direction is held for the step
        static string walkRoute;
        static float since, limit, started;
        // the case's start state beside the flags (null/0: the base's)
        static List<int> party, down = new List<int>();
        static int leader;
        static bool keep;
        static bool inFight, stuckSaid, ownFights, steppedOff;
        public static bool OwnFights => ownFights && phase != Phase.Idle && phase != Phase.Done;
        static int dead, heldFights;
        static float fightSince, namingSince, failing;
        const float NamingPatience = 15f;       // seconds a case's own steps have to type a name

        // a battle that knocking the monsters out doesn't end: its battle script holds it (a fight the story decides,
        // like one the party is meant to lose). Every script is ended, then the monsters: the game judges a battle
        // with no script running won.
        static void EndHard()
        {
            try { Integrator.Instance?.ExitAll(); }
            catch (Exception e) { Kit.Warn("[walk] ExitAll: " + e.Message); }
            HarnessUnits.KillAll?.Invoke();
        }
        static readonly List<string> lines = new List<string>();
        static readonly List<string> scripts = new List<string>();
        static readonly List<(int Bit, bool On)> setBits = new List<(int, bool)>();

        static DataStorage.Category Story(int seg) => (DataStorage.Category)seg;         // kScenarioFlag1-4
        static DataStorage.Category Chest(int seg) => (DataStorage.Category)(4 + seg);   // kTreasureFlag1-4

        internal static Picture Take()
        {
            var p = new Picture();
            var s = SnesEventRunner.State;
            p.Bits = s == null ? new byte[0] : (byte[])s.Bits.Clone();
            var ds = DataStorage.Instance;
            if (ds != null)
                for (int seg = 0; seg < Segments; seg++)
                    for (int i = 0; i < Segment; i++)
                    {
                        p.Story[seg * Segment + i] = ds.Get(Story(seg), i);
                        p.Chests[seg * Segment + i] = ds.Get(Chest(seg), i);
                    }
            var udm = UserDataManager.Instance();
            if (udm != null)
            {
                p.Gil = udm.OwendGil;
                p.Map = udm.CurrentMapId;
                foreach (var list in new[] { udm.GetOwnedItemsClone(), udm.GetImportantOwnedItemsClone() })
                    if (list != null)
                        foreach (var it in list)
                            if (it != null) p.Items[it.ContentId] = p.Items.TryGetValue(it.ContentId, out var n) ? n + it.Count : it.Count;
                if (udm.ReleasedJobs != null) foreach (var j in udm.ReleasedJobs) if (j != null) p.Jobs.Add(j.Id);
                if (udm.OwnedMagicList != null) foreach (var m in udm.OwnedMagicList) p.Spells.Add(m);
                if (udm.LearnedAbilityList != null) foreach (var a in udm.LearnedAbilityList) p.Abilities.Add(a);
                var chars = udm.GetOwnedCharactersClone(true);
                if (chars != null)
                    foreach (var c in chars)
                    {
                        if (c == null) continue;
                        foreach (var a in HarnessFixture.Learned(c)) p.Abilities.Add(a);
                        foreach (var a in LearnAbility.Taught(c.characterStatusId)) p.Taught.Add(a);
                    }
                foreach (var c in PartyState.Members())
                {
                    p.Party.Add(c.characterStatusId);
                    p.Members.Add(c.characterStatusId);
                    if (c.Parameter != null && c.Parameter.CurrentHP <= 0) p.Down.Add(c.characterStatusId);
                }
                foreach (var c in HarnessFixture.Party())
                    if (!p.Party.Contains(c.characterStatusId)) p.Placeless.Add(c.characterStatusId);
            }
            p.Cell = SnesEventRunner.PlayerCell() ?? (-1, -1);
            return p;
        }

        internal static void Differ(Picture a, Picture b, List<string> o)
        {
            for (int i = 0; i < Math.Min(a.Bits.Length, b.Bits.Length) * 8; i++)
            {
                bool x = (a.Bits[i / 8] & (1 << (i % 8))) != 0, y = (b.Bits[i / 8] & (1 << (i % 8))) != 0;
                if (x != y) o.Add($"bit {(y ? "+" : "-")}{i:X}");
            }
            for (int i = 0; i < a.Story.Length; i++)
            {
                if (a.Story[i] != b.Story[i]) o.Add($"prflag {(b.Story[i] != 0 ? "+" : "-")}{i / Segment + 1}:{i % Segment}");
                if (a.Chests[i] != b.Chests[i]) o.Add($"chest {(b.Chests[i] != 0 ? "+" : "-")}{i}");
            }
            foreach (var k in a.Items.Keys.Union(b.Items.Keys).OrderBy(k => k))
            {
                a.Items.TryGetValue(k, out var x);
                b.Items.TryGetValue(k, out var y);
                if (x != y) o.Add($"item {k} {y - x}");
            }
            if (a.Gil != b.Gil) o.Add($"gil {b.Gil - a.Gil}");
            void Sets(string name, HashSet<int> x, HashSet<int> y)
            {
                foreach (var k in y.Except(x).OrderBy(k => k)) o.Add($"{name} +{k}");
                foreach (var k in x.Except(y).OrderBy(k => k)) o.Add($"{name} -{k}");
            }
            Sets("job", a.Jobs, b.Jobs);
            Sets("spell", a.Spells, b.Spells);
            Sets("ability", a.Abilities, b.Abilities);
            Sets("taught", a.Taught, b.Taught);
            Sets("party", a.Party, b.Party);
            o.Add("members " + string.Join(",", b.Members));
            o.Add($"cell {b.Cell.X},{b.Cell.Y}");
            foreach (int c in b.Down.Except(a.Down)) o.Add($"down {c}");
            foreach (int c in a.Down.Except(b.Down)) o.Add($"up {c}");
            foreach (int c in b.Placeless.Except(a.Placeless)) o.Add($"placeless {c}");
            if (a.Map != b.Map) o.Add($"map {b.Map} {b.Cell.X} {b.Cell.Y}");
        }

        // the party a case starts with. Only touched when it differs, or when somebody is away (they left a place of their
        // own): a party the base's cases never change is left as the game made it.
        static void PutParty(List<int> want)
        {
            var now = Take();
            if (want.Count < 4 || !want.SequenceEqual(now.Members) || now.Down.Count > 0 || now.Placeless.Count > 0)
            {
                HarnessFixture.Arrange(want);
            }
            foreach (int c in down) HarnessFixture.KnockOut(c);
#if FF5_BUILD
            HarnessFixture.Lead(leader > 0 ? leader : want[0]);
#endif
        }

        // the base's story state put back: the VM's bits first (the remaster's flags a port reads from them follow)
        static int Restore()
        {
            if (basePicture == null) return 0;
            int n = 0;
            var s = SnesEventRunner.State;
            if (keep)
            {
                foreach (var b in setBits) s?.SetBit(Math.Abs(b.Bit), b.On);
                if (party != null || down.Count > 0 || leader > 0) PutParty(party ?? Take().Members);
                return 0;
            }
            if (s != null)
            {
                if (bitsHex != null) s.LoadBitsHex(bitsHex);
                else Array.Copy(basePicture.Bits, s.Bits, Math.Min(basePicture.Bits.Length, s.Bits.Length));
                foreach (var b in setBits) s.SetBit(Math.Abs(b.Bit), b.On);
            }
            var ds = DataStorage.Instance;
            if (ds == null) return 0;
            for (int seg = 0; seg < Segments; seg++)
                for (int i = 0; i < Segment; i++)
                {
                    int k = seg * Segment + i;
                    if (ds.Get(Story(seg), i) != basePicture.Story[k]) { ds.Set(Story(seg), i, basePicture.Story[k]); n++; }
                    if (ds.Get(Chest(seg), i) != basePicture.Chests[k]) { ds.Set(Chest(seg), i, basePicture.Chests[k]); n++; }
                }
            LearnAbility.Forget();
            // the party, the bag and the gil too: a scene of the remaster's can take the whole party away, and the
            // cases after it need one, and the spells learned are forgotten (jobs and abilities gained stay: the
            // characters have them)
            try
            {
                var now = Take();
                if (basePicture.Members.Count > 0) PutParty(party ?? basePicture.Members);
                var items = new OwnedItemClient();
                foreach (var k in basePicture.Items.Keys.Union(now.Items.Keys))
                {
                    basePicture.Items.TryGetValue(k, out var want);
                    now.Items.TryGetValue(k, out var have);
                    if (want > have) { items.AddOwnedItem(k, want - have); n++; }
                    else if (have > want) { items.RemoveOwnedItem(k, have - want); n++; }
                }
                foreach (int k in now.Spells.Except(basePicture.Spells)) UserDataManager.Instance().OwnedMagicList.Remove(k);
                int gil = purse > 0 ? purse : basePicture.Gil;
                if (now.Gil < gil) items.AddGil(gil - now.Gil);
                else if (now.Gil > gil) items.RemoveGil(now.Gil - gil);
            }
            catch (Exception e) { throw new InvalidOperationException("the party or the bag wasn't put back: " + e.Message.Split('\n')[0], e); }
            return n;
        }

        // the field left in a scene's state with nothing running (a script that ended without giving the field back):
        // nothing will change it but a map change
        static bool Dead(string busy) => busy != null && busy.StartsWith("the field's state", StringComparison.Ordinal);

        static bool ScriptRuns()
        {
            var i = Integrator.Instance;
            if (!MapScripts.MainCoreAlive(i)) return false;
            string name = i.scriptName ?? "";
            // a map's own script can run as long as the map with the player in control (Harness.State's "map script")
            return !(name.StartsWith("sc_map_", StringComparison.Ordinal) && Harness.FieldState() == SubSceneManagerMainGame.State.Player);
        }

        // nothing of a scene left: no fight, no VM event, no script, the field the player's
        internal static string Busy()
        {
            if (Harness.InBattle && !Harness.StaleBattle()) return "a battle";
            if (NamingWindow.IsOpen) return "the window that names a character";
            if (NamingWindow.ListIsOpen) return "Namingway's window";
            if (SnesEventRunner.Busy) return "the VM's event";
            if (ScriptRuns()) return "script " + (Integrator.Instance?.scriptName ?? "?");
            var fb = Harness.FieldBusy();
            if (fb != null) return fb;
            var st = Harness.FieldState();
            return st == SubSceneManagerMainGame.State.Player ? null : $"the field's state is {st}";
        }

        static string Objects((int X, int Y) cell)
        {
            var fc = UnityEngine.Object.FindObjectOfType<global::FieldMap>()?.fieldController;
            if (fc?.entityList == null) return "near: not on the field";
            var sb = new StringBuilder("near");
            foreach (var e in fc.entityList)
            {
                var p = e?.Property;
                if (p == null) continue;
                var (x, y) = CellOf(fc, e);
                if (Math.Abs(x - cell.X) + Math.Abs(y - cell.Y) > 2) continue;
                sb.Append($" e{p.EntityId}/{p.ObjectType}@{x},{y}{(Shows(e) ? "" : " hidden")}");
            }
            return sb.ToString();
        }

        static List<int> Ids(string option) => option.Substring(option.IndexOf('=') + 1).Split(',').Select(int.Parse).ToList();

        public static string Command(string[] a)
        {
            string sub = a.Length > 1 ? a[1].ToLowerInvariant() : "status";
            switch (sub)
            {
                case "base":
                    if (SnesEventRunner.State == null) return "error: walk: no event package is loaded";
                    if (phase != Phase.Idle && phase != Phase.Done) return "error: walk: a case runs";
                    basePicture = Take();
                    return $"walk base: map {basePicture.Map}, gil {basePicture.Gil}, {basePicture.Story.Count(v => v != 0)} story flags, " +
                           $"{basePicture.Items.Count} items, party [{string.Join(",", basePicture.Members)}]";
                case "start":
                    {
                        if (basePicture == null) return "error: walk: `snesev walk base` first";
                        if (phase != Phase.Idle && phase != Phase.Done) return $"error: walk {id} runs";
                        if (heldFights >= 2 && Harness.InBattle && !Harness.StaleBattle())
                        {
                            // two cases in a row ended inside a battle nothing ends: the rest of this launch would only
                            // wait on it. Each case left says so at once; the next launch plays them.
                            phase = Phase.Done;
                            return result = $"walk error {(a.Length > 2 ? a[2] : "?")} | the game is held in a battle the walker can't end";
                        }
                        if (a.Length < 7 || !int.TryParse(a[3], out prMap) || !int.TryParse(a[4], out point) || !int.TryParse(a[5], out snesMap))
                            return "error: snesev walk start ID MAP POINT SNESMAP e<entity>[/<entity>...]|c<x>,<y>|enter [bits=HEX] [set=+N,-N] [face=D] [gil=N] [secs=N] [near=X,Y] [fight=own] [party=ID,ID] [down=ID] [leader=ID] [keep] [then] [stand=X,Y] [hold=N] [draw=N,N]";
                        id = a[2];
                        target = a[6].ToLowerInvariant();
                        entities = Array.Empty<int>(); cell = null;
                        if (target.StartsWith("c") && target.Split(',') is { Length: 2 } xy && int.TryParse(xy[0].Substring(1), out int cx) && int.TryParse(xy[1], out int cy))
                            cell = (cx, cy);
                        else if (target != "enter" && !(target.StartsWith("e") && Array.TrueForAll(entities = target.Substring(1).Split('/').Select(t => int.TryParse(t, out int n) ? n : -1).ToArray(), n => n >= 0)))
                            return "error: walk: the target is e<entity id>[/<entity id>...] (the first that is there), c<x>,<y> (a cell the party steps onto) or enter";
                        bitsHex = null; limit = 60f; near = stand = null; purse = 0; walkHold = 8; SnesEventRunner.Draws.Clear(); ownFights = false; SnesEventRouter.HoldNext = true;
                        party = null; down = new List<int>(); leader = 0; keep = false;
                        setBits.Clear();
                        SnesEventPrHost.Faults.Clear();
                        SnesEventPrHost.WalkFacing = -1;
            heldFights = Harness.InBattle && !Harness.StaleBattle() ? heldFights + 1 : 0;
                        foreach (var x in a.Skip(7))
                        {
                            if (x.StartsWith("bits=")) bitsHex = x.Substring(5);
                            else if (x.StartsWith("set="))
                                foreach (var b in x.Substring(4).Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
                                    setBits.Add((int.Parse(b.Substring(1)), b[0] == '+'));
                            else if (x.StartsWith("face=")) SnesEventPrHost.WalkFacing = int.Parse(x.Substring(5));
                            else if (x.StartsWith("gil=")) purse = int.Parse(x.Substring(4));
                            else if (x.StartsWith("secs=")) limit = float.Parse(x.Substring(5), System.Globalization.CultureInfo.InvariantCulture);
                            else if (x == "fight=own") ownFights = true;
                            else if (x == "keep") keep = true;
                            else if (x.StartsWith("hold=")) walkHold = int.Parse(x.Substring(5));
                            else if (x.StartsWith("draw=")) foreach (int n in Ids(x)) SnesEventRunner.Draws.Enqueue(n);
                            else if (x == "then") SnesEventRouter.HoldNext = false;
                            else if (x.StartsWith("party=")) party = Ids(x);
                            else if (x.StartsWith("down=")) down = Ids(x);
                            else if (x.StartsWith("leader=")) leader = Ids(x)[0];
                            else if (x.StartsWith("near=") || x.StartsWith("stand="))
                            {
                                var c = x.Substring(x.IndexOf('=') + 1).Split(',');
                                var at = (int.Parse(c[0]), int.Parse(c[1]));
                                if (x[0] == 'n') near = at; else stand = at;
                            }
                        }
                        lines.Clear(); scripts.Clear();
                        fights = 0; inFight = false; stuckSaid = steppedOff = false; result = ""; dead = 0;
                        Harness.SkipMessages = true;
                        started = Time.realtimeSinceStartup;
                        Go(Phase.Settle);
                        return $"walk {id}: started";
                    }
                case "status":
                    return phase == Phase.Idle ? "walk: none" : phase == Phase.Done ? result : $"walk {id}: {phase} {Time.realtimeSinceStartup - since:0.0} s ({Busy() ?? "free"})";
                case "stop":
                    if (phase == Phase.Idle || phase == Phase.Done) return "walk: none runs";
                    lines.Add("stuck stopped in " + phase);
                    End();
                    Finish();
                    return result;
                default:
                    return "error: snesev walk base | start ... | status | stop";
            }
        }

        // the party on a tilemap cell (the map files' cells), as a warp leaves it
        static void Place(Last.Map.FieldController fc, int x, int y) => SnesEventRunner.Place(fc, x, y);

        // the party taken to the floor of the case's own object, or of a trigger object on its cell: the way in it came by
        // can be on the one under it, and there the walls of that one hold it
        static void ToFloorOf(Last.Map.FieldController fc, FieldEntity own, (int X, int Y) at)
        {
            if (own == null && fc.entityList != null)
                foreach (var e in fc.entityList)
                    if (e != null && e.TryCast<EventTriggerEntity>() != null && CellOf(fc, e) == at) { own = e; break; }
            if (own == null) return;
            var from = SnesEventRunner.Floor(fc.player);
            var to = SnesEventRunner.Floor(own);
            if (SnesEventRunner.ToFloor(fc, to)) lines.Add($"floor {from} to {to}");
        }

        // a cell without an object of its own (a tile trigger the router reads): the party taken to the floor on which its
        // walls let somebody step onto it, when the floor it came in on lets nobody
        static readonly LayerSetting.Layers[] floors = { LayerSetting.Layers.GroundLayer, LayerSetting.Layers.UpperLayer, LayerSetting.Layers.BottomLayer };
        // -> the record's line about it, null when the party stays on its floor
        internal static string ToOpenFloor(Last.Map.FieldController fc, (int X, int Y) at)
        {
            bool Open() => sides.Any(s => SnesEventRunner.OneStep(fc, (at.X + s.X, at.Y + s.Y), at));
            if (Open()) return null;
            var from = SnesEventRunner.Floor(fc.player);
            foreach (var to in floors)
            {
                if (to == from || !SnesEventRunner.ToFloor(fc, to)) continue;
                if (Open()) return $"floor {from} to {to}";
            }
            SnesEventRunner.ToFloor(fc, from);
            return null;
        }

        internal static bool Shows(FieldEntity e) => e.gameObject == null || e.gameObject.activeInHierarchy;

        // the tilemap cell an object of the field stands on
        static (int X, int Y) CellOf(Last.Map.FieldController fc, FieldEntity e) => SnesEventRunner.CellOf(fc, e.transform.position);

        // the party put on the next free cell beside the one it is to step onto. -> false: no side is left
        static readonly (string Key, int X, int Y)[] sides = { ("up", 0, 1), ("down", 0, -1), ("left", 1, 0), ("right", -1, 0) };
        static int walkSide;
        static bool[] walkOpen;     // which sides the room's walls leave open (all of them, when none is)
        // the key that turns the party the way a trigger asks (WalkFacing: 0 up, 1 right, 2 down, 3 left); null: any
        static string AskedKey => SnesEventPrHost.WalkFacing switch { 0 => "up", 1 => "right", 2 => "down", 3 => "left", _ => null };
        // a step from inside a wall never starts, and the party would end the scene there
        static void FirstSide(Last.Map.FieldController fc, (int X, int Y) to)
        {
            walkSide = 0;
            try { walkOpen = Array.ConvertAll(sides, s => (AskedKey ?? s.Key) == s.Key && SnesEventRunner.OneStep(fc, (to.X + s.X, to.Y + s.Y), to)); }
            catch (Exception e) { Kit.Info("[walk] no route search: " + e.Message); walkOpen = new bool[sides.Length]; }
            if (!walkOpen.Any(o => o)) Array.Fill(walkOpen, true);
        }

        static bool NextSide(Last.Map.FieldController fc, (int X, int Y) to)
        {
            while (walkSide < sides.Length)
            {
                var (key, dx, dy) = sides[walkSide++];
                if (AskedKey is { } asked && asked != key || !walkOpen[walkSide - 1]) continue;
                if (!SnesEventRunner.Walkable(fc, fc.player, to.X + dx, to.Y + dy)) continue;
                Place(fc, to.X + dx, to.Y + dy);
                walkKey = key;
                return true;
            }
            return false;
        }

        // a cell the keys can't step onto: the party is put on it and the router asked as a step would ask it, by the
        // cell, then by the object that stands there (the case's own, else the cell's trigger object: the router leaves the
        // step to it, and the game would ask it)
        static FieldEntity stepObject;
        static void Put(Last.Map.FieldController fc, int x, int y)
        {
            Place(fc, x, y);
            if (stepObject == null && fc.entityList != null)
                foreach (var e in fc.entityList)
                    if (e != null && Shows(e) && e.TryCast<EventTriggerEntity>() != null && CellOf(fc, e) == (x, y)) { stepObject = e; break; }
            // (a gate's event comes a moment after its action, which the PR keeps: SnesEventRouter.GateEvent)
            int before = SnesEventRouter.Routed;
            bool routed = SnesEventRouter.Stepped("placed") || stepObject != null &&
                          (SnesEventRouter.Action_Prefix(stepObject) ? SnesEventRouter.Routed > before : SnesEventRunner.Busy);
            lines.Add(routed ? "routed " + SnesEventRouter.LastRoute.Replace(';', ',') : "own nothing answers (placed)");
            Go(Phase.Run);
        }

        static void Go(Phase p)
        {
            phase = p;
            SnesEventRouter.WalkerPlays = true;
            SnesEventRouter.HoldActions = p == Phase.Run;
            SnesEventRouter.HoldTarget = p < Phase.Act ? entities : null;
            since = Time.realtimeSinceStartup;
            quiet = 0;
            frames = 0;
        }

        // what still runs is ended: a fight, the VM's event, the remaster's script
        static string End()
        {
            var o = new List<string>();
            if (Harness.InBattle && !Harness.StaleBattle()) { if (!Harness.BattleOpening()) o.Add((HarnessUnits.KillAll?.Invoke() ?? "")); return string.Join("; ", o); }
            if (SnesEventRunner.Busy) o.Add(SnesEventRunner.Stop());
            if (ScriptRuns()) o.Add(InterpreterCores.EndAll());
            return string.Join("; ", o);
        }

        static void Finish()
        {
            SnesEventRouter.HoldActions = false;
            SnesEventRouter.HoldTarget = null;
            if (InterpreterCores.Held(free: true) is { } held && !stuckSaid)
                lines.Add($"stuck the interpreter never let go of {held}: it takes no script after it");
            var after = Take();
            if (before != null) Differ(before, after, lines);
            for (int i = 0; i < fights; i++) lines.Add("battle");
            foreach (var s in scripts) lines.Add("script " + s);
            foreach (var s in SnesEventPrHost.Faults) lines.Add("stuck " + s);
            if (near != null) lines.Add(Objects(near.Value));
            // which SNES map the room it ended in stands for (the router's choice: its triggers are that map's)
            var here = SnesEventRouter.Current();
            var pkg = SnesEventRunner.Package;
            if (here != null && pkg != null)
                lines.Add($"here {here.Value.SnesMap} {(pkg.Owned.Contains(here.Value.SnesMap) ? "owned" : "unowned")}");
            SnesEventPrHost.WalkFacing = -1;
            heldFights = Harness.InBattle && !Harness.StaleBattle() ? heldFights + 1 : 0;
            result = $"walk done {id} | " + string.Join("; ", lines) + $"; seconds {Time.realtimeSinceStartup - started:0.0}";
            Kit.Info("[walk] " + result);
            phase = Phase.Done;
        }

        // each frame (SnesEventRunner.Update)
        public static void Update()
        {
            if (phase == Phase.Idle || phase == Phase.Done) return;
            try
            {
                if (frames % 30 == 0 && AtTitle()) return;
                Step();
                failing = 0;
            }
            catch (Exception e)
            {
                // an event that ends the game takes the field's own windows with it: asking them throws until the title is there
                if (AtTitle()) return;
                if (failing == 0) failing = Time.realtimeSinceStartup;
                if (phase >= Phase.Act && Time.realtimeSinceStartup - failing < 20f) return;
                failing = 0;
                result = $"walk error {id} | {e.GetType().Name}: {e.Message} in {phase}";
                Kit.Warn("[walk] " + e);
                phase = Phase.Done;
            }
        }

        // an event that ends the game goes back to the title: done, and the last case of its launch
        static bool AtTitle()
        {
            if (phase < Phase.Act || Harness.Scene() != "title") return false;
            lines.Add("ends at the title");
            near = null;
            Finish();
            return true;
        }

        static void Step()
        {
            float now = Time.realtimeSinceStartup, waited = now - since;
            frames++;
            string busy = Busy();
            // a fight: counted once, ended once it plays; a window or a question: action
            bool fight = Harness.InBattle && !Harness.StaleBattle();
            if (fight && !inFight && phase >= Phase.Act) fights++;
            if (fight && !inFight) fightSince = now;
            inFight = fight;
            // the request fights it (autobattle, its own steps); the case waits, and what follows gets its whole time
            if (fight && ownFights) { since = now; return; }
            if (fight && !Harness.BattleOpening() && frames % 45 == 0)
            {
                if (now - fightSince > 20f) { if (!lines.Contains("held battle")) lines.Add("held battle"); EndHard(); }
                else HarnessUnits.KillAll?.Invoke();
            }
            if (busy != null && frames % 12 == 0 && phase != Phase.Warp) Harness.HoldKey("action", 2);
            // the window that names a character takes no action key before a name is entered: the case's own steps may type
            // one (`naming NAME`); else the offered name is taken. Left open, it would hold every case after this one.
            // Namingway's own window renames nobody here: seen, then closed
            if (!NamingWindow.IsOpen && !NamingWindow.ListIsOpen) namingSince = now;
            else if (NamingWindow.ListIsOpen)
            {
                if (now - namingSince > 3f) { namingSince = now; lines.Add("Namingway's window"); NamingWindow.CloseList(); }
            }
            else if (now - namingSince > NamingPatience)
            {
                namingSince = now;
                if (NamingWindow.TakeOffered()) lines.Add("named as offered");
                Harness.HoldKey("action", 2);
            }
            if (phase >= Phase.Act)
            {
                string name = MapScripts.MainCoreAlive(Integrator.Instance) ? Integrator.Instance.scriptName : null;
                if (!string.IsNullOrEmpty(name) && !name.StartsWith("sc_map_", StringComparison.Ordinal) && !scripts.Contains(name) && scripts.Count < 8)
                    scripts.Add(name);
            }
            switch (phase)
            {
                case Phase.Settle:
                    // the case before left something running: ended, then the base's flags
                    if (busy != null && busy != "no field map")
                    {
                        if (waited > 1f && frames % 30 == 0) End();
                        if (waited < (Dead(busy) ? 3f : 30f)) return;
                        if (!Dead(busy)) lines.Add("unsettled " + busy);      // (a dead scene state: the warp below ends it)
                    }
                    // it left the party on a vehicle: off it first, as an event's own warp does (from FF IV's airships a room
                    // never finishes opening, and no case after that one would run)
                    if (!steppedOff && SnesEventRunner.Host?.Quantity(null, "riding") is int ridden && ridden > 0
                        && SnesEventRunner.Package?.RideOff.ContainsKey(ridden) == true)
                    {
                        steppedOff = true;
                        lines.Add($"off vehicle {ridden}: {HarnessFixture.Dismount()}");
                        return;
                    }
                    Restore();
                    before = target == "enter" ? Take() : null;
                    if (snesMap >= 0) SnesEventRouter.Arrived(prMap, snesMap);
                    string err = Harness.WarpNow(prMap, point);
                    if (err != null) { lines.Add("stuck " + err); Finish(); return; }
                    Go(Phase.Warp);
                    return;
                case Phase.Warp:
                    // the map change shows as the field leaving the player's hands, or as the map id itself
                    if (MapScripts.MapId == prMap && (busy != null || waited > 0.5f)) { Go(Phase.Arrive); return; }
                    if (waited > 20f) { lines.Add($"stuck the warp to map {prMap} point {point} never started (map {MapScripts.MapId})"); Finish(); }
                    return;
                case Phase.Arrive:
                    // the room's own load script and the mod's entrance event run to their end
                    quiet = busy == null ? quiet + 1 : 0;
                    if (quiet < 20)
                    {
                        if (waited < limit) return;
                        lines.Add("stuck on entering: " + busy + ", " + InterpreterCores.Describe(true).Replace(';', ','));
                        End();
                        if (target != "enter") { Go(Phase.Act); return; }
                        Finish();
                        return;
                    }
                    if (target == "enter") { lines.Add("entered"); Finish(); return; }
                    Go(Phase.Act);
                    return;
                case Phase.Act:
                    {
                        if (busy != null && waited < 10f) return;      // a stuck entrance scene being ended
                        // The warp cleared the room's temporary switches. A standalone trigger test
                        // starts inside the room, after the player operated the switches it asks for.
                        // Keep real entrances and continuations, and never restore the whole snapshot.
                        if (!keep && target != "enter" && SnesEventRunner.Dialect?.LoadClears is { Length: > 0 } cleared)
                            foreach (var b in setBits)
                                if (cleared.Contains(b.Bit)) SnesEventRunner.State?.SetBit(b.Bit, b.On);
                        before = Take();
                        var fc = UnityEngine.Object.FindObjectOfType<global::FieldMap>()?.fieldController;
                        var ep = UnityEngine.Object.FindObjectOfType<global::MainGame>()?.eventProcedure;
                        stepObject = null;
                        FieldEntity hit = null;
                        if (cell == null)
                        {
                            // (of several, the first that shows; else the first that is there at all)
                            if (fc?.entityList != null)
                                foreach (int id in entities)
                                    foreach (var e in fc.entityList)
                                        if (e?.Property != null && e.Property.EntityId == id &&
                                            (hit == null || !Shows(hit) && Shows(e))) hit = e;
                            if (hit == null || ep == null) { lines.Add("absent"); Finish(); return; }
                            if (!Shows(hit)) lines.Add("hidden");
                            else if (hit.TryCast<EventTriggerEntity>() != null)
                            {
                                // an object the party steps on: walked onto like a bare cell, so the game itself asks for it
                                stepObject = hit;
                                cell = CellOf(fc, hit);
                            }
                        }
                        if (cell is { } to)
                        {
                            // a step trigger by cell: the party beside the cell, then one step onto it with the key held,
                            // so the game's own step report starts the router (SnesEventRouter.Stepped)
                            if (fc?.player == null) { lines.Add("absent"); Finish(); return; }
                            ToFloorOf(fc, stepObject, to);
                            if (stepObject == null && ToOpenFloor(fc, to) is { } floor) lines.Add(floor);
                            walkRouted = SnesEventRouter.Routed; walkRoute = SnesEventRouter.LastRoute; walkTaps = 0;
                            walkKey = null;
                            if (!SnesEventRunner.Walkable(fc, fc.player, to.X, to.Y))
                            {
                                if (stepObject != null) { Put(fc, to.X, to.Y); return; }
                                lines.Add("stuck the party can't step on the cell (the room's own collision)");
                                Finish();
                                return;
                            }
                            FirstSide(fc, to);
                            if (!NextSide(fc, to))
                            {
                                // no cell to step from: the party put on it, and the router asked as a step would
                                Put(fc, to.X, to.Y);
                                return;
                            }
                            Go(Phase.Walk);
                            return;
                        }
                        // the party beside it, as the player who sets it off stands (a script that turns or steps the party
                        // starts from there)
                        try
                        {
                            var player = fc.player;
                            if (player != null && stand is { } own) Place(fc, own.X, own.Y);
                            else if (player != null)
                                player.transform.position = new Vector3(hit.transform.position.x, hit.transform.position.y, player.transform.position.z);
                            if (player != null) ToFloorOf(fc, hit, CellOf(fc, hit));
                        }
                        catch (Exception) { }
                        int routed = SnesEventRouter.Routed;
                        var act = ep.RequestEntityAction(hit);
                        lines.Add(SnesEventRouter.Routed > routed ? "routed " + SnesEventRouter.LastRoute.Replace(';', ',')
                                  : "own " + (act == null ? "no action" : "action started"));
                        Go(Phase.Run);
                        return;
                    }
                case Phase.Walk:
                    {
                        var at = SnesEventRunner.PlayerCell();
                        bool there = at != null && cell != null && at.Value == cell.Value;
                        if (SnesEventRouter.Routed > walkRouted)
                        {
                            lines.Add("routed " + SnesEventRouter.LastRoute.Replace(';', ','));
                            Go(Phase.Run);
                            return;
                        }
                        if (busy != null && waited > 0.5f)
                        {
                            // something of the game's own took the step (a door, a script)
                            // (why the router left it: nothing said, the game never asked it)
                            lines.Add($"own action started ({(SnesEventRouter.LastRoute == walkRoute ? "the router wasn't asked" : SnesEventRouter.LastRoute.Replace(';', ','))})");
                            Go(Phase.Run);
                            return;
                        }
                        // one tap a cell: a hold asked again every frame never starts (it begins on the next frame)
                        if (!there && waited < 3f) { if (walkTaps++ % 45 == 0) Harness.HoldKey(walkKey, walkHold); return; }
                        if (there && quiet++ < 30) return;       // on the cell: the step's report comes when it ends
                        if (there) { lines.Add("own nothing answers"); Go(Phase.Run); return; }
                        // (a door's cell lets the party in from one side only)
                        var wfc = UnityEngine.Object.FindObjectOfType<global::FieldMap>()?.fieldController;
                        if (cell != null && wfc?.player != null && NextSide(wfc, cell.Value)) { walkTaps = 0; Go(Phase.Walk); return; }
                        // the walk didn't get there (a cell the keys can't reach from its neighbours): the party is put
                        // on it and the router asked as a step would ask it; the record says so
                        lines.Add($"placed the walk stopped at {at?.X},{at?.Y}");
                        if (cell != null && wfc != null) Put(wfc, cell.Value.X, cell.Value.Y);
                        else { lines.Add("own nothing answers"); Go(Phase.Run); }
                        return;
                    }
                case Phase.Run:
                    quiet = busy == null ? quiet + 1 : 0;
                    if (quiet >= 30) { Finish(); return; }
                    dead = Dead(busy) ? dead + 1 : 0;
                    if (waited < limit && dead < 600) return;       // (600 frames of a dead scene state: it stays)
                    if (!stuckSaid) lines.Add("stuck " + busy + ", " + (SnesEventRunner.Busy ? SnesEventRunner.StatusLine() : InterpreterCores.Describe(true)).Replace(';', ','));
                    stuckSaid = true;
                    if (frames % 30 == 0) End();
                    if (waited < limit + 15f && Busy() != null) return;     // a fight being ended: its windows closed
                    Finish();
                    return;
            }
        }
    }
}
#endif
