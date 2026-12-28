"""Which rooms of an FF IV ROM the party can come to, and where every way out of them leads (kit; for ff4_map_port.py).

    .venv/Scripts/python tools/ff4_ways.py MOD.sfc [map ...]       # the ways out of each map

A step takes the party out of a room in three ways (field/trigger.asm CheckTriggerSub):
  - a tile whose second byte has 80 looks for a trigger on its cell: an exit names the map, the cell and the way to face;
  - a tile with 10, and a step past the map's edge where that isn't barred (property 4, bit 7), goes back to where the party
    came from: the map stack's last entry, the cell of the trigger that led here. The remaster has a plain door there, with
    one place it leads to: the way in whose landing is nearest by foot (`Way.back`). A room several places lead into at the
    same spot (a shared inn) is one copy of itself for each (`copies`).
"""
import collections
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff4_events as E  # noqa: E402
import ff4_maps as FM  # noqa: E402
import ff4_rooms as FR  # noqa: E402

SIZE = FR.SIZE
TRIGGER, BACK, SAVE = 0x80, 0x10, 0x08      # a tile's second byte: look for a trigger, go back; its first: a save point
UP, RIGHT, DOWN, LEFT = range(4)
STEPS = {UP: (0, -1), RIGHT: (1, 0), DOWN: (0, 1), LEFT: (-1, 0)}

# at: the cell one steps on (past the edge for an edge way); to: (map, x, y, facing) one lands on; back: it leads back to
# the way in `source` ((map, x, y), None for a plain exit)
Way = collections.namedtuple("Way", "at to source")


