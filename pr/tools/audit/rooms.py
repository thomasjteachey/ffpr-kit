"""Audit of the ways between maps: whether each SNES map the player can get to has a Pixel Remaster room, and whether
what leads there arrives.

  no-room   an SNES map a way leads to, or one the port owns, that no PR room stands for
  warp      an event's warp that arrives nowhere, or on another cell than the SNES's: the scene goes on from there
  door      a PR door on an SNES exit's cell that leads to a room which doesn't stand for the exit's map
  shut      an SNES exit whose PR way is one object with a step trigger beside it: once that has no event, nobody gets through

The ways are the package's: its maps' exits, and the warps of the events their triggers, NPCs and items can run, followed
from the new game's event. A warp's arrival is read from the port's own room files.
"""
import snes_event_common as C
from snes_map_twins import NEAR

from .events import Events, _kit, game_of
from .model import finding
from .walker import conditions

AUDIT = "rooms"


class Ways:
    def __init__(self, seed):
        self.seed, self.ev = seed, Events(seed)
        self.maps = {int(m): d for m, d in seed.pkg["maps"].items()}
        self.exits = {int(m): [r for r in rows if isinstance(r, list) and r[2] >= 0]
                      for m, rows in (seed.pkg.get("exits") or {}).items()}
        self.parents = set((seed.pkg.get("parents") or {}).get("warps", []))    # warps back to where the party came from

    def warps(self, events):
        """[(event, command address, SNES map, x, y)] of the warps of these events (not of those they call)."""
        ev = self.ev
        return [(e, c.pos, *ev.warp(c)) for e in sorted(events) for c in ev.cmds(e)
                if ev.prim(c) == "warp" and c.pos not in self.parents]

    def events_of(self, m):
        """The events the triggers and NPCs of SNES map m can run, those they call included."""
        d, out = self.maps.get(m) or {}, set()
        settable = self.ev.written_bits()
        for entry in {t[2] for t in d.get("tiles", [])} | \
                     {n[3] for n in d.get("npcs", []) if settable is None or n[4] in settable}:
            for e in self.ev.entry_events(entry):
                out |= self.ev.calls(e)
        return out

    def reach(self):
        """({SNES map: what first leads there}, {event}): what the player can get to from the new game."""
        first = set()
        for e in [(self.seed.pkg.get("start") or {}).get("event")] + \
                 [x for it in (self.seed.pkg.get("item_events") or {}).values() for x in self.ev.entry_events(it["entry"])]:
            first |= self.ev.calls(e) if e else set()
        events, maps, todo = set(first), {}, []

        def go(rows):
            for m, why in rows:
                if m is not None and m not in maps:
                    maps[m] = why
                    todo.append(m)
        go((w[2], f"event {w[0]}") for w in self.warps(first))
        while todo:
            m = todo.pop()
            go((x[2], f"the exit of SNES map {m} at ({x[0]},{x[1]})") for x in self.exits.get(m, ()))
            new = self.events_of(m) - events
            events |= new
            go((w[2], f"event {w[0]} from SNES map {m}") for w in self.warps(new))
        return maps, events


def _arrival(seed, room, point):
    """The cell of a PR room's arrival point, or None."""
    return next(((o["x"], o["y"]) for o in seed.room_objects(room)
                 if o["layer"] == "entity_default" and o["type"] == C.POINT_TYPE and o["props"].get("object_id") == point), None)


def _warp(seed, ways, pos, m, x, y):
    """What is wrong with a warp's arrival, or None."""
    row = (seed.pkg.get("warps") or {}).get(str(pos))
    if not row:
        return "it has no arrival"
    rooms = {r["id"]: r for r in (ways.maps.get(m) or {}).get("rooms", [])}
    room = rooms.get(row[0])
    if room is None:
        return f"it arrives in PR map {row[0]}, which doesn't stand for the map"
    if wrapped := getattr(_kit(game_of(seed)), "wrapped", None):
        x, y = wrapped(m, x, y, room)
    at, want = _arrival(seed, room["name"], row[1]), C.row_cell(room, x, y, anyway=True)
    if at is None:
        return f"{room['name']} has no arrival point {row[1]}"
    off = abs(at[0] - want[0]) + abs(at[1] - want[1])
    return f"it arrives on ({at[0]},{at[1]}) of {room['name']}, not on ({want[0]},{want[1]})" if off > C.DOORSTEP else None


