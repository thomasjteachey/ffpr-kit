"""Whether a mod's moved doors lead where its entrance table says, checked offline on the files room_clones wrote.

    check = DoorCheck(cloner, folder)       # a Cloner whose write(folder) has run
    check.wrong                             # [text]: doors that go elsewhere, or leave the wrong flags behind
    check.checked, check.halves             # {(SNES map, spot)}: moved entrances with a door (a copy's all); second halves
                                            # of a wide one
    check.passed                            # {SNES map}: maps the PR hasn't got, whose one door a way goes on through
    check.scenes                            # {(SNES map, spot, script)}: story scenes that play at a door first, as before
    check.world                             # the room_walk.World of the doors as they are now (room_clones.world)
    check.at(map id, cells, story)          # the SNES entrances (Source) one comes to on these cells
    check.story(ruin, later)                # a story to walk in: every flag a door asks for, unset or (later) set
    check.walk(landings, story)             # everything one gets to from there: {(SNES map, spot, story)}, broken doors

moved_doors.py decides what a door becomes; this reads what became of it. It takes the PR's object at an entrance's spot,
does what it does (the script is run, room_clones.after_door) in every story that matters there - which world, which
version of the room, what the event on the door's tile asks - and looks the arrival up on the SNES map the table names.
"""
import collections
import itertools
import json
import os

import port_chests
import pr_script as PS
import prdata as P
import room_clones as RC
import room_doors as D
from moved_doors import EVENT_GID, RUIN, WORLDS
from prkit import room_walk as W
from room_doors import apart, leads


WORLD, WORLD_MAPS = ("Map_10010", "Map_10020", "Map_10010_1"), 3        # the PR's world maps; the SNES has 0-2


