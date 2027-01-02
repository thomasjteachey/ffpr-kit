#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using Last.Entity.Field;
using Last.Interpreter;
using Last.Management;
using Last.Map;
using UnityEngine;
using FieldController = Last.Map.FieldController;

namespace PrKit.Events
{
    // A port's story played on, stop by stop, as a player plays it (tools/audit/story.py; docs/port-audit.md "The story
    // run"): the walk to a stop is skipped, the last step or the talk is real, and nothing is ever put back. The walker
    // (SnesEventWalker) is its opposite: each of its cases starts from the same state, its fights are ended for it.
    //
    //   snesev play on|off                    on: the events' battles keep the monsters' own HP (off: a test's weak ones)
    //   snesev play names on|off              on: a window that names a character takes the name it offers (off: the run's own
    //                                         steps type one)
    //   snesev play ID TARGET [side=above|below|left|right] [stand=X,Y] [face=up|down|left|right] [follow] [loose] [secs=N] [idle=N] [buy=CONTENT[xN],..]
    //     [party=WHO,WHO/WHO,..] [in=MAP:X,Y ..] [from=MAP:X,Y ..] [or=X,Y[/X,Y..]] [to=MAP[/MAP..]]
    //     to: the rooms it ends in: a party that is still where it began waits there for what comes on a clock (Expect seconds)
    //     [door=MAP:X,Y:MAP ..]: doors between the rooms of in=: taken first when who the stop is for isn't in this one
    //     from: the rooms the stop begins in: a party an earlier stop left elsewhere is taken to the first ("taken to")
    //                                         the next stop, started once the field is the player's. Cells are the room's
    //                                         tilemap cells. TARGET:
    //       c<x>,<y>        the party beside the cell, then a step onto it with the direction key held (a door, a step
    //                       trigger, a pit)
    //       e<id>[/<id>]    somebody or something: the party beside it, turned to it by its key, the action key pressed;
    //                       an object one steps on: its cell (of several, the first that is there)
    //       n<x>,<y>        the one who stands nearest to the cell (4 cells at most), as an entity: for a route that knows
    //                       where somebody stood in the SNES game and not who that is here
    //       a<x>,<y>        the action key, the party beside the cell and turned to it (what has no object of its own)
    //       follow          for an entity that moves, plan again when it walks away during the approach
    //       tame            the room's people who walk about are taken away first (guards that throw the party out at a touch)
    //       loose           others walk into the party on the way: after such a fight the stop goes on
    //       ride            the action key at the nearest vehicle of this map
    //       fly<x>,<y>      the vehicle ridden steered to the cell by the direction keys
    //       land            the action key until the party is on foot (off a chocobo: the cancel key)
    //       free            nothing: only waits until the field is the player's
    //       wait            nothing, until something begins by itself (a scene on a clock)
    //                                         or: other cells for the step, taken when only there something waits for one
    //                                         side: where the party stands beside the target (default: the first side it can
    //                                         get to); stand, face: a cell and a direction of the stop's own (over a counter)
    //   snesev play status                    "play ID: <phase>" while it runs; "play done ID | line; line; ..." or
    //                                         "play failed ID | why; ..." after
    //   snesev play stop                      no more of it (the scene stays as it is)
    //
    // The record: from M X,Y (where the party was), way N (the steps the game's own route search takes from there to
    // where the stop starts, floors and stairs included) or "way none" (a look: it may be shut in, or the search fooled by
    // a bridge), what it did, then what changed (SnesEventWalker's lines), the fights and scripts, riding, song, screen
    // (when it isn't clear), and "here" as the walker's.
    public static class SnesEventStory
    {
        enum Phase { Idle, Ready, Turn, Act, Step, Fly, Switch, Run, Done }

        public static bool On { get; private set; }

        static Phase phase = Phase.Idle;
        static string id = "", target = "", result = "";
        static int[] entities = Array.Empty<int>();
        static (int X, int Y)? cell, stand, home;    // home: where the other game's room has the person who was met far from there
        static string side, face;
        static float limit, since, started;
        static int frames, quiet, fights, tries, routed, ridingThen, inScene, noField, engineErrors;
        static float idle, idled;       // wait idle=: seconds of the game's clock to do nothing for, and those gone by
        static bool inFight, failed, follow, loose, tame, offered, onCell;     // onCell: a scene began on the stop's own cell
        static float namingSince;
        static readonly List<string> lines = new List<string>(), scripts = new List<string>();
        static readonly Queue<(int X, int Y, string Key)> stands = new Queue<(int, int, string)>();
        static (int X, int Y, string Key) at;
        static SnesEventWalker.Picture before;

        // the sides of a cell: the word for it, where that is, and the key that goes from there to the cell
        static readonly (string Word, int X, int Y, string Key)[] Sides =
            { ("below", 0, 1, "up"), ("above", 0, -1, "down"), ("right", 1, 0, "left"), ("left", -1, 0, "right") };

        static FieldController Field => FieldMaps.Controller;
        // the airship asks up (climb) or down (land)
        static FieldPlayerKeyTwoStepController Arrows
        {
            get
            {
                if (Field?.FieldPlayerControllerList is { } all)
                    foreach (var c in all)
                        if (c != null && c.InputEnable && c.TryCast<FieldPlayerKeyTwoStepController>() is { } two) return two;
                return null;
            }
        }
        const int Chocobo = 3;
        static int Riding => SnesEventRunner.Host.Quantity(null, "riding") ?? 0;
        internal static bool Running => Playing;
        static bool Playing => phase != Phase.Idle && phase != Phase.Done;

        // what the game's own part has to say about the stop under way
        internal static void Note(string line) { if (Playing) lines.Add(line); }

        static (int X, int Y) Cell(string s)
        {
            var c = s.Split(',');
            return (int.Parse(c[0]), int.Parse(c[1]));
        }

