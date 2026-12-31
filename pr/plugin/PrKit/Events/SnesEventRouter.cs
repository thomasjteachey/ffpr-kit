using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Management;
using Last.Map;

namespace PrKit.Events
{
    // The trigger router (docs/one-button-porting.md, phase 2): in a room the VM owns (the package's "owned" SNES maps:
    // rooms the mod changed), the ROM's own trigger tables decide what runs, not the PR's scenes.
    //  - Talking to an NPC or stepping on a trigger object: the game asks EventProcedure for the object's action, in
    //    RequestEntityAction when the player presses the button before it and in ReuqestAction when the party steps on it
    //    (FootEvent.RequestTriggerAction). The router answers both: it matches the entity to the package's triggers for this PR room (the PR object that stands for an
    //    SNES tile or NPC trigger), runs that SNES event on the VM, and the PR's own scene doesn't start.
    //  - Stepping on a cell no PR object stands on: the SNES map's step trigger there, when the package says the room has
    //    none of the remaster's for it (the room's Steps: a mod's own trigger on a cell the remaster left empty). The game
    //    reports the step once its own foot checks are done (FieldCellEntry); a door of the remaster's on such a cell is
    //    tied to the trigger as a Pass trigger: the trigger's event runs in the door's place, and the door opens when
    //    the case list runs none (the SNES checks a cell's event before its exit).
    //  - Entering the room: once the room is on the field and its own load script is done, the SNES map's entrance event.
    // Rooms the VM doesn't own keep the PR's own events. Last.* only: every PR's field asks the same way.
    //
    // Several SNES maps can share one PR room (story copies of a place, lookalikes, the other world's twin). Which one
    // the room is now (Choose), in order: the SNES map the VM's own warp named; else the map the SNES door the party left
    // the room before through leads to, by the story state where the SNES asks it (SnesEventPackage.LeadsTo; without a
    // door there, the maps any way out of that room leads to); then, among those, the map with the most trigger
    // objects on the field that no other candidate has (the PR's load script shows the story layer that fits
    // the story state), then the most on the field; then the package's Rank (own over copy).
    public static class SnesEventRouter
    {
        public static bool On;
        static bool patched;
        static int lastRevision = -1, arrivedPr = -1, arrivedSnes = -1, choiceRevision = -1, prevSnes = -1;
        static (int X, int Y)? prevCell;      // the SNES cell of prevSnes the party was last seen on
        // a test's word for the two (snesev from): the next room is chosen as if the party left this cell for it
        internal static (int SnesMap, int X, int Y)? LeftFrom;
        static bool entranceDue;
        static (int X, int Y)? arrivalDue;      // the cell a door put the party on, still to be looked at (Underfoot)
        static int changedFrame;
        static (int SnesMap, SnesEventPackage.Room Room, SnesEventPackage.PrRoom Pr)? choice;
        public static string LastRoute = "", LastChoice = "";
        public static int Routed;
        // the walker's switch (SnesEventWalker): its case has started what it is about, and whatever else the party it put
        // there and its key presses touch is no part of the case: dropped, and so is what the cell would run after it
        internal static bool HoldActions;
        internal static bool WalkerPlays;           // (this game runs the walker's cases)
        internal static int[] HoldTarget;           // (the case's own objects until its turn: a key pressed on the way in can be one's answer)
        internal static bool HoldNext = true;       // (false: what the cell runs after the case's event is part of the case too)
        // talk events an event changed in this room visit: (SNES map, SNES object) -> event address (actor_event)
        static readonly Dictionary<(int, int), int> events = new Dictionary<(int, int), int>();

        public static void SetEvent(int snesMap, int obj, int ev) => events[(snesMap, obj)] = ev;

        public static void Enable(Harmony h)
        {
            On = true;
            SnesPeople.Enable(h);
            if (patched) return;
            patched = true;
            foreach (var (name, what) in new[] { ("RequestEntityAction", "talk"), ("ReuqestAction", "step") })
                if (!Hooks.Patch(h, typeof(EventProcedure), name, typeof(SnesEventRouter), prefix: nameof(Action_Prefix)))
                    Kit.Warn($"[snesev] EventProcedure.{name} not hooked: no {what} routing");
            // step triggers by cell: the game's own report of a step, or (a game it isn't hooked in) the party's cell
            // read each frame
            try { stepPoll = !FieldCellEntry.Observe(h, _ => Stepped("step")); }
            catch (Exception e) { stepPoll = true; Hooks.WarnOnce("snesev-step-hook", e); }
            if (stepPoll) Kit.Info("[snesev] step triggers by cell: the party's cell is read each frame (no step report in this game)");
        }

        static bool stepPoll;
        static (int Revision, int X, int Y)? polled;
        public static int Steps;      // step triggers started by cell

        // the event an entry would run from the state as it is (0: none; -1: the address is an event's own)
        static int EventOf(int addr, int snesMap)
        {
            if (SnesEventRunner.Dialect == null || SnesEventRunner.State == null) return -1;
            return new SnesEventVm(SnesEventRunner.Dialect, SnesEventRunner.Package, SnesEventRunner.State, SnesEventRunner.Host) { SnesMap = snesMap }.EventOf(addr);
        }

        // whether an entry with no event due has nothing left to wait for (SnesEventVm.Done)
        static bool Done(int addr, int snesMap) =>
            SnesEventRunner.Dialect != null && SnesEventRunner.State != null &&
            new SnesEventVm(SnesEventRunner.Dialect, SnesEventRunner.Package, SnesEventRunner.State, SnesEventRunner.Host) { SnesMap = snesMap }.Done(addr);

        // The events run so far since the player last had the party, each the trigger under the last one's landing, with
        // the cell each began on
        static readonly HashSet<(int Event, (int X, int Y)? Cell)> landed = new HashSet<(int, (int, int)?)>();

        // the room visit and the party's cell when the event that runs now began (SnesEventRunner.Run)
        static (int Revision, (int X, int Y)? Cell) began;
        internal static void Began() => began = (FieldMaps.Active?.Revision ?? -1, SnesEventRunner.PlayerCell());
        static bool byStep;     // a step trigger started the event that runs (or ran last)
        static (int Revision, int Entity, int Facing)? talked;   // who the event that runs was started by talking to, and how they looked

