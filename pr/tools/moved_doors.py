"""What the doors of the game's own rooms do when a mod sends them elsewhere (room_clones.Cloner's rooms with moved doors).

A PR door is a GotoMap object: it leads to one arrival point. An entrance the mod sends to one place gets that. Some
need more, and all of it is in the door index (room_doors.py):

  versions   several SNES maps are one PR room (Narshe before and after the world's ruin), each with doors of its own
  worlds     one SNES map is two PR rooms (a house for either world): what leads there picks the world one is in
  events     the event on a door's own tile takes the party elsewhere by the story, and the mod's door has to wait for it
  arrivals   a scene waits where one lands, and the PR keeps it with the door that led there
  flags      the mod sets flags as one comes into a map (Rules.enters)

The game has doors like that itself: an object one steps on runs a script that tests flags and changes the map. Such a
door becomes one of those here, with a script of its own in its room's folder. No code of the mod's runs for it.

A door is decided as cases, [(conditions, Stop)], the first whose conditions hold: conditions are (category, index,
value) flags, a Stop what happens then. One case without flags is a plain door.
"""
import collections
import copy
import json
import os

import mod_maps as MM
import pr_script as PS
import prdata as P
import room_doors as D
import snes_maps as SM
import snes_rooms as R
from prkit import room_walk as W
from room_doors import apart, leads, shorts

RUIN = ("ScenarioFlag2", 41)       # set in the World of Ruin
WORLDS = {"WoB": 0, "WoR": 1}      # RUIN's value in the world of a room
EVENT_GID, GOTO_GID = 998, MM.GOTO_GID
AS_EVENT = {"action_id": 2, "direction": 0, "gimmick": False, "ignore_route_link_object_id": -1, "link_object_id": 0,
            "object_id": 0, "object_type": D.EVENT}
AS_DOOR = {"action_id": 3, "direction": 0, "link_object_id": 0, "object_id": 0, "object_type": W.GOTO_MAP, "script_id": 0}
ONLY_EVENT = ("gimmick", "ignore_route_link_object_id")
ONLY_DOOR = ("map_id", "point_id")

OPEN_TRIGGER, MINIMAP_ICON = 8, 18
STAIRS = 2                    # a minimap icon's kind: stairs (the others name a shop, the inn, the world map)
BESIDE = 2                    # cells between a door and the opening door tile or icon that belongs to it

Stop = collections.namedtuple("Stop", "flags ways")      # ((category, index, value), ...) to set, then a Way (by world)
Way = collections.namedtuple("Way", "world map point scene")    # scene: a game script that plays instead of a bare change
Source = collections.namedtuple("Source", "map index spot old new changed")
GONE = Stop((), ())
WORLD_SCRIPTS = ("sc_map_10010", "sc_map_10020")      # what the world maps run when the party comes onto them


class Rules:
    """What a mod says about its doors beside its entrance table.

    enters     {SNES map: ((category, index, value), ...)}: the flags the mod sets as one comes into the map
    versions   (category, first index) of free flags, one for each SNES map that shares a PR room: set while the party
               is there by one of these doors. The world maps clear them, for a party that left another way (a Warp)
    script_id  the first script.csv id for doors with a script; prefix: their scripts' names begin with it
    """

    def __init__(self, enters=None, versions=None, script_id=0, prefix="sc_door"):
        self.enters, self.versions, self.script_id, self.prefix = enters or {}, versions, script_id, prefix