        public static string Command(string[] a)
        {
            string sub = a.Length > 1 ? a[1] : "status";
            switch (sub)
            {
                case "names":
                    offered = a.Length > 2 && a[2] == "on";
                    return "play names " + (offered ? "as offered" : "by the run");
                case "on": case "off": On = sub == "on"; return "play " + sub;
                case "rolls": return StoryRolls.Tell(a.Skip(2));
                case "status":
                    return phase == Phase.Idle ? "play: none" : phase == Phase.Done ? result
                        : $"play {id}: {phase} {Time.realtimeSinceStartup - since:0.0} s ({SnesEventWalker.Busy() ?? "free"})";
                case "stop":
                    if (!Playing) return "play: none runs";
                    Fail("stopped in " + phase);
                    return result;
            }
            if (Playing) return $"error: play {id} runs";
            if (a.Length < 3) return "error: snesev play on|off | ID TARGET [side=..] [stand=X,Y] [face=..] [follow] [tame] [secs=N] [idle=N] [buy=CONTENT[xN],..] [party=WHO,WHO/WHO,..] [in=MAP:X,Y ..] [from=MAP:X,Y ..] [door=MAP:X,Y:MAP ..] [or=X,Y/..] [by=SCRIPT/..] [home=X,Y] | status | stop";
            id = sub;
            target = a[2].ToLowerInvariant();
            entities = Array.Empty<int>();
            cell = stand = home = null; met = IntPtr.Zero; side = face = null; limit = 90f; idle = 0f; misses = 0; follow = loose = tame = onCell = false; again = 0; goal = Array.Empty<int>(); rooms.Clear(); starts.Clear(); within.Clear(); lead = null; taken = null; buys.Clear(); inShop = inParties = 0; parties = null; others = Array.Empty<(int, int)>(); mine = Array.Empty<int>();
            if (target[0] is 'c' or 'a' or 'n' && target.Contains(',')) cell = Cell(target.Substring(1));
            else if (target.StartsWith("fly") && target.Contains(',')) cell = Cell(target.Substring(3));
            else if (target[0] == 'e' && target.Length > 1 && char.IsDigit(target[1])) entities = target.Substring(1).Split('/').Select(int.Parse).ToArray();
            else if (target is not ("ride" or "land" or "climb" or "deck" or "free" or "wait" or "veldt" or "switch")) return "error: play: the target is c<x>,<y>, a<x>,<y>, n<x>,<y>, e<id>[/<id>...], ride, fly<x>,<y>, land, climb, deck, switch, wait, veldt or free";
            foreach (var x in a.Skip(3))
            {
                string v = x.Substring(x.IndexOf('=') + 1);
                if (x.StartsWith("side=")) side = v;
                else if (x.StartsWith("face=")) face = v;
                else if (x == "follow") follow = true;
                else if (x == "loose") loose = true;
                else if (x == "tame") tame = true;
                else if (x.StartsWith("stand=")) stand = Cell(v);
                else if (x.StartsWith("in=")) rooms[int.Parse(v.Split(':')[0])] = Cell(v.Split(':')[1]);
                else if (x.StartsWith("from=")) starts.Add((int.Parse(v.Split(':')[0]), Cell(v.Split(':')[1])));
                else if (x.StartsWith("door=") && v.Split(':') is { Length: 3 } d) within.Add((int.Parse(d[0]), Cell(d[1]), int.Parse(d[2])));
                else if (x.StartsWith("buy="))
                    foreach (var one in v.Split(',')) { var c = one.Split('x'); buys.Add((int.Parse(c[0]), c.Length > 1 ? int.Parse(c[1]) : 1)); }
                else if (x.StartsWith("by=")) mine = v.Split('/').Select(int.Parse).ToArray();
                else if (x.StartsWith("home=")) home = Cell(v);
                else if (x.StartsWith("to=")) goal = v.Split('/').Select(int.Parse).ToArray();
                else if (x.StartsWith("or=")) others = v.Split('/').Select(Cell).ToArray();
                else if (x.StartsWith("party=")) parties = v.Split('/').Select(g => g.Split(',', StringSplitOptions.RemoveEmptyEntries).Select(int.Parse).ToArray()).ToArray();
                else if (x.StartsWith("idle=")) { idle = float.Parse(v, System.Globalization.CultureInfo.InvariantCulture); idled = 0f; }
                else if (x.StartsWith("secs=")) limit = float.Parse(v, System.Globalization.CultureInfo.InvariantCulture);
                else return $"error: play: {x}?";
            }
            if (side != null && !Sides.Any(s => s.Word == side)) return "error: play: side=above|below|left|right";
            if (mine.Length > 0 && entities.Length > 0 && stand == null) (follow, misses) = (true, 5);     // (they roam; out of reach at the start is no reason to wait)
            if (follow && (entities.Length == 0 || stand != null)) return "error: play: follow needs an entity and no fixed stand";
            lines.Clear(); scripts.Clear(); stands.Clear(); tried.Clear(); at = default; floor = null; doors = 0; offFirst = false;
            fights = 0; inFight = failed = expecting = false; result = "";
            On = true;
            Harness.SkipMessages = true;
            engineErrors = HarnessUnityErrors.Distinct;
            started = Time.realtimeSinceStartup;
            Go(Phase.Ready);
            return $"play {id}: started";
        }

        static void Go(Phase p)
        {
            phase = p;
            since = Time.realtimeSinceStartup;
            frames = quiet = 0;
        }

        static void Fail(string why)
        {
            failed = true;
            lines.Insert(0, why.Replace(';', ','));
            Finish();
        }

        static void Finish()
        {
            var after = SnesEventWalker.Take();
            HarnessPicture.Log(id, "after");
            SceneCast.Log(id);
            if (before != null) SnesEventWalker.Differ(before, after, lines);
            for (int i = 0; i < fights; i++) lines.Add("battle");
            foreach (var e in HarnessUnityErrors.Since(engineErrors)) lines.Add("engine error " + e.Replace(';', ','));
            foreach (var s in scripts) lines.Add("script " + s);
            if (Riding is var r && r != 0) lines.Add($"riding {r}");
            var audio = AudioManager.Instance;
            lines.Add("song " + (audio != null && audio.IsPlaying(BgmChannel.Primary) ? audio.GetPlayingBgmId(BgmChannel.Primary) : 0));
            if (Screen() is { } dark) lines.Add("screen " + dark);
            if (Field?.player is { } p && !SnesEventWalker.Shows(p)) lines.Add("player hidden");
            var here = SnesEventRouter.Current();
            var pkg = SnesEventRunner.Package;
            if (here != null && pkg != null) lines.Add($"here {here.Value.SnesMap} {(pkg.Owned.Contains(here.Value.SnesMap) ? "owned" : "unowned")}");
            lines.Add($"at {MapScripts.MapId} {after.Cell.X},{after.Cell.Y}");
            before = null;
            result = $"play {(failed ? "failed" : "done")} {id} | " + string.Join("; ", lines) + $"; seconds {Time.realtimeSinceStartup - started:0.0}";
            Kit.Info("[play] " + result);
            phase = Phase.Done;
        }

        // The shop a scene opens is told (its wares: "content:price ..."), sells what buy= asks for and is left again. The game's
        // own part sets these: the open shop's wares, "" while it opens, null when none is; one bought, null or what kept it from it
        public static Func<string> ShopWares;
        // A window the run's own steps work (the Coliseum's wagers): no key of the player's own. The game's part sets it
        public static Func<bool> HandsOff;
        public static Func<int, string> ShopBuy;
        static readonly List<(int Content, int Count)> buys = new();
        static int inShop;

        static bool Shopping()
        {
            string wares = ShopWares?.Invoke();
            if (wares == null) { inShop = 0; return false; }
            if (wares == "" && inShop == 0) return true;
            if (++inShop == 20)
            {
                lines.Add("shop " + wares);
                foreach (var (content, count) in buys)
                    for (int i = 0; i < count; i++)
                        if (ShopBuy(content) is { } why) { lines.Add($"no {content} bought: {why.Replace(';', ',')}"); break; }
                buys.Clear();
            }
            if (inShop > 40 && inShop % 12 == 0) Harness.HoldKey("cancel", 2);
            return true;
        }

        // The menu that makes the parties, which a scene opens, makes those of party= (none given: as they stand) and closes. The
        // game's own part sets it: null when no such menu is open; told to make them, what the parties are then
        public static Func<bool, int[][], string> PartyMenu;
        static int[][] parties;
        static int again, fightsThen;       // loose: how often the stop went on, and the fights before
        static int inParties;

        static bool Organizing()
        {
            if (PartyMenu?.Invoke(false, null) == null) { inParties = 0; return false; }
            if (++inParties == 30)
            {
                lines.Add("party menu " + PartyMenu(true, parties));
                parties = null;
            }
            return true;
        }

        static readonly string[] DeckKeys = { "shortcut", "menu", "select", "pageup", "pagedown", "cancel" };   // (cancel lands the ship)
        static readonly string[] SwitchKeys = { "pageup", "switchleft", "pagedown", "switchright", "select" };
        static string walkers;
        static string Walkers() => string.Join(",", PartyState.Members().Select(c => c.characterStatusId));