        // An event ended and the party stands on a step trigger whose case list names an event now: that one goes on
        // with the scene, without a step. A warp put it there (landing; every game: the Fork Tower's, where each half of
        // the party is set up on arrival and the screen fades in there), or, in a game that looks at the party's cell
        // whenever it rests on one (the dialect's cell_after_event), it stood there all along: a talk or a fight set the
        // bit its cell waits for (Ramuh's fight, the ward that opens behind a beaten boss, a scene in several parts).
        // Not a trigger that goes by the way the party faces or by the button: those answer the player. But an event that
        // walked the party to another cell of the room in such a game left it facing the way it walked, and the cell it
        // came to answers that too (the stepping stones of FF V's ship graveyard: one jump event lands on the next stone,
        // whose trigger is the next jump; the remaster has objects for the first and the last stone only, so the SNES
        // map's own cells count there). ran: the event that ended (0: not known). No event twice from one cell in such a
        // chain, and none twice at all but by such a walk.
        // goesOn is false after a failure or when a native script continues the scene.
        public static void EventDone((int SnesMap, int X, int Y, (int X, int Y) Cell)? landing, int ran, bool goesOn)
        {
            bool stepped = byStep;
            byStep = false;
            if (talked is { } who && who.Revision == FieldMaps.Active?.Revision) SnesActors.LookBack(who.Entity, who.Facing);
            talked = null;
            if (!goesOn || stepped && SnesEventRunner.Dialect.TriggerRearms) { landed.Clear(); return; }
            try
            {
                var cell = SnesEventRunner.PlayerCell();
                bool walked = landing == null && SnesEventRunner.Dialect.CellAfterEvent && cell != null && began.Cell != null &&
                              began.Cell != cell && began.Revision == FieldMaps.Active?.Revision;
                if (ran > 0) landed.Add((ran, began.Cell));
                bool checkedStep = false;
                if (On && stepped && landing == null && began.Revision == FieldMaps.Active?.Revision &&
                    began.Cell is { } start && cell is { } end && Here() is { } current &&
                    current.Pr.StepDoors.TryGetValue(current.Pr.SnesCell(start.X, start.Y), out var door))
                {
                    if (walked && current.Pr.SnesCell(end.X, end.Y) == (door.X, door.Y))
                    {
                        landed.Clear();
                        Leave(door, current.SnesMap, false);
                        return;
                    }
                    // A bit-test event leaves the party on the same tile facing the same way.
                    // Its new bits choose the next event, which either passes or pushes the party back.
                    var package = SnesEventRunner.Package;
                    checkedStep = start == end && package.Events.TryGetValue(ran, out var addr) && package.BitCases.ContainsKey(addr);
                }
                if (!On || CellTrigger(landing, walked || checkedStep, walked) is not { } under ||
                    landed.Any(e => e.Event == under.Event && (!walked || e.Cell == cell))) { landed.Clear(); return; }
                Routed++;
                LastRoute = $"map {MapScripts.MapId}: {(under.Landed ? "landed" : "still")} on ({under.X},{under.Y}) -> SNES map {under.Here.SnesMap} event {under.Entry:X6}";
                Kit.Info("[snesev] route " + LastRoute);
                byStep = true;
                SnesEventRunner.Run(under.Entry, under.Here.SnesMap, under.Here.Pr);
            }
            catch (Exception e) { Hooks.WarnOnce("snesev-landing", e); }
        }

        // A door put the party on a step trigger's cell (a loaded game: the save's cell) and the player has the party now:
        // in a game that looks at the cell the party rests on, its event runs without a step (the people of FF V's
        // meteorites come out to a party at the door). Not on a world map, whose cells the party comes back to are the
        // remaster's own, and not in a test walker's case, which steps on its cells itself. A case that goes by the way
        // the party faces is taken where the package says which way the door has it look ("arrival_facing").
        static void Underfoot()
        {
            var cell = SnesEventRunner.PlayerCell();
            if (SnesEventRunner.Busy || WalkerPlays || cell != arrivalDue || !SnesEventRunner.Dialect.CellAfterEvent) { arrivalDue = null; return; }
            if (MapScripts.Busy || FieldMaps.MainGameState != SubSceneManagerMainGame.State.Player) return;
            arrivalDue = null;
            try
            {
                if (Here() is not { } here || SnesEventRunner.Package.WorldArrivals.ContainsKey(here.SnesMap)) return;
                var at = here.Pr.SnesCell(cell.Value.X, cell.Value.Y);
                bool turned = SnesEventRunner.Package.ArrivalFacing.TryGetValue((here.SnesMap, at.X, at.Y), out int way);
                if (turned) FieldMaps.Controller?.player?.LookAt(way switch { 0 => UnityEngine.Vector2.up, 1 => UnityEngine.Vector2.right, 2 => UnityEngine.Vector2.down, _ => UnityEngine.Vector2.left });
                if (CellTrigger(null, turned) is not { } under) return;
                Routed++;
                LastRoute = $"map {MapScripts.MapId}: arrived on ({under.X},{under.Y}) -> SNES map {under.Here.SnesMap} event {under.Entry:X6}";
                Kit.Info("[snesev] route " + LastRoute);
                SnesEventRunner.Run(under.Entry, under.Here.SnesMap, under.Here.Pr);
            }
            catch (Exception e) { Hooks.WarnOnce("snesev-arrival", e); }
        }

        // the step trigger under the party once an event is over, and the event it runs then; null: none. faces: the way
        // the party faces is the game's own too, so a case may go by it. bare: a cell only the SNES map has a trigger for counts
        static ((int SnesMap, SnesEventPackage.Room Room, SnesEventPackage.PrRoom Pr) Here, int X, int Y, int Entry, int Event, bool Landed)? CellTrigger(
            (int SnesMap, int X, int Y, (int X, int Y) Cell)? landing, bool faces = false, bool bare = false)
        {
            var cell = SnesEventRunner.PlayerCell();
            if (Here() is not { } here || cell == null) return null;
            bool landed = landing is { } l && l.SnesMap == here.SnesMap && l.Cell == cell;
            if (!landed && (!SnesEventRunner.Dialect.CellAfterEvent || HoldActions && HoldNext || MapScripts.Busy)) return null;
            var (x, y) = landed ? (landing.Value.X, landing.Value.Y) : here.Pr.SnesCell(cell.Value.X, cell.Value.Y);
            int entry = here.Pr.Steps.TryGetValue((x, y), out int step) ? step
                : here.Pr.Triggers.Find(t => t.Kind == "tile" && t.X == x && t.Y == y)?.Event ??
                  (bare && here.Room.Tiles.TryGetValue((x, y), out int own) ? own : 0);
            if (entry <= 0 || !SnesEventRunner.Package.Entries.TryGetValue(entry, out var en) || en.Button ||
                !faces && en.Compares.Any(c => c.Any(q => q.Quantity == "facing")) || !landed && !Rides(here.SnesMap, x, y)) return null;
            int ev = EventOf(entry, here.SnesMap);
            return ev > 0 ? (here, x, y, entry, ev, landed) : null;
        }

        // whether the SNES map answers a step on the cell with what the party rides (Package.Answers; true without a rule)
        static bool Rides(int snesMap, int x, int y) =>
            !SnesEventRunner.Package.HasRidingRule(snesMap) || SnesEventRunner.Host.Quantity(null, "riding") is not { } riding ||
            SnesEventRunner.Package.Answers(snesMap, x, y, riding);

