"""Rooms an FF IV mod drew that the remaster never had, drawn with the remaster's own tiles (kit; the FF IV side of
snes_rooms.Model, which chooses the tiles).

    .venv/Scripts/python tools/ff4_rooms.py MOD.sfc OUT [map ...]     # each room: the SNES's picture and the PR's (dev PC)
    .venv/Scripts/python tools/ff4_rooms.py eval [map ...]            # vanilla's rooms held out and drawn again

FF IV has 16 tilesets (128 tiles, both layers from the same one) and a palette per map. What the remaster drew for an
SNES cell is learned from every vanilla room the tile alignment ties to one of its rooms: by tile numbers with the same
tileset and palette, then the same tileset, and by the cell's SNES picture in any room.

The second layer of a map (property 9) can be
  - part of the room: it scrolls along with the first. A cell is both tiles;
  - scenery far behind that scrolls slower (a forest under a mountain path). The remaster has those as pictures behind
    the tiles (FarBGLayer): a room whose scenery it has takes that picture, with its settings, from the room it is in (`far`);
  - a veil over the room (mist, water over everything: one tile in front, mixed half and half): no part of the cells, but of
    the room's colors;
  - one tile all over that moves (lava, a moat): cells like any other. Water is a layer of masks in the remaster that a
    shader draws by, in the colors its map gives it (WaterGroup: `water`).

Who walks where: the remaster draws a walker between two of its tile layers, on BottomCollision over BottomLayer, on
GroundCollision over GroundLayer too. What is learned from a room of the first kind is put as the second kind has it
(`raised`), and a built room is one of the second kind, with BottomCollision for the SNES's lower level where a room has
two (`Levels`): a bridge is then over who walks under it.
"""
import argparse
import collections
import functools
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff4_events as E  # noqa: E402
import ff4_maps as FM  # noqa: E402
import ff4snes as F4  # noqa: E402

SIZE = 32
WALL = 0                # tile properties' first byte: no level lets the party on it
DECK = 0                # the tileset of the airships' decks
# vanilla's airship at a dock and over the underground: `alignment` has their rooms with a map of the deck alone
DECKS = {195: (("Map_30171_11", -2, -3), ("Map_20011_22", 0, -3), ("Map_20300", -2, -3)), 198: (("Map_20310", -7, -3),)}
SAVE, DAMAGE = 0x08, 0x01       # its bit for a save point; the second byte's for a floor that hurts
FITS = .85              # a loosely aligned room teaches if this much of it is walkable where the map is
REPEATS = .7            # and one nobody walks in if more of what the SNES repeats is the same (one cell off: under .7)
HOT = 1.5               # water this much redder than blue is lava
NEW, WET = 0x80, 0x100  # Rooms' tile numbers: a tile vanilla's tileset doesn't have; water of the second layer that shows
PALETTES, PALETTES_LEN = 0x0A5E00, 33 * 128     # the maps' palettes (0x14DE00 in the SNES's addresses, 128 bytes each)
OUT = 0x400             # the fill tile the SNES shows past the map's edge, PAD cells of which a built room goes on with
PAD = 10


