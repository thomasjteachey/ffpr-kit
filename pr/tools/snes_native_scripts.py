"""Game-free rules for the remaster's own scripted objects in the rooms a port owns.

A PR room keeps objects with scripts of the remaster's own (a pedestal that gives a job, a boss's spot, a wall that
opens). Where a mod has its own events, the port decides for each of them, by rule, from the mod's ROM tables and the
remaster's scripts; no list of objects is kept by hand:

  cut        (cut_objects) the script gives, fights, changes the party or plays a scene, and the SNES map has nothing on
             its cell: the kit's router starts nothing there (the room row's "cut").
  shows      (room_changes) the script only shows a change of the room that an SNES event makes to the map's tiles: the
             router starts it when that event is over (the room row's "shows").
  gone       (left_behind) a person of the original game's whom the mod took off the map: the kit hides them in the room (the
             room row's "gone"). One who waits off the room's cells for a scene, and stands for nobody of the mod's, is
             gone and cut.
  stands     (stands) an object of the remaster's, not one of its people, in an NPC's place: a boss's figure, the walls
             beside it, a fire, a sealed weapon, the lock of a door. It is there as long as the NPC is (the room row's
             "stands"). One that shuts a door the SNES never shuts stands for nobody, and is never there.
  owned too  (flag_driven, landed_on) maps the mod left alone that the port must answer for all the same.

A game's event front end (snes_event_common.FrontEnd) is the seam. On top of FrontEnd's, the game's module gives:
  is_world(m)               whether an SNES map is a world map (the remaster's own vehicles and doors stay)
  calls(rom, e)             {event e and every event it calls}
  event_bytes(rom, e)       one event's commands, to walk from 0
  warp_commands(rom)        [(event, SNES map, x, y)]: every warp command of every event
  quiet_on_arrival(conds)   whether a trigger's conditions keep it from running under a party a warp put on it
and data/<game>_script_weights.json says what each of the remaster's scripts does (tools/audit/prscript.py, from the
game's own files: `python -m audit.prscript weights <game>`).
"""
import json
import os
from functools import lru_cache

import snes_event_common as C

TILE_PRIMS = ("tiles",)     # the dialect primitives that change a map's tiles
GATE = 8                    # the PR map object type of a gate (OpenTrigger)
DOOR = 3                    # ... of a door to another map (GotoMap)
# the dialect primitives of an event that does nothing but open a gate (and walk the party through it)
OPENING = {"tiles", "event_bit", "actor", "sound", "sound_driver", "shake", "wait", "nop", "return", "unsupported"}
FIGURES = {5, 10, 11}       # PR map object types that can stand in a person's place: a wall, a figure, a picture