def _doors(seed, ways, m):
    """[(exit row, PR room, where its door leads instead)] of SNES map m: the exits none of whose doors, in any of the
    map's rooms, leads to a room of the exit's map (a room several maps share has the others' doors too)."""
    names, out = seed.rooms(), []
    for x, y, to, *_ in ways.exits.get(m, ()):
        mine = {r["id"] for r in (ways.maps.get(to) or {}).get("rooms", [])}
        cells = [(r["name"], C.row_cell(r, x, y)) for r in (ways.maps.get(m) or {}).get("rooms", [])]
        doors = [(name, o["props"]["map_id"]) for name, at in cells if at for dx, dy in NEAR for o in seed.room_objects(name)
                 if o["type"] == C.DOOR_TYPE and (o["x"], o["y"]) == (at[0] + dx, at[1] + dy)
                 and names.get(o["props"].get("map_id"))]
        if doors and mine and not any(leads in mine for _name, leads in doors):
            out.append(((x, y, to), doors[0][0], names[doors[0][1]]))
    return out


def _shut(seed, ways, m):
    """[(exit row, PR room, entity, the trigger's cell)] of SNES map m: the exits the PR's way through is a script of an
    object that is tied to a step trigger on another cell, where the room row has no way out for it ("scripted_doors") and the
    trigger's own events don't warp there."""
    names, out = seed.script_names(), []

    def way(room, o):
        d = seed.room_script(room, names.get(o["props"].get("script_id") or 0))
        return d and any(op.get("mnemonic") == "ChangeMap" for op in d.get("Mnemonics", []))
    for x, y, to, *_ in ways.exits.get(m, ()):
        ways_out, dead = 0, []
        for r in (ways.maps.get(m) or {}).get("rooms", []):
            at = C.row_cell(r, x, y)
            for o in seed.room_objects(r["name"]) if at else ():
                if (o["x"] - at[0], o["y"] - at[1]) not in NEAR:
                    continue
                eid = o["props"].get("entity_id")
                tied = [t for t in r["triggers"] if t[6] == eid]
                if o["type"] == C.DOOR_TYPE:
                    ways_out += 1
                elif way(r["name"], o):
                    events = {e for t in tied for run in ways.ev.entry_events(t[3]) for e in ways.ev.calls(run)}
                    if not tied or any(t[0] == "tile" and (t[1], t[2]) == (x, y) for t in tied) or \
                            r.get("scripted_doors", {}).get(str(eid), [[], None])[1] or any(w[2] == to for w in ways.warps(events)):
                        ways_out += 1
                    else:
                        dead.append(((x, y, to), r["name"], eid, (tied[0][1], tied[0][2])))
        out += dead[:1] if not ways_out else []
    return out