class MovedDoors:
    def __init__(self, cloner, rules=None):
        self.c, self.rules = cloner, rules or Rules()
        # (a number the mod gave a copy is that room now, and no version of the place that had it)
        places = [dict(g, maps=[m for m in g["maps"] if m not in cloner.copies]) for g in D.versions()]
        self.group = {m: g for g in places for m in g["maps"]}
        cat, first = self.rules.versions or (None, 0)
        self.bits = {m: (cat, first + k) for k, m in enumerate(sorted(self.group))} if cat else {}
        self.left = []             # [(map, spot, why)]: moved doors the PR has no place for
        self.scripts = {}          # {(PR room, its instructions): (id, name)}
        self.files = {}            # {PR room or a copy's name: {script name: (id, script)}}
        self.paths = {}            # {script id: its file, relative to the folder written to}
        self.used = set()          # the version flags some door sets
        self.done = collections.defaultdict(dict)       # {(SNES map, spot): {PR room: cases}}, for a report and tests
        self._two, self._van = {}, None

    def load(self, name):
        """A script of the game's, from an earlier step's copy where there is one."""
        mine = os.path.join(self.c.out, os.path.relpath(PS.path(name), P.VANILLA))
        if not os.path.exists(mine):
            return PS.load(name)
        with open(mine, encoding="utf-8") as f:
            return json.load(f)

    # --- where a landing is --------------------------------------------------------------------------------------
    def two(self, m):
        """Whether the PR has a SNES map's rooms once for each world."""
        if m not in self._two:
            self._two[m] = {"WoB", "WoR"} <= {r.get("world") for r in D.own_rooms(m)}
        return self._two[m]

    def vanilla_ways(self):
        """{(SNES map, x, y): {world or None: Way}}: where the game's own doors to that spot lead, with the scene that
        waits there."""
        if self._van is None:
            self._van = collections.defaultdict(dict)
            names = {i: n for n, i in self.c.ids.items()}
            for m in sorted(D.index()):
                es = {e["index"]: e for e in SM.exits(self.c.vanilla, m) if e["kind"] == "short"}
                for r in D.own_rooms(m):
                    for i, d in sorted(r["doors"].items()):
                        if "to" not in d:
                            continue
                        for to in [leads(es[int(i)])] + [t for _, t in D.event_cases(m, i) if t]:
                            room = next((q for q in D.own_rooms(to[0]) if q["pr"] == names.get(d["to"][0])), None)
                            if room is None:
                                continue
                            world = room.get("world") if self.two(to[0]) else None
                            scene = d["script"][0][2] if d.get("scene") == "arrival" else None
                            if world not in self._van[to] or scene and not self._van[to][world].scene:
                                self._van[to][world] = Way(world, *d["to"], scene)
                            break
        return self._van

    def ways(self, dest, x, y, facing=2):
        """The Ways of a landing on SNES map dest at (x, y): one, or one for each world; () where the PR has nothing."""
        return self._through(dest, x, y, facing)[0]

    def _through(self, dest, x, y, facing, seen=()):
        """(the Ways of a landing, the SNES maps gone into on the way, the one landed in last)."""
        c, seen = self.c, seen + (dest,)
        if dest in c.copies:
            to = c.arrive(dest, x, y, facing)
            return (Way(None, *to, None),) if to else (), seen
        known = self.vanilla_ways().get((dest, x, y), {})
        rooms = D.own_rooms(dest) or [r for r in D.index().get(dest, []) if not r.get("lookalike")]
        out = []
        for world in ("WoB", "WoR") if self.two(dest) else (None,):
            if world in known:
                out.append(known[world])
                continue
            to = self._beside([r for r in rooms if world is None or r.get("world") in (world, None)], dest, x, y, facing)
            if to:
                out.append(Way(world, *to, None))
        if not out:                                       # nowhere to stand: on through the door there
            e = min(shorts(c.mod, dest), key=lambda e: apart(e["tiles"][0], (x, y)), default=None)
            if e and e["dest"] < D.MAPS and e["dest"] not in seen:
                return self._through(*leads(e), e["flags"] >> 3 & 3, seen)
        return tuple(out), seen

    def _beside(self, rooms, dest, x, y, facing):
        """(PR map id, PointIn id) of a spot of a SNES map in one of these rooms: where one comes in by the entrance
        nearest it, else a free cell there. None when its own entrance is one the PR hasn't got."""
        c, has = self.c, {int(i) for r in rooms for i in r["doors"] if D.arrives(r, i)}
        near = sorted((apart(e["tiles"][0], (x, y)), e["index"] not in has, e["index"]) for e in shorts(c.vanilla, dest))
        if near and near[0][0] <= D.LANDING and near[0][1]:
            return None
        found = sorted((apart(c._at(dest, int(i)), (x, y)), k, int(i)) for k, r in enumerate(rooms) for i in r["doors"]
                       if D.arrives(r, i))
        if found and found[0][0] <= D.LANDING:
            r = rooms[found[0][1]]
            return c.ids[r["pr"]], c._arrival(r, found[0][2], c.added[r["pr"]])
        for r in rooms:
            at = c._spot(r, x, y)
            if at:
                return c.ids[r["pr"]], c._point_in(c._room(r["pr"]), at[1], at[2], at[0], facing, c.added[r["pr"]])
        return None

    # --- what a door does ---------------------------------------------------------------------------------------
    def flags(self, dest, source, through=()):
        """The flags one sets on the way from SNES map `source` into `dest`, `through` others."""
        out = {tuple(f[:2]): f[2] for m in (*through, dest) for f in self.rules.enters.get(m, ())}
        if source in self.bits:
            out[self.bits[source]] = 0
        for m in self.group[dest]["maps"] if dest in self.bits else ():
            out[self.bits[m]] = int(m == dest)
        return tuple((*f, v) for f, v in sorted(out.items()))

    def stop(self, landing, source, facing=2):
        """The Stop of a way that leads to a SNES landing (map, x, y); None when there is nowhere to arrive."""
        ways, (*through, dest) = self._through(*landing, facing)
        return Stop(self.flags(dest, source, through), ways) if ways else None

    def _as_it_was(self, s, target):
        """The Stop of an entrance the mod left alone: what its object does now."""
        return Stop(self.flags(s.new["dest"], s.map), (Way(None, *target),))

    def of_source(self, s, target):
        """One SNES map's cases for one of its entrances. target: (map id, point id, None) or (0, 0, script) of the PR's
        object there, None for a new one."""
        events = D.event_cases(s.map, s.index) if s.old and s.old["kind"] == "short" else []

        def own():
            if s.new is None:
                return GONE
            if target and not s.changed and not events:
                return self._as_it_was(s, target)
            return self.stop(leads(s.new), s.map, s.new["flags"] >> 3 & 3) or self._nowhere(s, leads(s.new))
        out = [(held, self.stop(to, s.map) or self._nowhere(s, to) if to else own()) for held, to in events]
        return out if out and not out[-1][0] else out + [((), own())]

    def _nowhere(self, s, landing):
        self.c.problems.append(f"map {s.map} entrance {s.spot}: nowhere to arrive at {landing}")
        return GONE

    def cases(self, sources, target):
        """A PR door's cases for the SNES entrances it stands for."""
        by = {}
        for s in sources:
            if s.map not in by or s.changed:
                by[s.map] = s
        if len(by) == 1:
            return simplest(self.of_source(*by.values(), target), self._facts)
        group = self.group.get(min(by))
        if not all(self.group.get(m) is group and group for m in by):
            self.c.problems.append(f"maps {sorted(by)} share a door and are no versions of a room")
            return simplest(self.of_source(by[min(by)], target), self._facts)
        out = []
        each = {m: self.of_source(s, target) for m, s in sorted(by.items())}
        for m, cs in each.items():
            out += [(((*self.bits[m], 1),) + held, st) for held, st in cs] if m in self.bits else []
        for held, m in group["now"]:
            if m in each:
                out += [(tuple(map(tuple, held)) + h, st) for h, st in each[m]]
        return simplest(out, self._facts)

    def _facts(self, known):
        """What follows from known flags: the party is in one version of a room at a time."""
        out = dict(known)
        for m, bit in self.bits.items():
            if known.get(bit) == 1:
                out.update({self.bits[k]: 0 for k in self.group[m]["maps"] if k != m})
        return out

    # --- which doors --------------------------------------------------------------------------------------------
    def sources(self):
        """Every entrance of the maps the PR has: [Source]."""
        c, out = self.c, []
        for m in sorted(set(D.index()) | set(c.rewired)):
            if m in c.copies:
                continue
            only = c.rewired.get(m, ())
            old = {e["tiles"][0]: e for e in shorts(c.vanilla, m)}
            new = {e["tiles"][0]: e for e in shorts(c.mod, m)}
            for xy in sorted(set(old) | set(new)):
                a, b = old.get(xy), new.get(xy)
                moved = (only is None or xy in only) and not (a and b and leads(a) == leads(b))
                out.append(Source(m, a["index"] if a else None, xy, a, b,
                                  m in c.rewired and (moved or bool(b) and b["dest"] in c.copies)))
            for e in SM.exits(c.vanilla, m):
                if e["kind"] == "long":
                    out.append(Source(m, e["index"], e["tiles"][0], e, e, False))
        return out

    def plan(self):
        """{PR room: [(object keys, cases, SNES cell, room entry)]}; object keys: [(story layer file or None, object id)],
        [] for a door to add."""
        at, todo = collections.defaultdict(list), collections.defaultdict(list)
        for s in self.sources():
            if s.changed:
                self.c.changes[s.map][s.spot] = None
            long = s.old is not None and s.old["kind"] == "long"
            rooms = D.own_rooms(s.map) if long else self.rooms_with(s) if s.old else []
            for r in rooms:
                keys = [(None, o) for o in r["long"].get(str(s.index), ())] if long else self.keys(r["doors"].get(str(s.index), {}))
                for key in keys:
                    at[r["pr"], key].append((s, r))
                if not keys and s.changed and s.new:
                    self._bare(s, r, todo)
            if s.changed and s.new and not rooms:
                self._added(s, todo)
        for (pr, key), found in sorted(at.items(), key=lambda q: (q[0][0], q[0][1][0] or "", q[0][1][1])):
            if not any(s.changed or self._sets(s) for s, _ in found):
                continue
            target, scene, name = self._object(pr, key, found[0])
            if scene == "door" and self._always_plays(name):
                continue
            sources = [s for s, _ in found]
            cases = self.cases(sources, target)
            if not any(s.changed for s in sources) and not any(st.flags for _, st in cases):
                continue
            s, r = found[0]
            for k, _ in found:
                self.done[k.map, k.spot][pr] = cases
                if k.changed:
                    self.c.changes[k.map][k.spot] = _first(cases)
            todo[pr].append((key, cases, (s.spot[0] + r["dx"], s.spot[1] + r["dy"]), name if scene == "door" else None))
        return todo

    def _sets(self, s):
        """Whether going through an entrance the mod left alone sets a flag, by itself or by the event on its tile."""
        events = D.event_cases(s.map, s.index) if s.old["kind"] == "short" else []
        dests = [s.new["dest"]] if s.new else []
        return any(self.flags(m, s.map) for m in dests + [to[0] for _, to in events if to])

    @staticmethod
    def keys(d):
        return [(None, o) for o in d.get("at", ())] + \
            sorted({tuple(o[:2]) for k in ("story", "script") for o in d.get(k, ())}, key=lambda k: (k[0] or "", k[1]))

    def rooms_with(self, s):
        """The room entries in which an entrance is a door to change: those that have it, and the other world's where one
        can walk up to it."""
        own = [r for r in D.own_rooms(s.map) if str(s.index) in r["doors"]]
        there = [r for r in own if D.is_there(r["doors"][str(s.index)])]
        worlds = {r.get("world") for r in there}
        there += [r for r in own if there and s.changed and self.two(s.map) and r.get("world") not in worlds | {None} and
                  "spot" in r["doors"][str(s.index)] and not r["doors"][str(s.index)].get("wall")]
        return there or [r for r in D.index().get(s.map, []) if r["agree"] and not own and
                         D.is_there(r["doors"].get(str(s.index), {}))][:1] or own

    def _object(self, pr, key, found):
        """(what the PR's object does now, whose its scene is, its script's name)."""
        s, r = found
        d = r["doors"].get(str(s.index), {}) if s.old["kind"] == "short" else {}
        name = next((x[2] for x in d.get("script", ()) if tuple(x[:2]) == key), None)
        if name:
            return (0, 0, name), d.get("scene"), name
        p = W.props(self.c.find(pr, *key))
        return (p["map_id"], p["point_id"], None), None, None

    def _always_plays(self, name):
        """Whether a door's own scene leaves nothing for a moved door to do: it has no plain change of map."""
        return not any(_plain(o) for o in self.load(name)["Mnemonics"])

    def _wide(self, s):
        """Whether an entrance without a PR door is half of a wide one: the door beside it changes with it."""
        beside = [o for o in self._by_map()[s.map] if o.spot != s.spot and o.new and apart(o.spot, s.spot) == 1]
        return any(o.new["dest"] == s.new["dest"] and apart(leads(o.new)[1:], leads(s.new)[1:]) <= 1 and o.old and
                   any(D.is_there(r["doors"].get(str(o.index), {})) for r in self.rooms_with(o)) for o in beside)

    def _by_map(self):
        if not hasattr(self, "_sources"):
            self._sources = collections.defaultdict(list)
            for s in self.sources():
                self._sources[s.map].append(s)
        return self._sources

    def _bare(self, s, r, todo):
        """A moved entrance at a spot of a room where the PR has no door: a new one, unless it is no way out."""
        d = r["doors"][str(s.index)]
        if self._wide(s):
            return
        if d.get("wall"):
            self.left.append((s.map, s.spot, "a wall on the SNES"))
            return
        self._new(s, r, todo, tuple(d["spot"]))

    def _added(self, s, todo):
        """A moved entrance that is in no room of the index: one the mod added, or one the PR has nothing for."""
        if s.old and self._wide(s):
            return
        own = D.own_rooms(s.map)
        here = [r for r in own if self.c._spot(r, *s.spot)] or own
        if s.old or not here:
            self.left.append((s.map, s.spot, "no such place in the PR's rooms" if own else "the PR has no such room"))
            return
        self._new(s, here[0], todo, None)

    def _new(self, s, r, todo, spot):
        cases = self.cases([s], None)
        self.done[s.map, s.spot][r["pr"]] = cases
        self.c.changes[s.map][s.spot] = _first(cases)
        todo[r["pr"]].append((spot, cases, s.spot, r))

    # --- writing ------------------------------------------------------------------------------------------------
    def write(self, todo):
        for pr, jobs in sorted(todo.items()):
            self._room(pr, jobs)

    def _room(self, pr, jobs):
        c, room = self.c, self.c._room(pr)
        by_id = {o["id"]: o for _, o, _ in room.objects}
        acts, adds, cells, gone, stay = {}, [], {}, [], set()
        for key, cases, at, extra in jobs:
            if isinstance(extra, dict):                     # a door to add, extra: its room entry
                spot = self._clear(extra, key, at)
                if spot is None:
                    c.problems.append(f"{pr}: no free cell for the new door at {at}")
                    continue
                adds.append((spot, cases))
                stay.add(tuple(spot[1:]))
                continue
            acts[key], cells[key] = (cases, extra), at
        for _, o, _ in room.of_type(W.GOTO_MAP):
            if (None, o["id"]) not in acts:
                stay |= set(W.cells(o))
        for (f, oid), (cases, _) in acts.items():
            where = W.cells(by_id[oid]) if f is None else [cells[f, oid]]
            (gone.extend if all(st == GONE for _, st in cases) else stay.update)(where)
        for f in sorted({f for f, _ in acts}, key=lambda f: f or ""):
            for lay in W.object_layers(c.doc(pr, f or "entity_default.json", c.out)):
                lay["objects"] = [n for o in lay.get("objects") or []
                                  for n in [self.changed(pr, o, *acts[f, o["id"]]) if (f, o["id"]) in acts else
                                            None if f is None and _shut(o, gone, stay) else o] if n]
        c._add(c.doc(pr, out=c.out), [self.new_door(pr, spot, cases) for spot, cases in adds])

    def new_door(self, room, spot, cases):
        """A door object (tile units) for a spot (layer, x, y) of a room."""
        n, x, y = spot
        to = self.does(room, cases)
        if to[0] == "door":
            return dict(MM.Builder.goto(x, y, to[1:], None), object_layer=W.LAYERS[n])
        return {"name": "GotoMap", "x": x, "y": y, "gid": EVENT_GID, "object_layer": W.LAYERS[n],
                "properties": dict(AS_EVENT, entity_id=0, script_id=to[1])}

    def _clear(self, r, spot, at):
        """Where a door goes that the PR has no object for: not on a cell one arrives at."""
        c, arrive = self.c, set()
        room = c._room(r["pr"])
        for n, o, _ in room.of_type(W.POINT_IN):
            arrive |= {(n,) + p for p in W.cells(o)}
        arrive |= {(W.LAYERS.index(p["object_layer"]), p["x"], p["y"]) for p in c.added[r["pr"]]}
        if spot and tuple(spot) not in arrive:
            return tuple(spot)
        x, y = at[0] + r["dx"], at[1] + r["dy"]
        area = room.reach(c.landing_cells(r, [int(i) for i in r["doors"] if D.arrives(r, i)]))
        return min((q for q in area - arrive if D._far(q[1:], (x, y)) <= D.LANDING),
                   key=lambda q: (apart(q[1:], (x, y)), q), default=None)

    def does(self, room, cases, scene=None):
        """("door", PR map id, PointIn id) for cases a plain door can do, else ("script", script id)."""
        if scene is None and len(cases) == 1 and len(cases[0][1].ways) == 1:
            st = cases[0][1]
            if not st.flags and not st.ways[0].scene:
                return "door", st.ways[0].map, st.ways[0].point
        return "script", self.script(room, cases, scene)

    def changed(self, room, o, cases, scene=None):
        """A PR object made to do what its cases say, or None: the door is gone."""
        if all(st == GONE for _, st in cases):
            return None
        to = self.does(room, cases, scene)
        o = copy.deepcopy(o)
        have = {p["name"]: p["value"] for p in o.get("properties") or []}
        event = to[0] == "script"
        have = {k: v for k, v in have.items() if k not in (ONLY_DOOR if event else ONLY_EVENT)}
        have.update(AS_EVENT if event else AS_DOOR)
        have.update({"script_id": to[1]} if event else {"map_id": to[1], "point_id": to[2]})
        if "gid" in o:
            o["gid"] = EVENT_GID if event else GOTO_GID
        o["name"] = "GotoMap"
        o["properties"] = [{"name": k, "type": "bool" if isinstance(v, bool) else "string" if isinstance(v, str) else "int",
                            "value": v} for k, v in sorted(have.items())]
        return o

    # --- scripts ------------------------------------------------------------------------------------------------
    def script(self, room, cases, scene=None):
        """The id of the script that does these cases in a room. scene: the game's script the door had, which plays on
        and does them where it changed the map without one."""
        key = room, json.dumps(cases), scene
        if key not in self.scripts:
            sid, name = self._new_script(room, key)
            self.used |= {f[:2] for _, st in cases for f in st.flags if f[2] and f[:2] in self.bits.values()}
            self.files.setdefault(room, {})[name] = sid, door_script(name, cases, scene, self.load)
        return self.scripts[key][0]

    def _new_script(self, room, key):
        """The next of the ids and names the mod gave for scripts, with its script.csv row."""
        n = len(self.scripts)
        sid, name = self.rules.script_id + n, f"{self.rules.prefix}_{n:03d}"
        if not self.rules.script_id:
            self.c.problems.append(f"{room}: a script is needed and the mod gave no ids for them")
        self.scripts[key] = sid, name
        self.c.door_rows.append({"id": str(sid), "script_name": name})
        return sid, name

    def own_script(self, room, make):
        """A script of a room's own that is no door's (room_people): make(its name) -> {script name: document}, that one
        and those it goes on with, which are only known by name. -> its id."""
        sid, name = self._new_script(room, (room, "own", len(self.scripts)))
        self.files.setdefault(room, {}).update({n: (sid if n == name else None, sc) for n, sc in make(name).items()})
        return sid

    def write_scripts(self, out):
        """The scripts' files, listed in their rooms. -> relative paths."""
        written = set()
        for room, scripts in sorted(self.files.items()):
            group = next((R.group_of(c.pr) for c in self.c.rooms if c.name == room), None) or R.group_of(room)
            folder = room if room.count("_") == 1 else room.rsplit("_", 1)[0]
            base = f"{R.RES}/{folder}"
            for name, (sid, sc) in sorted(scripts.items()):
                path = os.path.join(out, group, *base.split("/"), room, name + ".json")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(sc, f, ensure_ascii=False)
                rel = f"{group}/{base}/{room}/{name}.json"
                if sid is not None:
                    self.paths[sid] = rel
                written.add(rel)
            PS.list_in_map(out, group, folder, room, sorted(scripts))
            R.add_keys(out, group, "room_clones", [(f"{room}/{n}", f"{base}/{room}/{n}") for n in sorted(scripts)] +
                       [("package", f"{base}/package")])
            written |= {f"{group}/{base}/package.json", f"{group}/keys/room_clones.json"}
        for name in WORLD_SCRIPTS if self.used else ():
            sc = self.load(name)
            PS.hook(sc, 1, "in_no_version", [PS.op("ResetFlag", i=[i], s=[c]) for c, i in sorted(self.used)])
            PS.save(sc, out)
            group, stem = PS.rel(name).rsplit(".", 1)[0].split("/", 1)
            R.add_keys(out, group, "room_clones", [("/".join(stem.split("/")[-2:]), stem)])
            written |= {PS.rel(name), f"{group}/keys/room_clones.json"}
        return written