class World:
    """The maps of a ROM with the ways between them. vanilla: the game's own ROM, for a mod's."""

    def __init__(self, data, vanilla=None):
        self.rom = E.Rom(data, vanilla)
        self.maps = FM.Maps(data, vanilla)
        self.triggers = self.rom.map_triggers()
        self._tiles, self._levels, self._landings, self._by_event = {}, {}, {}, set()
        self.facings = self._facings()
        self.sources = collections.defaultdict(dict)        # {map: {(map, x, y) of a way in: where it lands (x, y, facing)}}
        self.arrivals = collections.defaultdict(set)        # {map: {(x, y)}} every way in, the events' too
        self.reached = self._reach()
        self.floor = {m: self._floor(m) for m in self.reached if m < FM.MAPS}

    def tiles(self, m):
        """The two property bytes of map m's cells, rows."""
        if m not in self._tiles:
            ts, bg1, _bg2, _p = self.maps.map(m)
            props = self.maps.tile_props(ts)
            self._tiles[m] = [[props[v & 0x7F] for v in row] for row in bg1]
        return self._tiles[m]

    def levels(self, m):
        if m not in self._levels:
            self._levels[m] = FR.Levels([[p[0] for p in row] for row in self.tiles(m)])
        return self._levels[m]

    def bounded(self, m):
        """Whether nobody walks off map m's edge."""
        return bool(self.maps.props(m)[4] & 0x80)

    def exits(self, m):
        """[(x, y, map, x, y, facing)]: the triggers that lead elsewhere, on cells that look for one."""
        out, seen = [], set()
        for x, y, kind, a, b, c in self.triggers.get(m, ()):
            live = m >= FM.MAPS or x < SIZE and y < SIZE and self.tiles(m)[y][x][1] & TRIGGER
            if live and kind == "exit" and (x, y) not in seen:
                out.append((x, y, a, b, c, DOWN if E.is_world(a) else self.facings[m, x, y]))
            seen.add((x, y))            # (the game takes a cell's first trigger)
        return out

    def _facings(self):
        """{(map, x, y): the way one faces after the exit there}: the top bits of the x it leads to."""
        records = [(base + k, span) for asset, base in (("mapTriggers1", 0), ("mapTriggers2", E.MAP_BANK))
                   for k, span in enumerate(self.rom.records(asset))]
        records += [(E.WORLD_MAP + w, span) for w, span in enumerate(self.rom.world_records())]
        return {(m, self.rom.data[j], self.rom.data[j + 1]): self.rom.data[j + 3] >> 6
                for m, (s, e) in records for j in reversed(range(s, e - 4, 5))}

    def landings(self, e):
        if e not in self._landings:
            self._landings[e] = E.FE.landings(self.rom, e) if 0 < e < len(self.rom.events) else []
        return self._landings[e]

    def event_ways(self, m):
        """[((x, y), (map, x, y))]: where the events of map m take the party first, from the cell of what starts them."""
        out, lists = [], self.rom.triggers_scripts()
        scripts = self.rom.npc_scripts()
        runs = [((x, y), lists[a][0]) for x, y, kind, a, _b, _c in self.triggers.get(m, ()) if kind == "event" and a < len(lists)]
        runs += [((x, min(y + 1, SIZE - 1)), scripts[sc][0]) for _slot, sc, x, y in self.rom.npcs().get(m, ()) if sc < len(scripts)]
        for at, cases in runs:
            out += [(at, self.landings(e)) for _conds, e in cases if e and self.landings(e)]
        return out

    def _reach(self):
        """The maps the party can come to: from the worlds and every event's warps over every exit. What the
        story keeps shut is not looked at, so it is the most there can be."""
        todo, seen, late = [w for w in range(E.WORLD_MAP, E.WORLD_MAP + 3)], set(), []
        for e in range(1, len(self.rom.events)):        # (the new game's, and those the engine or other events start)
            for m, x, y in self.landings(e):
                self.arrivals[m].add((x, y))
                todo.append(m)
        while todo:
            m = todo.pop()
            if m in seen:
                continue
            seen.add(m)
            for x, y, to, b, c, face in self.exits(m):
                self.sources[to][m, x, y] = b, c, face
                self.arrivals[to].add((b, c))
                todo.append(to)
            late += [(m, *at, lands) for at, lands in self.event_ways(m)]
        for m, x, y, lands in late:             # a room only events lead into: the way back is to what started them
            to, b, c = lands[0]
            if to != m and all(src in self._by_event for src in self.sources[to]):
                self.sources[to][m, x, y] = b, c, UP
                self._by_event.add((m, x, y))
        return seen

    def _floor(self, m, starts=None):
        """The walkable cells of map m one gets to from where one comes in (or from `starts`), whatever the levels."""
        lv = self.levels(m)
        todo = collections.deque(sorted(c for c in (self.arrivals[m] if starts is None else starts) if c in lv.states))
        out = set(todo)
        while todo:
            for to in lv.beside(*todo.popleft()):
                if to in lv.states and to not in out:
                    out.add(to)
                    todo.append(to)
        return out

    def walks(self, m, start):
        """{cell: steps on foot from start} (the levels left out)."""
        lv, out, todo = self.levels(m), {start: 0}, collections.deque([start])
        while todo:
            at = todo.popleft()
            for to in lv.beside(*at):
                if to in lv.states and to not in out:
                    out[to] = out[at] + 1
                    todo.append(to)
        return out

    def backs(self, m):
        """[(the cell stepped on, the last cell of the map before it)]: the ways that lead back where one came from."""
        if m not in self.floor:         # a world has no edge
            return []
        out, tiles = [], self.tiles(m)
        for x, y in sorted(self.floor[m]):
            if tiles[y][x][1] & (TRIGGER | BACK) == BACK and not tiles[y][x][0] & SAVE:
                out.append(((x, y), (x, y)))
            if not self.bounded(m):
                out += [((x + dx, y + dy), (x, y)) for dx, dy in STEPS.values() if not (0 <= x + dx < SIZE and 0 <= y + dy < SIZE)]
        return out

    def ways(self, m, source=None):
        """[Way]: every way out of map m. source: a map the ways back lead to, where several share a landing (`copies`)."""
        out = [Way((x, y), (a, b, c, face), None) for x, y, a, b, c, face in self.exits(m)]
        mine = {s: at for s, at in self.sources[m].items() if source is None or s[0] == source or len(
            {t[0] for t, o in self.sources[m].items() if o[:2] == at[:2]}) == 1}
        near = {at: self.walks(m, at) for at in {v[:2] for v in mine.values()} if at in self.levels(m).states}
        for at, last in self.backs(m):
            found = sorted((near.get(land[:2], {}).get(last, 999), abs(land[0] - last[0]) + abs(land[1] - last[1]), s)
                           for s, land in mine.items())
            if found:
                s = found[0][2]
                face = DOWN if E.is_world(s[0]) else (mine[s][2] + 2) & 3
                out.append(Way(at, (*s, face), s))
        return out

    def copies(self, m):
        """[source map]: the maps that lead into map m at one spot, for a room that goes back to each. [None]: one room does."""
        spots = collections.defaultdict(set)
        for s, land in self.sources[m].items():
            if s[0] != m and s not in self._by_event:
                spots[land[:2]].add(s[0])
        return sorted(max(spots.values(), key=len)) if self.backs(m) and spots and max(map(len, spots.values())) > 1 else [None]


def main(argv=None):
    import ff4snes as F4
    args = argv or sys.argv[1:]
    van = open(F4.vanilla_rom_path(), "rb").read()
    w = World(van if args[0] == "vanilla" else open(args[0], "rb").read(), van)
    print(len(w.reached), "maps reached")
    for m in [int(a) for a in args[1:]] or sorted(m for m in w.reached if m < FM.MAPS):
        ways, backs = w.ways(m), w.backs(m)
        lost = len({at for at, _ in backs} - {way.at for way in ways})
        if args[1:] or lost or w.copies(m) != [None]:
            print(m, "in from", dict(list(w.sources[m].items())[:6]), "copies", w.copies(m), "without a way back", lost)
        if args[1:]:
            for way in ways:
                print("   ", way)


if __name__ == "__main__":
    main()