def cases(seed):
    """[{"from": [SNES map, x, y], "set": ["+bit"], "map", "point", "cell", "snes_map"}]: one way into each SNES map that
    shares a PR room with others, and into each that has a room of the port's own (its warps), for a run in the game: the
    party arrives at "point" as if it left the "from" cell (None: a scene's warp), and the room must stand for "snes_map"."""
    ways, out, done = Ways(seed), [], set()
    reached, _events = ways.reach()
    shared = {}
    for m, d in ways.maps.items():
        for r in d.get("rooms", []):
            shared.setdefault(r["id"], set()).add(m)
    game = seed.table("map", game=True)
    first = {p["room"]: p["point"] for rows in (seed.pkg.get("added_points") or {}).values() for p in rows}

    def add(m, x, y, to, flags):
        rooms = [r for r in (ways.maps.get(to) or {}).get("rooms", []) if len(shared[r["id"]]) > 1 or r["id"] not in game]
        if to in done or not rooms:
            return
        for r in rooms:
            points = [o["props"]["object_id"] for o in seed.room_objects(r["name"])
                      if o["type"] == C.POINT_TYPE and o["layer"] == "entity_default"]
            point = first.get(r["name"]) if first.get(r["name"]) in points else (points or [None])[0]
            if point is not None:
                done.add(to)
                out.append({"from": None if m is None else [m, x, y], "set": flags, "map": r["id"], "point": point, "snes_map": to,
                            "cell": list(_arrival(seed, r["name"], point))})
                return
    for m in sorted(reached):
        rows = seed.pkg["exits"].get(str(m), [])
        triggers = {(x, y) for x, y, to, *_ in rows if to < 0}
        for x, y, to, *entry in rows:
            near = {(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
            if to >= 0 and to != m and not triggers & near:
                add(m, x, y, to, [])
        for x, y, to, *entry in rows:
            if to >= 0:
                continue
            for ev in ways.ev.entry_events(entry[0]):
                lands = seed.pkg["lands"].get(str(ev), [])
                flags, face = conditions(seed, entry[0], {ev})
                if len(lands) == 1 and face is None:
                    add(m, x, y, lands[0], flags)
    for to in sorted(reached):
        if any(r["id"] not in game for r in (ways.maps.get(to) or {}).get("rooms", [])):
            add(None, 0, 0, to, [])         # only scenes warp there
    return out


def steps(case):
    """The harness's steps for one case, and the line that passes it."""
    pr, (x, y) = case["map"], case["cell"]
    flags = [f"snesev bit {int(f[1:]):X} {int(f[0] == '+')}" for f in case["set"]]
    go = [f"warp {pr} {case['point']} nofade", f"until here: map {pr}: SNES map 20 check snesev here every 0.5"]
    left = ["snesev from {} {} {}".format(*case["from"])] if case["from"] else []
    return flags + left + go + ["snesev positions", "snesev stop"], \
        [f"here: map {pr}: SNES map {case['snes_map']} ", rf"positions .*p@{x},{y}\b"]


def run(seed):
    ways, out = Ways(seed), []
    reached, events = ways.reach()
    for m in sorted(set(reached) | seed.owned):
        if (ways.maps.get(m) or {}).get("rooms"):
            continue
        how = f"{reached[m]} leads there" if m in reached else "the port owns it, and no way leads there"
        out.append(finding(AUDIT, "no-room", f"m{m}", "high" if m in reached else "low",
                           f"SNES map {m} has no PR room ({how})", snes_map=m))
    off = {}
    for e, pos, m, x, y in ways.warps(range(1, len(seed.events))):
        if e in events or e in ways.ev.reachable():
            if why := _warp(seed, ways, pos, m, x, y):
                off.setdefault((e, m, x, y), (why, e in events))
    for (e, m, x, y), (why, met) in sorted(off.items()):
        out.append(finding(AUDIT, "warp", f"e{e}:m{m}:{x},{y}", "high" if met else "low",
                           f"event {e} warps to {seed.place(m)} at ({x},{y}): {why}"
                           + ("" if met else " (nothing the player can get to starts the event)"),
                           snes_map=m, cell=[x, y], event=e))
    for m in sorted(m for m in reached if m in seed.owned):
        for (x, y, to), room, leads in _doors(seed, ways, m):
            out.append(finding(AUDIT, "door", f"m{m}:{x},{y}:{room}", "medium",
                               f"{seed.place(m)}: the exit at ({x},{y}) leads to {seed.place(to)}, the door there in {room} "
                               f"to {leads}, which doesn't stand for it", snes_map=m, cell=[x, y]))
        for (x, y, to), room, eid, at in _shut(seed, ways, m):
            out.append(finding(AUDIT, "shut", f"m{m}:{x},{y}", "high",
                               f"{seed.place(m)}: the exit at ({x},{y}) to {seed.place(to)} is entity {eid} in {room}, which answers for the "
                               f"trigger at {at}: with no event left there, nothing lets the party through", snes_map=m, cell=[x, y]))
    return out