        // Whether something carries the party: a belt, a crane or a lift moves it on while the field says it is the player's.
        // Stood still for a third of a second is off it (a belt's corner, a crane that turns).
        static Vector3 stoodAt;
        static float stoodSince;
        static bool Carried()
        {
            if (Riding > 1 || Field?.player is not { } party) return false;     // (an airship sways where it hangs)
            var here = party.transform.position;
            if (here != stoodAt) { stoodAt = here; stoodSince = Time.time; }
            return Time.time - stoodSince < 0.35f;
        }

        // the screen when it isn't clear: a fade that was left on
        static string Screen()
        {
            try { return Il2CppSystem.Fade.FadeManager.Instance is { } f && f.IsStateFadeOut() ? "faded out" : null; }
            catch (Exception) { return null; }
        }

        // the steps from one cell to another over the room's floors and stairs, by the game's own search (a tap on the
        // field walks by it); -1: no way it knows
        // overTo: the floor the last cell is on, where a stair or a bridge leads onto another than the party's
        static int Way(FieldController fc, (int X, int Y) from, (int X, int Y) to, float? overTo = null)
        {
            if (from == to && overTo == null) return 0;
            var o = SnesEventRunner.Origin(fc);
            var field = fc.Cast<Last.Map.IMapAccessor>();
            float z = MapRouteSearcher.EntityWorldPositionToCellPosition(field, fc.player).z;
            try
            {
                var way = MapRouteSearcher.Search(field, new Vector3(from.X - o.X, from.Y - o.Y, z), new Vector3(to.X - o.X, to.Y - o.Y, overTo ?? z), true);
                return way == null || way.Count == 0 ? -1 : way.Count;
            }
            catch (Exception) { return -1; }        // (a world map, or a cell off the room's edge: its search throws)
        }

        // `snesev way X,Y [X,Y ...]`: from the party's cell to each of these: the steps onto it, and to the nearest cell
        // beside it ("5,3 12/11"; -1: no way)
        internal static string Ways(string[] a)
        {
            var fc = Field;
            if (fc?.player == null) return "error: not on the field";
            var from = SnesEventRunner.PlayerCell() ?? (-1, -1);
            string One((int X, int Y) to)
            {
                int on = Way(fc, from, to);
                int by = Sides.Select(s => Way(fc, from, (to.X + s.X, to.Y + s.Y))).Where(n => n >= 0).DefaultIfEmpty(-1).Min();
                return $"{to.X},{to.Y} {on}/{by}";
            }
            return $"way from {from.Item1},{from.Item2}: " + string.Join(", ", a.Skip(1).Select(Cell).Select(One));
        }

        // the places the stop can start from, the ones the party can walk to first, and the record's line about the way
        static void Plan(FieldController fc, (int X, int Y) to, bool step)
        {
            var from = SnesEventRunner.PlayerCell() ?? (-1, -1);
            // (a hall over the floor its side door is on: the party goes on to the floor that has a way onto the cell)
            // (not where a door stands on the party's own floor: no side of a sideways stair is open, and on another floor it leads nowhere)
            if (step && !OnCell(fc).Any(e => e.TryCast<EventTriggerEntity>() != null && SnesEventRunner.Floor(e) == SnesEventRunner.Floor(fc.player))
                && SnesEventWalker.ToOpenFloor(fc, to) is { } opened) lines.Add(opened);
            var able = new List<(int X, int Y, string Key, int Way)>();
            if (stand is { } own)
                able.Add((own.X, own.Y, face ?? Sides.FirstOrDefault(s => (to.X + s.X, to.Y + s.Y) == own).Key, Way(fc, from, own)));
            else
                foreach (var s in Sides)
                {
                    var c = (to.X + s.X, to.Y + s.Y);
                    if (side != null && side != s.Word || !SnesEventRunner.Walkable(fc, fc.player, c.Item1, c.Item2) && c != from) continue;
                    // (a step needs an open edge between the two cells; a word doesn't: a chest or a counter is no floor)
                    if (step && !SnesEventRunner.OneStep(fc, c, to)) continue;
                    able.Add((c.Item1, c.Item2, s.Key, Way(fc, from, c)));
                }
            bool shut = able.Count == 0;
            if (step && shut && stand == null)      // (its cell's edges say no: the key is tried all the same)
                foreach (var s in Sides.Where(s => side == null || side == s.Word))
                    if (SnesEventRunner.Walkable(fc, fc.player, to.X + s.X, to.Y + s.Y)) able.Add((to.X + s.X, to.Y + s.Y, s.Key, Way(fc, from, (to.X + s.X, to.Y + s.Y))));
            // a sideways stair: a step to the side goes a cell up or down with it
            if (step && stand == null && (shut || !able.Any(c => c.Way >= 0)))
                foreach (var (dx, key, word) in new[] { (-1, "right", "left"), (1, "left", "right") })
                    foreach (int dy in new[] { -1, 1 })
                    {
                        var c = (X: to.X + dx, Y: to.Y + dy);
                        if ((side == null || side == word) && SnesEventRunner.Walkable(fc, fc.player, c.X, c.Y))
                            able.Add((c.X, c.Y, key, Way(fc, from, c)));
                    }
            floor = null;
            if (step && stand == null && !able.Any(c => c.Way >= 0) && Over(fc, from, to) is { Count: > 0 } over) able = over;
            // (no side of it is open on any floor: the top of a stair. Each try starts on the door's floor, which a try before may have left)
            if (step && shut && floor == null && stand == null && OnCell(fc).Where(e => e.TryCast<EventTriggerEntity>() != null).Select(SnesEventRunner.Floor).Distinct().ToArray() is { Length: 1 } doorOn) { floor = doorOn[0]; lines.Add($"from {floor}"); }
            // each pursuit must start within walking distance, unless none has for a while (the way search knows one floor)
            if (follow && (misses = able.Any(c => c.Way >= 0) ? 0 : misses + 1) is > 0 and < 6) able.RemoveAll(c => c.Way < 0);
            foreach (var c in able.OrderBy(c => c.Way < 0).ThenBy(c => c.Way)) stands.Enqueue((c.X, c.Y, c.Key));
            int best = able.Where(c => c.Way >= 0).Select(c => c.Way).DefaultIfEmpty(-1).Min();
            if ((best >= 0 ? $"way {best}" : "way none") is var way && lines.LastOrDefault() != way) lines.Add(way);
        }

