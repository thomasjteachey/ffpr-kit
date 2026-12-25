"""Two audits of who answers the player in a room the mod owns.

In a room that stands for an SNES map the port owns, the kit's router gives a PR object's action to the mod's SNES
event when the package ties that object to an SNES trigger or NPC; any other object keeps the remaster's own script
(PrKit SnesEventRouter: "has no SNES trigger: the PR's own"). So:

  live      a PR object the package ties to nothing still runs the remaster's vanilla script there. In a randomizer
            that is the vanilla story: its reward, its scene, its party change (Worlds Collide's "needs Strago in the
            party" reports, Career Day's Tycoon return). Listed by what the script can do from the story state a port
            leaves the remaster in.
  unfired   an SNES trigger or NPC of an owned map that no PR object stands for, or a step trigger with a person of the
            remaster's in its place: the mod's event there can never start (a check that gives nothing, a lock that
            doesn't block).

The story state: the remaster's own flags stay as a new game has them, except the ones the port maps to the mod's
bits or reads as set because the mod cut their scene (the package's native_flags), and the ones a script that still
runs can set.
"""
from collections import Counter

import snes_event_common as C

from .events import Events, answered
from .model import finding
from .prscript import Scripts, weight

AUDIT = "native"
NPC = 6
GOTO_MAP = 3      # a door: its map_id and point_id say where to
CHEST_ACTION = 6
NEAR = 2          # cells: how far the package looks for an NPC's PR object


class StoryState:
    """The remaster's story flags as a ported seed leaves them: 0, 1, or None (either)."""

    def __init__(self, seed):
        self.known = {}
        for row in seed.pkg.get("native_flags", []):
            self.known[(row[0], row[1])] = 1 if len(row) > 3 and row[3] else None

    def __call__(self, seg, idx):
        return self.known.get((seg, idx), 0)

    def open(self, keys):
        """Flags a live script can set: either value from here on. -> whether anything changed."""
        new = [k for k in keys if k not in self.known]
        for k in new:
            self.known[k] = None
        return bool(new)


def acts(o):
    """What a PR object does when the player talks to it or steps on it: ("script", id), ("line", key) or None."""
    p = o["props"]
    if o["x"] < 0 or o["y"] < 0:
        return None                       # parked off the map: a scene puts it in place, the player can't reach it
    if p.get("action_id") == CHEST_ACTION and "content_id" in p:
        return None                       # a chest: the port's chest step owns those
    if (p.get("script_id") or 0) > 0:
        return ("script", p["script_id"])
    if o["type"] == NPC and p.get("message_key"):
        return ("line", p["message_key"])
    return None


class Rooms:
    """Every room's live objects under one story state."""

    def __init__(self, seed):
        self.seed = seed
        self.scripts = Scripts(seed)
        self.events = Events(seed)
        self.state = StoryState(seed)
        self.names = seed.script_names()

    def ours(self, row):
        """The objects of a room row the port answers for: tied to an SNES trigger, or cut (the router starts none of
        their scripts)."""
        return {t[6] for t in row.get("triggers", []) if t[6]} | set(row.get("cut", ()))

    def room(self, room):
        """(the room's own script's Result or None, the objects on the field, [(SNES map, row, unrouted objects)])
        for the owned SNES maps the room stands for; the last list is empty for a room the port doesn't own."""
        ms = self.seed.map_script(room)
        res = self.scripts.run(ms, self.state, room=room) if ms else None
        layers = {"entity_default"} | (res.layers if res else set())
        objs = [o for o in self.seed.room_objects(room) if o["layer"] in layers]
        # a room can stand for several SNES maps (story copies, the other world's twin), and the router goes by the one
        # it stands for now: each has its own list
        rows = [(m, row) for m, row in self.seed.snes_maps_of().get(room, []) if m in self.seed.owned]
        owned = [(m, row, [o for o in objs if acts(o) and o["props"].get("entity_id") not in self.ours(row)])
                 for m, row in rows]
        return res, objs, owned

    def run_object(self, room, o):
        kind, v = acts(o)
        if kind != "script":
            return None
        name = self.names.get(v)
        return self.scripts.run(name, self.state, room=room) if name else None