        // The party stands on a cell it just stepped onto, and the game's own checks of the cell are done: the SNES
        // map's step trigger there that no PR object stands for, if its case list runs an event. Not while anything
        // else runs (an event, a script or a map change the game's own checks started: those took the step), and not
        // where the trigger's own object, one only some story layouts have, is on the field: that one answers the step
        // (one the remaster made for the button, or for other vehicles than the one ridden, doesn't: the cell answers the
        // step, as on the SNES).
        // -> whether an event started. how: "step" (the game's report), "poll", or a test's own word.
        public static bool Stepped(string how)
        {
            if (!On || SnesEventRunner.Package == null) return false;
            try
            {
                Walked(true);
                if (SnesEventRunner.Busy || MapScripts.Busy || FieldMaps.MainGameState != SubSceneManagerMainGame.State.Player) return false;
                var here = Here();
                if (here == null) return false;
                var cell = SnesEventRunner.PlayerCell();
                if (cell == null) return false;
                var (x, y) = here.Value.Pr.SnesCell(cell.Value.X, cell.Value.Y);
                if (!here.Value.Pr.Steps.TryGetValue((x, y), out int entry))
                {
                    // (a cell only the remaster's object answers for, and it doesn't hear what the party rides: Torna
                    // Canal's gate, which knows the pirates' ship and not the airship afloat)
                    if (SnesEventRunner.Host.Quantity(null, "riding") is not > 0 ||
                        here.Value.Pr.Triggers.Find(t => t.Role == SnesEventPackage.TriggerRole.Plain && t.Kind == "tile" && (t.X, t.Y) == (x, y)) is not { } deaf) return false;
                    entry = deaf.Event;
                }
                if (!Rides(here.Value.SnesMap, x, y))
                {
                    LastRoute = $"map {MapScripts.MapId}: {how} on ({x},{y}): SNES map {here.Value.SnesMap} answers no step on transportation {SnesEventRunner.Host.Quantity(null, "riding")}";
                    return false;
                }
                var own = here.Value.Pr.Triggers.FindAll(t => t.Role == SnesEventPackage.TriggerRole.Plain && t.Kind == "tile" && (t.X, t.Y) == (x, y) && t.Event == entry);
                if (own.Count > 0 && OnField(true, true) is { } there && own.Exists(t => there.Contains(t.EntityId)))
                {
                    if (leftFrame != UnityEngine.Time.frameCount)       // (it answered this very step: its reason stays)
                        LastRoute = $"map {MapScripts.MapId}: {how} on ({x},{y}): the trigger's own object is on the field";
                    return false;
                }
                int ev = EventOf(entry, here.Value.SnesMap);
                if (ev == 0)
                {
                    LastRoute = $"map {MapScripts.MapId}: {how} on ({x},{y}): SNES map {here.Value.SnesMap} entry {entry:X6} runs no event";
                    return false;
                }
                Routed++; Steps++;
                // (objects beside the cell that show the event's change of the room are tied to it: the first one's)
                WaitToShow(here.Value.Pr, here.Value.Pr.Triggers.Find(t => t.Kind == "tile" && t.X == x && t.Y == y && !t.Pass)?.EntityId ?? -1, ev);
                LastRoute = $"map {MapScripts.MapId}: {how} on ({x},{y}) -> SNES map {here.Value.SnesMap} event {entry:X6}";
                Kit.Info("[snesev] route " + LastRoute);
                byStep = true;
                SnesEventRunner.Run(entry, here.Value.SnesMap, here.Value.Pr);
                return true;
            }
            catch (Exception e) { Hooks.WarnOnce("snesev-step", e); return false; }
        }

        // the object on the field that answers for the SNES step trigger on a cell of this room (it can stand a cell or
        // two aside); -1: none does, the cell itself answers
        internal static int ObjectOf(int x, int y)
        {
            if (Here() is not { } here) return -1;
            var at = here.Pr.SnesCell(x, y);
            var there = OnField(true, here.Pr.Steps.ContainsKey(at));      // (a cell that answers by itself only leaves it to a step object)
            return here.Pr.Triggers.Find(t => t.Role == SnesEventPackage.TriggerRole.Plain && t.Kind == "tile" && (t.X, t.Y) == at && there != null && there.Contains(t.EntityId))?.EntityId ?? -1;
        }

        // Where the party stood when the router last looked (the room visit and the cell)
        static (int Revision, int X, int Y)? stood;

        // The bits the game itself clears when the party starts a step, and when a map loads (the dialect's step_clears
        // and load_clears), for what the player does: the party stands on another cell than at the last look, or in
        // another room. Called before the router reads any trigger's case list, and each frame. An event's own steps and
        // warps are the VM's (it clears as the SNES does, and a bit an event sets before it warps stays set on arrival:
        // that is how it keeps the trigger it lands on quiet).
        // stepped: at the game's own report of a step (a game whose dialect clears nothing is only looked at then).
        static void Walked(bool stepped = false)
        {
            var d = SnesEventRunner.Dialect;
            var s = SnesEventRunner.State;
            if (d == null || s == null || (!stepped && d.StepClears.Length == 0 && d.LoadClears.Length == 0)) return;
            var f = FieldMaps.Active;
            var cell = f == null ? null : SnesEventRunner.PlayerCell();
            if (cell == null) return;
            var now = (f.Value.Revision, cell.Value.X, cell.Value.Y);
            if (!SnesEventRunner.Busy && stood is { } was && was != now)
            {
                foreach (int b in d.StepClears) s.SetBit(b, false);
                if (was.Revision != now.Revision)
                    foreach (int b in d.LoadClears) s.SetBit(b, false);
            }
            stood = now;
        }

        // (without the game's step report) the party's cell each frame: a new cell in the same room visit is a step
        static void PollStep(int revision)
        {
            var cell = SnesEventRunner.PlayerCell();
            if (cell == null) { polled = null; return; }
            var now = (revision, cell.Value.X, cell.Value.Y);
            bool moved = polled != null && polled.Value.Revision == revision && polled.Value != now;
            polled = now;
            if (moved) Stepped("poll");
        }

        // the room the field shows, if the package knows it and the VM owns the SNES map it stands for now
        public static (int SnesMap, SnesEventPackage.Room Room, SnesEventPackage.PrRoom Pr)? Here()
        {
            var c = Current();
            return c != null && SnesEventRunner.Package.Owned.Contains(c.Value.SnesMap) ? c : null;
        }

        // a scene of the remaster's plays on a map of its own: the map stands for no SNES map meanwhile (SnesEventScenes.cs)
        internal static bool Offstage;

        // the SNES map the room on the field stands for (owned or not), chosen once per room visit
        public static (int SnesMap, SnesEventPackage.Room Room, SnesEventPackage.PrRoom Pr)? Current()
        {
            var p = SnesEventRunner.Package;
            var f = FieldMaps.Active;
            if (p == null || f == null || Offstage) return null;
            if (f.Value.Revision != choiceRevision)
            {
                choiceRevision = f.Value.Revision;
                choice = Choose(p, f.Value.MapId);
                if (choice is { } room) SnesEventRunner.State?.Entered(room.SnesMap, SnesEventRunner.Dialect.MapSetKeeps);
            }
            return choice;
        }