class NativeScripts:
    """The rules for one game's front end (fe: a snes_event_common.FrontEnd)."""

    def __init__(self, fe):
        self.fe, self.g = fe, fe.g
        self.doc = lru_cache(maxsize=None)(self._doc)

    def _doc(self):
        """data/<game>_script_weights.json: {"scripts", "by_flags", "shows"}."""
        from kit_data import kit_data
        path = os.path.join(self.g.DATA, f"{self.g.GAME}_script_weights.json")
        with open(kit_data(path, "what the remaster's own field scripts do"), encoding="utf-8") as f:
            return json.load(f)

    def weights(self):
        """{the remaster's field script: "reward" | "scene"}."""
        return self.doc()["scripts"]

    def names(self):
        """{script id: name} of the remaster's field scripts."""
        return C.script_names(os.path.join(self.g.GAME_DIR, "master", "Assets", "GameAssets", "Serial", "Data", "Master"))

    def cut_objects(self, rom):
        """FrontEnd.maps' cut: the objects of a PR room whose own script gives a reward, starts a fight, changes the
        party or plays a scene, where the SNES map the room stands for has nothing on their cell. The map's own tables
        say everything a player can meet there, so on the SNES nothing happens on that cell: the mod took the event
        out, or has it somewhere else. Left alone: an object on one of the map's exits (the remaster's scripted doors),
        a chest (the port's chest tables decide it) and one parked off the room's cells (scenes start those, no player
        does; left_behind sees to the people among them)."""
        names, weights, triggers, is_world = self.names(), self.weights(), rom.map_triggers(), self.g.is_world

        def cut(m, _rname, objs, trig, cell):
            if is_world(m):
                return []           # the world maps: the PR's own vehicles and doors
            doors = {cell(x, y) for x, y, kind, _a, _b, _c in triggers.get(m, []) if kind == "exit"}
            tied = {r[6] for r in trig}
            return sorted({p["entity_id"] for _fn, t, x, y, p in objs
                           if "entity_id" in p and p["entity_id"] not in tied and (x, y) not in doors
                           and t != C.CHEST_TYPE and x >= 0 and y >= 0
                           and names.get(p.get("script_id") or 0) in weights})
        return cut

    def claim(self, rom, maps, owned, entries, grow=True):
        """Settles which maps the port answers for, once the rooms are tied (FrontEnd.maps, FrontEnd.owned): grow: the
        maps the mod left alone that it must own all the same join `owned` (flag_driven, landed_on), if it changed any
        (the game ported as itself plays the remaster's own story); then a room of a map that is still not owned loses
        its "cut" (the remaster's own events are that map's port).
        -> {SNES map: {(x, y)}}, the step triggers to answer whether the mod changed them or not (landed_on)."""
        landed = {}
        if grow and owned:
            owned |= self.flag_driven(maps, owned)
            landed = self.landed_on(rom, maps, owned, entries)
            owned |= set(landed)
        for m, d in maps.items():
            if int(m) not in owned:
                for r in d["rooms"]:
                    r.pop("cut", None)
        return landed

    def left_behind(self, rom, vrom, maps, owned):
        """Writes each room row's "gone": the remaster's people (entity ids) who stand where the original game has an NPC
        and the mod's map has none, and who stand for no NPC of the mod's elsewhere. On the SNES nobody is there; in the
        game they would stand in the way, and on a step trigger's cell nobody could set it off. The remaster stands some
        a cell or two from where the original has them: on a map that lost people, those that are cut (cut_objects) are
        gone too, wherever they stand (the Machine Heads of the Pyramid of Moore).
        So are the people parked off the room's cells whose own script gives, fights or plays a scene, where they stand
        for no NPC of the mod's either (the ties are settled by now): a scene the port still plays for what it shows of
        the room (a wall opens), or the room's own timer, would bring them in, and from then on they act when they touch
        the party. They are cut as well. (FF V's Pyramid of Moore: its snakes come out of the wall a second after the
        party is in, and their touch starts the original's battle by number. A mod with no snakes there gave that
        number to its last battle.) An object of another kind with a scene of its own, on such a cell, is one of them
        too (FF IV's doors that attack). -> how many."""
        mine, theirs, count, names, weights = rom.npcs(), vrom.npcs(), 0, self.names(), self.weights()
        for m in owned:
            if self.g.is_world(m):
                continue
            here = {(x, y) for _slot, _sc, x, y in mine.get(m, [])}
            left = {(x, y) for _slot, _sc, x, y in theirs.get(m, [])} - here - {(0, 0)}      # (0,0: an unused slot)
            for r in (maps.get(str(m)) or {}).get("rooms", []):
                cells = {C.row_cell(r, x, y) for x, y in left}
                used = {t[6] for t in r["triggers"]} | set(r["entities"].values())
                there = [(t, x, y, p) for _fn, t, x, y, p in self.fe.room_objects(r["name"])
                         if p.get("entity_id", 0) > 0 and p["entity_id"] not in used]
                people = [(x, y, p) for t, x, y, p in there if t == C.NPC_TYPE]
                scenes = {p["entity_id"] for t, x, y, p in there
                          if t != C.NPC_TYPE and (x, y) in cells and names.get(p.get("script_id") or 0) in weights}
                waiting = {p["entity_id"] for x, y, p in people
                           if (x < 0 or y < 0) and names.get(p.get("script_id") or 0) in weights}
                cut = set(r.get("cut", ())) if left else ()
                gone = sorted({p["entity_id"] for x, y, p in people if (x, y) in cells or p["entity_id"] in cut} | waiting | scenes)
                if waiting:
                    r["cut"] = sorted({*r.get("cut", ()), *waiting})
                if gone:
                    r["gone"] = gone
                    count += len(gone)
        return count

    def stands(self, maps, owned, first, seen, lock=lambda m, slot: False, open_doors=()):
        """Writes each room row's "stands", {entity id: [NPC slots]}: the objects of the remaster's that are none of its
        people (FIGURES) and stand on an SNES NPC's cell, or answer for one. The remaster takes them off with story flags
        of its own, which a port never sets, so without this they stay for good: the boss beaten, his figure and two
        walls still in the doorway behind him (FF V's Wind Shrine, 2026-12-27). The kit hides one while every NPC it
        stands for has its switch off, and the events show and hide it with them (SnesEventRouter.Settle,
        SnesEventPrHost.Mirror).
        first(bit) -> whether an NPC's switch is on when a game starts; seen(m, slot) -> whether the NPC has a picture.
        One that starts away counts only with a picture, and only for an object that is in the way: any other is a spot
        for a scene to use, and what the remaster draws on its cell is the room's (the Wind Crystal).
        On a map the mod left alone only the locks of its doors count (lock(m, slot): an NPC who is an obstacle and no
        more), each there while his switch is on. A mod that turns the switch off from the first event on has the door open (FF V's
        Castle Exdeath: no way out of it, 2026-12-27). The remaster's own lock can stand a row off his cell, in the
        door itself.
        open_doors: {(SNES map, x, y)}, the exits the remaster shuts until a scene of the original has been played, and
        the SNES never does. -> how many objects."""
        count = 0
        for m in sorted(int(k) for k in maps):
            d = maps[str(m)]
            if self.g.is_world(m):
                continue
            if m not in owned:
                count += self.locks(d, first, lambda slot: lock(m, slot))
                continue
            people = [n for n in d.get("npcs", []) if (n[1], n[2]) != (0, 0) and (first(n[4]) or seen(m, n[0]))]
            for r in d.get("rooms", []) if people else ():
                figures, solid, rows, there = {}, set(), {}, set()
                for _fn, t, x, y, p in self.fe.room_objects(r["name"]):
                    if t in FIGURES and p.get("entity_id", 0) > 0:
                        figures.setdefault(p["entity_id"], set()).add((x, y))
                        if p.get("collision"):
                            solid.add(p["entity_id"])
                for slot, x, y, entry, bit in people:
                    at = C.row_cell(r, x, y)
                    here = {e for e, cells in figures.items() if at in cells}
                    here |= {t[6] for t in r["triggers"] if t[:4] == ["npc", x, y, entry] and t[6] in figures
                             and t[7:] in ([], [C.STAND_IN])}
                    for e in here:
                        rows.setdefault(e, []).append(slot)
                        if first(bit):
                            there.add(e)
                if rows := {str(e): sorted(slots) for e, slots in sorted(rows.items()) if e in there | solid}:
                    r["stands"] = rows
                    count += len(rows)
        for m, x, y in sorted(open_doors):
            for r in (maps.get(str(m)) or {}).get("rooms", []) if m in owned else ():
                doors, solid = self.doorways(r)
                for e in sorted(solid.get(C.row_cell(r, x, y), ())):
                    if C.row_cell(r, x, y) in doors and str(e) not in r.get("stands", {}):
                        r.setdefault("stands", {})[str(e)] = []
                        count += 1
        return count

    def doorways(self, r):
        """-> ({the cells of room row r's doors}, {cell: {the objects (FIGURES) that shut it}})."""
        doors, solid = set(), {}
        for _fn, t, x, y, p in self.fe.room_objects(r["name"]):
            if t == DOOR:
                doors.add((x, y))
            elif t in FIGURES and p.get("collision") and p.get("entity_id", 0) > 0:
                solid.setdefault((x, y), set()).add(p["entity_id"])
        return doors, solid

    def locks(self, d, first, lock):
        """stands, on a map the mod left alone: the locks of its doors -> how many."""
        count, locks = 0, [n for n in d.get("npcs", []) if (n[1], n[2]) != (0, 0) and first(n[4]) and lock(n[0])]
        for r in d.get("rooms", []) if locks else ():
            doors, solid = self.doorways(r)
            for slot, x, y, _entry, _bit in locks:
                if (at := C.row_cell(r, x, y)) is None:
                    continue
                spot = next((c for c in (at, (at[0], at[1] - 1), (at[0], at[1] + 1)) if c in doors and c in solid), None)
                for e in sorted(solid.get(spot, ())):
                    r.setdefault("stands", {}).setdefault(str(e), []).append(slot)
                    count += 1
        return count

    def flag_driven(self, maps, owned):
        """The maps the mod left alone that the port must own all the same: an object that stands for one of the map's
        triggers has a script that gives something, fights, changes the party or plays a scene, and goes by the
        remaster's own story flags. A port sets those only where the mod's bits say so (the package's native_flags), so
        the script goes by a story that never happened (FF V's Fork Tower: who is in which team); the SNES map's own
        event goes by the bits the mod's events do set, on the VM."""
        names, by_flags = self.names(), set(self.doc()["by_flags"])
        out = set()
        for m, d in maps.items():
            if self.g.is_world(int(m)) or int(m) in owned:
                continue
            for r in d["rooms"]:
                tied = {t[6] for t in r["triggers"]}
                if any(p.get("entity_id") in tied and names.get(p.get("script_id") or 0) in by_flags
                       for _fn, _t, _x, _y, p in self.fe.room_objects(r["name"])):
                    out.add(int(m))
        return out

    def landings(self, rom):
        """{SNES map: {(event, x, y)}} of the events that warp the party onto one of its step triggers: on the SNES the
        trigger under an arriving party runs."""
        steps = {(m, x, y) for m, rows in rom.map_triggers().items() for x, y, kind, _a, _b, _c in rows if kind == "event"}
        out = {}
        for e, m, x, y in self.g.warp_commands(rom):
            if not self.g.is_world(m) and (m, x, y) in steps:
                out.setdefault(m, set()).add((e, x, y))
        return out

    def landed_on(self, rom, maps, owned, entries):
        """{SNES map: {(x, y)}}: the step triggers an event of an owned map warps the party onto. The remaster has no
        trigger there: the script it left the first map by does that part too, and the port plays the mod's event in
        its place (FF V's Fork Tower: who climbs which side is settled on arrival). The kit runs the trigger under an
        arriving party (SnesEventRouter.EventDone), so the port owns those maps and answers those cells, changed or
        not. Left alone: a trigger the game keeps quiet right after a warp (the game's quiet_on_arrival)."""
        g = self.g
        played = {e for m in owned for r in [maps.get(str(m)) or {}]
                  for entry in [t[2] for t in r.get("tiles", [])] + [n[3] for n in r.get("npcs", [])]
                  for _c, first in entries.get(str(entry), {}).get("cases", []) for e in g.calls(rom, first)}
        steps = {(m, x, y): a for m, rows in rom.map_triggers().items() for x, y, kind, a, _b, _c in rows if kind == "event"}
        out = {}
        for m, spots in self.landings(rom).items():
            if not (maps.get(str(m)) or {}).get("rooms"):
                continue
            for e, x, y in spots:
                cases = entries[str(g.TRIGGER_BASE + steps[m, x, y])]["cases"]
                quiet = any(g.quiet_on_arrival(conds) for conds, _ev in cases)
                if e in played and not quiet and any(ev for _c, ev in cases):
                    out.setdefault(m, set()).add((x, y))
        return out

    def gates(self, rom, maps, owned, entries):
        """Writes the rooms' "gates" rows, {entity id: [events]} -> how many: the PR's gates an SNES trigger is tied to,
        each with those of its events that are the gate opening and no more. A gate is an obstacle until its own action
        has opened it, so a port that runs the SNES event in its place shuts the party in on its cell: the router leaves
        the action to the PR, and gives the event its flags. A gate with no such event is listed too: it opens once the
        SNES has nothing left to say there."""
        g, plain, n = self.g, {}, 0

        def opening(e):
            if e not in plain:
                prims = {g.prim(rom.dl, op) for c in g.calls(rom, e)
                         for _pos, op, _n in self.fe.walk(g.event_bytes(rom, c), 0, rom.dl)}
                plain[e] = prims <= OPENING and bool(prims & {"tiles", "event_bit", "actor"})
            return plain[e]
        for m in owned:
            for r in (maps.get(str(m)) or {}).get("rooms", []):
                gates = {p["entity_id"] for _fn, t, _x, _y, p in self.fe.room_objects(r["name"]) if t == GATE and p.get("entity_id")}
                rows = {}
                for t in r["triggers"]:
                    if t[6] in gates:
                        rows.setdefault(t[6], set()).update(e for _c, e in entries[str(t[3])]["cases"] if e and opening(e))
                if rows:
                    r["gates"] = {str(k): sorted(v) for k, v in sorted(rows.items())}
                    n += len(rows)
        return n

    def doors(self, rom, maps, owned):
        """Writes the rooms' "scripted_doors" rows, {entity id: [[[segment, index, value]], [script, PR map, point, x, y] or None]}
        -> how many: the PR's scripted doors an SNES step trigger is tied to. First the switches the door's script sets
        for the room beyond it (a wall the SNES event opens once the party is there: the PR's room is drawn from its own
        switch as it loads). Then the way out: the SNES map's exit on the cell (x, y) beside the trigger, which the PR made
        one object with it; it opens when the trigger has no event to run, or none any more once that has run. Left dead,
        it shuts the party in for good (a house in Crescent, whose exit has a trigger in front of it that plays once) or
        out (the top of the Phoenix Tower, behind a wall that opens). script: the PR's own, "" where that plays a scene or
        gives something: the kit changes the map itself."""
        doors, names, heavy, n = self.doc().get("doors", {}), self.names(), self.weights(), 0
        ids = {int(m): {r["id"] for r in d.get("rooms", [])} for m, d in maps.items()}
        exits = {m: [(x, y, to) for x, y, kind, to, *_ in rows if kind == "exit"] for m, rows in rom.map_triggers().items()}
        for m in owned:
            for r in (maps.get(str(m)) or {}).get("rooms", []):
                ways = {}
                for _fn, _t, _x, _y, p in self.fe.room_objects(r["name"]):
                    script = names.get(p.get("script_id") or 0)
                    if script in doors and p.get("entity_id"):
                        ways.setdefault(p["entity_id"], (*doors[script], "" if script in heavy else script))
                rows = {}
                for kind, x, y, _entry, _a, _b, eid, *_role in r["triggers"]:
                    if kind != "tile" or eid not in ways:
                        continue
                    leads, switches, script = ways[eid]
                    out = min(((abs(x - ex) + abs(y - ey), [script, *way, ex, ey]) for ex, ey, to in exits.get(m, ())
                               for way in leads if 0 < abs(x - ex) + abs(y - ey) <= C.DOORSTEP and way[0] in ids.get(to, ())),
                              default=(0, None))[1]
                    if switches or out:
                        rows[eid] = [switches, out or rows.get(eid, [0, None])[1]]
                if rows:
                    r["scripted_doors"] = {str(k): v for k, v in sorted(rows.items())}
                    n += len(rows)
        return n

    def room_changes(self, rom, maps, owned, entries):
        """Writes the rooms' "shows" rows, {entity id: [script, [events]]} -> how many. A trigger's event changes the
        map's tiles (a wall opens, a switch turns), which the VM can't do to a PR room, whose walls are objects with
        scripts of their own. The script of the PR object tied to the trigger shows the same change; the router starts
        it once the event is over. Only a script that does nothing else, its fight apart (tools/audit/prscript.shows):
        then the one its fight goes on to runs, so a fight the mod took out stays out and one it kept is the event's."""
        g, names, shows = self.g, self.names(), self.doc()["shows"]
        changing, n = {}, 0

        def changes(e):
            if e not in changing:
                changing[e] = any(rom.dl["ops"].get(f"{op:02X}", {}).get("prim") in TILE_PRIMS for c in g.calls(rom, e)
                                  for _pos, op, _n in self.fe.walk(g.event_bytes(rom, c), 0, rom.dl))
            return changing[e]
        for m in owned:
            for r in (maps.get(str(m)) or {}).get("rooms", []):
                objs = self.fe.room_objects(r["name"])
                script = {}         # (a story layout can have the same object again, without its script)
                for _fn, _t, _x, _y, p in objs:
                    script[p.get("entity_id")] = script.get(p.get("entity_id")) or names.get(p.get("script_id") or 0)
                rows, tied = {}, {t[6] for t in r["triggers"]}
                # a step trigger no object stands on, next to objects that show its change: the mod moved the trigger
                # (one spot between two walls that each had their own): they are its objects
                for x, y, entry in r.get("steps", []):
                    at = C.row_cell(r, x, y)
                    if at is None or not any(e and changes(e) for _c, e in entries[str(entry)]["cases"]):
                        continue
                    for e in sorted({p["entity_id"] for _fn, t, ox, oy, p in objs
                                     if "entity_id" in p and p["entity_id"] not in tied
                                     and shows.get(script[p["entity_id"]]) is not None
                                     and max(abs(ox - at[0]), abs(oy - at[1])) <= 1}):
                        r["triggers"].append(["tile", x, y, entry, -1, -1, e, C.BESIDE])
                        tied.add(e)
                        if e in r.get("cut", ()):
                            r["cut"].remove(e)
                for t in r["triggers"]:
                    if t[6] in rows or shows.get(script.get(t[6])) is None:
                        continue
                    evs = sorted({e for _c, e in entries[str(t[3])]["cases"] if e and changes(e)})
                    if evs:
                        rows[t[6]] = [shows[script[t[6]]] or script[t[6]], evs]
                if rows:
                    r["shows"] = {str(k): v for k, v in sorted(rows.items())}
                    n += len(rows)
        return n