def _near(seed, m, row, o):
    """The SNES triggers and NPCs of map m near a PR object's cell, as text."""
    d = seed.pkg["maps"][str(m)]
    x, y = C.row_snes_cell(row, o["x"], o["y"])
    out = []
    for kind, rows in (("trigger", [(t[0], t[1]) for t in d.get("tiles", [])]),
                       ("NPC", [(n[1], n[2]) for n in d.get("npcs", [])])):
        for tx, ty in rows:
            if abs(tx - x) + abs(ty - y) <= NEAR + 1:
                out.append(f"{kind} at ({tx},{ty})")
    return f"SNES cell ({x},{y}): " + (", ".join(sorted(set(out))[:3]) if out else "nothing within 3 cells")


DEMOTE = {"high": "medium", "medium": "low", "low": "low", "info": "info"}


def reward_keys(effects):
    """The rewards among a script's effects, as the rewards audit names them: ("GetItem", content) or
    ("SysCall", text)."""
    return {(e[0], e[1][0]) if e[0] == "GetItem" else (e[0], e[2][0])
            for e in effects if (e[0] == "GetItem" and e[1]) or (e[0] == "SysCall" and e[2])}


def classify(r, owned):
    """(rule, severity) of a script of the remaster's that still runs, or None when nobody would mind.
    owned: the room stands for an SNES map the mod changed, or for none anybody knows of (what the mod made of the
    place is unknown); else the mod left the map alone and the remaster's own is the port, wrong only where it goes by
    a story flag (which a ported game never sets as the remaster would)."""
    w = weight(r)
    if w is None:
        return None
    if w == "reward" and r.ported:
        return "ported-reward", "info"             # the port's own edit of that script: the rewards audit checks it
    if not owned and not r.reads:
        return None
    return {"reward": ("live-reward", "high"), "scene": ("live-scene", "medium"), "remark": ("live-remark", "low")}[w]


def live(seed, rooms=None, depth=0):
    """The remaster's own events that still run, from the rooms' story state -> (findings, the story flags those
    events can set). depth: how many rounds of such flags the state already holds; past 0 a finding needs another of
    the remaster's scenes to have run first, and ranks one lower."""
    rooms = rooms or Rooms(seed)
    out, sets = [], set()
    after = "" if not depth else f" (only once the remaster's own scenes have set story flags: round {depth})"
    sev_of = (lambda s: s) if not depth else DEMOTE.get
    som = seed.snes_maps_of()
    for room in sorted(seed.rooms().values()):
        res, objs, owned = rooms.room(room)
        if res:
            sets |= set(res.sets())
        is_owned = bool(owned)
        if not owned:
            maps = som.get(room, [])
            m, row = maps[0] if maps else (None, None)
            owned = [(m, row, [o for o in objs if acts(o)])]
        ours = is_owned or not som.get(room)
        what = "although the port owns" if is_owned else "in a room the port leaves to the remaster,"
        m0 = owned[0][0]
        # the room's own script: a scene it plays by itself on entering, from this story state
        c = classify(res, ours)
        if c and c[0] != "ported-reward" and (res.heavy() or res.lines()):
            out.append(finding(AUDIT, "entry-scene", room, sev_of("high" if res.heavy() else "medium"),
                               f"{room}{seed.area(room)}: entering can play the remaster's own scene ({res.summary()}) "
                               f"{what} {seed.place(m0) if m0 is not None else 'no SNES map'}{after}", depth=depth,
                               room=room, snes_maps=[m for m, _r, _u in owned], scripts=sorted(res.scripts)[:6]))
        quiet = Counter()
        seen = set()
        for m, row, unrouted in owned:
            for o in unrouted:
                eid = o["props"].get("entity_id")
                if (eid, o["layer"]) in seen:
                    continue
                seen.add((eid, o["layer"]))
                kind, v = acts(o)
                if kind == "line":
                    quiet["npc"] += is_owned
                    continue
                r = rooms.run_object(room, o)
                name = rooms.names.get(v, f"script {v}")
                if r:
                    sets |= set(r.sets())
                c = classify(r, ours)
                if not c:
                    continue
                rule, sev = c
                if rule == "ported-reward":         # for the rewards audit: what the port's own edits give, live
                    seed.shared.setdefault("native_gives", set()).update(reward_keys(r.effects))
                near = f" For SNES map {m}, {_near(seed, m, row, o)}" if is_owned else ""
                near = near or ("" if som.get(room) else " No SNES map is known to be this room.")
                reads = "" if ours else " It goes by story flag(s) " + ", ".join(
                    f"{seg + 1}:{i}" for seg, i in sorted(r.reads)[:6]) + "."
                out.append(finding(AUDIT, rule, f"{room}:{o['layer']}:e{eid}", sev_of(sev),
                                   f"{room}{seed.area(room)}: the remaster's own {name} still runs from "
                                   f"{o['name'] or 'object'} at ({o['x']},{o['y']}): {r.summary()}.{near}{reads}{after}",
                                   depth=depth, room=room, snes_map=m, entity=eid, layer=o["layer"], script=name,
                                   cell=[o["x"], o["y"]], owned=is_owned))
        if quiet["npc"]:
            out.append(finding(AUDIT, "live-npc-lines", room, "info",
                               f"{room}: {quiet['npc']} NPC(s) the package ties to nothing speak the remaster's line",
                               room=room, count=quiet["npc"]))
    return out, sets


