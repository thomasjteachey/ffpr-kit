"""SNES maps with no aligned PR room, given the rooms of their twins (any SNES-era Pixel Remaster).

The SNES games keep one place in several maps (before and after a story event, a town by day and by night): the same
layout and tiles under another map number, with other NPCs and triggers. The PR keeps such a place as one room with
story layouts, so the tile alignment (tools/snes_tile_register.py) ties the room to one of the maps and leaves its twins
with none. A twin gets the rooms of the aligned maps that share its layout key (a game's front end reads it from its
map properties: layouts and tileset first, then the first layout alone), at the same offset, as copies (not aligned:
the event VM's router tells the twins in a room apart by the exits the party came through and the objects on the
field). When the twins' rooms are in more than one PR place (a layout the game reuses, such as a house interior), the
place a neighbouring map (one an exit leads to or from) is aligned to decides; with none, the map gets no room.
"""
import collections


def place(name):
    """A PR room's place: Map_20010_1 -> Map_20010."""
    return name.rsplit("_", 1)[0]


def extend(alignment, keys, exits):
    """alignment: {SNES map: [(PR id, PR room, dx, dy, aligned)]}; keys: {SNES map: [layout keys, surest first]};
    exits: [(SNES map, SNES map)] (either way). Returns ({SNES map: rows} for the twins, {SNES map: why} for the maps
    left out)."""
    by = collections.defaultdict(list)
    for m, rows in alignment.items():
        if rows:
            for k in keys.get(m, ()):
                by[k].append(m)
    near = collections.defaultdict(set)
    for a, b in exits:
        if a != b:
            near[a].add(b)
            near[b].add(a)
    out, left = {}, {}
    for m, ks in sorted(keys.items()):
        if alignment.get(m):
            continue
        twins = next((by[k] for k in ks if by.get(k)), [])
        rows = [r for t in sorted(twins) for r in alignment[t]]
        if not rows:
            left[m] = "no twin"
            continue
        places = {place(r[1]) for r in rows}
        if len(places) > 1:
            around = {place(r[1]) for n in near[m] for r in alignment.get(n, ())}
            rows = [r for r in rows if place(r[1]) in around]
            if len({place(r[1]) for r in rows}) != 1:
                left[m] = f"twins in {len(places)} places"
                continue
        seen = set()
        out[m] = [(pid, name, dx, dy, False) for pid, name, dx, dy, _a in rows
                  if (pid, name) not in seen and not seen.add((pid, name))]
    return out, left



NEAR = ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0))     # a PR door stands on its SNES exit's cell, or beside it
OFF = 3               # cells: how far from the SNES landing cell the PR puts the arrival point of the same door
KNOWN, DOOR = 20, 3   # evidence for a room's offset: the tiles' own, or a twin's; a door on an exit's cell
SURE = 2 * DOOR       # what a pair the walk finds needs: a known offset, or two doors that fit
ROUNDS = 8            # the walk goes again while it learns something, so often at most