        static (int SnesMap, SnesEventPackage.Room Room, SnesEventPackage.PrRoom Pr)? Choose(SnesEventPackage p, int pr)
        {
            var all = p.Candidates(pr).ToList();
            if (all.Count == 0) { LastChoice = $"map {pr}: no SNES map"; return null; }
            int prefer = pr == arrivedPr ? arrivedSnes : -1;
            var warped = all.Where(c => c.SnesMap == prefer).ToList();
            if (warped.Count > 0) { LastChoice = $"map {pr}: SNES map {prefer} (the VM's warp)"; return warped[0]; }
            if (all.Count == 1) { LastChoice = $"map {pr}: SNES map {all[0].SnesMap} (the only one)"; return all[0]; }
            var set = all;
            string why = "";
            if (prevSnes >= 0)
            {
                var to = p.LeadsTo(prevSnes, prevCell, all.Select(c => c.SnesMap).ToHashSet(), e => EventOf(e, prevSnes));
                if (to.Count > 0)
                {
                    set = all.Where(c => to.Contains(c.SnesMap)).ToList();
                    why = $"ways out of SNES map {prevSnes}{(prevCell is { } a ? $" at ({a.X},{a.Y})" : "")}; ";
                }
                if (set.Count == 1) { LastChoice = $"map {pr}: SNES map {set[0].SnesMap} ({why}the only one)"; return set[0]; }
            }
            // the field's evidence: each candidate's trigger objects that are on the field, first those no other candidate
            // has (an object several share says nothing). An object that isn't there counts for nothing: an NPC can be
            // hidden by the story within one SNES map too.
            var present = OnField() ?? new HashSet<int>();
            // (NPC objects the port added to a host room stand there whatever the room stands for: no evidence)
            var ents = set.ToDictionary(c => c.SnesMap, c => new HashSet<int>(c.Pr.Triggers.Where(t => t.EntityId > 0 && !p.IsAdded(pr, t.EntityId)).Select(t => t.EntityId)));
            var scored = set.Select(c =>
            {
                var mine = ents[c.SnesMap];
                int own = mine.Count(e => present.Contains(e) && !ents.Any(o => o.Key != c.SnesMap && o.Value.Contains(e)));
                return (c, own, shown: mine.Count(present.Contains), rank: p.Rank(c));
            }).ToList();
            var best = scored.OrderByDescending(x => x.own).ThenByDescending(x => x.shown).ThenBy(x => x.rank).ThenBy(x => x.c.SnesMap).First();
            LastChoice = $"map {pr}: SNES map {best.c.SnesMap} ({why}objects on the field, its own/all: " +
                         string.Join(", ", scored.Select(x => $"{x.c.SnesMap}{(p.Owned.Contains(x.c.SnesMap) ? "" : " not owned")}{(x.c.Pr.Copy ? " copy" : "")} " +
                                                              $"{x.own}/{x.shown} of {ents[x.c.SnesMap].Count}")) + ")";
            return best.c;
        }

        // whether one of these objects (`there`) is the remaster's own for an added NPC's SNES NPC, one only some story
        // layouts have: that one is the NPC then
        static bool Doubled(SnesEventPackage p, int prMap, SnesEventPackage.AddedNpc a, HashSet<int> there)
        {
            if (there == null || Current() is not { } now) return false;
            var mine = now.Pr.Triggers.Find(t => t.Kind == "npc" && t.EntityId == a.Entity);
            return mine != null && now.Pr.Triggers.Exists(t => t.Kind == "npc" && (t.X, t.Y, t.Event) == (mine.X, mine.Y, mine.Event) &&
                                                               there.Contains(t.EntityId) && !p.IsAdded(prMap, t.EntityId));
        }

        // the port's added NPC objects in this room: shown while the room stands for their SNES map, their show bit is
        // set (the VM's state) and no object of the remaster's is the NPC, hidden otherwise; checked every few frames.
        // Once the party is settled in the room, a running event shows and hides them itself, in step with its scene: the
        // VM's state is ahead of what plays, and an object taken off in the middle of a move would hold the scene for good.
        static int addedFrame, settled = -1;
        static void ShowAdded(int prMap, bool now = false)
        {
            var p = SnesEventRunner.Package;
            if (!p.Added.TryGetValue(prMap, out var list)) return;
            if (!now && (UnityEngine.Time.frameCount - addedFrame < 10 || SnesEventRunner.Busy && settled == FieldMaps.Active?.Revision)) return;
            addedFrame = UnityEngine.Time.frameCount;
            if (MapScripts.Busy && !SnesEventRunner.Busy) return;     // the room's own load script places its objects first
            var fc = FieldMaps.Controller;
            if (fc?.entityList == null) return;
            int snes = Current()?.SnesMap ?? -1, first = SnesEventRunner.Dialect?.NpcFirst ?? -1;
            SnesPeople.Entered(FieldMaps.Active?.Revision ?? -1, p, prMap, snes);
            var there = OnField(true);
            foreach (var e in fc.entityList)
            {
                var id = e?.Property?.EntityId ?? 0;
                var a = list.Find(x => x.Entity == id);
                if (a == null || a.ShowBit < 0 || a.Follows > 0 || staged.Contains(id) || sentOff.Contains(id)) continue;   // (shown and hidden by the event)
                bool show = a.SnesMap == snes && SnesPeople.Is(a) && (SnesEventRunner.State == null || SnesEventRunner.State.Stands(first + a.Npc, a.ShowBit)) && !Doubled(p, prMap, a, there);
                var go = e.gameObject;
                if (go != null && go.activeSelf != show) go.SetActive(show);
            }
            SnesPeople.Follow(list, fc);
        }

        // the objects that weren't on the field and an event of this room visit brought on: its own from then on
        static readonly HashSet<int> staged = new HashSet<int>();

        // the objects an event of this room visit took off the field: off until the room loads again, whatever their switch
        // says, as on the SNES (it reads the switches when a map loads). Without this an added NPC the event hid, with its
        // switch still on, was back as soon as the event was over (the wolf of Quelb twice on one cell; Bal's gate guards)
        static readonly HashSet<int> sentOff = new HashSet<int>();
        public static void SentOff(int entity, bool off)
        {
            if (entity <= 0) return;
            if (off) sentOff.Add(entity); else sentOff.Remove(entity);
        }

        // an event shows or hides one: its own from then on
        public static void Brought(int entity, bool on)
        {
            if (entity <= 0) return;
            if (on) staged.Add(entity); else staged.Remove(entity);
            SentOff(entity, !on);
        }