class Look:
    """What a map's cells look like on the SNES (snes_rooms.Look's side for FF IV). tile(n): a tile's (under, over the
    sprites) pixels; veil: the pixels of a tile that lies over all of it, mixed half and half."""

    def __init__(self, tile, veil=None):
        self.tile, self.veil = tile, veil
        self._cells, self._signatures, self._keys = {}, {}, {}

    def pixels(self, a, b):
        """The cell with its clear pixels: rows of RGBA."""
        import numpy as np
        if (a, b) not in self._cells:
            (low, high), (back, front) = self.tile(a), self.tile(b) if b is not None else (None, None)
            px = np.zeros((16, 16, 4), np.uint8)
            for part in (back, low, front, high):       # (the second layer's over tiles lie before the first's under ones)
                if part is not None:
                    px = np.where(part[..., 3:] > 0, part, px)
            if self.veil is not None:
                mixed = np.where(px[..., 3:] > 0, (px.astype(int) + self.veil) // 2, self.veil)
                px = np.where(self.veil[..., 3:] > 0, mixed, px).astype(np.uint8)
            self._cells[a, b] = px
        return self._cells[a, b]

    def cell(self, a, b):
        import numpy as np
        px = self.pixels(a, b)
        return np.where(px[..., 3:] > 0, px[..., :3], 0).astype(np.uint8)

    def clear(self, a, b):
        """Whether a cell shows nothing at all."""
        return not self.pixels(a, b)[..., 3].any()

    def opened(self, a):
        """The 4x4 blocks (0-15) the first layer's tile leaves clear."""
        clear = (self.pixels(a, None)[..., 3] == 0).reshape(4, 4, 4, 4).mean((1, 3)).ravel()
        return frozenset(i for i in range(16) if clear[i] > .5)

    def key(self, a, b):
        if (a, b) not in self._keys:
            self._keys[a, b] = hashlib.blake2b(self.cell(a, b).tobytes(), digest_size=8).digest()
        return self._keys[a, b]

    def signature(self, a, b):
        if (a, b) not in self._signatures:
            blocks = self.cell(a, b).reshape(4, 4, 4, 4, 3).astype(int).sum((1, 3)) // 16
            self._signatures[a, b] = tuple(int(v) for v in blocks.ravel())
        return self._signatures[a, b]


def redrawn(mine, vans, dark=48):
    """Whether a mod's tile is vanilla's, or vanilla's with something else in its darkness: a pattern in the rock around a
    room. (Both: rows of RGBA.)"""
    import numpy as np
    other = np.abs(mine[..., :3].astype(int) - vans[..., :3]).max(-1) > 8
    other |= (mine[..., 3] > 0) != (vans[..., 3] > 0)
    return not other.any() or bool(vans[..., 3].any() and (vans[..., :3].max(-1)[other] <= dark).all())


def raised(stack):
    """A stack of a room one walks on BottomCollision in, for one walked on GroundCollision: what is over the walker's head
    a layer higher."""
    b, w, g, u, c = stack
    return (b, w, 0, g, u or c) if g else stack


def lowered(stack):
    """A stack for who walks on BottomCollision: the floor in the bottom layer. The floor's lower tile is lost where it has
    two (its `under`)."""
    b, w, g, u, c = stack
    return (g, w, 0, u, c) if g else stack


def under_head(stack):
    """raised()'s other way: a learned stack for a room walked on BottomCollision."""
    b, w, g, u, c = stack
    return (b if b and not g else g, w, u, c, 0)


def deck(stack):
    """A bridge's stack with who walks under it: what one walks on in the layer over their head."""
    b, w, g, u, c = stack
    return stack if g else (0, w, b, u, c)


@functools.lru_cache(maxsize=None)
def low_cells(room):
    """The cells of a PR room whose walkers are drawn under GroundLayer: open on BottomCollision alone; without a second
    layer its walls too."""
    with open(os.path.join(E.room_dir(room), "collision.json"), encoding="utf-8") as f:
        grids = {lay["name"]: lay for lay in json.load(f)["layers"] if lay.get("data")}
    low = grids.pop("BottomCollision", None)
    if low is None:
        return frozenset()
    w = low["width"]
    return frozenset((i % w, i // w) for i, v in enumerate(low["data"])
                     if not grids or v != 1 and all(lay["data"][i] == 1 for lay in grids.values()))


class Levels:
    """Where one walks on an SNES map (field/move.asm CheckTilePass): a tile's first byte is 1 upper level, 2 lower, 3 both,
    + 4 a bridge that keeps the level one came on. As two grids of the remaster's, open cells {"Ground": upper, "Bottom":
    lower}, and `switch` {grid: {cell: the grid one goes on in}}: a layer change happens on the step onto its cell. A map
    without steps the levels forbid is all Ground."""

    def __init__(self, props):
        self.p = props
        self.states = self._walk()
        self.two = any(len(zs) > 1 for (x, y), zs in self.states.items() if props[y][x] & 4) or any(self.barred())
        self.open = {"Ground": {(x, y) for (x, y), zs in self.states.items() if not self.two or any(z & 1 for z in zs)},
                     "Bottom": {(x, y) for (x, y), zs in self.states.items() if self.two and any(z & 2 for z in zs)}}
        self.switch = self._switches() if self.two else {"Ground": {}, "Bottom": {}}

    def beside(self, x, y):
        return [(xx, yy) for xx, yy in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)) if 0 <= xx < SIZE and 0 <= yy < SIZE]

    def step(self, at, z, to):
        """The level one is on after a step, None where the game bars it."""
        a, b = self.p[at[1]][at[0]], self.p[to[1]][to[0]]
        if not (b & 4 or b & 3 & z if a & 4 else b & ((a & 3) + 4)):
            return None
        return z if b & 4 else b & 3

    def _walk(self):
        out = collections.defaultdict(set)
        todo = [((x, y), v & 3) for y, row in enumerate(self.p) for x, v in enumerate(row) if v & 7 and not v & 4]
        while todo:
            at, z = todo.pop()
            if z not in out[at]:
                out[at].add(z)
                todo += [(to, now) for to in self.beside(*at) if (now := self.step(at, z, to)) is not None]
        return dict(out)

    def barred(self):
        """The steps between two walkable cells the levels forbid."""
        for at, zs in self.states.items():
            yield from ((at, z, to) for to in self.beside(*at) if to in self.states for z in zs if self.step(at, z, to) is None)

    def _switches(self):
        """A cell of both levels leads to either: who steps from one onto a cell of one level goes on in that one's grid.
        Where that cell also lies beside the other level's (a ledge one could climb so), the cell of both levels does it.
        A bridge one came on from a cell of both levels leads to either too."""
        kind = lambda c: self.p[c[1]][c[0]] & 7  # noqa: E731
        out = {"Ground": {}, "Bottom": {}}
        for at, zs in self.states.items():
            for to in self.beside(*at) if kind(at) == 3 or 3 in zs else ():
                for mine, other, here, there in ((1, 2, "Bottom", "Ground"), (2, 1, "Ground", "Bottom")):
                    if to in self.states and kind(to) == mine and not (kind(at) & 4 and other in zs):
                        ledge = kind(at) == 3 and any(kind(c) == other or other in self.states[c] for c in self.beside(*to)
                                                      if c in self.states and c != at)
                        out[here][at if ledge else to] = there
        return out

    def collision_cells(self, layer):
        """Walkable cells on entry. FF IV checks the incoming floor before applying ToLayer.
        Keep these extra entry cells out of open, which also controls how the floor is drawn.
        """
        return self.open[layer].union(self.switch[layer])

    def grid(self, at):
        """The grid someone put on a cell stands in."""
        if at in self.switch["Ground"]:
            return "Bottom"
        return "Bottom" if at in self.open["Bottom"] and at not in self.open["Ground"] else "Ground"


def scrolls_apart(props):
    """Whether a map's second layer scrolls by itself: property 9, $C0 the speed (0: along with the first layer), $06
    parallax across and down (else it drifts by itself), at $80 as fast as the first layer."""
    how = props[9]
    return bool(how & 0xC0) and how & 0xC6 != 0x86


def drifts(props):
    return bool(props[9] & 0xC0) and not props[9] & 0x06