class Settle:
    """Which rooms a map has, told by where the doors go (settle)."""

    def __init__(self, alignment, keys, ways, doors, inside, start, fixed=()):
        self.al, self.keys, self.doors, self.inside = alignment, keys, doors, inside
        self.ids = {r[1]: r[0] for rows in alignment.values() for r in rows}
        self.anchors = set(start)
        self.fixed = set(fixed) | self.anchors
        self.had = {m: {tuple(r[1:4]) for r in rows} for m, rows in alignment.items()}
        self.measured = {m: {tuple(r[1:4]) for r in rows if r[4]} for m, rows in alignment.items()}   # by their tiles
        self.out, self.into = collections.defaultdict(set), collections.defaultdict(set)
        for a, x, y, b, bx, by in ways:
            self.out[a].add((x, y, b, bx, by))
            self.into[b].add((x, y, a, bx, by))
        self.drawn = collections.defaultdict(set)      # {layout key: {(room, dx, dy)}}: the rooms cut from a layout
        for m, rooms in self.had.items():
            if m not in self.fixed:
                for k in keys.get(m, ()):
                    self.drawn[k] |= rooms

    def holds(self, room, x, y):
        return self.inside(room[0], x + room[1], y + room[2])

    def door(self, room, x, y):
        """{(PR room, its cell)} a door on an SNES cell of a room leads to, or empty."""
        d = self.doors(room[0])
        return next((d[c] for q in NEAR if (c := (x + room[1] + q[0], y + room[2] + q[1])) in d), ())

    def cells(self, m, room):
        """The cells of map m its exits and landings use that the room draws."""
        return {(x, y) for x, y, *_ in self.out[m] if self.holds(room, x, y)} | \
               {(x, y) for *_, x, y in self.into[m] if self.holds(room, x, y)}

    def place_at(self, m, room, land, cell, got):
        """A PR room as a room of map m whose SNES cell `land` is its cell `cell`: ((room, dx, dy), evidence). A door
        that leads to a room already met (got) for the map its exit leads to counts twice."""
        known = self.had.get(m, set()).union(*(self.drawn.get(k, ()) for k in self.keys.get(m, ())))
        d, best = self.doors(room), None
        for ax in range(-OFF, OFF + 1):
            for ay in range(-OFF, OFF + 1):
                at = room, cell[0] - land[0] + ax, cell[1] - land[1] + ay
                n = KNOWN * (at in known) + DOOR * sum(
                    1 + bool({t for t, _c in to} & {r[0] for r in got.get(b, ())})
                    for x, y, b, *_ in self.out[m] if (to := d.get((x + at[1], y + at[2]))))
                rank = n, -abs(ax) - abs(ay)
                if best is None or rank > best[0]:
                    best = rank, at
        return best[1], best[0][0]

    def walk(self, start):
        """{map: {(room, dx, dy)}} the party meets from these rooms on: an SNES exit and the PR's door on its cell are
        one way, so the room behind the door stands for the map behind the exit."""
        got = {m: set(rooms) for m, rooms in start.items()}
        todo = [(m, room) for m, rooms in sorted(got.items()) for room in sorted(rooms)]
        while todo:
            m, room = todo.pop(0)
            for x, y, b, bx, by in sorted(self.out[m]):
                if b in self.anchors or not self.holds(room, x, y):
                    continue
                for to, cell in sorted(self.door(room, x, y), key=str):
                    if to not in self.ids or cell is None or any(r[0] == to and self.holds(r, bx, by)
                                                                 for r in got.get(b, ())):
                        continue
                    at, sure = self.place_at(b, to, (bx, by), cell, got)
                    was = {r for r in got.get(b, ()) if r[0] == to}      # at another place on the map
                    if sure >= SURE and not was & self.measured.get(b, set()):
                        got[b] = got.get(b, set()) - was | {at}
                        todo.append((b, at))
        return got

    def score(self, m, room, now):
        """How well a room fits a map whose cells it draws: doors that lead where the SNES's do, less those that lead
        elsewhere; the agreeing ones alone; whether it is in the place of the rooms around the map."""
        good = bad = 0
        for x, y, b, _bx, _by in self.out[m]:
            to = {t for t, _c in self.door(room, x, y)} if self.holds(room, x, y) and now.get(b) else ()
            if to:
                ok = bool(to & {r[0] for r in now[b]})
                good, bad = good + ok, bad + (not ok)
        for ax, ay, a, x, y in self.into[m]:
            seen = [any(t == room[0] for t, _c in self.door(r, ax, ay)) for r in now.get(a, ())
                    if self.holds(r, ax, ay) and self.door(r, ax, ay)] if self.holds(room, x, y) else ()
            if seen:
                good, bad = good + any(seen), bad + (not any(seen))
        around = {place(r[0]) for n in {b for _x, _y, b, *_ in self.out[m]} | {a for _x, _y, a, *_ in self.into[m]}
                  if n != m for r in now.get(n, ())}
        return good - bad, good, place(room[0]) in around

    def undrawn(self, m, rooms):
        """The cells map m's exits and landings use that none of these rooms draws."""
        cells = {(x, y) for x, y, *_ in self.out[m]} | {(x, y) for *_, x, y in self.into[m]}
        return {c for c in cells if not any(self.holds(r, *c) for r in rooms)}

    def pool(self, m, cells, rooms):
        """The rooms cut from map m's layout (its surest key that has any) that draw some of these cells and aren't
        among its rooms."""
        names = {r[0] for r in rooms}
        got = ({r for r in self.drawn.get(k, ()) if r[0] not in names and self.cells(m, r) & cells}
               for k in self.keys[m])
        return next((p for p in got if p), set())

    def run(self):
        now = {m: set(rooms) for m, rooms in self.had.items()}
        sure = self.walk({m: now[m] for m in self.anchors})
        claimed = collections.defaultdict(set)
        for m, rooms in sure.items():
            for r in rooms:
                claimed[r[0]].add(m)
        for m, rooms in sure.items():
            if m in self.fixed:
                continue
            # a room the walk gives to other maps only, on cells that a room of this map's own draws
            mine = set().union(*(self.cells(m, r) for r in rooms))
            lost = {r for r in now.get(m, ()) if r not in rooms and claimed.get(r[0]) and m not in claimed[r[0]]
                    and self.cells(m, r) & mine}
            now[m] = {r for r in now.get(m, set()) - lost if r[0] not in {q[0] for q in rooms}} | rooms
        for m, rooms in self.walk(now).items():
            if m not in self.fixed:
                now[m] = rooms
        # cells no room of the map draws yet: the room of its layout whose doors fit best, as far as the maps around it
        # have rooms or could have them (two maps without a room can show each other's)
        for _ in range(ROUNDS):
            open_ = {m: self.undrawn(m, now.get(m, ())) for m in self.keys if m not in self.fixed}
            pools = {m: self.pool(m, cells, now.get(m, ())) for m, cells in open_.items() if cells}
            could = {**now, **{m: now.get(m, set()) | pool for m, pool in pools.items()}}
            more = {}
            for m, pool in pools.items():
                marks = {r: self.score(m, r, could) for r in pool}
                fit = {r for r, s in marks.items() if s[0] >= 0 and (s[1] or s[2]) and
                       all(s >= t for q, t in marks.items() if self.cells(m, q) & self.cells(m, r) & open_[m])}
                if fit:
                    more[m] = now.get(m, set()) | fit
            if not more:
                break
            now.update(more)
        out = {}
        for m, rooms in now.items():
            rows = [r for r in self.al.get(m, ()) if tuple(r[1:4]) in rooms or m in self.fixed]
            at = {tuple(r[1:4]) for r in rows}
            rows += [(self.ids[r[0]], *r, False) for r in sorted(rooms) if r not in at and m not in self.fixed]
            if rows:
                out[m] = rows
        return out