def _first(cases):
    """(PR map id, PointIn id) of the first place a door's cases lead to, or None."""
    return next(((w.map, w.point) for _, st in cases for w in st.ways if w.map), None)


def _shut(o, gone, stay):
    """Whether an object is the opening door tile or the stairs icon of a door that is gone."""
    p = W.props(o)
    if p.get("object_type") != OPEN_TRIGGER and not (p.get("object_type") == MINIMAP_ICON and p.get("minimap_icon_type") == STAIRS):
        return False
    near = lambda ds: min([D._far(a, b) for a in W.cells(o) for b in ds] + [99])   # noqa: E731
    return near(gone) <= BESIDE and near(gone) < near(stay)


def simplest(cases, facts=lambda known: known):
    """The same cases with nothing in them that is known by then: conditions already met or failed, flags that have their
    value, the other world's way, cases that do what the last one does."""
    out, failed = [], {}
    for held, st in cases:
        known = facts(dict(failed))
        rest, never = [], False
        for cat, i, v in held:
            now = known.get((cat, i))
            if now is None:
                rest.append((cat, i, v))
                known[cat, i] = v
                known = facts(known)
            elif now != v:
                never = True
        if never:
            continue
        flags = tuple(f for f in st.flags if known.get(f[:2]) != f[2])
        ruin = {f[:2]: f[2] for f in st.flags}.get(RUIN, known.get(RUIN))
        ways = st.ways
        if len(ways) > 1 and ruin is not None:
            ways = tuple(w for w in ways if WORLDS[w.world] == ruin)
        if len(ways) == 1:
            ways = (ways[0]._replace(world=None),)
        out.append((tuple(rest), Stop(flags, ways)))
        if not rest:
            break
        if len(rest) == 1:
            failed[rest[0][:2]] = 1 - rest[0][2]
    while len(out) > 1 and out[-2][1] == out[-1][1]:
        del out[-2]
    return out