class Rooms:
    """The maps of a ROM as cells: the tiles' numbers and looks. Vanilla's own (learned None), or a mod's as vanilla's
    tiles: its tile n is the vanilla tile that looks the same and has the same properties (its own number first; `redrawn`), else
    its own number if it looks the same, else
    n + NEW; both looks in vanilla's colors (`look`), as the mod may give a place another palette (`seen`: its true
    colors). A cell of the second layer that shows water has + WET."""

    def __init__(self, data, learned=None):
        from snes_tile_sources import Source
        self.learned = learned
        van = learned.van if learned else self
        self.maps = FM.Maps(data, van.maps.data if learned else None)
        self.source = Source(4, data, worlds=False)
        self.van = van
        self.plain = self.source
        if learned:
            in_vanilla = bytearray(data)
            in_vanilla[PALETTES:PALETTES + PALETTES_LEN] = van.maps.data[PALETTES:PALETTES + PALETTES_LEN]
            self.plain = Source(4, bytes(in_vanilla), worlds=False, looks={(ts, pal) for ts, pal in van.source._art})
        self._looks, self._seen = {}, {}

    def key(self, m):
        """(tileset, the palette whose vanilla rooms it is compared with)."""
        p = self.maps.props(m)
        ts, pal = p[2] & 0x0F, p[5]
        return (ts, pal) if not self.learned else (ts, self.learned.palette(ts, pal))

    def look(self, m):
        k = self.key(m)
        if k not in self._looks:
            own, van = self.plain, self.van.source
            self._looks[k] = Look(lambda n: own.tile(k, 0, n & 0x7F) if n & NEW else van.tile(k, 0, n & 0x7F))
        return self._looks[k]

    def seen(self, m):
        """The map's look in its own colors, by its own tile numbers, under its veil."""
        p = self.maps.props(m)
        k = (p[2] & 0x0F, p[5]), self.veil(m)
        if k not in self._seen:
            self._seen[k] = Look(lambda n: self.source.tile(k[0], 0, n & 0x7F),
                                 None if k[1] is None else self.source.tile(k[0], 1, k[1])[1])
        return self._seen[k]

    @functools.lru_cache(maxsize=None)
    def names(self, ts):
        """{the mod's tile: what it is called here}."""
        import numpy as np
        if not self.learned:
            return {n: n for n in range(128)}
        k = ts, self.learned.palette(ts, None)
        own, van = (Look(lambda n, source=source: source.tile(k, 0, n)) for source in (self.plain, self.van.source))
        kind = lambda look, props, n: (b"".join(part.tobytes() for part in look.tile(n)), props[n])  # noqa: E731
        mine, vans = self.maps.tile_props(ts), self.van.maps.tile_props(ts)
        have, saves = {}, [n for n in range(128) if vans[n][0] & SAVE]
        for n in range(128):
            have.setdefault(kind(van, vans, n), n)
        out = {}
        for n in range(128):
            same = redrawn(own.pixels(n, None), van.pixels(n, None))
            exact = np.array_equal(own.pixels(n, None), van.pixels(n, None))
            if mine[n] == vans[n] and (mine[n][0] & SAVE or same):
                out[n] = n
            else:       # (a tile with only other properties, such as where monsters come, is still vanilla's drawing)
                out[n] = have.get(kind(own, mine, n), saves[0] if saves and mine[n][0] & SAVE else n if exact else n + NEW)
        return out

    def scenery(self, m):
        """The PR room that has the scenery behind map m as a picture, or None. Behind an airship it is one even where the
        SNES lets it lie still."""
        p = self.maps.props(m)
        far = self.learned.far if self.learned else self.far
        return far.get((p[2] & 0x0F, p[8])) if p[8] and (scrolls_apart(p) or p[2] & 0x0F == DECK) else None

    far = {}

    @functools.lru_cache(maxsize=None)
    def backing(self, m):
        """The one tile all of map m's second layer is, or None."""
        _ts, _bg1, bg2, _p = self.maps.map(m)
        tiles = {v & 0x7F for row in bg2 for v in row} if bg2 else ()
        return next(iter(tiles)) if len(tiles) == 1 else None

    @functools.lru_cache(maxsize=None)
    def veil(self, m):
        """The tile the SNES mixes over all of map m, or None."""
        p, tile = self.maps.props(m), self.backing(m)
        if tile is None or not p[9] & 1:
            return None
        return tile if (self.source.tile((p[2] & 0x0F, p[5]), 1, tile)[1][..., 3] > 0).mean() > .9 else None

    @functools.lru_cache(maxsize=None)
    def liquid(self, m):
        """Whether the one tile all over map m's second layer is water or lava: it drifts, or is as hot as lava."""
        p, tile = self.maps.props(m), self.backing(m)
        if tile is None or self.veil(m) is not None or p[2] & 0x0F not in self.learned.wet:
            return False
        return drifts(p) or _hot(tuple(self.source.tile((p[2] & 0x0F, p[5]), 0, tile)[0][..., :3].reshape(-1, 3).mean(0)))

    def cells(self, m):
        """(BG1 rows, BG2 rows or None where the layer is no part of the cells, {tile: its properties})."""
        ts, bg1, bg2, _p = self.maps.map(m)
        name, props = self.names(ts), self.maps.tile_props(ts)
        if self.scenery(m) or self.veil(m) is not None:
            bg2 = None
        bg1 = [[v & 0x7F for v in row] for row in bg1]
        tp = {name[n]: props[n] for n in reversed(range(128))}
        rows = [[name[v] for v in row] for row in bg1]
        if not bg2:
            return rows, None, tp
        back = [[name[v & 0x7F] for v in row] for row in bg2]
        if self.learned:
            wet, look = self.learned.wet.get(ts), self.look(m)
            if self.liquid(m):
                back = [[wet] * SIZE for _ in range(SIZE)]
            back = [[b + WET if b == wet and look.opened(a) else b for a, b in zip(r1, r2)] for r1, r2 in zip(rows, back)]
        return rows, back, tp


def shape(rows, props, x, y):
    def wall(xx, yy):
        return 2 if not (0 <= yy < SIZE and 0 <= xx < SIZE) else int(props[rows[yy][xx]][0] & 7 == WALL)
    return wall(x, y - 1), wall(x, y + 1), wall(x - 1, y), wall(x + 1, y)


def pictures_behind(tm):
    """The far and near pictures of a PR map's tilemap (its imagelayers)."""
    return [lay for lay in tm["layers"] if lay.get("type") == "imagelayer"]


