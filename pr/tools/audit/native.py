"""Two audits of who answers the player in a room the mod owns.

In a room that stands for an SNES map the port owns, the kit's router gives a PR object's action to the mod's SNES
event when the package ties that object to an SNES trigger or NPC; any other object keeps the remaster's own script
(PrKit SnesEventRouter: "has no SNES trigger: the PR's own"). So:

  live      a PR object the package ties to nothing still runs the remaster's vanilla script there. In a randomizer
            that is the vanilla story: its reward, its scene, its party change (Worlds Collide's "needs Strago in the
            party" reports, Career Day's Tycoon return). Listed by what the script can do from the story state a port
            leaves the remaster in.
  unfired   an SNES trigger or NPC of an owned map that no PR object stands for: the mod's event there can never
            start (a check that gives nothing, a lock that doesn't block).

The story state: the remaster's own flags stay as a new game has them, except the ones the port maps to the mod's
bits or reads as set because the mod cut their scene (the package's native_flags), and the ones a script that still
runs can set.
"""
from collections import Counter

from .events import Events
from .model import finding
from .prscript import Scripts

AUDIT = "native"
NPC = 6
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

    def routed(self, row):
        return {t[6] for t in row.get("triggers", []) if t[6]}

    def room(self, room):
        """(the room's own script's Result or None, the objects on the field, [(SNES map, row, unrouted objects)])
        for the owned SNES maps the room stands for; the last list is empty for a room the port doesn't own."""
        ms = self.seed.map_script(room)
        res = self.scripts.run(ms, self.state, room=room) if ms else None
        layers = {"entity_default"} | (res.layers if res else set())
        objs = [o for o in self.seed.room_objects(room) if o["layer"] in layers]
        # a room can stand for several SNES maps (story copies, the other world's twin); which one it is now the
        # router chooses in the game. An object is surely the remaster's only when none of them ties it.
        rows = [(m, row) for m, row in self.seed.snes_maps_of().get(room, []) if m in self.seed.owned]
        tied = set().union(*(self.routed(row) for _m, row in rows)) if rows else set()
        free = [o for o in objs if acts(o) and o["props"].get("entity_id") not in tied]
        owned = [(m, row, free if i == 0 else []) for i, (m, row) in enumerate(rows)]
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
    x, y = o["x"] - row["dx"], o["y"] - row["dy"]
    out = []
    for kind, rows in (("trigger", [(t[0], t[1]) for t in d.get("tiles", [])]),
                       ("NPC", [(n[1], n[2]) for n in d.get("npcs", [])])):
        for tx, ty in rows:
            if abs(tx - x) + abs(ty - y) <= NEAR + 1:
                out.append(f"{kind} at ({tx},{ty})")
    return f"SNES cell ({x},{y}): " + (", ".join(sorted(set(out))[:3]) if out else "nothing within 3 cells")


DEMOTE = {"high": "medium", "medium": "low", "low": "low", "info": "info"}
SCENE_LINES = 4       # lines: from here a script that still runs is a scene, not a remark


def reward_keys(effects):
    """The rewards among a script's effects, as the rewards audit names them: ("GetItem", content) or
    ("SysCall", text)."""
    return {(e[0], e[1][0]) if e[0] == "GetItem" else (e[0], e[2][0])
            for e in effects if (e[0] == "GetItem" and e[1]) or (e[0] == "SysCall" and e[2])}


def classify(r, owned):
    """(rule, severity) of a script of the remaster's that still runs, or None when nobody would mind.
    owned: the room stands for an SNES map the mod changed; else the mod left the map alone and the remaster's own is
    the port, wrong only where it goes by a story flag (which a ported game never sets as the remaster would)."""
    if r is None or not (r.progress() or r.shows()):
        return None
    if r.heavy() and r.ported:
        return "ported-reward", "info"             # the port's own edit of that script: the rewards audit checks it
    if not owned and not r.reads:
        return None
    if r.heavy():
        return "live-reward", "high"
    if r.lines() >= SCENE_LINES and r.sets():
        return "live-scene", "medium"
    if r.lines() or r.sets():
        return "live-remark", "low"
    return None                                    # a door, a switch's animation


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
        what = "although the port owns" if is_owned else "in a room the port leaves to the remaster,"
        m0 = owned[0][0]
        # the room's own script: a scene it plays by itself on entering, from this story state
        c = classify(res, is_owned)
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
                c = classify(r, is_owned)
                if not c:
                    continue
                rule, sev = c
                if rule == "ported-reward":         # for the rewards audit: what the port's own edits give, live
                    seed.shared.setdefault("native_gives", set()).update(reward_keys(r.effects))
                near = f" For SNES map {m}, {_near(seed, m, row, o)}" if is_owned else ""
                reads = "" if is_owned else " It goes by story flag(s) " + ", ".join(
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


def unfired(seed, rooms=None):
    """SNES triggers and NPCs of owned maps that no PR object stands for."""
    ev = (rooms.events if rooms else None) or Events(seed)
    reach = ev.reachable()
    out = []
    for m in sorted(seed.owned):
        d = seed.pkg["maps"].get(str(m))
        if not d:
            continue
        tied = {(t[0], t[1], t[2], t[3]) for r in d.get("rooms", []) for t in r.get("triggers", [])}
        rows = [("tile", t[0], t[1], t[2]) for t in d.get("tiles", [])] + \
               [("npc", n[1], n[2], n[3]) for n in d.get("npcs", [])]
        lines_only = 0
        for kind, x, y, entry in rows:
            if (kind, x, y, entry) in tied:
                continue
            fx = ev.entry_effects(entry)
            if not fx.progress():
                lines_only += bool(fx.lines)
                continue
            elsewhere = bool(fx.events) and fx.events <= reach
            heavy = fx.rewards or fx.battles or fx.warps or fx.shops or fx.party or fx.items or fx.vehicles
            sev = "low" if elsewhere else "high" if heavy else "medium"
            why = "no PR room stands for this map" if not d.get("rooms") else "no PR object stands on its cell"
            out.append(finding(AUDIT, "unfired", f"m{m}:{kind}:{x},{y}", sev,
                               f"{seed.place(m)}: the mod's {kind} at ({x},{y}) can never fire ({why}): {fx.summary()}"
                               + ("; another trigger can still start the same events" if elsewhere else ""),
                               snes_map=m, cell=[x, y], entry=entry, rewards=sorted(set(fx.rewards)),
                               events=sorted(fx.events)[:8]))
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
