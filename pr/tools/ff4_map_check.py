"""Proves offline that a ported FF IV mod's rooms can be played: walks them from their own files and compares with the ROM.

    python ff4_map_check.py MOD.sfc NAME [maps]        NAME: the port's (its rooms are in build/rooms/NAME, put there by ff4_map_port)

For every map the party can come to, from every spot it can come in at:
  walk    the cells it gets to in the remaster's room (walls, levels and layer changes: prkit/room_walk) against those it gets
          to on the SNES; a difference the game's own room has already is the remaster's
  ways    every way out has a door there, one the party gets to, and it lands on an open cell where the SNES puts the party
"""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff4_events as E  # noqa: E402
import ff4_maps as FM  # noqa: E402
import ff4_ways as FW  # noqa: E402
import ff4snes as F4  # noqa: E402
from prkit import room_walk as RW  # noqa: E402

SIZE = 32
LEVEL = {"Bottom": 0, "Ground": 1, "Upper": 2}
CHEST = 7       # object_type


def levels_at(lv, at):
    """The levels one can be on, put on a cell: its own, on a bridge either it can be crossed on."""
    if at not in lv.states:
        return ()
    v = lv.p[at[1]][at[0]]
    return lv.states[at] if v & 4 else (v & 3,)


def snes_walk(lv, at):
    """{cell}: where one gets on the SNES from a cell one is put on."""
    starts = [(at, z) for z in levels_at(lv, at)] if at in lv.states else [(c, z) for c in lv.beside(*at) for z in lv.states.get(c, ())]
    seen, todo = set(starts), list(starts)
    while todo:
        c, z = todo.pop()
        for to in lv.beside(*c):
            now = lv.step(c, z, to) if to in lv.states else None
            if now is not None and (to, now) not in seen:
                seen.add((to, now))
                todo.append((to, now))
    return {c for c, _z in seen}


def snes_path(lv, starts, to):
    """[cell]: the shortest walk on the SNES from one of the cells `starts` to a cell, [] where there is none."""
    todo, back = collections.deque(), {}
    for at in sorted(starts):
        for z in levels_at(lv, at):
            back[at, z] = None
            todo.append((at, z))
    while todo:
        here = todo.popleft()
        if here[0] == to:
            out = []
            while here:
                out.append(here[0])
                here = back[here]
            return out[::-1]
        for c in lv.beside(*here[0]):
            z = lv.step(*here, c) if c in lv.states else None
            if z is not None and (c, z) not in back:
                back[c, z] = here
                todo.append((c, z))
    return []