class RoomModel:
    """Made in Learned.model: snes_rooms.Model with FF IV's ways to show what is behind the first layer."""

    def stack(self, a, b, around, shape=None):
        k = id(self.textures), a, b, around, shape      # (a map and what the mod made of it are mostly the same cells)
        if k not in self.known:
            self.known[k] = super().stack(a, b, around, shape)
        return self.known[k]

    def _found(self, a, b, around, shape):
        """Nothing where the SNES shows nothing (the scenery's picture is behind it); a cell in water no vanilla cell has
        the same of: the tile as it is where it has the same clear parts, before the water."""
        none = (0,) * len(self.LAYERS)
        a, around = a & ~OUT, around and tuple(-1 if v >= OUT else v for v in around)
        if self.look.clear(a, b):
            return none, 0
        if b is None or not b & WET:
            s, how = super()._found(a, b, around, shape)
            if s and how == 40 and self.bare(a, b, s):
                return none, 34
            if s and not self.drawn(a, b) and not (all(map(self.flat, filter(None, s))) and (how < 30 or any(self.dark()))):
                return self.dark(), 34
            return self.lifted(s) if s and self.hides(a) else s, how
        if self.look.clear(a, None):
            return self.water or none, 0
        s, how = self._stack(a, b, around, shape, self.shows(a, b))
        if s is not None and how % 3 < 2:
            return s, how
        return self.before_water(a) or super()._found(a, b, around, shape)

    def bare(self, a, b, stack):
        """Whether a tile that is mostly clear, before nothing (a spike's end), was taken for one that is there."""
        clear = self.look.opened(a)
        return (b is None or not self.drawn(b, None)) and len(clear) > 10 and len(clear - self._open(stack)) > 5

    def _pictures(self):
        """What a cell nothing is known of may look like: no water in a room without any."""
        at, seen = self.LAYERS.index("BottomWater"), super()._pictures()
        return seen if self.wet else [(sig, stack) for sig, stack in seen if not stack[at]]

    def dark(self):
        """What the remaster mostly has where the SNES is black in this tileset: nothing, or the plain tile of its rock. Any
        other picture there is that one room's."""
        if self.darkness is None:
            none = (0,) * len(self.LAYERS)
            black, plain = self.blacks(), collections.Counter()
            for stack, n in black.items() if black[none] * 2 < sum(black.values()) else ():
                stack = tuple(self.twin(ref) for ref in stack)
                if any(stack) and self.twins_ok(stack) and all(map(self.flat, filter(None, stack))):
                    plain[stack] += n
            self.darkness = plain.most_common(1)[0][0] if plain else none
        return self.darkness

    def flat(self, ref):
        """Whether a tile is of one color, near enough."""
        if ref not in self.flats:
            tile = self.tile_of(self.group, ref)
            self.flats[ref] = tile is not None and float((tile[..., :3] * (tile[..., 3:] > 0)).std((0, 1)).max()) < 6
        return self.flats[ref]

    def hides(self, a):
        """Whether who walks on the tile is behind all of it (a way through a wall): the SNES draws it over the sprites."""
        if a not in self.hiding:
            over = self.look.tile(a)[1] if self.walks.get(a, WALL) & 7 != WALL and not self.walks[a] & 4 else None
            self.hiding[a] = over is not None and float((over[..., 3] > 0).mean()) > .9
        return self.hiding[a]

    def lifted(self, stack):
        """The same picture with a whole tile of it over the walker's head."""
        whole = [ref and not self._open((ref,), .9) for ref in stack]
        b, _w, g, u, c = stack
        wall, over = (g, [u, c]) if whole[2] else (b, [g, u, c])
        over = [ref for ref in over if ref]
        if whole[3] or whole[4] or not (whole[0] or whole[2]) or len(over) > 1:     # (two more pieces: they hide enough of them)
            return stack
        return wall, 0, 0, wall, over[0] if over else 0

    def shows(self, a, b, ok=None):
        """A tile of the first layer alone is water (falls) or not, whatever is around it: a ladder that crosses a river
        in the remaster's rooms is a dry ladder elsewhere."""
        ok = super().shows(a, b, ok)
        if self.hides(a):
            seen = ok
            ok = lambda stack: not self._open(stack, .9) and seen(stack)       # noqa: E731
        if b is not None and b & WET:
            return ok
        at = self.LAYERS.index("BottomWater")
        if a not in self.watery:
            count = collections.Counter()
            for _key, t in self.tiers:
                for st, n in t.single.get(a, {}).items():
                    count[bool(st[at])] += n
            self.watery[a] = count[True] > count[False] if count else None
        wet = self.watery[a]
        return ok if wet is None else lambda stack: bool(stack[at]) == wet and ok(stack)

    def collision(self, a, b, prop):
        """The mod's own word: its chests, people and doors stand by it."""
        return int(prop[0] & 7 == WALL)

    def filled(self, holes, layers, coll, shown):
        """A tile of the void around a room no remaster room has drawn is void, not the wall beside it."""
        void = [at for at in holes if self.outside(*at)]
        return {**{at: (0,) * len(self.LAYERS) for at in void},
                **super().filled([at for at in holes if at not in void], layers, coll, shown)}

    outside = staticmethod(lambda x, y: False)

    def sees(self, rooms, m):
        """{cell: its stack} of map m of `rooms`, None where nothing known looks like it."""
        bg1, bg2, tp = rooms.cells(m)
        room = self.convert(bg1, bg2, tp, trim=None)
        out = {(x, y): tuple(room.layers[n][y][x] for n in self.LAYERS) for y in range(SIZE) for x in range(SIZE)}
        return {(x, y): st if any(st) or self.look.clear(bg1[y][x], bg2[y][x] if bg2 else None) else None for (x, y), st in out.items()}

    def before_water(self, a):
        under, clear, best = self.LAYERS.index("GroundLayer"), self.look.opened(a), None
        for i, (_key, t) in enumerate(self.tiers):
            for st, n in (t._get("single", a, self.exclude.get(_key)) or {}).items():
                for over in {(0,) * under + st[under:], (0,) * under + (st[0],) + st[under + 1:] if not st[under] else st}:
                    if any(over) and not over[0] and self.twins_ok(over):
                        off = len(self._open(tuple(self.twin(r) for r in over)) ^ clear)
                        rank = off, i, -n, str(over)
                        if best is None or rank < best[0]:
                            best = rank, over
        if best is None or best[0][0] > 8 or not self.water:
            return None
        return self.water[:under] + best[1][under:], 2