        // An event is about to play an object: false when it isn't on the field (its NPC's switch is off), and the event
        // doesn't bring it on (`shows`). The game waits for a move of such an object for good, so its steps are made
        // here at once, unseen, as on the SNES. One it brings on is made ready for the script's Show.
        public static bool Stage(int entity, bool shows, int dx = 0, int dy = 0)
        {
            if (entity <= 0 || staged.Contains(entity)) return true;
            var fc = FieldMaps.Controller;
            if (fc?.entityList == null) return true;
            foreach (var e in fc.entityList)
            {
                if (e?.Property == null || e.Property.EntityId != entity || e.gameObject == null) continue;
                if (e.gameObject.activeInHierarchy) return true;
                if (shows)
                {
                    staged.Add(entity);
                    e.gameObject.SetActive(true);
                    e.Hide(0f);
                    return true;
                }
                if (dx != 0 || dy != 0)
                    e.transform.position += fc.ConvertCellPositionToWorldPosition(new UnityEngine.Vector3(dx, dy, 0)) -
                                            fc.ConvertCellPositionToWorldPosition(UnityEngine.Vector3.zero);
                return false;
            }
            return true;
        }

        const int NpcObject = 6;      // a PR map object's type: an NPC
        const int DoorObject = 3;     // ... a door (GotoMap)

        // The party is in a room and its own load script is done: the remaster's NPCs whose SNES NPCs all have their
        // switch off are taken off, as the SNES leaves them out when it loads a map (a boss beaten, a guard who left), and
        // so are those whose SNES NPC the mod took off the map (the room's Gone), and the objects that stand in an NPC's
        // place (the room's Stands: a boss's figure and the walls beside it, the lock of a door).
        // From here on the events show and hide them (SnesEventPrHost.Mirror). Only where the package says which
        // switches a new game starts with (init_bits): without, the VM's state doesn't know an NPC that is there.
        public static void Settle()
        {
            var p = SnesEventRunner.Package;
            if (!On || p == null || SnesEventRunner.State == null) return;
            try
            {
                int visit = FieldMaps.Active?.Revision ?? -1;
                if (settled != visit) { staged.Clear(); sentOff.Clear(); }
                settled = visit;
                ShowAdded(MapScripts.MapId, true);
                if (p.InitFirst < 0) return;
                if (Current() is not { } here) return;
                bool ours = p.Owned.Contains(here.SnesMap);     // a map the mod left alone: only the locks of its doors
                if (!ours && here.Pr.Stands.Count == 0) return;
                var fc = FieldMaps.Controller;
                if (fc?.entityList == null) return;
                var gone = new List<int>();
                foreach (var e in fc.entityList)
                {
                    var prop = e?.Property;
                    if (prop == null || prop.EntityId <= 0) continue;
                    if (here.Pr.Stands.TryGetValue(prop.EntityId, out var slots))
                    {
                        if (StandsFor(here.Room, slots) || e.gameObject == null || !e.gameObject.activeInHierarchy) continue;
                        e.Hide(0f);
                        gone.Add(prop.EntityId);
                        continue;
                    }
                    if (!ours || (int)prop.ObjectType != NpcObject || p.IsAdded(MapScripts.MapId, prop.EntityId)) continue;
                    var mine = here.Pr.Triggers.FindAll(t => t.EntityId == prop.EntityId);
                    if (!here.Pr.Gone.Contains(prop.EntityId) &&
                        (mine.Count == 0 || mine.Exists(t => t.Kind != "npc" || t.Role != SnesEventPackage.TriggerRole.Plain || Shown(here.Room, t)))) continue;
                    if (e.gameObject == null || !e.gameObject.activeInHierarchy) continue;
                    e.Hide(0f);
                    if (here.Pr.Gone.Contains(prop.EntityId))
                        foreach (var r in e.gameObject.GetComponentsInChildren<UnityEngine.Renderer>(true)) r.enabled = false;
                    gone.Add(prop.EntityId);
                }
                if (gone.Count > 0) Kit.Info($"[snesev] SNES map {here.SnesMap}: not here (switch off, or no NPC of the mod's): entities {string.Join(", ", gone)}");
            }
            catch (Exception e) { Hooks.WarnOnce("snesev-settle", e); }
        }

        // whether one of these NPCs of the SNES map has its switch on (but: a switch a running event turns off)
        public static bool StandsFor(SnesEventPackage.Room room, int[] slots, int but = -1) =>
            room.Npcs.Exists(n => Array.IndexOf(slots, n.Index) >= 0 && n.ShowBit != but && SwitchOn(n));

        // The room's Gone stay away. A scene of the remaster's which the port still plays for what it shows of the room (the
        // spikes of the Pyramid of Moore, whose wall lets two snakes out) puts them on the field again. It plays to its end
        // with them there, unseen (Settle), since a move of someone who isn't on the field can hold it for good.
        static int awayFrame;
        static void KeepAway(int revision)
        {
            if (settled != revision || UnityEngine.Time.frameCount - awayFrame < 5 || MapScripts.Busy || SnesEventRunner.Busy) return;
            awayFrame = UnityEngine.Time.frameCount;
            if (Current() is not { } here || here.Pr.Gone.Count == 0 || FieldMaps.Controller?.entityList is not { } list) return;
            foreach (var e in list)
                if (e?.Property != null && here.Pr.Gone.Contains(e.Property.EntityId) && e.gameObject != null && e.gameObject.activeSelf)
                {
                    e.Hide(0f);
                    Kit.Info($"[snesev] SNES map {here.SnesMap}: entity {e.Property.EntityId} came back on in a scene of the remaster's: taken off");
                }
        }

        // the PR entity ids of the objects on the field now (shown: without the hidden ones; steppedOn: those that hear the
        // party's step on what it rides), or null off the field
        public static HashSet<int> OnField(bool shown = false, bool steppedOn = false)
        {
            var fc = FieldMaps.Controller;
            if (fc?.entityList == null) return null;
            var ids = new HashSet<int>();
            int riding = steppedOn ? SnesEventRunner.Host?.Quantity(null, "riding") ?? 0 : 0;
            foreach (var e in fc.entityList)
            {
                var prop = e?.Property;
                if (prop != null && (!shown || e.gameObject != null && e.gameObject.activeInHierarchy) &&
                    (!steppedOn || e.TryCast<Last.Entity.Field.EventTriggerEntity>() != null && (riding == 0 || prop.CheckTargetTransportationIds(riding))))
                    ids.Add(prop.EntityId);
            }
            return ids;
        }

        // the VM's own warp named the SNES map it went to: that PR room stands for it until the party leaves
        public static void Arrived(int prMap, int snesMap)
        {
            arrivedPr = prMap; arrivedSnes = snesMap;
            choiceRevision = -1;    // chosen again: the warp's map wins
        }