def _mod_reads(seed, same):
    """The flags the mod's own case lists go by: every condition of a trigger or NPC of an owned map that isn't the
    original game's own (`same`)."""
    out = set()
    for m in seed.owned:
        d = seed.pkg["maps"].get(str(m)) or {}
        rows = [("tile", t[0], t[1], t[2]) for t in d.get("tiles", [])] + \
               [("npc", n[1], n[2], n[3]) for n in d.get("npcs", [])]
        for row in rows:
            if row in same.get(m, ()):
                continue
            for conds, _ev in (seed.pkg["entries"].get(str(row[3])) or {}).get("cases", []):
                for c in conds or []:
                    if isinstance(c, list) and len(c) == 2 and isinstance(c[0], int):
                        out.add(c[0])
    return out


def _objects_on(seed, d, kind, x, y):
    """The PR objects on an SNES trigger's cell in the map's rooms (within the NPC reach for an NPC) that the player
    can set off: one with a script or a line, or a door (a map change). What the player meets there in the game
    although the package tied none of them to the trigger. [{room, entity, type, layer, script, to, cell}]: the
    walker's cases for the trigger (audit/walker.py)."""
    out = []
    reach = NEAR if kind == "npc" else 0
    names = seed.script_names()
    for r in d.get("rooms", []):
        cx, cy = C.row_cell(r, x, y, anyway=True)
        for o in seed.room_objects(r["name"]):
            p = o["props"]
            a = acts(o)
            door = p.get("map_id") if o["type"] == GOTO_MAP and (p.get("map_id") or 0) > 0 else None
            if not (a or door) or "entity_id" not in p or o["x"] < 0 or \
                    abs(o["x"] - cx) + abs(o["y"] - cy) > reach:
                continue
            out.append({"room": r["name"], "entity": p["entity_id"], "type": o["type"], "layer": o["layer"],
                        "script": names.get(a[1]) if a and a[0] == "script" else None, "to": door,
                        "cell": [o["x"], o["y"]]})
    return out[:6]


def _in_the_way(seed, r, m, x, y):
    """The entity of a person who stands on SNES map m's step trigger's cell for no NPC of the mod's, or None: nobody can
    step there. (A person the port added to a shared room for another SNES map shows only while the room is that map:
    the package's "added", SnesEventRouter.)"""
    at, tied = C.row_cell(r, x, y), {t[6] for t in r["triggers"]} | set(r.get("gone", ()))
    tied |= {a["entity"] for rows in seed.pkg.get("added", {}).values() for a in rows
             if a["room"] == r["name"] and a["snes_map"] != m}
    for o in seed.room_objects(r["name"]):
        e = o["props"].get("entity_id") or 0
        if o["type"] == NPC and (o["x"], o["y"]) == at and e > 0 and e not in tied and True in seed.met(r["name"], e):
            return e
    return None