class Learned:
    """What the remaster drew for vanilla's cells: snes_rooms.Tiles by (tileset, palette), by tileset, and of every room."""

    def __init__(self, data):
        self.SM, self.R = FM.use_ff4()
        self.van = Rooms(data)
        self.pairs, self.far = collections.defaultdict(list), {}
        decks = {r for rooms in DECKS.values() for r, _dx, _dy in rooms}
        aligned = {m: [row[1:] for row in rooms if row[1] not in decks] for m, rooms in E.alignment(twins=False).items() if m < FM.MAPS}
        for m, rooms in sorted({**aligned, **{m: [(*row, True) for row in rooms] for m, rooms in DECKS.items()}}.items()):
            for r, dx, dy, sure in rooms:
                if r in self.SM.pr_tilemaps() and (sure or self._fits(m, r, dx, dy)):
                    self.pairs[m].append((r, dx, dy))
                    p = self.van.maps.props(m)
                    if p[8] and scrolls_apart(p) and any(lay["name"].startswith("Far") for lay in pictures_behind(self.R._cells(r)[1])):
                        self.far.setdefault((p[2] & 0x0F, p[8]), r)
        self.van.far = self.far
        self._own = {}
        self.wet = self._water_tiles()

    def _fits(self, m, room, dx, dy):
        """Whether a loosely aligned room is walkable where the map is; one of a scene nobody walks in (an airship's deck):
        whether the cells the SNES repeats are the same there too."""
        ts, bg1, _bg2, _p = self.van.maps.map(m)
        tp, cells = self.van.maps.tile_props(ts), self.R._cells(room)[0]
        spots = self.R.active(cells, 1)
        if not spots:
            rows, back, _tp = self.van.cells(m)
            drawn = collections.defaultdict(collections.Counter)
            for x, y in self.shown(cells):
                if 0 <= x - dx < SIZE and 0 <= y - dy < SIZE:
                    drawn[rows[y - dy][x - dx], back and back[y - dy][x - dx]][cells[y][x][0]] += 1
            again = [c for c in drawn.values() if sum(c.values()) > 1]
            return sum(max(c.values()) for c in again) > REPEATS * sum(sum(c.values()) for c in again)
        same = sum(0 <= x - dx < SIZE and 0 <= y - dy < SIZE and (cells[y][x][1] == 0) == (tp[bg1[y - dy][x - dx] & 0x7F][0] & 7 != WALL)
                   for x, y in spots)
        return same >= FITS * len(spots)

    def shown(self, cells, border=1):
        """The cells of a room that teach: snes_rooms.active, or where nobody walks all that show something."""
        return self.R.active(cells, border) or {(x, y) for y, row in enumerate(cells) for x, (refs, _c) in enumerate(row) if any(refs)}

    def _water_tiles(self):
        """{tileset: its tile of the second layer that is water}: under most of the water the remaster drew."""
        at, count = self.R.LAYERS.index(self.R.WATER[0]), collections.defaultdict(collections.Counter)
        for m, rows in self.pairs.items():
            _bg1, bg2, _tp = self.van.cells(m)
            for r, dx, dy in rows if bg2 else ():
                for y, row in enumerate(self.R._cells(r)[0]):
                    for x, (refs, _c) in enumerate(row):
                        if refs[at] and 0 <= x - dx < SIZE and 0 <= y - dy < SIZE:
                            count[self.van.key(m)[0]][bg2[y - dy][x - dx]] += 1
        return {ts: c.most_common(1)[0][0] for ts, c in count.items()}

    @functools.lru_cache(maxsize=None)
    def palette(self, ts, pal):
        """The vanilla palette tileset ts is compared in: pal where a taught room has it, else most of its rooms'."""
        have = collections.Counter(self.van.key(m)[1] for m in self.pairs if self.van.key(m)[0] == ts)
        have = have or collections.Counter(p for t, p in sorted(self.van.source._art) if t == ts)
        return pal if pal in have else have.most_common(1)[0][0]

    def own(self, m):
        """Tiles of vanilla map m's rooms alone."""
        if m not in self._own:
            R, tiles = self.R, self.R.Tiles()
            at = R.LAYERS.index(R.WATER[0])
            bg1, bg2, tp = self.van.cells(m)
            look = self.van.look(m)
            for room, dx, dy in self.pairs.get(m, ()):
                cells, _ = R._cells(room)
                group, low = R.group_of(room), low_cells(room)
                for x, y in self.shown(cells, 2):
                    refs, coll = cells[y][x]
                    sx, sy = x - dx, y - dy
                    if not (0 <= sx < SIZE and 0 <= sy < SIZE) or not any(refs):
                        continue
                    a, b = bg1[sy][sx], bg2[sy][sx] if bg2 else None
                    if b is not None and refs[at]:
                        b += WET
                    stack = tuple(R._learned(r, group) for r in refs)
                    tiles.add(a, b, R._around(bg1, sx, sy), tp[a], raised(stack) if (x, y) in low else stack, coll, group,
                              shape(bg1, tp, sx, sy), (look.key(a, b), look.signature(a, b)))
            self._own[m] = tiles
        return self._own[m]

    @functools.lru_cache(maxsize=None)
    def tiles(self, key):
        """key: ("graphics", (tileset, palette)), ("tilesets", tileset) or None for every room."""
        out = self.R.Tiles()
        for m in self.pairs:
            ts, pal = self.van.key(m)
            if key is None or key == ("graphics", (ts, pal)) or key == ("tilesets", ts):
                out.merge(self.own(m))
        return out

    def _model(self, tiers, group, exclude, look):
        """snes_rooms.Model with RoomModel's ways; its `water`: the stack a cell of nothing but water has in this group."""
        kind = type("Model", (RoomModel, self.R.Model), {"LAYERS": self.R.LAYERS})
        mdl, at = kind(tiers, self.tiles(None), group, exclude, None, look), self.R.LAYERS.index(self.R.WATER[0])
        mdl.watery, mdl.known, mdl.hiding, mdl.walks, mdl.flats, mdl.tile_of = {}, {}, {}, {}, {}, self._tile
        mdl.darkness, mdl.blacks, mdl.wet = None, collections.Counter, True
        mdl.water = next((st for st in self._waters_whole() if mdl.ok(st)), None) if group else None
        return mdl

    @functools.lru_cache(maxsize=None)
    def _blacks(self, m):
        """The remaster's stacks where vanilla's map m is black, and how many cells have them."""
        out, (bg1, bg2, _tp) = collections.Counter(), self.van.cells(m)
        drawn = self.R.Model([], self.tiles(None), None, None, None, self.van.look(m)).drawn
        for room, dx, dy in self.pairs[m]:
            cells, low = self.R._cells(room)[0], low_cells(room)
            for x, y in self.shown(cells):
                if 0 <= x - dx < SIZE and 0 <= y - dy < SIZE:
                    a, b = bg1[y - dy][x - dx], bg2[y - dy][x - dx] if bg2 else None
                    if not drawn(a, b):
                        refs = raised(cells[y][x][0]) if (x, y) in low else cells[y][x][0]
                        out[tuple(self.R._learned(ref, self.R.group_of(room)) for ref in refs)] += 1
        return out

    def _tile(self, group, ref):
        """A tile's pixels, rows of RGBA, or None where a group has no picture of its atlas."""
        import numpy as np
        w, h, px = self.R.group_atlas(group, ref[0]) or (0, 0, b"")
        n, cols = ref[1] & ~self.R.FLIPS, w // 16
        return np.frombuffer(px, np.uint8).reshape(h, w, 4)[::-1][n // cols * 16:, n % cols * 16:][:16, :16] if w else None

    @functools.lru_cache(maxsize=None)
    def _waters_whole(self):
        """The remaster's stacks of nothing but water, the bed under it and the whole mask, the most used first."""
        at, count = self.R.LAYERS.index(self.R.WATER[0]), collections.Counter()
        for room in sorted({r for rows in self.pairs.values() for r, _dx, _dy in rows}):
            group = self.R.group_of(room)
            for row in self.R._cells(room)[0]:
                count.update((group, refs) for refs, _c in row if refs[at] and refs[0] and not any(refs[at + 1:]))

        def whole(group, ref):
            tile = self._tile(group, ref)
            return tile is not None and tile[..., 3].min() > 250 and tile[..., 2].min() > 60 and \
                tile[..., :2].max() < 60     # (red: a shore, green: falls)
        out = collections.Counter()
        for (group, refs), n in count.items():
            if whole(group, refs[at]):
                out[tuple(self.R._learned(r, group) for r in refs)] += n
        return [st for st, _n in out.most_common()]

    @functools.lru_cache(maxsize=None)
    def _in_water(self, ts):
        """Tiles of the vanilla rooms with tileset ts that the remaster gave water."""
        out, at = self.R.Tiles(), self.R.LAYERS.index(self.R.WATER[0])
        for m, rows in self.pairs.items():
            if self.van.key(m)[0] == ts and any(refs[at] for r, _dx, _dy in rows for row in self.R._cells(r)[0] for refs, _c in row):
                out.merge(self.own(m))
        return out

    def model(self, rooms, m, group=None, held_out=None):
        """The converter of map m of `rooms` (a mod's, or vanilla's), into `group` or the one that draws most of it."""
        R = self.R
        ts, pal = rooms.key(m)
        tiers = [(k, self.tiles(k)) for k in (("graphics", (ts, pal)), ("tilesets", ts)) if self.tiles(k).cells]
        if rooms.learned and rooms.liquid(m):
            tiers.insert(0, (("wet", ts), self._in_water(ts)))
        exclude = None
        if held_out is not None:
            own = self.own(held_out)
            exclude = {None: own, **{k: own for k, _ in tiers}}
        bg1, bg2, tp = rooms.cells(m)
        look = rooms.look(m)
        if group is None:
            found = [g for _k, t in tiers for g in R.groups_by_cells(t.groups)] or list(self.tiles(None).groups)
            group = max(dict.fromkeys(found), key=lambda g: self.fit(tiers, look, bg1, bg2, g, exclude))
        mdl = self._model(tiers, group, exclude, look)
        mdl.walks = {n: tp[n][0] for row in bg1 for n in row}
        mdl.wet = any(v & WET for row in bg2 or () for v in row)
        mdl.blacks = lambda: sum((self._blacks(v) for v in self.pairs if v != held_out and self.van.key(v)[0] == ts),
                                 collections.Counter())
        return mdl

    def fit(self, tiers, look, bg1, bg2, group, exclude):
        """How many of a room's cells `group`'s atlases can draw from a cell known to look the same."""
        probe = self.R.Model(tiers, self.tiles(None), group, exclude, None, look)
        n = 0
        for (a, b), count in collections.Counter((bg1[y][x], bg2[y][x] if bg2 else None)
                                                 for y in range(SIZE) for x in range(SIZE)).items():
            s, how = probe._known(a, b, None, None, look.key(a, b), probe.shows(a, b))
            n += count * (0 if s is None else 1 if how % 3 == 2 and how < 30 else 2)
        return n

    # --- a mod's room ---

    def like(self, rooms, m, group):
        """The PR room of `group` a new room is made like (its map.csv row, layers and entity layers): the map's own, else
        one of a vanilla map with its tileset."""
        van = [m] + sorted(self.pairs, key=lambda v: (self.van.key(v) != rooms.key(m), self.van.key(v)[0] != rooms.key(m)[0], v))
        found = [r for v in van for r, _dx, _dy in self.pairs.get(v, ()) if self.R.group_of(r) == group]
        return found[0] if found else next(r for r in sorted(self.SM.pr_tilemaps()) if self.R.group_of(r) == group)

    @functools.lru_cache(maxsize=None)
    def waters(self):
        """[(the SNES's mean color of a vanilla map's water, the PR room, its WaterGroup)]."""
        out, at = [], self.R.LAYERS.index(self.R.WATER[0])
        for m, rows in sorted(self.pairs.items()):
            bg1, bg2, _tp = self.van.cells(m)
            for r, dx, dy in rows:
                cells, tm = self.R._cells(r)
                group = self.R.water_group(tm)
                wet = [(x - dx, y - dy) for y, row in enumerate(cells) for x, (refs, _c) in enumerate(row)
                       if refs[at] and 0 <= x - dx < SIZE and 0 <= y - dy < SIZE] if group else ()
                if wet:
                    out.append((_mean(self.van.look(m), bg1, bg2, wet), r, group))
        return out

    def water(self, rooms, m, wet):
        """The WaterGroup whose map's water is nearest in color to what map m shows at the cells `wet`, None without any."""
        if not wet:
            return None
        _ts, bg1, bg2, _p = rooms.maps.map(m)
        color = _mean(rooms.seen(m), bg1, bg2, wet)
        far = lambda c: sum((a - b) ** 2 for a, b in zip(c, color))  # noqa: E731
        return min(self.waters(), key=lambda w: (_hot(_drawn(w[2])) != _hot(color), far(w[0]), w[1]))[2]

    def build(self, rooms, m, group=None, keep=()):
        """Map m of a mod as a PR room of its own: Built. keep: cells it surely has (the step past its edge)."""
        mdl = self.model(rooms, m, group)
        bg1, bg2, tp = rooms.cells(m)
        fill = rooms.names(rooms.key(m)[0])[rooms.maps.props(m)[4] & 0x7F]
        back = bg2 and rooms.backing(m) is not None and next(b for row in bg2 for b in row) & ~WET
        back = None if back is None or back is False else back + WET * (rooms.liquid(m) and bool(mdl.look.opened(fill)))

        def framed(rows, v):
            side = [v] * PAD
            return [side + side + [v] * SIZE for _ in range(PAD)] + [side + row + side for row in rows] + \
                   [side + side + [v] * SIZE for _ in range(PAD)]
        inside = [(x, y) for y in range(SIZE) for x in range(SIZE)]
        scene = not any(tp[v][0] & 7 for row in bg1 for v in row)      # (a scene's sea or sky, which nobody walks on: all of it shows)
        void = {(x + PAD, y + PAD) for x, y in inside if bg1[y][x] == fill and not tp[fill][0] & 7 and not scene}
        mdl.outside = lambda x, y: (x, y) in void or not (PAD <= x < PAD + SIZE and PAD <= y < PAD + SIZE)
        whole = mdl.convert(framed(bg1, fill + OUT), framed(bg2, back) if bg2 else None, {**tp, fill + OUT: (WALL, 0)},
                            **({"trim": None} if scene else {}))
        levels = Levels([[tp[v][0] for v in row] for row in bg1])
        lost = 0
        for x, y in levels.open["Bottom"]:
            stack = tuple(whole.layers[n][y + PAD][x + PAD] for n in self.R.LAYERS)
            bridge = tp[bg1[y][x]][0] & 4
            lost += bool(stack[0] and stack[2]) and not bridge
            for n, ref in zip(self.R.LAYERS, deck(stack) if bridge else lowered(stack)):
                whole.layers[n][y + PAD][x + PAD] = ref
        room, x0, y0 = cropped(self.R, whole, [(x + PAD, y + PAD) for x, y in keep])
        dx, dy = PAD - x0, PAD - y0
        behind, at = rooms.scenery(m), self.R.WATER[0]
        wet = [(x, y) for x, y in inside if 0 <= x + dx < room.width and 0 <= y + dy < room.height and room.layers[at][y + dy][x + dx]]
        return Built(m, room, dx, dy, mdl, self.like(rooms, m, mdl.group), pictures_behind(self.R._cells(behind)[1]) if behind else [],
                     self.water(rooms, m, wet),
                     levels, lost)


# A map drawn as a room: PR cell = SNES cell + dx, dy; like: the PR room it is made like; far, water: its pictures and
# water settings; levels: Levels of the SNES's cells; lost: floors of two tiles that a lower level has only one layer for
Built = collections.namedtuple("Built", "map room dx dy model like far water levels lost")


def cropped(R, room, keep=()):
    """A room without its empty edges, and where it starts: (Room, x, y)."""
    used = [*keep] + [(x, y) for y in range(room.height) for x in range(room.width)
            if room.collision[y][x] != 1 or any(rows[y][x] for rows in room.layers.values())] or [(0, 0)]
    x0, x1 = min(x for x, _ in used), max(x for x, _ in used) + 1
    y0, y1 = min(y for _, y in used), max(y for _, y in used) + 1
    cut = lambda rows: [row[x0:x1] for row in rows[y0:y1]]  # noqa: E731
    return (R.Room(x1 - x0, y1 - y0, {n: cut(rows) for n, rows in room.layers.items()}, cut(room.collision), room.unknown,
                   room.guessed), x0, y0)


def grade(learned, rooms, m, cells, group, dx, dy):
    """The change of colors that makes a PR room (`cells`: rows of stacks of map group `group`, PR = SNES + dx, dy) map m's:
    room_grades.fitted's pairs, none where it has the game's. The water's masks stay as they are."""
    import numpy as np
    import room_grades as RC
    R, at = learned.R, learned.R.LAYERS.index(learned.R.WATER[0])
    _ts, raw1, raw2, _p = rooms.maps.map(m)
    bg1, bg2, _tp = rooms.cells(m)
    raw2 = None if rooms.veil(m) is not None or rooms.scenery(m) else raw2
    own = R.picture(cells, group)
    own = own.reshape(own.shape[0] // 4, 4, own.shape[1] // 4, 4, 3).mean((1, 3))
    look, seen, rows = rooms.look(m), rooms.seen(m), ([], [], [])
    for y, row in enumerate(cells):
        for x, stack in enumerate(row):
            sx, sy = x - dx, y - dy
            if any(stack) and not stack[at] and 0 <= sx < SIZE and 0 <= sy < SIZE:
                for out, v in zip(rows, (own[y * 4:y * 4 + 4, x * 4:x * 4 + 4],
                                         look.signature(bg1[sy][sx], bg2[sy][sx] if bg2 else None),
                                         seen.signature(raw1[sy][sx], raw2[sy][sx] if raw2 else None))):
                    out.append(v)
    if not rows[0]:
        return []
    pairs, _before, _after = RC.fitted([tuple(np.array(v, float).reshape(-1, 3) for v in rows)])
    return pairs + [(c, c, PIN) for c in MASKS] if pairs else []


# the colors of the water's masks (snes_rooms.WATER), which a grade must leave alone
MASKS = [(r, g, b) for r, g, b in [(0, 0, b) for b in range(64, 256, 32)] + [(0, 0, 255), (255, 0, 0), (0, 255, 0), (128, 0, 128), (0, 128, 128)]
         + [(0, g, 40) for g in range(96, 256, 32)] + [(r, 0, 60) for r in range(96, 256, 32)]]
PIN = 1


def _mean(look, bg1, bg2, cells):
    """The mean color of a look's cells, those with the least of the first layer in them."""
    import numpy as np
    cells = sorted(cells, key=lambda c: -len(look.opened(bg1[c[1]][c[0]])))
    px = np.concatenate([look.cell(bg1[y][x], bg2[y][x] if bg2 else None).reshape(-1, 3) for x, y in cells[:256]])
    return tuple(float(v) for v in px.mean(0))


def _drawn(group):
    """The color a WaterGroup gives its water (black: the shader's blue)."""
    argb = next((p["value"] for p in group.get("properties", ()) if p["name"] == "custom_water_color"), "#ff000000")
    return tuple(int(argb[i:i + 2], 16) for i in (3, 5, 7))


def _hot(color):
    return color[0] > HOT * color[2]


def picture(rooms, m, area=(0, 0, SIZE, SIZE)):
    """The map as the SNES shows it, RGB rows, scenery that scrolls by itself where the map starts; area: the cells from x0, y0
    up to x1, y1, past the map's edge its fill tile."""
    import numpy as np
    _ts, bg1, bg2, p = rooms.maps.map(m)
    look, fill = rooms.seen(m), p[4] & 0x7F
    if rooms.veil(m) is not None:
        bg2 = None

    def cell(x, y):
        inside = 0 <= x < SIZE and 0 <= y < SIZE
        return look.cell(bg1[y][x] if inside else fill, bg2[y % SIZE][x % SIZE] if bg2 else None)
    x0, y0, x1, y1 = area
    return np.vstack([np.hstack([cell(x, y) for x in range(x0, x1)]) for y in range(y0, y1)])


def evaluate(learned, maps=None):
    """Vanilla's rooms drawn by a model that hasn't seen them: {map: [cells, walkable right, the PR's stack or one it uses for
    the same cell, none]}."""
    R, van, out = learned.R, learned.van, {}
    for m in maps or sorted(learned.pairs):
        if not learned.pairs.get(m):
            continue
        room, dx, dy = learned.pairs[m][0]
        low = low_cells(room)
        mdl = learned.model(van, m, group=R.group_of(room), held_out=m)
        bg1, bg2, tp = van.cells(m)
        cells, _ = R._cells(room)
        inside = [(x, y, x - dx, y - dy) for x, y in sorted(learned.shown(cells)) if 0 <= x - dx < SIZE and 0 <= y - dy < SIZE]
        used = collections.defaultdict(set)
        for x, y, sx, sy in inside:
            used[bg1[sy][sx], bg2[sy][sx] if bg2 else None].add(raised(cells[y][x][0]) if (x, y) in low else cells[y][x][0])
        row = [0, 0, 0, 0]
        for x, y, sx, sy in inside:
            refs, coll = cells[y][x]
            if any(refs):
                a, b = bg1[sy][sx], bg2[sy][sx] if bg2 else None
                s, _how = mdl.stack(a, b, R._around(bg1, sx, sy), shape(bg1, tp, sx, sy))
                row[0] += 1
                row[1] += (mdl.collision(a, b, tp[a]) == 0) == (coll == 0)
                row[2] += s in used[a, b]
                row[3] += s is None
        if row[0]:
            out[m] = row
    return out


def changed(data, learned):
    """(the mod's Rooms, [the maps with a new layout or tileset that a way leads to])."""
    import ff4_ways
    rooms, reached = Rooms(data, learned), ff4_ways.World(data, learned.van.maps.data).reached
    return rooms, [m for m, (c, _) in FM.diff(rooms.maps, learned.van.maps).items() if c == "room" and m in reached]


def sheet(learned, rooms, built, path):
    """A PNG: the SNES's picture of a room, and the built one's (with its scenery's place left red)."""
    import numpy as np
    from PIL import Image
    R, room = learned.R, built.room
    cells = [[tuple(room.layers[n][y][x] for n in R.LAYERS) for x in range(room.width)] for y in range(room.height)]
    pr = R.picture(cells, built.model.group).clip(0, 255).astype(np.uint8)
    pairs = grade(learned, rooms, built.map, cells, built.model.group, built.dx, built.dy)
    if pairs:
        import color_grade
        import room_grades as RC
        colors, back = np.unique(pr.reshape(-1, 3), axis=0, return_inverse=True)
        dry = np.repeat(np.repeat([[not c[R.LAYERS.index(R.WATER[0])] for c in row] for row in cells], 16, 0), 16, 1)
        painted = np.asarray(color_grade.move(colors.astype(float), pairs, RC.NEAR)).clip(0, 255).astype(np.uint8)
        pr = np.where(dry[..., None], painted[back.ravel()].reshape(pr.shape), pr)
    if built.far:
        for y in range(room.height):
            for x in range(room.width):
                if not any(cells[y][x]):
                    pr[y * 16:y * 16 + 16, x * 16:x * 16 + 16] = (90, 0, 40)
    area = -built.dx, -built.dy, room.width - built.dx, room.height - built.dy
    Image.fromarray(np.hstack([picture(rooms, built.map, area), pr])).save(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom", help="the mod's ROM, or 'eval'")
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args(argv)
    van_data = open(F4.vanilla_rom_path(), "rb").read()
    learned = Learned(van_data)
    if a.rom == "eval":
        res = evaluate(learned, [int(m) for m in a.rest])
        for m, r in res.items():
            print(f"{m:3d}: {r[0]:4d} cells, walk {r[1] / r[0]:.0%}, tiles {r[2] / r[0]:.0%}, none {r[3]}")
        tot = [sum(r[i] for r in res.values()) for i in range(4)]
        print(f"all: {tot[0]} cells, walk {tot[1] / tot[0]:.1%}, tiles {tot[2] / tot[0]:.1%}, none {tot[3]}")
        return
    rooms, maps = changed(open(a.rom, "rb").read(), learned)
    os.makedirs(a.rest[0], exist_ok=True)
    for m in [int(m) for m in a.rest[1:]] or maps:
        b = learned.build(rooms, m)
        sheet(learned, rooms, b, os.path.join(a.rest[0], f"room_{m:03d}.png"))
        print(m, rooms.key(m), b.model.group, "like", b.like, "unknown", b.room.unknown, "guessed", b.room.guessed, "far",
              rooms.scenery(m), "veil", rooms.veil(m), "liquid", rooms.liquid(m), "new tiles",
              sum(v >= NEW for v in rooms.names(rooms.key(m)[0]).values()), "water", b.water and next(
                  (p["value"] for p in b.water.get("properties", ()) if p["name"] == "custom_water_color"), "the game's"),
              "levels", 1 + b.levels.two, "lost", b.lost, "size", b.room.width, b.room.height, "at", b.dx, b.dy, flush=True)


if __name__ == "__main__":
    main()