        // The places beside a cell on the room's other floors, the first floor the party can walk to (a bridge it goes over,
        // a path under one): their floor is `floor`, and the party is on its own again.
        static LayerSetting.Layers? floor;
        static int doors;
        static readonly Dictionary<int, (int X, int Y)> rooms = new Dictionary<int, (int X, int Y)>();     // in=MAP:X,Y: the target's cell in that room
        static readonly List<(int Map, (int X, int Y) Cell)> starts = new List<(int, (int, int))>();     // from=MAP:X,Y: where the stop begins
        static readonly List<(int Map, (int X, int Y) Cell, int To)> within = new List<(int, (int, int), int)>();     // door=MAP:X,Y:MAP
        static (string Target, (int X, int Y)? Cell, int To)? lead;     // whom the stop is for, while the party goes through such a door
        static (int Map, (int X, int Y) Cell)? taken;     // the room the party is being taken to
        // A party that an earlier stop left in another room goes to the one this stop begins in, or every stop after it
        // would be played in the wrong place. -> true: on the way there
        static bool Taken()
        {
            if (taken is { } to)
            {
                if (MapScripts.MapId != to.Map) { if (Time.realtimeSinceStartup - since > 30f) Fail($"the party never came to {to.Map}"); return phase != Phase.Done; }
                SnesEventRunner.Place(Field, to.Cell.X, to.Cell.Y);
                taken = null;
                return false;
            }
            int here = MapScripts.MapId;
            if (starts.Count == 0 || Riding != 0 || starts.Any(s => s.Map == here) || rooms.ContainsKey(here)) return false;
            taken = starts[0];
            lines.Add($"taken to {starts[0].Map} from {here}");
            if (Harness.WarpNow(starts[0].Map, 1) is { } why) { Fail(why); return true; }
            Go(Phase.Ready);
            return true;
        }
        static readonly List<string> tried = new List<string>();    // each place the stop was tried from, and where the party got
        static List<(int X, int Y, string Key, int Way)> Over(FieldController fc, (int X, int Y) from, (int X, int Y) to)
        {
            var mine = SnesEventRunner.Floor(fc.player);
            var field = fc.Cast<Last.Map.IMapAccessor>();
            var able = new List<(int X, int Y, string Key, int Way)>();
            foreach (var other in new[] { LayerSetting.Layers.GroundLayer, LayerSetting.Layers.UpperLayer, LayerSetting.Layers.BottomLayer })
            {
                if (other == mine || !SnesEventRunner.ToFloor(fc, other)) continue;
                float z = MapRouteSearcher.EntityWorldPositionToCellPosition(field, fc.player).z;
                var there = Sides.Where(s => (side == null || side == s.Word) && SnesEventRunner.OneStep(fc, (to.X + s.X, to.Y + s.Y), to)).ToArray();
                SnesEventRunner.ToFloor(fc, mine);
                foreach (var s in there)
                    if (Way(fc, from, (to.X + s.X, to.Y + s.Y), z) is >= 0 and var way) able.Add((to.X + s.X, to.Y + s.Y, s.Key, way));
                if (able.Count == 0) continue;
                floor = other;
                lines.Add($"over to {other}");
                break;
            }
            return able;
        }

        // the party on the next place of the plan. -> false: none is left
        static bool Next(FieldController fc, FieldEntity who)
        {
            if (at.Key != null) tried.Add($"{at.Key} from {at.X},{at.Y} to {SnesEventRunner.PlayerCell()?.ToString() ?? "?"}");
            if (stands.Count == 0) return false;
            at = stands.Dequeue();
            if (SnesEventRunner.PlayerCell() != (at.X, at.Y)) SnesEventRunner.Place(fc, at.X, at.Y);
            if (who != null) SnesEventRunner.ToFloor(fc, SnesEventRunner.Floor(who));
            else if (floor is { } on) SnesEventRunner.ToFloor(fc, on);
            else if (target[0] == 'a' && OnCell(fc) is { Count: > 0 } things && !things.Any(e => SnesEventRunner.Floor(e) == SnesEventRunner.Floor(fc.player)))
                SnesEventRunner.ToFloor(fc, SnesEventRunner.Floor(things[0]));       // (a chest on the ground under a gallery the party came along)
            routed = SnesEventRouter.Routed;
            tries = 0;
            return true;
        }

        static int misses;
        static bool offFirst;
        // The floor switch on the target's cell whose script for stepping off answered the step onto it, and not its own: a scene
        // had carried the party across it (a fall). Somebody who walks there has that behind them.
        // (the game's own: a floor switch with a script for stepping off, and the end of that step)
        public static Func<FieldEntity, int> LeaveScript;
        public static Action<FieldEntity> LeftFloor;
        static FieldEntity Unpressed(FieldController fc)
        {
            bool ran(int id) => id > 0 && Master.Get<Last.Data.Master.Script>(id)?.ScriptName is { Length: > 0 } name && scripts.Contains(name);
            foreach (var e in OnCell(fc))
                if (LeaveScript != null && ran(LeaveScript(e)) && !(e.Property.TryCast<PropertyEvent>() is { } its && ran(its.ScriptId))) return e;
            return null;
        }

        static (int X, int Y)[] others = Array.Empty<(int, int)>();
        // whether something waits for a step onto the cell
        static bool Waits(FieldController fc, (int X, int Y) at)
        {
            if (fc.entityList != null)
                foreach (var e in fc.entityList)
                    if (e?.Property != null && e.TryCast<EventTriggerEntity>() != null && SnesEventRunner.CellOf(fc, e.transform.position) == at) return true;
            return false;
        }

        // who and what is on the target's cell
        static List<FieldEntity> OnCell(FieldController fc)
        {
            var here = new List<FieldEntity>();
            if (cell is { } to && fc?.entityList != null)
                foreach (var e in fc.entityList)
                    if (e?.Property != null && e.Pointer != fc.player.Pointer && SnesEventRunner.CellOf(fc, e.transform.position) == to) here.Add(e);
            return here;
        }

        // the same in words, for a stop that found nothing there
        static string There(FieldController fc)
        {
            if (cell is not { } to || fc?.player == null) return "no room";
            var here = OnCell(fc).Select(e => $"{e.GetIl2CppType().Name} {e.Property.EntityId}{(SnesEventWalker.Shows(e) ? "" : " hidden")} on {SnesEventRunner.Floor(e)}");
            return $"at {to.X},{to.Y}: {string.Join(", ", here.DefaultIfEmpty("nothing"))}; the party on {SnesEventRunner.Floor(fc.player)}";
        }

        static IntPtr met;      // the very one a "n" stop found nearest: several things of a room can have no number (0)

        static FieldEntity Find(FieldController fc)
        {
            FieldEntity hit = null;
            if (met != IntPtr.Zero && fc?.entityList != null)
                foreach (var e in fc.entityList)
                    if (e?.Property != null && e.Pointer == met && entities.Contains(e.Property.EntityId)) return e;
            if (fc?.entityList != null)
                foreach (int want in entities)
                    foreach (var e in fc.entityList)
                        if (e?.Property != null && e.Property.EntityId == want && (hit == null || !SnesEventWalker.Shows(hit) && SnesEventWalker.Shows(e))) hit = e;
            return hit;
        }

        const int Near = 5, Strolled = 12;      // cells from where somebody stands on the other game, or, if they walk about, may have walked
        static int[] mine = Array.Empty<int>();  // the scripts that do to the story what the stop does on the other game (by=)

        static FieldEntity Nearest(FieldController fc, (int X, int Y) to) =>
            (mine.Length > 0 ? Nearest(fc, to, 100, true, mine) : null) ?? Nearest(fc, to, Near, true) ?? Nearest(fc, to, Strolled, true) ?? Nearest(fc, to, Near, false) ?? Nearest(fc, to, Strolled, false);

        // Whether somebody does anything when spoken to: the soldiers of a play on the stage below stand nearer than the rat.
        static bool Answers(FieldEntity e) =>
            e.Property.TryCast<PropertyEvent>() is not { } p || p.ActionId > 0 || p.ScriptId > 0 || p.TryCast<PropertyTalk>()?.MessageKey is { Length: > 0 };

        static FieldEntity Nearest(FieldController fc, (int X, int Y) to, int best, bool answering, int[] by = null)
        {
            FieldEntity hit = null;
            if (fc.entityList != null)
                foreach (var e in fc.entityList)
                {
                    if (e?.Property == null || !SnesEventWalker.Shows(e)) continue;
                    // (who is a person on the other game can be a thing here that answers when spoken to: a stone, a sign)
                    if (e.TryCast<FieldNonPlayer>() == null && e.Property.TryCast<PropertyDefaultEntity>() is not { ScriptId: > 0 }) continue;
                    if (answering && !Answers(e)) continue;
                    if (by != null && !(e.Property.TryCast<PropertyEvent>() is { } p && by.Contains(p.ScriptId))) continue;
                    var at = SnesEventRunner.CellOf(fc, e.transform.position);
                    int far = Math.Abs(at.X - to.X) + Math.Abs(at.Y - to.Y);
                    if (far < best) { best = far; hit = e; }
                }
            return hit;
        }

