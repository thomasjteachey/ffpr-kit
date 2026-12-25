"""Game-free rules for the remaster's own scripted objects in the rooms a port owns.

A PR room keeps objects with scripts of the remaster's own (a pedestal that gives a job, a boss's spot, a wall that
opens). Where a mod has its own events, the port decides for each of them, by rule, from the mod's ROM tables and the
remaster's scripts; no list of objects is kept by hand:

  cut        (cut_objects) the script gives, fights, changes the party or plays a scene, and the SNES map has nothing on
             its cell: the kit's router starts nothing there (the room row's "cut").
  shows      (room_changes) the script only shows a change of the room that an SNES event makes to the map's tiles: the
             router starts it when that event is over (the room row's "shows").
  gone       (left_behind) a person of the original game's whom the mod took off the map: the kit hides them in the room (the
             room row's "gone").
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
        does)."""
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
        game they would stand in the way, on a step trigger's cell too (FF V's Exdeath, whom Career Day's map doesn't
        have: nobody could step where his fight starts). -> how many."""
        mine, theirs, count = rom.npcs(), vrom.npcs(), 0
        for m in owned:
            if self.g.is_world(m):
                continue
            here = {(x, y) for _slot, _sc, x, y in mine.get(m, [])}
            left = {(x, y) for _slot, _sc, x, y in theirs.get(m, [])} - here - {(0, 0)}      # (0,0: an unused slot)
            for r in (maps.get(str(m)) or {}).get("rooms", []) if left else ():
                cells = {C.row_cell(r, x, y) for x, y in left}
                used = {t[6] for t in r["triggers"]} | set(r["entities"].values())
                gone = sorted({p["entity_id"] for _fn, t, x, y, p in self.fe.room_objects(r["name"])
                               if t == C.NPC_TYPE and (x, y) in cells and p.get("entity_id", 0) > 0} - used)
                if gone:
                    r["gone"] = gone
                    count += len(gone)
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
                script = {p.get("entity_id"): names.get(p.get("script_id") or 0) for _fn, _t, _x, _y, p in objs}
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