class DoorCheck:
    def __init__(self, cloner, folder):
        self.c, self.folder, self.moved = cloner, folder, cloner.doors
        report = cloner.report()
        self.world = RC.world(folder, report["rooms"], scripts=report["scripts"], doors=True)
        self.names = {int(r["id"]): r["map_name"] for r in P.Table("map")} | {c.map_id: c.name for c in cloner.rooms}
        self.wrong, self.checked, self.halves, self.passed, self.scenes = [], set(), set(), set(), set()
        self._layers, self._sources, self._flags, self._uses = {}, collections.defaultdict(list), None, {}
        self._doors()

    # --- the story ------------------------------------------------------------------------------------------------
    def version(self, m, story):
        """The SNES map a PR room is in a story, for one of the maps that share it."""
        group = self.moved.group.get(m)
        if not group:
            return m
        there = [k for k in group["maps"] if self.moved.bits and story.get(self.moved.bits[k])]
        return there[0] if there else next(k for held, k in group["now"] if all(story.get((c, i), 0) == v for c, i, v in held))

    def story(self, ruin, later=False):
        """{flag: value} of every flag a door may ask for, in no version of a room."""
        if self._flags is None:
            flags = {(c, i) for g in D.versions() for held, _ in g["now"] for c, i, _ in held}
            flags |= {(c, i) for m in D.index() for s in self.moved._by_map()[m] for held, _ in self.events(s) for c, i, _ in held}
            flags |= {tuple(f[:2]) for fs in self.moved.rules.enters.values() for f in fs}
            flags |= {f[:2] for rs in D.index().values() for r in rs for d in r["doors"].values() if d.get("scene")
                      for x in d["script"] for f in self.uses(x[2], "Branch") if f[0].startswith("Scenario")}
            self._flags = flags
        return {f: int(later) for f in self._flags} | {RUIN: int(ruin)} | {b: 0 for b in self.moved.bits.values()}

    def stories(self, sources, scene=None):
        """Every story that may matter to a door: {flag: value}. sources: the SNES entrances it stands for; scene: the
        game's script it had, which may play first."""
        flags = {RUIN} | {f[:2] for f in self.uses(scene, "Branch") if f[0].startswith("Scenario")}
        flags |= {(c, i) for s in sources for held, _ in self.events(s) for c, i, _ in held}
        bits = set()
        for s in sources:
            group = self.moved.group.get(s.map, {"maps": (), "now": ()})
            flags |= {(c, i) for held, _ in group["now"] for c, i, _ in held}
            bits |= {self.moved.bits[m] for m in group["maps"] if m in self.moved.bits}
        flags |= {tuple(f[:2]) for fs in self.moved.rules.enters.values() for f in fs}
        flags, bits = sorted(flags - bits), sorted(bits)
        for values in itertools.product((0, 1), repeat=len(flags)):
            for there in [None] + bits:
                yield dict(zip(flags, values)) | {b: int(b == there) for b in self.moved.bits.values()}

    def uses(self, script, mnemonic):
        """[(first name, first number, second)] of a game script's instructions of a kind; [] without a script."""
        if (script, mnemonic) not in self._uses:
            ops = [o["operands"] for o in self.moved.load(script)["Mnemonics"] if o["mnemonic"] == mnemonic] if script else []
            self._uses[script, mnemonic] = [(o["sValues"][0], *o["iValues"][:2]) for o in ops]
        return self._uses[script, mnemonic]

    @staticmethod
    def events(s):
        return D.event_cases(s.map, s.index) if s.old and s.old["kind"] == "short" else []

    # --- what the table says ----------------------------------------------------------------------------------------
    def sent(self, s, story):
        """The SNES landing an entrance leads to in a story: (map, x, y), or None."""
        for held, to in self.events(s):
            if all(story.get((c, i), 0) == v for c, i, v in held):
                if to:
                    return to
                break
        return leads(s.new) if s.new else None

    def after(self, m, passed, landing, story):
        """The story once the party has gone from SNES map m to a landing: the flags the mod sets there."""
        out = dict(story)
        for k in self.moved.group[m]["maps"] if m in self.moved.bits else ():
            out[self.moved.bits[k]] = 0
        for k in [*passed, landing[0]]:
            for c, i, v in self.moved.rules.enters.get(k, ()):
                out[c, i] = v
        return out

    # --- what is there ----------------------------------------------------------------------------------------------
    def objects(self, r):
        """({(story layer file or None, object id): (object, properties, layer)} of a room as it is now, the ids the game's
        has)."""
        pr = r["pr"]
        if pr not in self._layers:
            out = {}
            for f in {None} | {k[0] for d in r["doors"].values() for k in self.moved.keys(d)}:
                path = os.path.join(os.path.dirname(self.c.files[pr]), f or "entity_default.json")
                mine = os.path.join(self.folder, os.path.relpath(path, P.VANILLA))
                with open(mine if os.path.exists(mine) else path, encoding="utf-8") as h:
                    out.update({(f, o["id"]): (o, p, n) for n, o, p in W.Room({}, json.load(h)).objects})
            self._layers[pr] = out, {o["id"] for _, o, _ in W.Room.load(os.path.dirname(self.c.files[pr])).objects}
        return self._layers[pr]

    def doors_of(self, s, r):
        """The objects an entrance is in a room: [(key, (object, properties, layer) or None: it is gone)], [] for none."""
        now, old = self.objects(r)
        if s.old and s.old["kind"] == "long":
            keys = [(None, o) for o in r["long"].get(str(s.index), ())]
        else:
            keys = self.moved.keys(r["doors"].get(str(s.index), {}))
        if keys:
            return [(k, now.get(k)) for k in keys]
        at = s.spot[0] + r["dx"], s.spot[1] + r["dy"]
        new = sorted((min(apart(at, c) for c in W.cells(o)), i) for (f, i), (o, p, _) in now.items()
                     if not f and i not in old and p.get("object_type") in (W.GOTO_MAP, D.EVENT))
        return [((None, new[0][1]), now[None, new[0][1]])] if new and new[0][0] <= 2 * D.LANDING else []

    def scene(self, r, s, key):
        """The game's script of an object at a door that a story scene is, or None."""
        d = r["doors"].get(str(s.index), {}) if s.old and s.old["kind"] == "short" else {}
        return next((x[2] for x in d.get("script", ()) if tuple(x[:2]) == key), None) if d.get("scene") == "door" else None

    def goes(self, p, story):
        """Where an object takes the party in a story: (PR map id, cell, the story after, PointIn id), or None: nowhere."""
        now = tuple(sorted(story.items()))
        ways = [(p["map_id"], p["point_id"], (), now)] if p.get("object_type") == W.GOTO_MAP else self.world.links(p, now)
        return next(((m, self.world.point(m, pid), dict(then), pid) for m, pid, _, then in ways), None)

    def before(self, pr, key):
        """[(PR map id, PointIn id)] an object of the game's led to."""
        p = W.props(self.c.find(pr, *key))
        if p.get("object_type") == W.GOTO_MAP:
            return [(p["map_id"], p["point_id"])]
        return [t[:2] for t in PS.journeys(port_chests.script_name(p.get("script_id")) or "")]

    def is_at(self, landing, m, cell):
        """Whether a PR cell is where one lands on the SNES."""
        dest, x, y = landing
        rooms = [(c.name, c.entry) for c in self.c.of.get(dest, ())] or [(r["pr"], r) for r in self.rooms(dest)]
        for name, r in rooms:
            if name != self.names.get(m) or cell is None:
                continue
            if D._far(cell[1:], (x + r["dx"], y + r["dy"])) <= D.LANDING:
                return True
            for k, d in r["doors"].items():
                if apart(self.c._at(dest, int(k)), (x, y)) <= D.LANDING and D.arrives(r, k):
                    if tuple(d["land"][:3]) == cell if "land" in d else self.world.point(m, d["in"]) == cell:
                        return True
        return False

    def other_world(self, landing, m, story):
        """Whether a PR room is the other world's, and there is one of this world to land in."""
        here = {r["pr"]: r.get("world") for r in self.rooms(landing[0])} if self.moved.two(landing[0]) else {}
        return WORLDS.get(here.get(self.names.get(m)), story[RUIN]) != story[RUIN] and \
            {w.world for w in self.moved.ways(*landing)} >= set(WORLDS)

    @staticmethod
    def rooms(m):
        return D.own_rooms(m) or [r for r in D.index().get(m, []) if not r.get("lookalike")]

    # --- walking ------------------------------------------------------------------------------------------------------
    def at(self, m, cells, story):
        """The SNES entrances one comes to on some cells of a PR room in a story."""
        return [s for n, o, s in self._sources.get(self.names.get(m), ()) if W.touches(cells, n, o) and
                self.version(s.map, story) == s.map]

    def cell(self, m, pid):
        """An arrival point's cell; one no door of the mod's leads to may not be in the files."""
        new = ((W.LAYERS.index(p["object_layer"]), p["x"], p["y"]) for p in self.c.added.get(self.names.get(m), ())
               if p["properties"]["object_id"] == pid)
        return self.world.point(m, pid) or next(new, None)

    def land(self, landing, story):
        """(PR map id, cell) of a SNES landing in a story, or None."""
        ways = [w for w in self.moved.ways(*landing) if w.world is None or WORLDS[w.world] == story.get(RUIN, 0)]
        return (ways[0].map, self.cell(*ways[0][1:3])) if ways else None

    def walk(self, landings, story):
        """({(SNES map, spot, whether the world is in ruin)}: the entrances one gets to from these landings through every
        door, [doors that lead nowhere])."""
        starts = [(m, *cell) for m, cell in filter(None, (self.land(at, story) for at in landings))]
        reached, broken = self.world.explore(starts, story=tuple(sorted(story.items())))
        return {(s.map, s.spot, dict(now)[RUIN]) for (m, now), cells in reached.items() for s in self.at(m, cells, dict(now))}, \
            [b for b in broken if self.names.get(b[2][0]) not in WORLD]

    # --- the comparison -----------------------------------------------------------------------------------------------
    def _doors(self):
        shared = collections.defaultdict(list)            # one object may be a door of several versions of a room
        for s in self.moved.sources():
            rooms = D.own_rooms(s.map) if s.old and s.old["kind"] == "long" else self.moved.rooms_with(s) if s.old else D.own_rooms(s.map)
            here = [(r, d) for r in rooms for d in self.doors_of(s, r)]
            for r, (_, d) in here:
                if d:
                    self._sources[r["pr"]].append((d[2], d[0], s))
            for r, (key, d) in list(here):
                name = d and self.scene(r, s, key)
                if name and port_chests.script_name(d[1].get("script_id")) == name:      # the game's own takes the party along
                    self.scenes.add((s.map, s.spot, name))
                    here.remove((r, (key, d)))
            if s.changed and here:
                self.checked.add((s.map, s.spot))
            elif s.changed and s.new and self.moved._wide(s):
                self.halves.add((s.map, s.spot))
            for r, (key, d) in here:
                shared[r["pr"], key].append((s, r, d))
        for c in self.c.rooms:
            self._copy(c)
        for (pr, key), found in sorted(shared.items(), key=str):
            s, r, door = found[0]
            world = WORLDS.get(r.get("world")) if self.moved.two(s.map) else None
            self._door(pr, key, [s for s, _, _ in found], door, world, self.scene(r, s, key))

    def _copy(self, c):
        """The doors of a room the mod made."""
        room = self.world.room(c.map_id)
        for i, e in sorted(c.exits.items()):
            x, y = e["tiles"][0]
            at = x + c.entry["dx"], y + c.entry["dy"]
            door = min((p for _, o, p in room.objects if p.get("object_type") in (W.GOTO_MAP, D.EVENT)
                        and min(D._far(at, q) for q in W.cells(o)) <= D.LANDING), default=None,
                       key=lambda p: min(apart(at, q) for _, o, k in room.objects if k is p for q in W.cells(o)))
            for ruin in (0, 1) if door else ():
                got = self.goes(door, self.story(ruin))
                if not got or not self.is_at(leads(e), *got[:2]) and self.has(leads(e)):
                    self.wrong.append(f"copy {c.snes} {(x, y)}: to {leads(e)} on the SNES, {got and got[:2]} here")
            if door:
                self.checked.add((c.snes, (x, y)))

    def _door(self, pr, key, sources, door, world, scene):
        by = {}
        for s in sources:
            if s.map not in by or s.changed:
                by[s.map] = s
        touched = any(s.changed for s in sources) or door and door[0].get("gid") == EVENT_GID and \
            door[1].get("script_id", 0) >= self.moved.rules.script_id > 0
        done = set()
        on, its_own = self.uses(scene, "ChangeMap"), {f[:2] for k in ("SetFlag", "ResetFlag") for f in self.uses(scene, k)}
        for story in self.stories(by.values(), scene):
            s = by.get(self.version(min(by), story))
            if s is None or world is not None and story[RUIN] != world:       # one is never in the other world's room
                continue
            want = self.sent(s, story)
            got = self.goes(door[1], story) if door else None
            text = f"map {s.map} {s.spot} ({pr})"
            if got and any(then and (m, p) == (got[0], got[3]) for then, m, p in on):                                # the scene plays first, as on the SNES
                self.scenes.add((s.map, s.spot, scene))
                continue
            if want is None or got is None:
                if want or got and touched:
                    done.add(f"{text}: to {want} on the SNES, {got and got[:2]} here")
                continue
            same = not s.changed and not any(all(story.get((c, i), 0) == v for c, i, v in held) for held, to in self.events(s) if to) \
                and (got[0], got[3]) in self.before(pr, key)
            if want[0] >= D.MAPS or want[0] < WORLD_MAPS:
                if not same and self.names.get(got[0]) not in WORLD or \
                        any(got[2][b] for b in self.moved.bits.values()):
                    done.add(f"{text}: to the world map, {self.names.get(got[0])} here, or still in a version of a room")
                continue
            passed = []
            while touched and not same and not self.is_at(want, *got[:2]):
                e = min(RC.shorts(self.c.mod, want[0]), key=lambda e: apart(e["tiles"][0], want[1:]), default=None)
                if not e or e["dest"] in passed + [want[0]] or e["dest"] >= D.MAPS or self.has(want):
                    done.add(f"{text}: to {want} on the SNES, {self.names.get(got[0], got[0])} {got[1]} here")
                    break
                passed.append(want[0])
                want = leads(e)
            else:
                self.passed.update(passed)
                if not same and self.other_world(want, got[0], got[2]):
                    done.add(f"{text}: to {want}, the other world's {self.names[got[0]]}")
                then = self.after(s.map, passed, want, story)
                bad = [f for f, v in then.items() if f not in self.moved.bits.values() and f not in its_own and got[2][f] != v]
                if bad or self.version(want[0], got[2]) != want[0]:
                    done.add(f"{text}: to {want}, but the flags {bad} or the version {self.version(want[0], got[2])}")
        self.wrong += sorted(done)

    def has(self, landing):
        """Whether the PR has the place one lands at: the entrance beside it, or ground where there is none."""
        beside = [e for e in RC.shorts(self.c.vanilla, landing[0]) if apart(e["tiles"][0], landing[1:]) <= D.LANDING]
        return any(any(D.arrives(r, e["index"]) for e in beside) if beside else self.c._spot(r, *landing[1:])
                   for r in self.rooms(landing[0]))