def unfired(seed, rooms=None):
    """SNES triggers and NPCs of owned maps that no PR object stands for."""
    ev = (rooms.events if rooms else None) or Events(seed)
    reach = ev.reachable()
    out = []
    same = {int(m): {tuple(r) for r in rows} for m, rows in (seed.vanilla_triggers or {}).items()}
    mod_reads = _mod_reads(seed, same)
    ids = {int(k): i for k, i in (seed.pkg.get("loads_as") or {}).items()}
    settable = ev.written_bits()
    spots = lambda row: [(r["name"], r["dx"], r["dy"]) for r in (row or {}).get("rooms", [])]      # noqa: E731
    for m in sorted(seed.owned):
        d = seed.pkg["maps"].get(str(m))
        if not d:
            continue
        if ids.get(m) in seed.owned and spots(d) == spots(seed.pkg["maps"].get(str(ids[m]))):
            continue        # it loads under another map's id, in the same rooms: that map's triggers, that map's findings
        tied = {row for r in d.get("rooms", []) for row in answered(seed, r)}
        # (an NPC whose show switch a new game leaves clear and no event sets is never seen on the SNES either)
        rows = [("tile", t[0], t[1], t[2]) for t in d.get("tiles", [])] + \
               [("npc", n[1], n[2], n[3]) for n in d.get("npcs", []) if settable is None or n[4] in settable]
        lines_only = 0
        left = []
        for kind, x, y, entry in rows:
            fx = ev.entry_effects(entry)
            if (kind, x, y, entry) in tied:
                block = {r["name"]: e for r in d["rooms"] for e in [_in_the_way(seed, r, m, x, y)] if e} if kind == "tile" else {}
                if block and fx.progress():
                    out.append(finding(AUDIT, "unfired", f"m{m}:{kind}:{x},{y}", "high",
                                       f"{seed.place(m)}: nobody can step on the mod's tile at ({x},{y}): "
                                       + ", ".join(f"object {e} of {n}" for n, e in block.items())
                                       + f" stands there: {fx.summary()}",
                                       snes_map=m, cell=[x, y], entry=entry, rewards=sorted(set(fx.rewards)),
                                       events=sorted(fx.events)[:8], objects=[]))
                continue
            if not fx.progress():
                lines_only += bool(fx.lines)
                continue
            waits = []
            if (kind, x, y, entry) in same.get(m, ()):
                # the original game's own trigger, untouched by the mod: the port has nothing of the mod's to carry
                # here, as in a map the mod didn't change (the remaster plays its own version of the place). It still
                # counts when it sets a flag one of the mod's own case lists goes by: then the mod's event waits on it.
                waits = sorted({b for b, _v in fx.bits} & mod_reads)
                if not waits:
                    left.append((kind, x, y))
                    continue
            elsewhere = bool(fx.events) and fx.events <= reach
            heavy = fx.rewards or fx.battles or fx.warps or fx.shops or fx.party or fx.items or fx.vehicles
            sev = "low" if elsewhere else "high" if heavy else "medium"
            why = "no PR room stands for this map" if not d.get("rooms") else \
                "its PR object waits for a story of the remaster's that the port never tells" \
                if any(tuple(t[:4]) == (kind, x, y, entry) for r in d["rooms"] for t in r["triggers"]) else \
                "no PR object stands on its cell"
            out.append(finding(AUDIT, "unfired", f"m{m}:{kind}:{x},{y}", sev,
                               f"{seed.place(m)}: the mod's {kind} at ({x},{y}) can never fire ({why}): {fx.summary()}"
                               + ("; another trigger can still start the same events" if elsewhere else "")
                               + (f"; the original game's own trigger, but it sets flag(s) "
                                  f"{', '.join(f'{b:X}' for b in waits[:4])} the mod's own triggers go by" if waits else ""),
                               snes_map=m, cell=[x, y], entry=entry, rewards=sorted(set(fx.rewards)),
                               events=sorted(fx.events)[:8], objects=_objects_on(seed, d, kind, x, y)))
        if left:
            out.append(finding(AUDIT, "unfired-vanilla", f"m{m}", "info",
                               f"{seed.place(m)}: {len(left)} trigger(s) or NPC(s) nothing in the room stands for are "
                               f"the original game's own, untouched by the mod: left to the remaster",
                               snes_map=m, count=len(left), cells=[[k, x, y] for k, x, y in left][:40]))
        if lines_only:
            out.append(finding(AUDIT, "unfired-lines", f"m{m}", "info",
                               f"{seed.place(m)}: {lines_only} NPC or trigger line(s) of the mod can't be heard",
                               snes_map=m, count=lines_only))
    return out


def run(seed, rounds=8):
    rooms = Rooms(seed)
    out, seen = [], set()
    for depth in range(rounds):
        found, sets = live(seed, rooms, depth)
        for f in found:
            if f["key"] not in seen:
                seen.add(f["key"])
                out.append(f)
        if not rooms.state.open(sets):
            break
    return out + unfired(seed, rooms)