def _plain(o):
    """Whether an instruction changes the map with no scene after it."""
    return o["mnemonic"] == "ChangeMap" and not o["operands"]["sValues"][0]


def door_script(name, cases, scene=None, load=PS.load):
    """The field script of a door. scene: a game script to start from."""
    w = _Writer(load)
    if scene:
        sc = copy.deepcopy(load(scene))
        plain = [i for i, o in enumerate(sc["Mnemonics"]) if _plain(o)]
        start = PS.append(sc, "moved", w.cases(cases, len(sc["Mnemonics"]) + 1))
        for i in plain:
            sc["Mnemonics"][i] = PS.op("Jump", i=[start], kind=sc["Mnemonics"][i]["type"])
        sc["Segments"] += w.segments
        sc["Name"] = name
        return sc
    ops = [PS.label("Main")]
    ops += w.cases(cases, 1)
    PS._resolve(ops, 0)
    return {"SystemFlag": {"SkipInitialize": 0, "KeepPlayerPuppet": 0, "KeepBadStatusVisual": 0, "RidingVehicle": 0},
            "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": len(ops)}] + w.segments, "ScriptLocal": ["なし"],
            "ScriptLocalValue": [0], "Animations": [], "Mnemonics": ops, "Name": name, "Title": {"main": name, "sub": ""}}