        // where the game has each of several parties (the story's counters), and the room it says this one is in
        static string Rooms()
        {
            try
            {
                var store = Last.Interpreter.DataStorage.Instance;
                return "counters " + string.Join(" ", Enumerable.Range(0, 16).Select(i => store.Get(Last.Interpreter.DataStorage.Category.kScenarioVariable, i))) + $", saved room {SaveMapManager.Instance?.SaveData?.MapId}, room {MapScripts.MapId}";
            }
            catch (Exception e) { return "counters: " + e.Message; }
        }

        static float? stumbled;

        // the save window after the ending: the last thing a game shows
        static bool Won()
        {
            try { return Last.UI.SaveWindowManager.Instance is { IsOpen: true, isCompleted: true }; }
            catch (Exception) { return false; }
        }

        // each frame (SnesEventRunner.Update)
        public static void Update()
        {
            if (!Playing) return;
            float now = Time.realtimeSinceStartup;
            try { Tick(); stumbled = null; }
            // (a room that is being left or loaded has no cells for a moment)
            catch (Exception) when (phase == Phase.Run && now - (stumbled ??= now) < 10f) { }
            catch (Exception e)
            {
                Kit.Warn("[play] " + e);
                try { Fail($"error {e.GetType().Name}: {e.Message.Split('\n')[0]} in {phase}"); }
                catch (Exception) { result = $"play failed {id} | {e.GetType().Name} in {phase}"; phase = Phase.Done; }
            }
        }