        // before the game starts an object's own action, talked to or stepped on. -> whether it may
        public static bool Action_Prefix(Last.Entity.Field.FieldEntity __0)
        {
            if (!On || __0 == null) return true;
            try
            {
                var prop = __0.Property;
                if (prop == null) return true;
                int oid = prop.ObjectId, eid = prop.EntityId;
                if (HoldTarget != null && Array.IndexOf(HoldTarget, eid) >= 0)
                {
                    LastRoute = $"map {MapScripts.MapId}: object {oid} entity {eid} before its turn: dropped (the walker's case)";
                    return false;
                }
                if (HoldActions)
                {
                    LastRoute = $"map {MapScripts.MapId}: object {oid} entity {eid} after the case's own: dropped (the walker's case)";
                    return false;
                }
                if (SnesEventRunner.Busy)
                {
                    // The VM runs one event at a time and asks nothing of the field meanwhile, as the SNES: an object that
                    // is one of the SNES's triggers (or a door on a step trigger's cell: the event took the step) waits,
                    // or its own script would start inside the event's. Any other object's action is the PR's own.
                    if (Current() is { } now && now.Pr.Triggers.Exists(t => IsFor(t, __0, now.Pr)))
                    {
                        LastRoute = $"map {MapScripts.MapId}: object {oid} entity {eid} while the VM's event runs: held";
                        return false;
                    }
                    return Left($"object {oid} entity {eid} while the VM's event {SnesEventRunner.StatusLine()}: the PR's own");
                }
                Walked();
                var here = Here();
                if (here == null)
                {
                    return Left($"object {oid} entity {eid}: no SNES map of the port's stands here ({LastChoice})");
                }
                // the PR entity's EntityId (the room's own numbering, the same at runtime); a runtime ObjectId is a layer index,
                // not the tiled object id, so only an explicit object_id property matches it
                var hits = here.Value.Pr.Triggers.Where(t => (t.PropObjectId > 0 && t.PropObjectId == oid) ||
                                                             IsFor(t, __0, here.Value.Pr)).ToList();
                if (hits.Count == 0)
                {
                    return PrOwn(here.Value.Pr, eid, $"object {oid} entity {eid} has no SNES trigger on SNES map {here.Value.SnesMap}");
                }
                var pick = Pick(hits, here.Value.SnesMap, here.Value.Room, here.Value.Pr);
                int ev = pick.Event;
                if (pick.Gated && !Shown(here.Value.Room, pick))
                {
                    return PrOwn(here.Value.Pr, eid, $"object {oid} entity {eid} for the NPC at ({pick.X},{pick.Y}), whose switch is off");
                }
                if (pick.StandIn && !Shown(here.Value.Room, pick))
                {
                    LastRoute = $"map {MapScripts.MapId}: object {oid} entity {eid} for the NPC at ({pick.X},{pick.Y}), whose switch is off: nothing, as on the SNES";
                    return false;
                }
                // (a cell that is a step trigger and one of the map's exits: with no event due the SNES takes the exit, here
                // the object's own way out: FF V's Library, a door on the world map)
                if ((pick.Pass || pick.Kind == "tile" && SnesEventRunner.Package.IsExit(here.Value.SnesMap, pick.X, pick.Y)) && EventOf(ev, here.Value.SnesMap) == 0)
                {
                    return PrOwn(here.Value.Pr, eid, $"object {oid} entity {eid} on the step trigger at ({pick.X},{pick.Y}): entry {ev:X6} runs no event");
                }
                // (the exit is the next cell on the SNES, whose trigger here has nothing to say now: a house whose door plays a
                // scene once, a gate that is open)
                bool door = here.Value.Pr.ScriptedDoors.TryGetValue(eid, out var way);
                if (door && way.Exit != null && pick.Kind == "tile")
                {
                    if (Free(way.Exit, pick, here.Value.SnesMap))
                    {
                        LastRoute = $"map {MapScripts.MapId}: object {oid} entity {eid}, the way out beside the step trigger at ({pick.X},{pick.Y}): entry {ev:X6} runs no event";
                        Kit.Info("[snesev] left " + LastRoute);
                        return Leave(way.Exit, here.Value.SnesMap, true);
                    }
                    wayOut = (lastRevision, here.Value.SnesMap, pick, way.Exit, SnesEventRunner.PlayerCell());
                }
                // a gate the SNES has nothing (more) to say about is the PR's to open: shut, it would hold the party on its
                // cell for good. One whose event waits for something (a tablet) stays shut, as on the SNES
                bool gate = here.Value.Pr.Gates.TryGetValue(eid, out var opening);
                if (gate && EventOf(ev, here.Value.SnesMap) == 0 && Done(ev, here.Value.SnesMap))
                {
                    return PrOwn(here.Value.Pr, eid, $"object {oid} entity {eid}, a gate at ({pick.X},{pick.Y}): entry {ev:X6} runs no event");
                }
                // an event earlier in this room visit gave the NPC another talk event
                var npc = pick.Kind == "npc" ? here.Value.Room.Npcs.FirstOrDefault(n => n.X == pick.X && n.Y == pick.Y && n.Event == pick.Event) : null;
                if (npc != null && SnesEventRunner.Dialect != null &&
                    events.TryGetValue((here.Value.SnesMap, SnesEventRunner.Dialect.NpcFirst + npc.Index), out var changed)) ev = changed;
                Routed++;
                LastRoute = $"map {MapScripts.MapId}: {pick.Kind} ({pick.X},{pick.Y}) object {oid} entity {eid} -> SNES map {here.Value.SnesMap} event {ev:X6}" +
                            (ev != pick.Event ? $" (changed from {pick.Event:X6})" : "");
                Kit.Info("[snesev] route " + LastRoute);
                // the event changes the map's tiles: the room shows it with the PR's own script, once the event is over
                WaitToShow(here.Value.Pr, eid, EventOf(ev, here.Value.SnesMap));
                // an event that does nothing but open the gate: the PR opens it its own way, now, and the event has its flags
                // when that is over
                if (gate && opening.Contains(EventOf(ev, here.Value.SnesMap)))
                {
                    gateEvent = (lastRevision, ev, here.Value.SnesMap, here.Value.Pr);
                    gateRoute = Routed;
                    return true;
                }
                // an event that is this door: what the door's own script sets for the room beyond it (the SNES event changes
                // that map's tiles once the party is there; the PR's room is drawn from its switch as it loads)
                if (door && SnesEventRunner.Package.Lands.ContainsKey(EventOf(ev, here.Value.SnesMap)))
                    foreach (var (segment, index, value) in way.Switches)
                        Last.Interpreter.DataStorage.Instance?.Set((Last.Interpreter.DataStorage.Category)segment, index, value);
                byStep = pick.Kind == "tile";
                talked = npc != null && SnesEventRunner.Dialect.TalkTurnsBack && SnesActors.Looks(eid) is { } looks
                    ? (FieldMaps.Active?.Revision ?? -1, eid, looks) : null;
                SnesEventRunner.Run(ev, here.Value.SnesMap, here.Value.Pr);
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("snesev-route", e); return true; }
        }