def settle(alignment, keys, ways, doors, inside, start, fixed=()):
    """Which rooms a map has, told by where the doors go. One layout holds several rooms, each SNES map uses some of
    them, and the PR often drew the same cells more than once (a room per story copy, or per place the layout is used
    in), so tiles alone give a room to the wrong one of the maps that share it. The SNES exits and the PR's doors on
    their cells are walked side by side from the world maps:
      - the room behind a door stands for the map behind the exit; one of its rooms the walk gives to other maps only,
        on the same cells, goes;
      - a room the walk never meets stays (its way in is an event's), and the walk goes on from it;
      - for a map's cells that no room draws yet: the room cut from its layout whose doors fit best.
    alignment: {SNES map: [(PR id, PR room, dx, dy, aligned)]} with the twins' rooms (extend); keys: as extend's; ways: [(SNES map, x, y, SNES map, x, y)],
    the game's exits (and events' warps): from a cell, to a cell; doors(PR room) -> {(x, y): {(PR room, its cell)}};
    inside(PR room, x, y): whether the PR cell is in the room; start: the maps the walk starts from (the
    world maps), and fixed: more maps whose rows stay as they are. Returns {SNES map: rows}: a row the map had keeps its place and its flag, a new one is a copy."""
    return Settle(alignment, keys, ways, doors, inside, start, fixed).run()