        static void Tick()
        {
            float now = Time.realtimeSinceStartup;
            frames++;
            string busy = SnesEventWalker.Busy();
            bool fight = Harness.InBattle && !Harness.StaleBattle();
            if (fight && !inFight) fights++;
            inFight = fight;
            if (Shopping() || Organizing()) { inScene = 0; since = now; return; }
            if (fight && HarnessFights.GameOver) { Fail("the party lost: Game Over"); return; }
            if (!fight && busy != null && busy != "no field map") SceneCast.Look();
            if (fight) { since = now; return; }         // (the run's own steps fight it; what follows gets its whole time)
            string script = MapScripts.MainCoreAlive(Integrator.Instance) ? Integrator.Instance.scriptName : null;
            if (!string.IsNullOrEmpty(script) && !script.StartsWith("sc_map_", StringComparison.Ordinal) && !scripts.Contains(script) && scripts.Count < 8) scripts.Add(script);
            // (a trap that throws the party back never leaves it on its cell: what the cell sets off has happened all the same)
            if (target[0] == 'c' && !string.IsNullOrEmpty(script) && !script.StartsWith("sc_map_", StringComparison.Ordinal) && SnesEventRunner.PlayerCell() == cell) onCell = true;
            if (script == "sc_game_over") { Fail("the party lost: Game Over"); return; }
            if (Won()) { lines.Add("the story is over, its last save offered"); Finish(); return; }
            float waited = now - since;
            if (!NamingWindow.IsOpen) namingSince = now;
            else if (offered && now - namingSince > 1.5f)
            {
                namingSince = now;
                NamingWindow.TakeOffered();
                Harness.HoldKey("action", 2);
            }
            // a message, a choice or a window of a scene's: the player's action key. Only in a scene that has gone on for a
            // while: pressed as the party arrives somewhere, it would work what stands there (a ship's wheel under its feet)
            // (a chest says what is in it in a state of the field's own)
            inScene = busy != null && Harness.FieldState() is SubSceneManagerMainGame.State.Event or SubSceneManagerMainGame.State.Message ? inScene + 1 : 0;
            if (inScene > 90 && (phase is Phase.Ready or Phase.Run || phase == Phase.Switch && idle > 0) && frames % 12 == 0 && !NamingWindow.IsOpen && HandsOff?.Invoke() != true) Harness.HoldKey("action", 2);
            // a page over the whole screen (the controls' help that ends a New Game's opening) closes with Start
            noField = phase == Phase.Ready && busy == "no field map" ? noField + 1 : 0;
            if (noField > 150 && noField % 40 == 0) Harness.HoldKey("start", 2);
            switch (phase)
            {
                case Phase.Ready:
                    quiet = busy == null && !Carried() ? quiet + 1 : 0;
                    if (quiet < 20) { if (waited > limit) Fail("the field never was the player's: " + busy + Held()); return; }
                    if (Taken() || phase == Phase.Done) return;
                    Begin();
                    return;
                case Phase.Turn:
                    // the way it faces: one tap of the key (a wall, a person or a counter stops the step itself)
                    if (frames == (follow ? 1 : 5) && at.Key != null) Harness.HoldKey(at.Key, 2);
                    if (frames >= (follow ? 3 : 25) && !(Field?.player?.IsMovingDestPosition ?? false)) Go(Phase.Act);
                    return;
                case Phase.Switch when target == "veldt":
                    if (busy != null) { quiet++; if (quiet > 20 && fights > veldtFights) Go(Phase.Run); return; }
                    if (fights > veldtFights) { Go(Phase.Run); return; }
                    if (waited > limit) { Fail("no fight on the Veldt"); return; }
                    if (frames % 15 == 1 && VeldtStep() is { } said && said.StartsWith("error")) Fail(said);
                    return;
                case Phase.Switch:
                    if (target == "wait")       // a scene on a clock
                    {
                        // (idle=: a scene that goes on first takes none of the time)
                        if (busy != null) { if (idle <= 0) { lines.Add("it began by itself"); Go(Phase.Run); } }
                        else if (idle > 0) { if ((idled += Time.deltaTime) > idle) { lines.Add($"nothing done for {idle:0} s"); Finish(); } }
                        else if (waited > 300f) Fail("nothing begins by itself");
                        return;
                    }
                    // the next of the parties a scene split the characters into: the game's own key for it
                    if (busy == null && Walkers() != walkers) { lines.Add("party " + Walkers()); Go(Phase.Run); return; }
                    if (busy == null && frames % 60 == 1)
                    {
                        // (the key that leads down to the deck of an airship does this on foot; then the others)
                        int n = frames / 120 % (SwitchKeys.Length + 1);
                        string key = n == 0 && FieldMaps.Current is { } here && Harness.KeyName(here.keyTransitionInboard) is { } its ? its : SwitchKeys[Math.Max(0, n - 1)];
                        if (!tried.Contains(key)) tried.Add(key);
                        Harness.HoldKey(key, 3);
                    }
                    else if (FieldMaps.Current == null && frames % 60 == 31) Harness.HoldKey("cancel", 3);      // (that key opened the map)
                    if (waited > 20f) Fail($"no other party to switch to ({string.Join(", ", tried)})");
                    return;
                case Phase.Act:
                    if (target == "deck")
                    {
                        // from the air down to the airship's deck: whichever key the game has for it
                        if (MapScripts.MapId != before.Map) { Go(Phase.Run); return; }
                        if (busy == null && frames % 90 == 1)
                        {
                            string key = tries % 2 == 0 && FieldMaps.Current is { } map && Harness.KeyName(map.keyTransitionInboard) is { } own ? own : DeckKeys[tries / 2 % DeckKeys.Length];
                            tries++;
                            tried.Add(key);
                            Harness.HoldKey(key, 3);
                        }
                        if (waited > 20f) Fail($"no key leads to the deck ({string.Join(", ", tried)})");
                        return;
                    }
                    if (Took(busy)) return;
                    if (target is "land" or "climb" && Arrows is { } arrows)
                    {
                        // an airship that can climb: the action key asks up or down, a direction picks, the action key goes
                        bool up = target == "climb";
                        if (frames % 20 == 1) Harness.HoldKey(arrows.selectedUp == up ? "action" : up ? "up" : "down", 3);
                        if (waited > 15f) Fail($"the airship's arrows ({(arrows.selectedUp ? "up" : "down")}) lead nowhere");
                        return;
                    }
                    // A roaming NPC can already be several cells away by the next ordinary
                    // attempt. Approach its current cell, still using the field's action key.
                    if (follow && frames >= 18 && Field is { } fc && Find(fc) is { } moving)
                    {
                        if (now - started > limit) { Fail("could not catch " + target); return; }
                        var here = SnesEventRunner.CellOf(fc, moving.transform.position);
                        if (here != cell && !fc.player.IsMovingDestPosition && (cell != null || frames % 30 == 0))
                        {
                            stands.Clear();
                            cell = here;
                            Plan(fc, here, false);
                            if (!Next(fc, moving)) { cell = null; return; }     // (out of reach where they are now: they walk on)
                            Go(Phase.Turn);
                            return;
                        }
                    }
                    if (frames % 60 == 1 && tries++ < 3) { Harness.HoldKey(target == "land" && (Riding == Chocobo || Above) ? "cancel" : "action", 3); return; }
                    if (tries <= 3) return;
                    if (target == "land" && Above && Elsewhere()) return;
                    if (target is "land" or "climb") { Fail($"the vehicle didn't {target} here"); return; }
                    if (Next(Field, Find(Field))) { Go(Phase.Turn); return; }
                    // (the person found nearest walks about and has left: after them)
                    if (target[0] == 'n' && !follow && Field is { } room && Find(room) is { } walker && SnesEventRunner.CellOf(room, walker.transform.position) is var gone && gone != cell)
                    {
                        lines.Add($"it walked on to {gone.X},{gone.Y}");
                        follow = true;
                        tries = 0;
                        stands.Clear();
                        cell = gone;
                        Plan(room, gone, false);
                        if (Next(room, walker)) { Go(Phase.Turn); return; }
                    }
                    // (... out of reach just now: somebody else in the way, or on a cell with no side free. Once more each second)
                    if (follow && now - started < 40f && Field is { } still && Find(still) is { } roamer)
                    {
                        if (frames % 60 != 0) return;
                        stands.Clear();
                        cell = SnesEventRunner.CellOf(still, roamer.transform.position);
                        Plan(still, cell.Value, false);
                        if (Next(still, roamer)) { tries = 0; Go(Phase.Turn); }
                        return;
                    }
                    // (what answers there may come and go, like the turtle that swims up to the bank: every side again, once a second)
                    if (now - started < 40f && cell is { } spot && Field is { } shore && OnCell(shore).Count > 0)
                    {
                        if (frames % 60 != 0) return;
                        stands.Clear();
                        Plan(shore, spot, false);
                        if (Next(shore, Find(shore))) Go(Phase.Turn);
                        return;
                    }
                    // (who walks into the party was that very one: beaten, and only its figure is left)
                    if (loose && fights > 0) { lines.Add("beaten on the way"); Go(Phase.Run); again = 20; return; }
                    Fail("nothing answers the action key" + (SnesEventRouter.Routed == routed ? $" ({SnesEventRouter.LastRoute})" : "") + $" (tried: {string.Join(", ", tried.Distinct())}; {There(Field)})");
                    return;
                case Phase.Step:
                    {
                        var p = SnesEventRunner.PlayerCell();
                        bool there = p != null && p == cell;
                        // (that answer has been given: it isn't asked for again as the party is put beside the switch)
                        if (offFirst && frames < 30) { if (!there && Unpressed(Field) is { } floor) LeftFloor?.Invoke(floor); return; }
                        if (Took(busy)) return;
                        if (!there && waited < 3f) { if (frames % 45 == 1) Harness.HoldKey(at.Key, Press()); return; }
                        if (there && quiet++ < 45) return;
                        // (something waits there for a step and this one didn't set it off: the next side, before it counts as silent)
                        if (there && Field is { } quietRoom && Waits(quietRoom, cell.Value) && Next(quietRoom, null)) { lines.Add($"silent from that side ({There(quietRoom)})"); Go(Phase.Step); return; }
                        if (there) { lines.Add("stepped, nothing answers"); lines.Add(There(Field)); Go(Phase.Run); return; }
                        if (Next(Field, null)) { Go(Phase.Step); return; }
                        Fail($"no step onto {cell?.X},{cell?.Y} (stopped at {p?.X},{p?.Y}: {string.Join(", ", tried)})");
                        return;
                    }
                case Phase.Fly:
                    Steer(waited);
                    return;
                case Phase.Run:
                    // (a screen that stays black for eight seconds was left so; before that it may be the way into another room)
                    quiet = busy == null && !Carried() && (waited > 8f || Screen() == null) ? quiet + 1 : 0;
                    if (expecting)
                    {
                        if (busy != null) { expecting = false; goal = Array.Empty<int>(); lines.Add($"it went on by itself after {waited:0} s"); Go(Phase.Run); return; }
                        if (waited < Expect) return;
                        expecting = false;
                        goal = Array.Empty<int>();
                    }
                    // (the way aboard can leave the field the player's for a moment first)
                    // A flight event can take the party directly into a room on foot.
                    if (target == "ride" && busy == null && Riding == 0 &&
                        !((parked || SnesEventRouter.Routed > routed) && MapScripts.MapId != before.Map))
                    {
                        if (waited > 10f) Fail("the vehicle was asked, and the party isn't aboard");
                        return;
                    }
                    // (the other party's room comes a moment after the change)
                    if (target == "switch" && MapScripts.MapId == before.Map && waited < 3f) return;
                    if (quiet < 30) { if (waited > limit) Fail("never over: " + busy + Held()); return; }
                    // (a door that only opened, and the party still before it: the step goes on)
                    if (target[0] == 'c' && at.Key != null && doors++ < 2 && scripts.Count == 0 && fights == 0 && SnesEventRouter.Routed == routed &&
                        MapScripts.MapId == before.Map && SnesEventRunner.PlayerCell() == (at.X, at.Y)) { lines.Add("the door opened"); Go(Phase.Step); return; }
                    if (target == "veldt" && Walkers() == walkers)
                    {
                        if (fights >= 30) { Fail("thirty fights on the Veldt, and nobody came"); return; }
                        veldtFights = fights;
                        Go(Phase.Switch);
                        return;
                    }
                    if (lead is { } on)
                    {
                        if (MapScripts.MapId != on.To) { Fail($"the door {target} didn't lead to {on.To}"); return; }
                        (target, cell, lead) = (on.Target, on.Cell, null);
                        within.Clear();
                        routed = SnesEventRouter.Routed;
                        Approach();
                        return;
                    }
                    if (loose && fights > fightsThen && MapScripts.MapId == before.Map && again < 20 && Waiting(Field))
                    {
                        again++;
                        lines.Add("somebody walked into the party");
                        Approach();
                        return;
                    }
                    if (target[0] == 'c' && !offFirst && scripts.Count > 0 && MapScripts.MapId == before.Map && SnesEventRunner.PlayerCell() == cell && Unpressed(Field) != null)
                    {
                        offFirst = true;
                        lines.Add("the switch answered for stepping off, once more");
                        Approach();
                        return;
                    }
                    if (goal.Length > 0 && MapScripts.MapId == before.Map && !goal.Contains(before.Map) && busy == null) { expecting = true; Go(Phase.Run); return; }
                    Finish();
                    return;
            }
        }

