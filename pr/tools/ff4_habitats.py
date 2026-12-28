"""Where a mod's monsters live, for the remaster's bestiary: a point a stretch of land and a point a place on the picture of
the world they are met in (habitat_point_group: a monster's points on one world; habitat_point: 16 to a cell of the PR's map,
which the picture is as wide as: gps.csv).

Met on the world: the 32 x 32 squares whose battle group has the monster. The remaster's own points tell in which of them a
party can walk at all, and where in one a point goes. Met in a place (random battles, monster boxes, the events of its
rooms): the point the remaster has for the place, else the way in from the world.
"""
from collections import Counter, defaultdict

import numpy as np

import ff4_events as EV
import ff4_worlds as WD

CELL = 16
SQUARES = ((1, 8, 0, 64), (2, 4, 64, 80), (3, 1, 80, 81))      # world, squares a row, first and last of the ROM's 81
SIDE = 32                                                      # cells across a square
MOST = 9                                                       # points on one picture, the remaster's own most
NEW_LAND = SIDE * SIDE // 8                                    # cells a square's land is new by before it gets a point of ours


class Lands:
    """Where the cells of the SNES's worlds are on the remaster's pictures. shifts: {world: (dx, dy)}; wide: {world: (cells
    across its picture, cells across the SNES's world)}."""

    def __init__(self, shifts, wide):
        self.shifts, self.wide = shifts, wide

    @classmethod
    def of(cls, port):
        place = getattr(getattr(port, "map_port", None), "place", None) or EV.alignment()
        across = {int(r["map_id"]): int(r["width"]) for r in port.mm.table("gps").rows.values()}
        wide = {w: across[w] for w in (1, 2, 3)}
        return cls({w: tuple(place[EV.WORLD_MAP + w - 1][0][2:4]) for w in wide},
                   {w: (n, 128 if n == 144 else n) for w, n in wide.items()})       # (vanilla's underground ends at 128)

    def point(self, w, x, y):
        """A cell's point. (The party's cell runs on past a smaller world's edge, to 255.)"""
        (dx, dy), (across, real) = self.shifts[w], self.wide[w]
        return tuple((c % real + d) % across * CELL + CELL // 2 for c, d in ((x, dx), (y, dy)))

    def cell(self, w, point):
        (dx, dy), (_, real) = self.shifts[w], self.wide[w]
        return tuple((c // CELL - d) % real for c, d in zip(point, (dx, dy)))

    @staticmethod
    def square(w, x, y):
        """The battle square of a cell (its number in the world), as field/rand_battle.asm has it."""
        _, n, first, last = SQUARES[w - 1]
        return min((y // SIDE) * n + x // SIDE, last - first - 1) if n > 1 else 0


def own_points(gd, lands):
    """The remaster's points: ({(world, area): (x, y)}, {(world, square): [(x, y)]})."""
    points, places, land = gd.table("habitat_point").rows, {}, defaultdict(set)
    for g in gd.table("habitat_point_group").rows.values():
        w = int(g["asset_group_id"])
        for i in range(int(g["base_id"]), int(g["base_id"]) + int(g["point_max"])):
            p = points.get(i)
            if p is None:
                continue
            at = int(p["pos_x"]), int(p["pos_y"])
            if int(p["area_id"]):
                places[w, int(p["area_id"])] = at
            else:
                land[w, lands.square(w, *lands.cell(w, at))].add(at)
    return places, {k: sorted(v) for k, v in land.items()}


def middle(points):
    """The point nearest to the middle of them all."""
    x, y = (sum(p[k] for p in points) / len(points) for k in (0, 1))
    return min(points, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2)


def event_battles(rom):
    """{map: battles} its events fight: an event's battle is where the party stands then, after the event's last warp."""
    out = defaultdict(set)
    for m, events in EV.map_events(rom).items():
        for e in events:
            if not 0 < e < len(rom.events):
                continue
            here = m
            for pos, op, n in EV.walk(rom.code, rom.events[e], rom.dl):
                if at := EV.warp_at(rom.code, pos, op, n):
                    here = at[0]
                elif op == 0xEC and n == 2:
                    out[here].add(rom.code[pos + 1] + 256 * (here in rom.second_bank()))
    return out


def new_land(world, w, lands, land):
    """More of `land`: a point on each stretch of land the mod built where the remaster has none. world: ff4_worlds.World."""
    fights = np.array([a & WD.WALKS and b & WD.BATTLES for a, b in world.now], bool)[world.mod]
    fresh = fights & (world.mod != world.van)
    taken = {tuple(c // SIDE for c in lands.cell(w, p)) for (at, _), ps in land.items() if at == w for p in ps}
    for y0 in range(0, world.size, SIDE):
        for x0 in range(0, world.size, SIDE):
            here = fights[y0:y0 + SIDE, x0:x0 + SIDE]
            if (x0 // SIDE, y0 // SIDE) in taken or fresh[y0:y0 + SIDE, x0:x0 + SIDE].sum() < NEW_LAND:
                continue
            ys, xs = np.nonzero(here)
            k = int(np.argmin((ys - ys.mean()) ** 2 + (xs - xs.mean()) ** 2))
            x, y = x0 + int(xs[k]), y0 + int(ys[k])
            land.setdefault((w, lands.square(w, x, y)), []).append(lands.point(w, x, y))


def ways_in(rom, area_of, lands):
    """{area: (world, x, y)}: where the worlds' ways into a place are, or into the place one goes through to reach it."""
    doors, links = defaultdict(list), defaultdict(Counter)
    for m, rows in rom.map_triggers().items():
        for x, y, kind, to, *_ in rows:
            if kind != "exit" or EV.is_world(to):
                continue
            if EV.is_world(m):
                w = m - EV.WORLD_MAP + 1
                doors[area_of(to)].append((w, *lands.point(w, x, y)))
            else:
                a, b = area_of(m), area_of(to)
                if a != b:
                    links[a][b] += 1
                    links[b][a] += 1
    out = {}
    for a, ds in doors.items():
        world = Counter(d[0] for d in ds).most_common(1)[0][0]
        out[a] = (world, *middle([d[1:] for d in ds if d[0] == world]))
    ring = list(out)
    while ring:                                                 # the places behind a place, nearest first
        nxt = []
        for a in ring:
            for b, _ in links[a].most_common():
                if b not in out and b is not None:
                    out[b] = out[a]
                    nxt.append(b)
        ring = nxt
    return out


def habitats(port, slots):
    """{slot: {world: [(area, x, y)]}}; area 0: out on the world."""
    rom = EV.Rom(port.mod.data, port.van.data)
    lands = Lands.of(port)
    places, land = own_points(port.gd, lands)
    for world in port.map_port.worlds.worlds if getattr(port, "map_port", None) else ():
        new_land(world, world.n + 1, lands, land)
    known = {}

    def area_of(m):
        if m not in known:
            known[m] = port.map_names(m).get("area_id") if 0 <= m < len(port.places.mod) else None
        return known[m]
    ways = ways_in(rom, area_of, lands)
    at = {}
    for (w, a), p in places.items():
        if a not in at or w == ways.get(a, (0,))[0]:
            at[a] = (w, *p)
    named = {port.places.area_name(a): p for a, p in sorted(at.items(), reverse=True)}      # (two halves of a place share a point)
    battles = {i: {m["slot"] for m in port.members(f)} for i, f in enumerate(port.mod.formations())}
    met = defaultdict(set)                                      # slot -> maps, or (world, square)
    groups, where = port.mod.battle_groups()["world"], port.mod.world_squares()
    for w, n, first, last in SQUARES:
        for k in range(first, last):
            if (w, k - first) in land:
                for j in range(1, 9):
                    for s in battles[groups[where[k]][f"battle{j}"] + 256 * (w > 1)]:
                        met[s].add((w, k - first))
    rooms = {b: set(ms) for b, ms in port.battle_maps().items()}
    for (m, _), c in port.mod.chests().items():
        if "battle" in c:
            rooms.setdefault(c["battle"], set()).add(m)
    for m, bs in event_battles(rom).items():
        for b in bs:
            rooms.setdefault(b, set()).add(m)
    for b, ms in rooms.items():
        for s in battles.get(b, ()):
            met[s] |= ms
    out = {}
    for s in slots:
        got = defaultdict(set)
        for x in met[s]:
            if isinstance(x, tuple):
                got[x[0]].add((0, *middle(land[x])))
            elif (a := area_of(x)) is not None and not EV.is_world(x) and (p := at.get(a) or named.get(port.places.area_name(a)) or ways.get(a)):
                got[p[0]].add((a, *p[1:]))
        out[s] = {w: thinned(ps) for w, ps in sorted(got.items())}
    return out


def thinned(points):
    """MOST of them at most: every place, and the points on the world that lie furthest apart."""
    points = sorted(points)
    keep = [p for p in points if p[0]][:MOST]
    rest = [p for p in points if not p[0]]
    while rest and len(keep) < MOST:
        far = max(rest, key=lambda p: min(((p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2 for q in keep), default=0))
        keep.append(far)
        rest.remove(far)
    return sorted(keep)