class Check:
    def __init__(self, world, place, folder, vanilla=None):
        """place: {SNES map: [(PR id, room, dx, dy)]}; folder(room name): its files; vanilla: the original's Check."""
        self.world, self.place, self.folder, self.vanilla = world, place, folder, vanilla
        self.rooms, self.by_id = {}, {r[0]: r[1] for rows in place.values() for r in rows}
        self.lines, self.count = [], collections.Counter()

    def room(self, name):
        if name not in self.rooms:
            self.rooms[name] = RW.Room.load(self.folder(name))
        return self.rooms[name]

    def say(self, what, text):
        self.count[what] += 1
        self.lines.append(f"{what}: {text}")

    def starts(self, room, at):
        """The levels someone is put on at a cell: its arrival points', else the open ones."""
        found = {n for n, o, _p in room.of_type(RW.POINT_IN) if RW.cells(o)[0] == at}
        return [(n, *at) for n in found or [n for n in room.grids if room.free(n, *at)]]

    def area(self, m, k, at):
        """(cells reached, {(layer, x, y)}) in the k-th room of map m from an SNES cell; None where the room has no such cell."""
        _pid, name, dx, dy = self.place[m][k]
        room = self.room(name)
        starts = self.starts(room, (at[0] + dx, at[1] + dy))
        area = room.reach(starts, shut=self.shut(room, dx, dy)) if starts else set()
        return {(x - dx, y - dy) for _n, x, y in area}, area

    @staticmethod
    def shut(room, dx, dy):
        """The cells nobody walks through: a chest's, and a door's past the SNES map's edge."""
        out = {c for _n, o, p in room.of_type(CHEST) if p.get("collision") for c in RW.cells(o)}
        return out | {(x, y) for _n, o, _p in room.of_type(RW.GOTO_MAP) for x, y in RW.cells(o)
                      if not (0 <= x - dx < SIZE and 0 <= y - dy < SIZE)}

    def differences(self, m, k, at):
        """(cells only the SNES lets one walk to, cells only the room does) from a cell one comes in at, without what is so
        in the original's room."""
        mine, _area = self.area(m, k, at)
        inside = {c for c in mine if 0 <= c[0] < SIZE and 0 <= c[1] < SIZE}
        lv, old, name = self.world.levels(m), self.vanilla, self.place[m][k][1]
        want, short, over = snes_walk(lv, at), set(), set()
        missing = want - inside
        if old and any(r[1] == name for r in old.place.get(m, ())) and at in old.world.levels(m).states:
            short, over = old.differences(m, next(i for i, r in enumerate(old.place[m]) if r[1] == name), at)
            for c in sorted(over & set(lv.states) - want):      # (a way the remaster added: what lies behind it too)
                want |= snes_walk(lv, c) if c not in want else set()
        return missing - short, inside - want - over

    def real(self, m, k):
        """The cells one comes in at in the k-th room of map m; not where a scene only hides the party, in a wall of the
        remaster's own room."""
        _pid, name, dx, dy = self.place[m][k]
        grids = self.room(name).grids
        width, height, _d = next(iter(grids.values()), (0, 0, 0))
        old = self.vanilla.room(name) if self.vanilla and any(r[1] == name for r in self.vanilla.place.get(m, ())) else None
        for at in sorted(self.world.arrivals[m]):
            x, y = at[0] + dx, at[1] + dy
            if 0 <= x < width and 0 <= y < height and at in self.world.levels(m).states and not (
                    old and at in self.vanilla.world.arrivals[m] and not any(old.free(n, x, y) for n in old.grids)):
                yield at

    def walks(self, m):
        """The walks from every way in that a room of the map holds."""
        for k in range(len(self.place[m])):
            name = self.place[m][k][1]
            for at in self.real(m, k):
                short, over = self.differences(m, k, at)
                self.count["walks"] += 1
                if short:
                    self.say("short", f"map {m} {name} from {at}: {len(short)} cells not reached {sorted(short)[:8]}")
                if over:
                    self.say("over", f"map {m} {name} from {at}: {len(over)} cells the SNES bars {sorted(over)[:8]}")

    def ways(self, m, copy_for):
        sources = [s for mm, s in copy_for if mm == m] or [None]
        for source in sources:
            rows = self.place[m] if source is None else [self.place[m][copy_for[m, source]]]
            for pid, name, dx, dy in rows:
                room = self.room(name)
                doors = collections.defaultdict(list)
                for n, o, p in room.of_type(RW.GOTO_MAP):
                    for c in RW.cells(o):
                        doors[c].append((n, o, p))
                ins = [self.area(m, next(i for i, r in enumerate(self.place[m]) if r[1] == name), a)[1] for a in self.world.arrivals[m]] \
                    if m < FM.MAPS else []
                area = set().union(*ins) if ins else None
                walked = set().union(*(snes_walk(self.world.levels(m), a) for a in self.world.arrivals[m])) if ins else ()
                for way in self.world.ways(m, source):
                    at = way.at[0] + dx, way.at[1] + dy
                    near = [d for c in ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0)) for d in doors.get((at[0] + c[0], at[1] + c[1]), ())]
                    self.count["ways"] += 1
                    last = min(max(way.at[0], 0), SIZE - 1) + dx, min(max(way.at[1], 0), SIZE - 1) + dy
                    if not near and last != at and area is not None and not any((n, *last) in area for n in LEVEL.values()):
                        self.count["edges the room shuts"] += 1
                        continue
                    if not near:
                        self.say("no door", f"map {m} {name} {way.at} -> {way.to}")
                        continue
                    ends = [self.lands(p, way.to) for _n, _o, p in near]
                    if None not in ends:
                        self.say("wrong door", f"map {m} {name} {way.at} -> {way.to}: {ends[0]}")
                    elif area is not None and not any(RW.touches(area, n, o) for (n, o, _p), e in zip(near, ends) if e is None):
                        if way.at in walked:
                            self.say("shut door", f"map {m} {name} {way.at} -> {way.to}: not on a level one gets to")

    def lands(self, p, to):
        """None where a door lands as the way does, else what is wrong."""
        name = self.by_id.get(p.get("map_id"))
        rows = [r for r in self.place.get(to[0], ()) if r[0] == p.get("map_id")]
        if not name or not rows:
            return f"goes to PR map {p.get('map_id')}, not one of {[r[0] for r in self.place.get(to[0], ())]}"
        room = self.room(name)
        points = [(n, *RW.cells(o)[0]) for n, o, q in room.of_type(RW.POINT_IN) if q.get("object_id") == p.get("point_id")]
        if not points:
            return f"PR map {p.get('map_id')} has no point {p.get('point_id')}"
        n, x, y = points[0]
        _pid, _n, dx, dy = rows[0]
        if to[0] < FM.MAPS and max(abs(x - dx - to[1]), abs(y - dy - to[2])) > 2:
            return f"lands on {(x - dx, y - dy)}"
        kept = self.vanilla and any(r[1] == name for r in self.vanilla.place.get(to[0], ())) and \
            any((k, *RW.cells(o)[0]) == points[0] for k, o, _q in self.vanilla.room(name).of_type(RW.POINT_IN))
        if room.grids and not kept and not room.free(n, x, y) and to[0] < FM.MAPS and (to[1], to[2]) in self.world.levels(to[0]).states:
            return f"lands in a wall {(x - dx, y - dy)} on level {n}"
        return None

    def run(self, maps, copy_for):
        for m in maps:
            self.walks(m)
        for m in list(maps):
            self.ways(m, copy_for)
        return self


def of_port(data, van, name, maps=None):
    """The Check of a port whose stage has run: its rooms.json (ff4_map_port.MapPort.report)."""
    shelf = os.path.join(E.PR_ROOT, "build", "rooms", name)
    with open(os.path.join(shelf, "rooms.json"), encoding="utf-8") as f:
        report = json.load(f)
    place = {int(m): [tuple(r) for r in row["rooms"]] for m, row in report["maps"].items()}
    copy_for = {(int(m), source): k for m, row in report["maps"].items() for source, k in row["copies"]}
    folder = lambda n: os.path.join(shelf, n) if os.path.isdir(os.path.join(shelf, n)) else E.room_dir(n)  # noqa: E731
    old = Check(FW.World(van), {m: [r[:4] for r in rows] for m, rows in E.alignment().items()}, E.room_dir)
    check = Check(FW.World(data, van), place, folder, old)
    return check.run(sorted(m for m in place if m < FM.MAPS and (not maps or m in maps)), copy_for)


def main(argv=None):
    args = argv or sys.argv[1:]
    with open(F4.vanilla_rom_path(), "rb") as f:
        van = f.read()
    with open(args[0], "rb") as f:
        data = f.read()
    check = of_port(data, van, args[1], {int(a) for a in args[2:]})
    print("\n".join(check.lines))
    print(dict(check.count))
    return bool(check.lines)


if __name__ == "__main__":
    sys.exit(main())