        // Whether a trigger is tied to the PR object that acts: by the object's entity id. The remaster gives most doors and
        // some of its event objects none (0): those go by the cell they stand on (a stand-in's can be beside its NPC's).
        static bool IsFor(SnesEventPackage.Trigger t, Last.Entity.Field.FieldEntity who, SnesEventPackage.PrRoom pr)
        {
            var prop = who.Property;
            if (t.EntityId > 0) return t.EntityId == prop.EntityId;
            if (t.EntityId != 0 || prop.EntityId != 0) return false;
            int type = (int)prop.ObjectType;
            if (t.Pass ? type != DoorObject : !t.StandIn || type == DoorObject || type == NpcObject) return false;
            var fc = FieldMaps.Controller;
            if (fc == null) return false;
            var cell = SnesEventRunner.CellOf(fc, who.transform.position);
            var (x, y) = pr.SnesCell(cell.X, cell.Y);
            return Math.Abs(x - t.X) + Math.Abs(y - t.Y) <= (t.StandIn ? 1 : 0);
        }

        // the SNES map has nothing for this object now: the PR's own action, unless the porter cut it (FrontEnd.maps
        // "cut": the PR's reward, fight or scene where the mod took it out, or has it elsewhere). -> whether it runs
        static bool PrOwn(SnesEventPackage.PrRoom room, int entity, string why)
        {
            bool cut = room.Cut.Contains(entity);
            Left($"{why}: the PR's own{(cut ? " is cut" : "")}");
            return !cut;
        }

        // the router starts no event for an action: said in the log, or a script of the remaster's that runs has no reason
        static bool Left(string why)
        {
            LastRoute = $"map {MapScripts.MapId}: {why}";
            leftFrame = UnityEngine.Time.frameCount;
            Kit.Info("[snesev] left " + LastRoute);
            return true;
        }
        static int leftFrame = -1;

        // the room change the running event waits to show (the room visit it belongs to, the PR's script)
        static (int Revision, string Script)? roomChange;
        // that script has the change's shaking and sounds: the event's own are left out (SnesEventPrHost)
        public static bool ShowsRoomChange => roomChange is { } c && c.Revision == lastRevision || gateRoute == Routed;

        // the event of a gate the PR is opening itself (the room visit it belongs to), and the route that began it
        static (int Revision, int Event, int SnesMap, SnesEventPackage.PrRoom Pr)? gateEvent;
        static int gateRoute = -1;

        static void GateEvent(int revision)
        {
            if (gateEvent is not { } g || SnesEventRunner.Busy || MapScripts.Busy) return;
            gateEvent = null;
            if (g.Revision == revision) SnesEventRunner.Run(g.Event, g.SnesMap, g.Pr);
        }

        // the way out beside the step trigger whose event runs (WayOut): taken once that is over, when the trigger has no
        // more to say and the party still stands there (the SNES's next cell on is the exit)
        static (int Revision, int SnesMap, SnesEventPackage.Trigger Pick, SnesEventPackage.WayOut To, (int X, int Y)? Cell)? wayOut;

        // whether a step trigger lets the party by to the exit beside it: no event for one who faces that way
        static bool Free(SnesEventPackage.WayOut to, SnesEventPackage.Trigger pick, int snesMap)
        {
            int faced = SnesEventPrHost.WalkFacing;
            SnesEventPrHost.WalkFacing = to.From(pick.X, pick.Y);
            try { return EventOf(pick.Event, snesMap) == 0; }
            finally { SnesEventPrHost.WalkFacing = faced; }
        }

        // -> whether the object's own action (the PR's script) does it; asked: that action is what the game asks about now
        static bool Leave(SnesEventPackage.WayOut to, int snesMap, bool asked)
        {
            LeftFrom = (snesMap, to.X, to.Y);
            if (to.Script == "") { SnesEventPrHost.Goto(to.PrMap, to.Point); return false; }
            if (!asked && MapScripts.Start(to.Script) is { } why) Kit.Warn($"[snesev] way out: {why}");
            return true;
        }

        static void TakeWayOut(int revision)
        {
            if (wayOut is not { } w || SnesEventRunner.Busy || MapScripts.Busy || roomChange != null) return;
            wayOut = null;
            if (w.Revision != revision || SnesEventRunner.PlayerCell() != w.Cell || !Free(w.To, w.Pick, w.SnesMap)) return;
            Kit.Info($"[snesev] way out: SNES map {w.SnesMap} ({w.To.X},{w.To.Y}) -> PR map {w.To.PrMap}");
            Leave(w.To, w.SnesMap, false);
        }

        static void WaitToShow(SnesEventPackage.PrRoom room, int entity, int ev) =>
            roomChange = room.Shows.TryGetValue(entity, out var show) && show.Events.Contains(ev) ? (lastRevision, show.Script) : null;

        // A routed object can call a different object's event. Let the actual tile write request
        // its room script, once per visit's action. Explicit object bindings and native gates win.
        internal static bool TileChange(SnesEventVm vm, SnesEventPackage.PrRoom room, bool queue = true)
        {
            if (began.Revision != lastRevision || room?.Id != MapScripts.MapId) return false;
            if (ShowsRoomChange) return true;
            if (vm.TileScript(room) is not { } script) return false;
            if (queue) roomChange = (lastRevision, script);
            return true;
        }

        // The room change's script belongs to the event: the field stays in the event's state until that is over too. The
        // game's own scripts never play with the field in the player's hands. As one ends, the game puts the party back
        // on the floor it was on when the script began: one that had walked on by then stood inside the walls.
        internal static bool RoomChangeDue => roomChange != null;
        static int shownFrame = -1;     // the frame that script started (-1: none plays)

        static void ShowRoomChange(int revision)
        {
            var host = SnesEventRunner.Host;
            if (shownFrame >= 0)
            {
                if (UnityEngine.Time.frameCount - shownFrame < 2 || MapScripts.MainCoreAlive(Last.Interpreter.Integrator.Instance)) { host.HoldEventState(); return; }
                shownFrame = -1;
                if (roomChange == null && !SnesEventRunner.Busy) host.EndEventState();
            }
            if (roomChange == null || SnesEventRunner.Busy || MapScripts.Busy) return;
            var (visit, script) = roomChange.Value;
            roomChange = null;
            if (visit != revision) { host.EndEventState(); return; }    // the event went on to another room
            host.HoldEventState();
            string why = MapScripts.Start(script);
            Kit.Info($"[snesev] room change: {script}" + (why == null ? "" : ": " + why));
            if (why == null) shownFrame = UnityEngine.Time.frameCount;
            else host.EndEventState();
        }

