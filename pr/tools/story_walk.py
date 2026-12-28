"""A stretch of the story played on the game's files, without the game: its rooms, doors, people and scenes, as a player
who tries everything would. It proves that a changed story (a scenario told another way, moved doors, a cut scene) can be
played from here to there, and names the scenes on the way.

    w = StoryWalk(files)                              # what a build or a seed wrote, over the game's own files
    at = w.scene(state, "sc_e_0001", "Map_20011")     # (state: script_machine.State) the scene, played to its end
    way = w.play(at, lambda at: at.state.get("ScenarioFlag1", 64))        # [(room, scene)], or Stuck

The scripts run in script_machine.py, the rooms are walked by prkit/room_walk.py. What it takes for granted: every fight
is won, chance never strikes, a person who walks about can be got round (one who stands is a wall), and a puzzle's walls that
an event moves are given (`opened`). It is a depth-first search: the scene that is next in the game's own numbering first,
back to the last choice when nothing is left to try.
"""
import collections
import copy
import csv
import glob
import itertools
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import json  # noqa: E402

import pr_script as S  # noqa: E402
import prdata as P  # noqa: E402
import script_machine as M  # noqa: E402
import snes_maps as SM  # noqa: E402
from prkit import room_walk as W  # noqa: E402

PARTY, CAMERA = -1001, 0
PERSON, DOOR, TILE = 6, W.GOTO_MAP, 2
JOINS, LEAVES, WAITS = "メンバー加入：", "メンバー離脱：", "控えに移動："
VISITS = 768                        # the last quarter of the scenario flags: where one has been, what was heard
STEP = ((0, -1), (1, 0), (0, 1), (-1, 0))


class Stuck(Exception):
    """Nothing is left to try. .best: the way that got furthest, .at: where it ended."""

    def __init__(self, text, best, at):
        super().__init__(text)
        self.best, self.at = best, at


NOWHERE = None, None, None          # of a person: the cell a scene left him on, whether it hid him, the cells he walks up and down


class At:
    """Where the story is: its flags and party, the room, the party's cell, the room's layers of people, who is hidden or
    elsewhere there."""

    def __init__(self, state, room, cell, layers=(), people=None):
        self.state, self.room, self.cell, self.layers, self.people = state, room, cell, tuple(layers), dict(people or {})

    def copy(self):
        st = copy.copy(self.state)
        st.scenario, st.treasure, st.vars, st.party = list(st.scenario), list(st.treasure), copy.copy(st.vars), list(st.party)
        st.roster = set(st.party if st.roster is None else st.roster)
        return At(st, self.room, self.cell, self.layers, self.people)


class _Room(W.Room):
    blocked, patrols, carried = frozenset(), (), ()

    def free(self, layer, x, y, opened=()):
        shut = (layer, x, y) in self.blocked and (layer, x, y) not in opened
        return frozenset() if shut else super().free(layer, x, y, opened)


def _beat(steps):
    """The cells between the points of a route, one after the other."""
    out = [steps[0]]
    for x, y in steps[1:]:
        while out[-1] != (x, y):
            a, b = out[-1]
            out.append((a + (x > a) - (x < a), b) if a != x else (a, b + (y > b) - (y < b)))
    return tuple(out)


def moves(ms, entry):
    """What a puppet's instructions do with where it is: [("to" or "by", x or None, y or None), ("at", another's entity id,
    None), ("column" or "row", an entity's id, how far from it), ("layer", n, None)], and whether it is hidden in the end
    (None: as before)."""
    out, hidden = [], None
    for m in ms[entry + 1:]:
        mn, v = m["mnemonic"], m["operands"]["iValues"]
        if mn == "Exit":
            break
        if mn == "Move":
            out.append(("by", STEP[v[0]][0] * v[1], STEP[v[0]][1] * v[1]))
        elif mn == "SetPos":
            if v[3] == 1:
                out.append(("at", v[4], None))
            out.append(("by" if v[3] == 1 else "to", v[0], v[1]))
        elif mn in ("Lerp", "Route"):
            out.append(("to", v[0], v[1]))
        elif mn == "MoveTo" and v[1]:
            out.append(("row" if v[0] == 1 else "column", v[2], v[3]))
        elif mn == "MoveTo":
            out.append(("to", None, v[2]) if v[0] == 1 else ("to", v[2], None))
        layer = v[2] if mn in ("SetPos", "Lerp", "Route") else v[3] if mn == "MoveTo" and v[1] == 0 else 0
        if layer:
            out.append(("layer", layer - 1, None))
        if mn in ("Hide", "Show"):
            hidden = mn == "Hide"
    return out, hidden