        const float Expect = 150f;
        static int[] goal = Array.Empty<int>();     // to=
        static bool expecting;

        // whether a loose stop is still to be done: whoever it is for still stands there, or the party isn't on its cell
        static bool Waiting(FieldController fc) =>
            entities.Length > 0 ? Find(fc) is { } who && SnesEventWalker.Shows(who) : target[0] == 'c' && !onCell && SnesEventRunner.PlayerCell() != cell;

        // One step on the Veldt (FF VI's part sets it), and the fights there so far: `veldt` goes on until one brings somebody
        public static Func<string> VeldtStep;
        static int veldtFights;

        // A step's key press in frames: eight at the game's own 60 a second. A run at several times the speed goes on as far in
        // fewer, and in eight it would cross a room, its thin walls too.
        static int Press() => Mathf.Clamp(Mathf.RoundToInt(8f / 60f / Mathf.Max(Time.deltaTime, 0.001f)), 1, 8);

        static string Held() => ", " + (SnesEventRunner.Busy ? SnesEventRunner.StatusLine() : InterpreterCores.Describe(true));

        // the stop's step or word was taken: an event of the router's, a script, a map change, a boarding
        static bool Took(string busy)
        {
            bool mine = SnesEventRouter.Routed > routed;
            if (!mine && busy == null && Riding == ridingThen) return false;
            // (a person without a script of their own: the game shows the one line their entity names, past every script)
            if (!mine && Harness.FieldState() is SubSceneManagerMainGame.State.Message
                && Find(Field)?.Property?.TryCast<PropertyTalk>()?.MessageKey is { Length: > 0 } said) Kit.Info("[person message] " + said);
            lines.Add(mine ? "routed " + SnesEventRouter.LastRoute.Replace(';', ',') : Riding != ridingThen ? $"vehicle {ridingThen} to {Riding}" : "the game's own");
            Go(Phase.Run);
            return true;
        }

        static void Begin()
        {
            before = SnesEventWalker.Take();
            HarnessPicture.Log(id, "before");
            SceneCast.Clear();
            var from = before.Cell;
            lines.Add($"from {MapScripts.MapId} {from.X},{from.Y}");
            ridingThen = Riding;
            routed = SnesEventRouter.Routed;
            if (target == "free") { Finish(); return; }
            if (target == "wait")
            {
                // (this game's scene had begun, or ended, before: the party is where it leads already)
                if (rooms.ContainsKey(MapScripts.MapId)) { lines.Add("it was over before"); Finish(); }
                else Go(Phase.Switch);
                return;
            }
            if (target == "veldt")
            {
                if (VeldtStep == null) { Fail("no Veldt in this game"); return; }
                walkers = Walkers();
                veldtFights = 0;
                Go(Phase.Switch);
                return;
            }
            if (target == "switch")
            {
                // the game learns which room this party stays in when it saves, at every change of room, and a test run skips those
                // saves: without this it takes the other party to be here too, and never loads that party's room
                SaveMapManager.Instance?.ToJson(false);
                lines.Add(Rooms());
                walkers = Walkers();
                Go(Phase.Switch);
                return;
            }
            Approach();
        }

        static void Tame(FieldController fc)
        {
            int gone = 0;
            if (fc?.entityList != null)
                foreach (var e in fc.entityList)
                    if (e?.TryCast<FieldNonPlayer>() != null && e.Property?.TryCast<PropertyNpc>() is { MoveType: > 0 } && SnesEventWalker.Shows(e))
                    {
                        e.transform.position += new Vector3(0f, 100000f, 0f);
                        e.gameObject.SetActive(false);
                        gone++;
                    }
            if (gone > 0) lines.Add($"{gone} taken away");
        }

        static void Approach()
        {
            if (tame) Tame(Field);
            var from = SnesEventRunner.PlayerCell() ?? before.Cell;
            fightsThen = fights;
            parked = false;
            stands.Clear();
            at = default;
            var fc = Field;
            if (fc?.player == null) { Fail("not on the field"); return; }
            if (rooms.TryGetValue(MapScripts.MapId, out var here) && cell is { } usual)
            {
                cell = here;
                target = target.Replace($"{usual.X},{usual.Y}", $"{here.X},{here.Y}");
            }
            // (a room holds other triggers at another time of its story, and one of them may lie beside the usual cell)
            else if (target[0] == 'c' && others.Length > 0 && !Waits(fc, cell.Value) && others.Where(c => Waits(fc, c)).ToArray() is { Length: > 0 } live)
            {
                cell = live[0];
                target = $"c{live[0].X},{live[0].Y}";
                lines.Add($"by {target}");
            }
            if (Riding == 0 && SnesEventRunner.SettleFloor(fc) is { } settled) lines.Add(settled);
            if (target is "land" or "climb" or "deck")
            {
                // (the scene before it led there)
                if (ridingThen == 0 && target == "deck" && !ModSaves.IsWorldMap(MapScripts.MapId)) { lines.Add("there already"); Finish(); return; }
                if (ridingThen == 0) { Fail("on foot already"); return; }
                if (site is { } s && SnesEventRunner.PlayerCell() is { } p && Math.Abs(s.X - p.X) + Math.Abs(s.Y - p.Y) > 3) site = null;
                tries = 0;
                Go(Phase.Act);
                return;
            }
            if (target.StartsWith("fly"))
            {
                if (ridingThen == 0) { Fail("the party rides nothing"); return; }
                site = cell;
                sites.Clear();
                Fly();
                return;
            }
            if (ridingThen != 0) lines.Add($"aboard {ridingThen}");
            if (target == "ride" && ridingThen != 0) { Finish(); return; }     // (the way out of a place can lead onto it)
            FieldEntity who = null;
            if (target[0] == 'n' && again == 0)
            {
                who = Nearest(fc, cell.Value);
                if (who == null && home is { } lives && (who = Nearest(fc, lives)) != null) cell = lives;
                if (who == null && lead == null && within.Where(d => d.Map == MapScripts.MapId && rooms.ContainsKey(d.To)).ToArray() is { Length: > 0 } ways)
                {
                    lead = (target, cell, ways[0].To);
                    cell = ways[0].Cell;
                    target = $"c{cell.Value.X},{cell.Value.Y}";
                    lines.Add($"by the door {target} to {ways[0].To}");
                    Plan(fc, cell.Value, true);
                    if (!Next(fc, null)) { Fail($"no place beside the door {cell.Value.X},{cell.Value.Y}"); return; }
                    Go(Phase.Step);
                    return;
                }
                // (somebody at large comes by sooner or later)
                if (who == null && Time.realtimeSinceStartup - started < 40f) { quiet = 0; if (lines.Count > 0) lines.RemoveRange(1, lines.Count - 1); return; }
                if (who == null) { Fail("nobody near " + target.Substring(1)); return; }
                entities = new[] { who.Property.EntityId };
                met = who.Pointer;
                cell = SnesEventRunner.CellOf(fc, who.transform.position);
                lines.Add($"e{entities[0]} at {cell.Value.X},{cell.Value.Y} is nearest");
            }
            else if (target == "ride")
            {
                var best = UserDataManager.Instance()?.OwnedTransportationList?.ToArray()
                    .Where(v => v != null && v.Enable && v.MapId == MapScripts.MapId)
                    .Select(v => (v.Id, X: Mathf.RoundToInt(v.Position.x), Y: Mathf.RoundToInt(v.Position.y)))
                    .OrderBy(v => Math.Abs(v.X - from.X) + Math.Abs(v.Y - from.Y)).Cast<(int Id, int X, int Y)?>().FirstOrDefault();
                if (best is { } v)
                {
                    lines.Add($"vehicle {v.Id} at {v.X},{v.Y}");
                    cell = (v.X, v.Y);
                }
                // (a ship a scene has parked is no vehicle until its next scene begins: a picture, and what answers the action key beneath it)
                else
                {
                    foreach (var e in fc.entityList)
                    {
                        if (e?.Property?.TryCast<PropertyEvent>() is not { ScriptId: > 0 } || e.TryCast<FieldNonPlayer>() != null) continue;
                        var c = SnesEventRunner.CellOf(fc, e.transform.position);
                        int far = Math.Abs(c.X - from.X) + Math.Abs(c.Y - from.Y);
                        if (far <= 4 && (who == null || far < Math.Abs(cell.Value.X - from.X) + Math.Abs(cell.Value.Y - from.Y))) (who, cell) = (e, c);
                    }
                    if (who == null) { Fail("no vehicle on this map"); return; }
                    parked = true;
                    lines.Add($"a parked ship at {cell.Value.X},{cell.Value.Y}: e{who.Property.EntityId}");
                }
            }
            else if (entities.Length > 0)
            {
                who = Find(fc);
                if (who == null) { Fail("absent " + target); return; }
                if (!SnesEventWalker.Shows(who)) { Fail("hidden " + target); return; }
                cell = SnesEventRunner.CellOf(fc, who.transform.position);
            }
            // (a tile some object of the room answers for: the step goes onto that one)
            else if (cell is { } tile && SnesEventRouter.ObjectOf(tile.X, tile.Y) is >= 0 and var own &&
                     fc.entityList.ToArray().FirstOrDefault(e => e?.Property != null && e.Property.EntityId == own) is { } stands_)
            {
                who = stands_;
                cell = SnesEventRunner.CellOf(fc, who.transform.position);
                lines.Add($"e{own} at {cell.Value.X},{cell.Value.Y} answers for it");
            }
            bool walk = target[0] == 'c' || !parked && who != null && who.TryCast<EventTriggerEntity>() != null;
            Plan(fc, cell.Value, walk);
            if (!Next(fc, who)) { Fail($"no place beside {cell.Value.X},{cell.Value.Y} to stand on"); return; }
            Go(walk ? Phase.Step : Phase.Turn);
        }