        // The trigger an action on a PR object means, of the several it can stand for: story variants of one NPC (the one
        // whose show bit is set), an NPC and the step trigger before it, neighbouring step triggers the remaster made one
        // object. One whose case list runs an event now comes before one that has nothing to do; among those an NPC of the
        // very cell the party stepped on (the SNES's stands there and answers before anyone could step on), the step
        // trigger the party stands on, then the NPC on the cell the party faces (two NPCs side by side the remaster made
        // one object).
        static SnesEventPackage.Trigger Pick(List<SnesEventPackage.Trigger> hits, int snesMap, SnesEventPackage.Room room, SnesEventPackage.PrRoom pr)
        {
            var shown = hits.Where(t => t.Kind != "npc" || Shown(room, t)).ToList();
            if (shown.Count < 2) return shown.FirstOrDefault() ?? hits[0];
            var runs = shown.Where(t => EventOf(t.Event, snesMap) != 0).ToList();
            if (runs.Count < 2) return runs.FirstOrDefault() ?? shown[0];
            (int X, int Y)? on = SnesEventRunner.PlayerCell() is { } cell ? pr.SnesCell(cell.X, cell.Y) : null;
            var ahead = on is { } o ? Ahead(o) : null;
            return runs.Find(t => t.Kind == "npc" && (t.X, t.Y) == on) ?? runs.Find(t => t.Kind == "tile" && (t.X, t.Y) == on) ?? runs.Find(t => t.Kind == "npc" && (t.X, t.Y) == ahead) ?? runs[0];
        }

        // the cell the party faces from (x, y); null without a field
        static (int X, int Y)? Ahead((int X, int Y) from)
        {
            switch (SnesEventRunner.Host.Quantity(null, "facing"))
            {
                case 0: return (from.X, from.Y - 1);
                case 1: return (from.X + 1, from.Y);
                case 2: return (from.X, from.Y + 1);
                case 3: return (from.X - 1, from.Y);
                default: return null;
            }
        }

        static bool Shown(SnesEventPackage.Room room, SnesEventPackage.Trigger t)
        {
            var npc = room.Npcs.FirstOrDefault(n => n.X == t.X && n.Y == t.Y && n.Event == t.Event);
            return npc == null || SwitchOn(npc);
        }

        internal static bool SwitchOn(SnesEventPackage.Npc npc)
        {
            var s = SnesEventRunner.State;
            // a show bit below the game's first NPC switch is no switch: always shown. FF VI's start at 0x300; a package
            // that carries the new game's NPC switches (init_bits: FF V's, from 0x200) says where its own start. (With
            // 0x300 for FF V, an NPC under switch 0x100 counted as shown whatever its switch said, and took the talk
            // from the story variant on its cell that was, whose event never started.)
            var pkg = SnesEventRunner.Package;
            int first = pkg != null && pkg.InitFirst >= 0 ? pkg.InitFirst : 0x300;
            return npc == null || s == null || npc.ShowBit < first || s.Stands((SnesEventRunner.Dialect?.NpcFirst ?? -1) + npc.Index, npc.ShowBit);
        }

        // The SNES checks the airship at cruising altitude, even without a step.
        // Wait for player control after boarding. Check the entry once per flight
        // in this room so a script cannot start again as soon as it finishes.
        static int flightFrames;
        static void CheckFlight()
        {
            var p = SnesEventRunner.Package;
            if (p.FlightEntries.Count == 0 || WalkerPlays || entranceDue || SnesEventRunner.Busy ||
                SnesEventRunner.State is not { } state || Here() is not { } here ||
                !p.FlightEntries.TryGetValue(here.SnesMap, out var flight)) return;
            if (FieldMaps.MainGameState != SubSceneManagerMainGame.State.Player || MapScripts.Busy) return;
            if (SnesEventRunner.Host.Quantity(null, "riding") is not int riding) return;
            if (riding != flight.Row && riding != p.Vehicle(state, flight.Row)) { flightFrames = 0; return; }
            if (flightFrames >= 3) return;
            flightFrames++;
            if (flightFrames < 3) return;
            if (EventOf(flight.Entry, here.SnesMap) <= 0) return;
            LastRoute = $"map {MapScripts.MapId}: flight {riding} -> SNES map {here.SnesMap} event {flight.Entry:X6}";
            Kit.Info("[snesev] route " + LastRoute);
            Routed++;
            byStep = true;
            SnesEventRunner.Run(flight.Entry, here.SnesMap, here.Pr);
        }

        // each frame: a new room on the field -> its SNES entrance event, once the room's own load script is done
        public static void Update()
        {
            if (!On || SnesEventRunner.Package == null) return;
            var f = FieldMaps.Active;
            if (f == null) return;
            // (before anything asks which SNES map the new room stands for)
            if (f.Value.Revision != lastRevision)
            {
                // the room left: its SNES map, and the cell the party left it from, say where its door led
                bool known = choiceRevision == lastRevision && choice != null;
                prevSnes = known ? choice.Value.SnesMap : -1;
                prevCell = known && stood is { } s && s.Revision == lastRevision ? choice.Value.Pr.SnesCell(s.X, s.Y) : null;
                if (LeftFrom is { } left) (prevSnes, prevCell, LeftFrom) = (left.SnesMap, (left.X, left.Y), null);
                WorldReturn.Arrived(prevSnes, prevCell);
                if (f.Value.MapId != arrivedPr) arrivedPr = arrivedSnes = -1;
                lastRevision = f.Value.Revision;
                flightFrames = 0;
                events.Clear();     // a room load reads the NPCs' events from the map again
                if (!SnesEventRunner.Busy) SnesEventRunner.State?.OnMap.Clear();     // and their switches (an event's own warp: the VM's)
                if (settled != lastRevision) { staged.Clear(); sentOff.Clear(); }
                // a room the running scene warped into: the scene goes on there; its entrance event isn't started over it
                // (the SNES calls it from inside the warp when the warp's flags ask; not modelled yet)
                entranceDue = !SnesEventRunner.Busy;
                arrivalDue = null;
                changedFrame = UnityEngine.Time.frameCount;
                addedFrame = 0;         // (nobody who isn't here is seen as the room comes on)
            }
            ShowAdded(f.Value.MapId);
            GateEvent(f.Value.Revision);
            SnesPeople.Update(SnesEventRunner.Package, f.Value.MapId);
            ShowRoomChange(f.Value.Revision);
            TakeWayOut(f.Value.Revision);
            KeepAway(f.Value.Revision);
            Walked();
            if (stepPoll) PollStep(f.Value.Revision);
            SnesRoomSong.Update();
            if (arrivalDue != null) Underfoot();
            CheckFlight();
            // the choice reads the field's objects: only once the room's own load script has placed them
            if (!entranceDue || UnityEngine.Time.frameCount - changedFrame < 3 || MapScripts.Busy || SnesEventRunner.Busy) return;
            entranceDue = false;
            arrivalDue = SnesEventRunner.PlayerCell();
            Settle();
            var h = Here();
            if (Current() is { } room) SnesRoomSong.Entered(room.SnesMap, false);
            else SnesRoomSong.Left();
            if (h == null || h.Value.Room.Entrance <= 0) return;
            int ev = h.Value.Room.Entrance;
            Routed++;
            LastRoute = $"map {MapScripts.MapId}: entrance -> SNES map {h.Value.SnesMap} event {ev:X6}";
            Kit.Info("[snesev] route " + LastRoute + " (" + LastChoice + ")");
            SnesEventRunner.Run(ev, h.Value.SnesMap, h.Value.Pr);
        }
    }
}