class StoryWalk:
    def __init__(self, files=None, world=(), scripts=None, opened=None, names=None, instead=None, won=None, closed=(), log=None):
        """world: the maps walked by their transportation.json. scripts: {script id: name} of a build's own ones. opened:
        {room: cells}. names: {status id: what the SysCalls call him}. instead: a function (At) -> [(label, script)], what may
        happen there besides what the room offers (an event of a fight). won: {fight's id: flags of the story it sets
        by itself} (what is stolen in it). closed: rooms
        nobody goes to (a side of the world that has no part in this stretch, or the one the story must need)."""
        self.files, self.world, self.opened, self.instead = files, set(world), opened or {}, instead or (lambda at: ())
        self.won, self.closed = won or {}, set(closed)
        self.log = log or (lambda *a: None)
        self.maps = {int(r["id"]): r["map_name"] for r in P.Table("map")}
        with open(os.path.join(P.MASTER, "script.csv"), encoding="utf-8-sig", newline="") as f:
            self.script_of = {int(r["id"]): r["script_name"] for r in csv.DictReader(f)}
        self.script_of.update(scripts or {})
        self.people = {v: k for k, v in (names or {}).items()}
        self.home = {n.lower(): os.path.dirname(p) for n, p in SM.pr_tilemaps().items()}
        self.new = {}
        for p in glob.glob(os.path.join(files, "**", "*.json"), recursive=True) if files else ():
            self.new[os.path.basename(os.path.dirname(p)).lower(), os.path.basename(p).lower()] = p
            if os.path.basename(p).startswith("sc_"):
                self.new[os.path.basename(p).lower()] = p
        self._docs, self._rooms, self._areas, self._stops, self.problems = {}, {}, {}, {}, collections.Counter()
        self.took = []
        self.visited = set()                    # such flags that a room's own script sets: they don't change the story

    def story(self, at):
        """What matters of the state, to know a place in the story again."""
        st = at.state
        flags = bytes(0 if i in self.visited else v for i, v in enumerate(st.scenario))
        kept = tuple(sorted((k, v) for k, v in st.vars.items() if v and k[0] != "ScriptLocalVariable"))
        return flags, bytes(st.treasure), kept, tuple(sorted(st.party))

    # --- files ------------------------------------------------------------------------------------------------------
    def doc(self, room, name):
        key = room.lower(), name.lower() + ".json"
        if key not in self._docs:
            path = self.new.get(key) or os.path.join(self.home.get(key[0], ""), name + ".json")
            self._docs[key] = None
            if os.path.exists(path):
                with open(path, encoding="utf-8-sig") as f:
                    self._docs[key] = json.load(f)
        return self._docs[key]

    def script(self, name, room):
        """The room's own script of that name, else the game's one."""
        if self.doc(room, name):
            return self.doc(room, name)
        key = name.lower() + ".json"
        if key not in self._docs:
            if key in self.new:
                with open(self.new[key], encoding="utf-8-sig") as f:
                    self._docs[key] = json.load(f)
            else:
                try:
                    self._docs[key] = S.load(name)
                except (KeyError, OSError):                  # (a room without a script of its own)
                    self._docs[key] = None
        return self._docs[key]

    def room(self, name, layers, people):
        """The room as it is now: its own objects and its layers', without the hidden, people who stand there as walls."""
        now = tuple(sorted((k, v) for k, v in people.items() if k > 0))
        key = name, layers, now
        if key not in self._rooms:
            ways = self.doc(name, "transportation") if name in self.world else None
            if ways:
                import snes_world
                grid = next(x["data"] for x in snes_world.layers(ways) if x["name"] == "Transportation01")
                size = int(len(grid) ** 0.5)
                walls = {"layers": [{"type": "tilelayer", "name": n, "width": size, "height": size, "data": grid} for n in W.COLLISIONS]}
            else:
                walls = self.doc(name, "collision")
            r = _Room(walls, {})
            for part in ("entity_default", *layers):
                more = self.doc(name, part)
                if more is None:
                    self.problems[f"{name} has no {part}"] += 1
                    continue
                found = _Room({}, more)
                r.ranges += found.ranges
                for n, o, p in found.objects:
                    cell, hidden, beat = people.get(p.get("entity_id"), NOWHERE)
                    if hidden:
                        continue
                    if cell:
                        o = dict(o, x=cell[0] * W.CELL, y=(cell[1] + ("gid" in o)) * W.CELL)
                    r.objects.append((n, o, dict(p, move_type=1) if beat else p))
                    if beat:
                        r.patrols += (tuple((n, x, y) for x, y in beat),)
            for n, o, p in r.objects:
                if p.get("object_type") == W.TO_LAYER:
                    for c in W.cells(o):
                        r.steps[(n,) + c].add(p.get("layer"))
            r.standing = frozenset((n,) + c for n, o, p in r.objects if p.get("object_type") == PERSON and not p.get("move_type")
                                  for c in W.cells(o))
            self._rooms[key] = r
        return self._rooms[key]

    # --- scenes -----------------------------------------------------------------------------------------------------
    def _run(self, at, script, answers):
        """One script on `at` (changed). -> how it ended, the menus."""
        running = []

        def entities(state, iv, sv):
            if sv[0] and sv[0] not in at.layers:
                at.layers += (sv[0],)
            for _, _, p in _Room({}, self.doc(at.room, sv[0]) or {"layers": []}).objects if sv[0] else ():
                at.people.pop(p.get("entity_id"), None)         # (loaded again, they are where the file has them)

        def slots(state, iv, sv):
            if iv[0] == 1:
                state.party = [c for c in iv[1:5] if c > 0]
                state.roster |= set(state.party)

        def fight(state, iv, sv):
            for flag in self.won.get(iv[0], ()):
                state.set("ScenarioFlag1", flag, 1)
            return ("Encount", iv[0], sv[0]) if sv[0] else None

        def walks(state, iv, sv):
            steps = [(s["cellx"], s["celly"]) for s in (self.doc(at.room, f"route_instruction_{iv[1]}") or {}).get("instruction_list", ())
                     if s["instruction_type"] == 1]
            cell, hidden, _ = at.people.get(iv[0], NOWHERE)
            at.people[iv[0]] = (cell, hidden, _beat(steps)) if iv[2] and steps else (steps[-1] if steps else cell, hidden, None)

        def where(entity):
            if entity == PARTY or entity == CAMERA and CAMERA not in at.people:
                return at.cell[1:]
            return at.people.get(entity, NOWHERE)[0] or next(
                (W.cells(o)[0] for _, o, p in self.room(at.room, at.layers, {}).objects if p.get("entity_id") == entity), None)

        def puppet(state, iv, sv):
            entity, (todo, hidden) = iv[1], moves(running[-1]["Mnemonics"], iv[2])
            cell, (_, was, beat) = where(entity), at.people.get(entity, NOWHERE)
            for how, x, y in todo:
                if how == "layer":
                    at.cell = (x, *at.cell[1:]) if entity == PARTY else at.cell
                elif how == "at":
                    cell = cell if x == entity else where(x)
                elif how in ("column", "row"):
                    there = where(x)
                    if cell and there:
                        cell = (there[0] + y, cell[1]) if how == "column" else (cell[0], there[1] + y)
                elif how == "to":
                    old = cell or (x, y)
                    cell = (old[0] if x is None else x, old[1] if y is None else y)
                    cell = None if None in cell else cell
                elif cell:
                    cell = (cell[0] + x, cell[1] + y)
            if entity == PARTY:
                at.cell = (at.cell[0], *cell) if cell else at.cell
            else:
                at.people[entity] = (cell, was if hidden is None else hidden, beat)

        def inside(state, iv, sv):
            other = self.script(sv[0], at.room)
            if other:
                run(other, ())

        def run(script, answers):
            running.append(script)
            r = M.Run(script, at.state, answers, syscalls=_Party(self.people), ops=ops, max_steps=4000)
            running.pop()
            return r
        ops = {"SetEntities": entities, "OrganizePartySlot": slots, "Encount": fight, "EncountBoss": fight, "ChangeScript": inside,
               "AssignMoveRoute": walks, "SetPuppet": puppet}
        return run(script, answers)

    def scene(self, at, name=None, room=None, answers=()):
        """The scene `name` from here (at: an At, or a State and the room), and all that follows it without the player:
        fights, other rooms, their own scripts. -> (At, [what was asked], [(room, script)])"""
        start = at if isinstance(at, At) else At(at, room, (1, 0, 0))
        at = start.copy()
        at.people.pop(CAMERA, None)                             # (it follows the party again)
        answers, asked, played, before = list(answers), [], [], set()
        for _ in range(60):
            script = self.script(name, at.room) if name else None
            if script is None:
                if name and not name.startswith("sc_map_"):
                    self.problems[f"no script {name}"] += 1
                return at, asked, played
            if not answers:
                here = at.room, name, self.story(at)
                if here in before:                      # round and round, until one answers something else
                    return start, asked, played
                before.add(here)
            r = self._run(at, script, answers)
            asked += r.offered
            answers = r.answers
            played.append((at.room, name))
            end = r.end or ("Exit",)
            if end[0] == "Loop":
                return start, asked, played
            if end[0] == "ChangeMap":
                room, name = self.maps.get(end[1]), end[3]
                if room is None:
                    raise ValueError(f"{played[-1]} goes to map {end[1]}")
                self.enter(at, room, end[2])
                name = name or f"sc_map_{room[4:]}"
            elif end[0] == "ChangeScript":
                name = end[1]
            elif end[0] == "Encount":
                name = end[2]
            else:
                return at, asked, played
        raise ValueError(f"no end: {played[-6:]}")

    def enter(self, at, room, point):
        at.room, at.layers, at.people = room, (), {}
        for k in [k for k in at.state.vars if k[0] in ("MapLocalVariable", "ScriptLocalVariable")]:
            del at.state.vars[k]
        for n, o, p in _Room({}, self.doc(room, "entity_default") or {"layers": []}).objects:
            if p.get("object_type") == W.POINT_IN and p.get("object_id") == point:
                at.cell = (n,) + W.cells(o)[0]
                return
        self.problems[f"{room} has no point {point}"] += 1

    # --- walking ----------------------------------------------------------------------------------------------------
    def stops(self, at, room):
        """The cells one doesn't get past: a door, or a scene that changes the story or takes the party elsewhere (back a
        step, over a gap: [(the scene's cells, where the party is then)] in .carried)."""
        key = at.room, at.layers, self.story(at)
        if key not in self._stops:
            carried = []
            out = {(n,) + c for n, o, p in room.objects if p.get("object_type") == DOOR for c in W.cells(o)}
            for n, o, p in room.objects:
                name = p.get("object_type") == TILE and self.script_of.get(p.get("script_id"))
                if name:
                    spot = at.copy()
                    spot.cell = (n,) + W.cells(o)[0]
                    end, _, played = self.scene(spot, name)
                    if len({r for r, _ in played}) > 1 or end.room != at.room or self.story(end)[:2] != self.story(at)[:2]:
                        out |= {(n,) + c for c in W.cells(o)}
                    elif end.cell != spot.cell:
                        out |= {(n,) + c for c in W.cells(o)}
                        carried.append(({(n,) + c for c in W.cells(o)}, end.cell))
            self._stops[key] = frozenset(out), carried
        out, room.carried = self._stops[key]
        return out

    def area(self, at):
        r = self.room(at.room, at.layers, at.people)
        r.blocked = r.standing | self.stops(at, r)
        key = at.room, at.cell, r.blocked, r.patrols
        if key not in self._areas:
            found = r.reach([at.cell], {*self.opened.get(at.room, ()), at.cell})
            for beat in r.patrols:
                found &= self._past(r, at, beat)
            if at.room in self.world:                       # (its layers are all the same ground)
                found = {(n, x, y) for _, x, y in found for n in range(3)}
            for c in found:
                self._areas[(at.room, c, r.blocked, r.patrols)] = found
            self._areas[key] = found
        return r, self._areas[key]

    def _past(self, room, at, beat):
        """What one reaches with somebody walking up and down these cells: past him where there is room, never through him (so
        a guard in a narrow way shuts it, wherever he is just now)."""
        walls, opened = room.blocked, self.opened.get(at.room, ())
        been = [set() for _ in beat]
        todo = [(i, {at.cell}) for i, c in enumerate(beat) if c != at.cell]
        while todo:
            i, new = todo.pop()
            new = new - been[i] - {beat[i]}
            if not new:
                continue
            room.blocked = walls | {beat[i]}
            now = room.reach(list(new), {*opened, at.cell} - {beat[i]}) - {beat[i]}
            been[i] |= now
            todo += [(k, now) for k in (i - 1, i + 1) if 0 <= k < len(beat)]
        room.blocked = walls
        return set().union(*been)

    def around(self, at):
        """Everything within reach that doesn't change the story: [At] (one a stretch of ground), and what does or may:
        [(At, script, [which ways one can look at it]) or, of a door, (At, None, (the room, its point))]."""
        todo, seen, places, offers = [at], set(), [], []
        while todo:
            here = todo.pop()
            room, area = self.area(here)
            key = here.room, here.layers, min(area), len(area)
            if key in seen:
                continue
            seen.add(key)
            places.append(here)
            offers += [(here, script, (2,)) for _, script in self.instead(here)]
            for cells, then in room.carried:
                if then not in area and any((n, x + a, y + b) in area for n, x, y in cells for a, b in STEP):
                    todo.append(here.copy())
                    todo[-1].cell = then
            for n, o, p in room.objects:
                kind = p.get("object_type")
                if not (kind == DOOR or p.get("script_id")):
                    continue
                cells = [(n,) + c for c in W.cells(o)]
                if not (any(c in area for c in cells) or (kind in (DOOR, PERSON, 5, 10, 17) or cells[0] in room.blocked)
                        and W.touches(area, n, o)):
                    continue
                if kind != DOOR:
                    name = self.script_of.get(p["script_id"])
                    if name:
                        spot = here.copy()
                        beside = {way: (k, x - a, y - b) for way, (a, b) in enumerate(STEP) for k, x, y in cells
                                  if (k, x - a, y - b) in area}
                        spot.cell = next((c for c in cells if c in area), cells[0] if kind == TILE else
                                         next(iter(beside.values()), spot.cell))
                        offers.append((spot, name, list(beside) or [0]))
                    continue
                to = self.maps.get(p.get("map_id"))
                if to is None or to in self.closed:
                    continue
                then = here.copy()
                self.enter(then, to, p.get("point_id"))
                then, _, played = self.scene(then, f"sc_map_{to[4:]}")
                if len(played) < 2 and then.state.party == here.state.party and then.state.treasure == here.state.treasure:
                    self.visited |= {i for i, (a, b) in enumerate(zip(here.state.scenario, then.state.scenario))
                                     if a != b and i >= VISITS}
                if self.story(then) == self.story(here):
                    todo.append(then)
                else:
                    offers.append((then, None, (to, p.get("point_id"))))
        return places, offers

    def play(self, at, goal, limit=3000, until=None):
        """-> [(room, script)] from here to where `goal`(At) says so, and the At there. Each step of it is left in .took, for a
        test that takes them in the game: (the At, its facing, the scene, the answers, the At after it); of a door the
        scene is None and the answers are the room and its point."""
        def number(script):
            m = re.match(r"sc_e_(\d+)", script or "")
            return int(m.group(1)) if m else None

        def key(a):
            _, area = self.area(a)
            return self.story(a), a.room, a.layers, min(area)
        stack, seen, best = [(at, [], ())], set(), ([], at)
        while stack and limit:
            at, way, took = stack.pop()
            if key(at) in seen:
                continue
            seen.add(key(at))
            limit -= 1
            if goal(at):
                self.took = list(took)
                return way, at
            if len(way) > len(best[0]):
                best = way, at
            last = next((n for n in (number(s) for _, s in reversed(way)) if n is not None), 0)
            found, new = [], set()
            _, offers = self.around(at)
            for spot, script, ways in offers:
                if script is None:
                    then = [(spot, [(spot.room, "a door")], (None, ways))]
                else:
                    then = []
                    for spot.state.facing in ways:
                        end, asked, played = self.scene(spot, script)
                        then.append((end, played, (spot.state.facing, ())))
                        menus = [range(min(len(a), 4)) for a in asked[:3]]
                        for answers in itertools.islice(itertools.product(*menus), 1, 12):
                            end, _, played = self.scene(spot, script, answers=answers)
                            then.append((end, played, (spot.state.facing, answers)))
                        if not any(m["mnemonic"] == "BranchByPlayerDirection" for r, name in played
                                   for m in self.script(name, r)["Mnemonics"]):
                            break
                for end, played, (facing, answers) in then:
                    if script and end.room == spot.room and self.story(end) == self.story(spot) and end.layers == spot.layers:
                        continue
                    to = key(end)
                    if to not in seen and to not in new:
                        new.add(to)
                        n = number(script)
                        rank = 500 if n is None else n - last if n >= last else 1000 + last - n
                        if n is not None and any(s == script for _, s in way):
                            rank += 2000                    # a lever again, only after everything new
                        found.append((rank, len(found), end, way + played, (*took, (spot, facing, script, answers, end))))
            for _, _, end, then, steps in sorted(found, key=lambda f: f[:2], reverse=True):
                stack.append((end, then, steps))
            self.log(at.room, way[-1:] and way[-1][1], [f[3][len(way)][1] for f in found])
        raise Stuck(f"{'too long' if not limit else 'nowhere to go'}: {best[1].room} after {best[0][-3:]}", *best)


class _Party(dict):
    """The SysCalls that change the party."""

    def __init__(self, people):
        super().__init__()
        self.people = people

    def get(self, name, default=None):
        who = self.people.get(name.partition("：")[2])
        if not who or not name.startswith((JOINS, LEAVES, WAITS)):
            return default

        def change(st):
            joins = name.startswith(JOINS)
            st.party = [c for c in st.party if c != who] + ([who] if joins and len(st.party) < 4 else [])
            st.roster = st.roster - {who} if name.startswith(LEAVES) else st.roster | {who}
        return change