def _if(flag, target):
    return PS.op("Branch", i=[flag[1], flag[2], target], s=[flag[0], "＝", "imm"])


class _Writer:
    """The instructions of a door's cases. at: the index of the first; segments: those of the scenes they play."""

    def __init__(self, load):
        self.load, self.segments = load, []

    def cases(self, cases, at):
        ops, leaves = [], {}
        for k, (held, st) in enumerate(cases):
            if not held:
                ops += [PS.op("Jump", i=[f"@to_{leaves[st]}"])] if st in leaves else self.stop(st, at + len(ops))
                break
            leaf = leaves.setdefault(st, len(leaves))
            if len(held) == 1:
                ops.append(_if(held[0], f"@to_{leaf}"))
                continue
            ops += [_if((c, i, 1 - v), f"@case_{k + 1}") for c, i, v in held]
            ops += [PS.op("Jump", i=[f"@to_{leaf}"]), PS.label(f"case_{k + 1}")]
        else:
            ops.append(PS.op("Exit"))
        for st, leaf in leaves.items():
            ops.append(PS.label(f"to_{leaf}"))
            ops += self.stop(st, at + len(ops))
        return ops

    def stop(self, st, at):
        ops = [PS.op("SetFlag" if v else "ResetFlag", i=[i], s=[c]) for c, i, v in st.flags]
        ways = st.ways
        if len(ways) == 2 and ways[0].scene and ways[0].scene == ways[1].scene:
            ways = ways[:1]                                 # the scene's script picks the world itself
        if len(ways) == 2:
            wob, wor = ways
            there = f"ruin_{at}"
            ops += [_if((*RUIN, 1), "@" + there)] + self.way(wob, at + len(ops) + 1)
            ops.append(PS.label(there))
            ops += self.way(wor, at + len(ops))
            return ops
        return ops + (self.way(ways[0], at + len(ops)) if ways else [PS.op("Exit")])

    def way(self, way, at):
        """The change of map, or the scene the game has there (its instructions as they are, moved to `at`)."""
        if not way.scene:
            return [PS.op("ChangeMap", i=[way.map, way.point]), PS.op("Exit")]
        sc = copy.deepcopy(self.load(way.scene))
        for o in sc["Mnemonics"]:
            o["label"] = f"{o['label']}_{at}" if o["label"] else ""
            for k in PS.JUMP_OPERANDS.get(o["mnemonic"], ()):
                o["operands"]["iValues"][k] += at
        self.segments += [dict(g, Label=f"{g['Label']}_{at}", EntryPoint=g["EntryPoint"] + at) for g in sc["Segments"]
                          if g["Label"] != "Main"]
        return sc["Mnemonics"]