        // --- a vehicle steered by the direction keys: along one axis, then the other --------------------------------

        static bool parked;            // the ship to board is one a scene left there
        static int step, blocked, heldFor;
        static (int X, int Y)? heldAt;
        static float perCell = 4f;     // frames a cell takes, measured from the holds before
        // the airship's view from behind: which way the ship has turned (radians, measured from where a key took it), the key held
        static readonly string[] Headings = { "right", "down", "left", "up" };
        static float turned;
        static readonly List<string> track = new List<string>();
        static int pressed, beside;
#if FF6_BUILD
        static bool Above => Field?.IsBirdView == true;
#else
        static bool Above => false;
#endif

        // (a ship doesn't set down on every cell, and the two games' maps differ by a cell here and there: the ones around it, nearest
        // first)
        static (int X, int Y)? site;
        static readonly HashSet<(int X, int Y)> sites = new HashSet<(int, int)>();

        static bool Elsewhere()
        {
            if (SnesEventRunner.PlayerCell() is not { } here) return false;
            site ??= here;
            sites.Add(here);
            var near = Enumerable.Range(-3, 7).SelectMany(x => Enumerable.Range(-3, 7).Select(y => (X: site.Value.X + x, Y: site.Value.Y + y)))
                .Where(c => !sites.Contains(c)).OrderBy(c => Math.Abs(c.X - site.Value.X) + Math.Abs(c.Y - site.Value.Y)).ToList();
            if (near.Count == 0 || sites.Count > 30) return false;
            cell = near[0];
            sites.Add(near[0]);
            Fly();
            return true;
        }

        static void Fly()
        {
            step = 8; blocked = beside = 0; heldAt = null; turned = 0f; track.Clear();
            Go(Phase.Fly);
        }

        static void Steer(float waited)
        {
            if (waited > limit) { Harness.EaseTurbo(false); Fail($"never there: {SnesEventRunner.PlayerCell()}{(track.Count > 0 ? "; flown " + string.Join(" | ", track.TakeLast(12)) : "")}"); return; }
            if (frames < step) return;
            var p = SnesEventRunner.PlayerCell();
            if (p == null) return;
            if (Above) Harness.EaseTurbo(Math.Abs(cell.Value.X - p.Value.X) + Math.Abs(cell.Value.Y - p.Value.Y) <= 4);   // (at turbo a frame is more than a cell's flight)
            if (p == cell)
            {
                if (quiet++ < 10) return;
                Harness.EaseTurbo(false);
                lines.Add($"flown to {p.Value.X},{p.Value.Y}");
                tries = 0;
                Go(target == "land" ? Phase.Act : Phase.Run);
                return;
            }
            // (a ship too fast to stop on a cell: beside it does, as whoever flies it lands there and walks)
            int off = Math.Abs(cell.Value.X - p.Value.X) + Math.Abs(cell.Value.Y - p.Value.Y);
            if (Above && off == 1 && ++beside > 6) { cell = p; lines.Add($"beside it: {p.Value.X},{p.Value.Y}"); return; }
            quiet = 0;
            if (heldAt is { } then)
            {
                int went = Math.Abs(p.Value.X - then.X) + Math.Abs(p.Value.Y - then.Y);
                if (went == 0) { if (++blocked > 8) { Fail($"blocked at {p.Value.X},{p.Value.Y}"); return; } }
                else
                {
                    blocked = 0;
                    if (heldFor >= 8) perCell = Mathf.Clamp(heldFor / (float)went, 0.5f, 30f);
                    if (Above) turned = Mathf.Atan2(p.Value.Y - then.Y, p.Value.X - then.X) - pressed * Mathf.PI / 2f;
                }
            }
            int dx = cell.Value.X - p.Value.X, dy = cell.Value.Y - p.Value.Y;
            // (the other axis when this one is blocked, for a ship along a coast)
            bool across = dx != 0 && (blocked % 4 < 2 || dy == 0);
            int left = Math.Abs(across ? dx : dy);
            if (Above)
            {
                // (seen from above and behind, a direction key turns the ship; with L and R held it moves that way, as the ship faces)
                float want = Mathf.Atan2(dy, dx) - turned;
                pressed = Mathf.RoundToInt(want / (Mathf.PI / 2f)) + (blocked % 4 == 3 ? 1 : 0) & 3;
                float skew = want - pressed * Mathf.PI / 2f;
                left = Math.Max(1, Mathf.RoundToInt(Mathf.Sqrt(dx * dx + dy * dy) * Mathf.Cos(skew)));
            }
            heldFor = left <= 2 ? Above ? 1 : 2 : Mathf.Clamp(Mathf.RoundToInt((left - 1) * perCell * 0.9f), 2, 240);
            if (Above) heldFor += blocked;   // (a press this short may not move it a whole cell)
            heldAt = p;
            Harness.HoldKey(Above ? "switchleft+switchright+" + Headings[pressed] : across ? dx > 0 ? "right" : "left" : dy > 0 ? "down" : "up", heldFor);
            step = frames + heldFor + 12;
            if (Above) track.Add($"{p.Value.X},{p.Value.Y} {Headings[pressed]} {heldFor} ({turned * Mathf.Rad2Deg:0})");
        }
    }
}
#endif
