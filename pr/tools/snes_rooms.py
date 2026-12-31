"""SNES rooms -> new Pixel Remaster maps: the PR's tiles for an SNES layout, and the files of a new map.

The PR redrew FF6's maps on 16 px atlases (one or more per map group: package.json "texture", e.g.
map353 for the Veldt cave), keeping the SNES's grid: each SNES cell became a stack of up to four PR
tiles (BottomLayer, GroundLayer, UpperLayer, CeilLayer) plus a collision value (the map's one
collision layer, GroundCollision or UpperCollision: 0 = walkable, 1 = blocked, 2-11 = the PR's
special cells). The PR draws the whole SNES layout on each of its room maps but makes only that
room walkable. So an SNES room the PR never had (a mod's new room, drawn with a vanilla tileset)
can be redrawn from what the PR did with the same SNES tiles elsewhere:

    import snes_rooms as R
    model = R.model(rom, m)                         # learned from the vanilla rooms that look like map m
    room = model.convert(bg1_rows, bg2_rows, R.tile_props(rom, m))
    R.write_map(out, model.group, "Map_30761_6", map_id=806, script_id=629, like="Map_30761_1",
                room=room, objects=[...])           # a Magicite folder with the new map
    R.clone_map(out, "Map_20071_10", "Map_20071_28", ...)   # a copy of a PR map, new objects
    R.render(room, "room.png")                      # a picture of it (the game's atlases, read only)

How a stack is chosen (`Model`): tiers of vanilla rooms, closest look first: the same SNES graphics
(map properties bytes 7-12), the same tilesets and graphics sets, the same two tilesets (a mod that
swapped a graphics set keeps the vanilla tileset's structure), the same BG1 tileset. Within a tier,
the BG1 tile with its four neighbours (the PR draws a wall's top row, a corner, a shadow
differently), then (BG1, BG2), then BG1 alone. Stacks are kept as atlas-local references (atlas
name, tile number) so rooms from several PR maps teach one model; a model writes into one map group
and keeps to the atlases that group has. Collision: (BG1, BG2, the tile's SNES properties), then
(BG1, properties), then the SNES properties alone over every vanilla room (`tile_props`: the
passability bytes the SNES field code uses; they alone decide 92% of the PR's collision).

Measured (`python tools/snes_rooms.py eval`): see `evaluate`.
New map ids and script ids must not be the game's (map.csv, map_script.csv): the caller picks them.
"""
import collections
import copy
import functools
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import kitpath  # noqa: E402,F401
except ImportError:   # the kit repository alone has none (its tools are already on the path)
    pass
import prdata as P  # noqa: E402
import snes_maps as SM  # noqa: E402

LAYERS = ("BottomLayer", "GroundLayer", "UpperLayer", "CeilLayer")      # (a game with others sets its own: ff4_maps.use_ff4)
WATER = ()          # those of them the remaster keeps in a map's WaterGroup: masks its water shader draws by
WATER_LOOK = ((0, 0, 0), (190, 220, 255), (20, 60, 130))      # picture()'s stand-in for the shader: shore, falls, water
RES = "Assets/GameAssets/Serial/Res/Map"
MASTER = "Assets/GameAssets/Serial/Data/Master"
FLIPS = 0xE0000000   # Tiled's flip bits on a gid
TWIN = 3        # two tiles whose pixels differ by less on average (of 255, by alpha) are one picture,
SPARSE = 20     # and the ones that show anything by less than this: a tile of a few pixels is mostly like any other
DARK = 40           # an SNES picture with no brighter color shows nothing: the void around a room


# --- SNES side -------------------------------------------------------------------------------------
def graphics(rom, m, base=SM.PROPS):
    """The bytes that decide how a map's SNES tiles look (graphics sets + tilesets)."""
    return bytes(rom[base + 33 * m + 7:base + 33 * m + 13])


def look(g):
    """Map properties bytes 7-12 unpacked as the field code does (C0/2690, C0/27D8): four 7-bit
    graphics sets, BG3 graphics, the BG1 tileset ((word 11) >> 2 & 0x7F), the BG2 tileset (byte
    12 >> 1)."""
    v = int.from_bytes(g[:4], "little")
    return {"sets": tuple(v >> 7 * k & 0x7F for k in range(4)), "bg3": v >> 28 | (g[4] & 3) << 4,
            "ts1": (g[4] | g[5] << 8) >> 2 & 0x7F, "ts2": g[5] >> 1}


def tiers(g):
    """The keys of a look, closest first (see the module notes)."""
    lk = look(g)
    return [("graphics", bytes(g)), ("sets", (lk["ts1"], lk["ts2"], lk["sets"])), ("tilesets", (lk["ts1"], lk["ts2"])),
            ("bg1", lk["ts1"])]


def tile_props(rom, m, props=SM.PROPS):
    """A map's SNES tile properties (snes_maps.tile_props): per BG1 tile (low, high) bytes."""
    return SM.tile_props(rom, m, props)


def _shape(rows, props, x, y):
    """Which of the 4 cells N, S, W, E of (x, y) are SNES walls (1), not (0), off the layout (2)."""
    if props is None:
        return None
    h, w = len(rows), len(rows[0])
    get = lambda xx, yy: (props[rows[yy][xx]][0] == SM.WALL) if 0 <= yy < h and 0 <= xx < w else 2
    return (int(get(x, y - 1)), int(get(x, y + 1)), int(get(x - 1, y)), int(get(x + 1, y)))


def _around(rows, x, y):
    """The BG1 tiles N, S, W, E of (x, y) (-1 off the layout)."""
    h, w = len(rows), len(rows[0])
    get = lambda xx, yy: rows[yy][xx] if 0 <= yy < h and 0 <= xx < w else -1
    return (get(x, y - 1), get(x, y + 1), get(x - 1, y), get(x + 1, y))


# --- PR side ---------------------------------------------------------------------------------------
def group_of(pr_map):
    """The asset group (Magicite folder, e.g. map_20071) a vanilla PR map is in."""
    rel = os.path.relpath(SM.pr_tilemaps()[pr_map], P.VANILLA)
    return rel.replace("\\", "/").split("/")[0]


_textures = {}


def group_textures(group):
    """The atlases a map group's package.json lists."""
    if group not in _textures:
        import glob
        names = set()
        for p in glob.glob(os.path.join(P.VANILLA, group, *RES.split("/"), "*", "package.json")):
            with open(p, encoding="utf-8") as f:
                names |= {t["name"] for t in json.load(f).get("texture", [])}
        _textures[group] = names
    return _textures[group]


atlas_of = P.atlas_of


# One atlas can be another image in each map group that has it: its first tiles are the same, the lamps, furniture and
# moving tiles added past them often aren't. So a tile that is another drawing in a group than in the atlas's first group
# is learned as ("map057@map_20371", 253); `_mine` gives it back to the groups that have it.
def variants():
    """{atlas: {map group: the tiles that are another drawing there}} (kept with vcache's files)."""
    global _variants
    if _variants is None:
        import pr_images
        import vcache
        game = os.path.isdir(P.VANILLA) and pr_images.bundle_folder(GAME)
        import keep
        doc = {} if not game else keep.apart("atlas_variants", (vcache.stamp(), GAME), "snes_rooms", "_variants_of", GAME, P.VANILLA) \
            if keep.on() else vcache.cached("atlas_variants_v2", _find_variants)
        _variants = {name: {g: frozenset(ns) for g, ns in groups.items()} for name, groups in doc.items()}
    return _variants


_variants = None


def _variants_of(game, vanilla):
    """_find_variants in a process of its own (keep.apart), which starts with FF VI's folders: an FF IV or V port's are
    given to it. (Without them a port with PRKIT_KEEP set learned FF IV's rooms from FF VI's pictures.)"""
    global GAME
    GAME, P.VANILLA = game, vanilla
    return _find_variants()


def _find_variants():
    import pr_images
    groups_of = collections.defaultdict(list)
    for group in sorted({group_of(pr) for pr in SM.pr_tilemaps()}):
        for name in group_textures(group):
            groups_of[name].append(group)
    shared = {name for name, groups in groups_of.items() if len(groups) > 1}
    images = collections.defaultdict(dict)          # atlas -> {its picture: the groups with it}
    for group in sorted({g for name in shared for g in groups_of[name]}):
        try:
            found = pr_images.textures(pr_images.bundle_for(GAME, group))
        except FileNotFoundError:
            continue
        for name in shared & set(found):
            images[name].setdefault(found[name], []).append(group)
    out = {}
    for name, pictures in images.items():
        if len(pictures) > 1:
            first, *others = pictures.items()
            base = dict(_atlas_tiles(first[0]))
            for picture_, groups in others:
                own = dict(_atlas_tiles(picture_))
                other = sorted(n for n in set(base) | set(own) if not _same_drawing(base.get(n), own.get(n)))
                if other:
                    out.setdefault(name, {}).update({g: other for g in groups})
    return out


def _same_drawing(a, b):
    """Whether two tiles (_atlas_tiles; None: an empty one) are one drawing, in whatever colors. A tile with next to
    nothing on it, a rail's last pixels, passes for an empty one."""
    if a is None or b is None:
        return all(t is None or (t[:, 3] > 127).mean() <= .1 for t in (a, b))
    both = (a[:, 3] > 127) & (b[:, 3] > 127)
    if ((a[:, 3] > 127) != (b[:, 3] > 127)).mean() > .1:
        return False
    if not both.any():
        return True
    x, y = (t[both, :3].mean(1) for t in (a, b))
    x, y = x - x.mean(), y - y.mean()
    if max(x.std(), y.std()) < 8:       # flat
        return True
    return float((x * y).mean()) > .5 * float(x.std() * y.std())


def _learned(ref, group):
    """A tile of a map group's as the learned tables name it."""
    return (f"{ref[0]}@{group}", ref[1]) if ref and ref[1] in variants().get(ref[0], {}).get(group, ()) else ref


def _image(name):
    """The atlas texture a learned tile's atlas name means."""
    name, _, group = name.partition("@")
    others = variants().get(name)
    if others and not group:
        group = min(g for g in {group_of(pr) for pr in SM.pr_tilemaps()} if name in group_textures(g) and g not in others)
    return group_atlas(group, name) if group else atlas(name)


def _mine(ref, group):
    """The tile that a learned name stands for in `group`, if the group has that drawing; None if not."""
    name, _, origin = ref[0].partition("@")
    if group and origin != group and (origin or ref[1] in variants().get(name, {}).get(group, ())):
        return None
    return name, ref[1]


def _tsets(tm):
    return sorted(((ts["firstgid"], atlas_of(ts)) for ts in tm["tilesets"]), reverse=True)


def _ref(gid, tsets):
    """A gid -> (atlas name, tile number | flip bits), or 0."""
    if not gid:
        return 0
    raw = gid & ~FLIPS
    for first, name in tsets:
        if raw >= first:
            return (name, (raw - first) | (gid & FLIPS))
    return 0


_tileset_entries = {}
# which PR maps a learning step read, in order (samples() -> _cells), so a learned Tiles read from disk can register
# the same tileset entries an uncached run would have: 77 of FF6's 173 atlases have entries that differ between maps
# (tile animations, a few images), so the first map that registers an atlas decides what room_tilesets writes
_tilesets_of = {}     # PR map -> its tilemap's "tilesets" (pr_cells)
_reach = {}           # samples() key -> the PR map it read (_cells), or absent
_reach_log = None     # a list while a learning step records


def _back_to_front(b, a, forms):
    """BG2's and BG1's tile as the SNES draws them: [(tile, its formations, the priority bit of the quarters to draw)]."""
    return [(tile, form, front) for front in (0, 1) for tile, form in ((b, forms[1]), (a, forms[0]))
            if tile is not None and 0 <= tile < 256]


class Look:
    """What an SNES map's tiles look like: its graphics sets in VRAM as the field code loads them
    (C0/2690: set 0 at chars 0-255, 1 at 256-383, 2 at 384-511, 3 at 512-767; data DF/DB00 + the
    3-byte pointers at the ROM's gfx_ptrs), its palette (props byte 25: 128 colours at `palettes`)
    and its two tilesets' 16x16 formations (DF/BA00). `cell(a, b)`: the 16x16 picture of a cell (BG2
    tile b under BG1 tile a, but over it where only b has the priority bit: a pillar's shaft, the
    dark past a door) as RGB bytes, black where both are clear; `key(a, b)` a short hash of it: two
    cells with one key look the same on the SNES, whatever their tile numbers."""

    def __init__(self, rom, m, t=None):
        t = t or SM.US
        p = SM.properties(rom, m, t.props)
        lk = look(graphics(rom, m, t.props))
        self.vram = bytearray(0x6000)
        for k, (at, size) in enumerate(((0, 0x2000), (0x2000, 0x1000), (0x3000, 0x1000), (0x4000, 0x2000))):
            ptr = int.from_bytes(rom[t.gfx_ptrs + 3 * lk["sets"][k]:t.gfx_ptrs + 3 * lk["sets"][k] + 3], "little")
            snes = 0xDFDB00 + ptr
            src = SM._file_offset((snes >> 16 & 0xFF) << 16 | snes & 0xFFFF)
            self.vram[at:at + size] = bytes(rom[src:src + size]).ljust(size, bytes(1))
        raw = rom[t.palettes + 256 * p["palette"]:t.palettes + 256 * p["palette"] + 256]
        self.pal = []
        for i in range(128):
            c = raw[2 * i] | raw[2 * i + 1] << 8
            self.pal.append(None if i % 16 == 0 else bytes(((c & 31) << 3, (c >> 5 & 31) << 3, (c >> 10 & 31) << 3)))
        self.forms = (SM.tileset(rom, lk["ts1"]), SM.tileset(rom, lk["ts2"]))
        self._chars, self._cells, self._keys, self._signatures = {}, {}, {}, {}

    def _char(self, n):
        if n not in self._chars:
            b = self.vram[32 * n:32 * n + 32] if 32 * n + 32 <= len(self.vram) else bytes(32)
            px = []
            for y in range(8):
                p0, p1, p2, p3 = b[2 * y], b[2 * y + 1], b[16 + 2 * y], b[17 + 2 * y]
                px.append([(p0 >> 7 - x & 1) | (p1 >> 7 - x & 1) << 1 | (p2 >> 7 - x & 1) << 2 | (p3 >> 7 - x & 1) << 3
                           for x in range(8)])
            self._chars[n] = px
        return self._chars[n]

    def cell(self, a, b):
        k = (a, b)
        if k not in self._cells:
            img = [bytes(3)] * 256
            for tile, form, front in _back_to_front(b, a, self.forms):
                f = form[tile]
                for q in range(4):
                    w = f[q] | f[q + 4] << 8
                    if w >> 13 & 1 != front:
                        continue
                    px = self._char(w & 0x3FF)
                    pal = (w >> 10 & 7) * 16
                    for y in range(8):
                        row = px[7 - y if w & 0x8000 else y]
                        for x in range(8):
                            c = self.pal[pal + row[7 - x if w & 0x4000 else x]]
                            if c is not None:
                                img[(8 * (q // 2) + y) * 16 + 8 * (q % 2) + x] = c
            self._cells[k] = b"".join(img)
        return self._cells[k]

    def key(self, a, b):
        k = (a, b)
        if k not in self._keys:
            import hashlib
            self._keys[k] = hashlib.blake2b(self.cell(a, b), digest_size=8).digest()
        return self._keys[k]

    def signature(self, a, b):
        """A coarse picture: the mean colour of each 4x4 block (48 numbers), for the nearest look."""
        if (a, b) in self._signatures:
            return self._signatures[a, b]
        c = self.cell(a, b)
        out = []
        for by in range(4):
            for bx in range(4):
                tot = [0, 0, 0]
                for y in range(4):
                    for x in range(4):
                        i = ((by * 4 + y) * 16 + bx * 4 + x) * 3
                        tot[0] += c[i]
                        tot[1] += c[i + 1]
                        tot[2] += c[i + 2]
                out += [v // 16 for v in tot]
        self._signatures[a, b] = tuple(out)
        return self._signatures[a, b]


_looks = {}


def look_of(rom, m, t=None):
    """The Look of map m (shared by every map with the same graphics and palette)."""
    t = t or SM.US
    key = (P.image_key(rom), graphics(rom, m, t.props), SM.properties(rom, m, t.props)["palette"], t.gfx_ptrs, t.palettes)
    if key not in _looks:
        _looks[key] = Look(rom, m, t)
    return _looks[key]


def pr_cells(pr_map):
    """A PR map's per-cell ((Bottom, Ground, Upper, Ceil refs), collision) rows and its tilemap JSON.
    A ref is (atlas, tile | flips) or 0. The collision is the map's collision layer (a few maps have
    two: a cell walkable on either is walkable)."""
    path = SM.pr_tilemaps()[pr_map]
    lay = SM.pr_layers(path)
    with open(os.path.join(os.path.dirname(path), "collision.json"), encoding="utf-8") as f:
        c = json.load(f)
    colls = []

    def walk(ls):
        for layer in ls:
            if layer.get("type") == "tilelayer":
                colls.append([layer["data"][r * layer["width"]:(r + 1) * layer["width"]] for r in range(layer["height"])])
            walk(layer.get("layers", []))
    walk(c.get("layers", []))
    with open(path, encoding="utf-8") as f:
        tm = json.load(f)
    for ts in tm["tilesets"]:
        _tileset_entries.setdefault(atlas_of(ts), ts)
    _tilesets_of.setdefault(pr_map, tm["tilesets"])
    H, W = tm["height"], tm["width"]
    ts = _tsets(tm)
    z = [[0] * W for _ in range(H)]

    def coll_row(y):
        layers = [cl[y] for cl in colls if y < len(cl)]
        if len(layers) == 1 and len(layers[0]) >= W:
            return layers[0][:W]
        out = []
        for x in range(W):
            vals = [row[x] for row in layers if x < len(row)]
            out.append(1 if not vals else 0 if 0 in vals else vals[0])
        return out
    drawn = [lay.get(n, z) for n in LAYERS]
    refs = {gid: _ref(gid, ts) for gid in {gid for rows in drawn for row in rows for gid in row}}
    rows = [list(zip(zip(*([refs[gid] for gid in rows[y][:W]] for rows in drawn), strict=True), coll_row(y), strict=True))
            for y in range(H)]
    return rows, tm


_cells_cache = {}


def _cells(pr):
    if pr not in _cells_cache:
        _cells_cache[pr] = pr_cells(pr)
    return _cells_cache[pr]


def active(cells, border=2):
    """The cells a PR room shows: its walkable cells and what borders them (`border` tiles)."""
    H, W = len(cells), len(cells[0])
    walk = {(x, y) for y in range(H) for x in range(W) if cells[y][x][1] == 0 and any(cells[y][x][0])}
    return {(x + a, y + b) for x, y in walk for a in range(-border, border + 1) for b in range(-border, border + 1)
            if 0 <= x + a < W and 0 <= y + b < H}


# --- learning --------------------------------------------------------------------------------------
class Room:
    """A converted room: layers {name: rows of refs (atlas, tile) or 0}, collision rows."""

    def __init__(self, width, height, layers, collision, unknown, guessed=0):
        self.width, self.height = width, height
        self.layers, self.collision, self.unknown = layers, collision, unknown
        self.guessed = guessed   # cells drawn from a looser rule (a tile seen without its neighbourhood)

    def atlases(self):
        return sorted({r[0] for rows in self.layers.values() for row in rows for r in row if r})


_best_cache = {}


def _best_for(tiles, key, counter, group, ok):
    """_most(counter, ok) for a picture, kept per (Tiles, picture, group and its atlases)."""
    k = (id(tiles), key, group)
    if k not in _best_cache:
        _best_cache[k] = _most(counter, ok)
    return _best_cache[k]


def _most(counter, ok=None):
    """The value counted most (the first of those counted as often) that is `ok`."""
    if not counter:
        return None
    first = max(counter, key=counter.__getitem__)       # (nearly always the answer: no need to sort them all)
    if ok is None or ok(first):
        return first
    for v, _ in counter.most_common()[1:]:
        if ok is None or ok(v):
            return v
    return None


class Tiles:
    """Counts from vanilla cells: the PR stack by (BG1, BG2, neighbours), (BG1, BG2), BG1; the
    collision by (BG1, BG2, SNES properties), (BG1, properties), properties."""
    # (each named in full: what is kept of these stands on the code that ran, and a name worked out, getattr(self, name),
    # could be any code's: keep_code.py)
    TABLES = {"ctx": lambda t: t.ctx, "shape": lambda t: t.shape, "pair": lambda t: t.pair, "single": lambda t: t.single,
              "vis": lambda t: t.vis, "vis_shape": lambda t: t.vis_shape, "coll_pair": lambda t: t.coll_pair,
              "coll_tile": lambda t: t.coll_tile, "coll_props": lambda t: t.coll_props}

    def __init__(self):
        self.ctx, self.shape, self.pair, self.single, self.vis, self.vis_shape, self.coll_pair, self.coll_tile, \
            self.coll_props = (collections.defaultdict(collections.Counter) for _ in self.TABLES)
        self.cells = 0
        self.groups = collections.Counter()
        self.signatures = {}      # vis key -> coarse picture (Look.signature)

    def add(self, a, b, around, prop, stack, coll, group=None, shape=None, vis=None):
        self.ctx[(a, b) + around][stack] += 1
        if shape is not None:
            self.shape[(a, b) + shape][stack] += 1
        if vis is not None:
            self.vis[vis[0]][stack] += 1
            self.signatures[vis[0]] = vis[1]
            if shape is not None:
                self.vis_shape[(vis[0],) + shape][stack] += 1
        self.pair[(a, b)][stack] += 1
        self.single[a][stack] += 1
        if coll is not None:      # None: a cell the PR blocks only because its room ends there
            self.coll_pair[(a, b, prop)][coll] += 1
            self.coll_tile[(a, prop)][coll] += 1
            self.coll_props[prop][coll] += 1
        self.cells += 1
        if group:
            self.groups[group] += 1

    def void(self):
        """The tiles that alone make a cell the SNES shows dark."""
        if not hasattr(self, "_void"):
            self._void = set()
            for key, counter in self.vis.items():
                if max(self.signatures.get(key) or (255,)) < DARK:
                    self._void |= {refs.pop() for refs in ({r for r in stack if r} for stack in counter) if len(refs) == 1}
        return self._void

    def merge(self, other):
        for table in self.TABLES.values():
            mine = table(self)
            for k, c in table(other).items():
                sums = mine[k]
                for what, n in c.items():       # (Counter.update asks every small counter what it is)
                    sums[what] = sums.get(what, 0) + n
        self.cells += other.cells
        self.groups.update(other.groups)
        self.signatures.update(other.signatures)
        return self

    def _get(self, table, key, exclude):
        c = self.TABLES[table](self).get(key)
        if c and exclude is not None:
            e = self.TABLES[table](exclude).get(key)
            if e:
                c = c - e
        return c or None

    def stack(self, a, b, around=None, ok=None, exclude=None, shape=None):
        """(PR stack or None, how: 0 neighbourhood (the 4 tiles around), 1 BG1+BG2 with which neighbours
        are walls (the PR draws a room's edge into the SNES void beside it), 1 BG1+BG2, 2 BG1 alone,
        3 none)."""
        for how, (table, key) in ((0, ("ctx", (a, b) + around if around else None)),
                                  (1, ("shape", (a, b) + shape if shape else None)), (1, ("pair", (a, b))),
                                  (2, ("single", a))):
            if key is None:
                continue
            c = self._get(table, key, exclude)
            s = _most(c, ok) if c else None
            if s is not None:
                return s, how
        return None, 3

    def collision(self, a, b, prop, exclude=None, props_only=False):
        keys = (("coll_props", prop),) if props_only else \
            (("coll_pair", (a, b, prop)), ("coll_tile", (a, prop)), ("coll_props", prop))
        for table, key in keys:
            c = self._get(table, key, exclude)
            if c:
                return _most(c)
        return None


_samples = {}


def samples(rom, m, pr, dx, dy, t=None):
    """A vanilla pair's learning cells: Tiles over the PR room's shown cells (cached)."""
    key = (P.image_key(rom), m, pr, dx, dy)
    if key in _samples:
        if _reach_log is not None and key in _reach:
            _reach_log.append(_reach[key])
        return _samples[key]
    tiles = Tiles()
    _samples[key] = tiles
    if pr not in SM.pr_tilemaps():
        return tiles
    bg1, bg2 = SM.layout(rom, m, 0, t=t), SM.layout(rom, m, 1, t=t)
    if bg1 is None:
        return tiles
    tp = tile_props(rom, m, t.props if t else SM.PROPS)
    _reach[key] = pr
    if _reach_log is not None:
        _reach_log.append(pr)
    cells, _ = _cells(pr)
    group = group_of(pr)
    named = functools.lru_cache(None)(lambda ref: _learned(ref, group))
    wk = SM.pr_walkable(pr)
    lk = look_of(rom, m, t)
    for (x, y) in active(cells):
        refs, coll = cells[y][x]
        sx, sy = x - dx, y - dy
        if not (0 <= sy < len(bg1) and 0 <= sx < len(bg1[0])) or not any(refs):
            continue
        b = bg2[sy][sx] if bg2 and sy < len(bg2) and sx < len(bg2[0]) else None
        a = bg1[sy][sx]
        if coll != 0 and cut(bg1, tp, wk, sx, sy, dx, dy):
            coll = None
        refs = tuple(named(ref) for ref in refs)
        tiles.add(a, b, _around(bg1, sx, sy), tp[a], refs, coll, group, _shape(bg1, tp, sx, sy),
                  (lk.key(a, b), lk.signature(a, b)))
    return tiles


def cut(bg1, tp, wk, sx, sy, dx, dy):
    """Whether a cell the PR blocks is one the SNES walks on that leads on past the PR room (the PR
    split the SNES map into rooms there): passable itself, with a passable neighbour outside the
    room's walkable cells. Such cells teach nothing about collision and aren't judged on it."""
    if tp[bg1[sy][sx]][0] == SM.WALL:
        return False
    for nx, ny in ((sx + 1, sy), (sx - 1, sy), (sx, sy + 1), (sx, sy - 1)):
        if 0 <= ny < len(bg1) and 0 <= nx < len(bg1[0]) and tp[bg1[ny][nx]][0] != SM.WALL and                 (nx + dx, ny + dy) not in wk:
            return True
    return False


def learn(rom, pairs, t=None, into=None):
    """Tiles from (SNES map, PR map, dx, dy) pairs (snes_maps.pr_maps gives them)."""
    tiles = into or Tiles()
    for m, pr, dx, dy in pairs:
        tiles.merge(samples(rom, m, pr, dx, dy, t))
    return tiles


TRAIN_WALK = 0.85   # pairs learned from: the PR walks where the SNES walks on 85%+ of its walkable cells


class Vanilla:
    """The vanilla rooms to learn from (snes_maps pairs found by chests, exits or tiles, walking
    where the SNES walks: not the 'layout' copies), grouped by every look tier; Tiles per tier key
    built on demand."""

    def __init__(self, us=None):
        import ff6snes as S
        self.us = us if us is not None else S.rom_bytes(P.VANILLA_ROM)
        self.pairs = collections.defaultdict(list)
        self.by_key = collections.defaultdict(list)
        for m, ms in SM.table().items():
            if m < 3:
                continue
            for mt in ms:
                walk = mt.walk or [None, 0]
                if mt.how != "layout" and not mt.scene and mt.pr in SM.pr_tilemaps() and                         (walk[0] is None or walk[1] < 8 or walk[0] >= TRAIN_WALK):
                    self.pairs[m].append((m, mt.pr, mt.dx, mt.dy))
            if self.pairs[m]:
                for key in tiers(graphics(self.us, m)):
                    self.by_key[key].append(m)
        self._tiles = {}
        self._all = None
        self._disk = None     # the learned Tiles kept on disk (_load), and whether this process added any
        self._dirty = False
        self._apart = None    # what _learn_apart learned (a test run's: keep.py)

    # The learned Tiles depend only on the vanilla ROM, the vanilla folder, the snes_maps pairs and this code, and
    # learning them took most of a minute in every process that converts a room (the mod's port: the Kaiser room;
    # the ROM-hack mod's maps). They're kept beside vcache's files (pr/cache/snes_rooms_tiles.pickle), keyed by all of
    # those inputs (any change: learned again), written once at exit (aside, then moved in). SNES_ROOMS_NOCACHE=1
    # skips the file (architecture roadmap item 6, 2026-11-20).
    def _fingerprint(self):
        import hashlib
        import vcache
        h = hashlib.sha1(b"snes_rooms tiles 2;")   # 2: with the tileset registrations
        h.update(hashlib.sha1(bytes(self.us)).digest())
        h.update(vcache.stamp().encode())
        srcs = [os.path.join(HERE, n) for n in ("snes_rooms.py", "snes_maps.py", "ff6snes.py", "prdata.py")]
        for f in srcs + [SM.DATA_FILE, SM.OVERRIDES_FILE]:
            try:
                with open(f, "rb") as fh:
                    h.update(fh.read())
            except OSError:
                h.update(b"-")
        h.update(repr(TRAIN_WALK).encode())
        return h.hexdigest()

    @staticmethod
    def _disk_path():
        import vcache
        return os.path.join(vcache.folder(), "snes_rooms_tiles.pickle")

    def _load(self):
        if self._disk is not None:
            return
        self._disk = {"fp": None, "tiles": {}, "every": None}
        if os.environ.get("SNES_ROOMS_NOCACHE"):
            return
        import pickle
        self._disk["fp"] = fp = self._fingerprint()
        try:
            with open(self._disk_path(), "rb") as f:
                doc = pickle.load(f)
            if isinstance(doc, dict) and doc.get("fp") == fp:
                self._disk = doc
        except Exception:   # missing, half-written by a crash, or from older code: learn again
            pass

    def _changed(self):
        if not self._dirty and not os.environ.get("SNES_ROOMS_NOCACHE"):
            import atexit
            atexit.register(self._save)
        self._dirty = True

    def _save(self):
        import pickle
        path = self._disk_path()
        tmp = f"{path}.{os.getpid()}.tmp"
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(tmp, "wb") as f:
                pickle.dump(self._disk, f, protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(tmp, path)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass

    # each learned Tiles is kept as its pickle, taken as it's learned (nothing done with it later reaches the file),
    # and read back only when a process asks for that key
    def _recorded(self, learn_it):
        """learn_it() with the PR maps it reads recorded: (its result, the pickled [(PR map, its tilesets)])."""
        import pickle
        global _reach_log
        outer, _reach_log = _reach_log, []
        try:
            t = learn_it()
            prs = list(dict.fromkeys(_reach_log))
        finally:
            log, _reach_log = _reach_log, outer
            if outer is not None:
                outer.extend(log)
        reg = [(pr, _tilesets_of.get(pr) or []) for pr in prs]
        return t, pickle.dumps(reg, protocol=pickle.HIGHEST_PROTOCOL)

    @staticmethod
    def _replay(reg_bytes):
        """Register the tileset entries a learning step's PR maps registered, in its order (setdefault: an atlas an
        earlier map registered keeps that map's entry, as in an uncached run)."""
        import pickle
        for pr, tss in pickle.loads(reg_bytes) if reg_bytes else []:
            _tilesets_of.setdefault(pr, tss)
            for ts in tss:
                _tileset_entries.setdefault(atlas_of(ts), ts)

    def _learned(self, what, learn_it):
        """_recorded(learn_it), or in a test run an earlier one's, learned by the same code (keep.py). Only for the
        vanilla game's own bytes: another ROM's rooms are learned here."""
        import ff6snes as S
        import keep
        import vcache
        if not keep.on() or bytes(self.us) != bytes(S.rom_bytes(P.VANILLA_ROM)):
            return self._recorded(learn_it)
        import pickle
        if self._apart is None:      # (all of it at once: the pairs' samples are most of the work, and tiers share them)
            self._apart = keep.apart("room_tiles", (hashlib.sha1(bytes(self.us)).hexdigest(), vcache.stamp()),
                                     "snes_rooms", "_learn_apart")
        b, reg = self._apart[what]
        self._replay(reg)
        return pickle.loads(b), reg

    def tiles(self, key):
        if key not in self._tiles:
            import pickle
            self._load()
            b = self._disk["tiles"].get(key)
            regs = self._disk.setdefault("regs", {})
            if b is not None and key in regs:
                t = pickle.loads(b)
                self._replay(regs[key])
            else:
                def learn_it():
                    t = Tiles()
                    for m in self.by_key.get(key, []):
                        learn(self.us, self.pairs[m], into=t)
                    return t
                t, regs[key] = self._learned(("tier", key), learn_it)
                self._disk["tiles"][key] = pickle.dumps(t, protocol=pickle.HIGHEST_PROTOCOL)
                self._changed()
            self._tiles[key] = t
        return self._tiles[key]

    def own(self, m, key=None):
        """What a held-out evaluation of map m must not learn from: its pairs and every other map's on
        the same PR rooms (its story-state twins), among the maps of tier `key` (all maps: None)."""
        prs = {pr for _, pr, _, _ in self.pairs.get(m, [])}
        maps = self.by_key.get(key, []) if key is not None else list(self.pairs)
        return learn(self.us, [p for v in maps for p in self.pairs[v] if p[1] in prs])

    def every(self):
        """Every vanilla room (for the collision by SNES properties alone)."""
        if self._all is None:
            import pickle
            self._load()
            b = self._disk.get("every")
            if b is not None and self._disk.get("every_reg") is not None:
                t = pickle.loads(b)
                self._replay(self._disk["every_reg"])
            else:
                def learn_it():
                    t = Tiles()
                    for m in self.pairs:
                        learn(self.us, self.pairs[m], into=t)
                    return t
                t, self._disk["every_reg"] = self._learned(("every",), learn_it)
                self._disk["every"] = pickle.dumps(t, protocol=pickle.HIGHEST_PROTOCOL)
                self._changed()
            self._all = t
        return self._all


def _learn_apart():
    """{("tier", key) or ("every",): the Tiles of that tier or of every room, pickled, and the tileset entries learning
    them registered (_recorded)}."""
    import gc
    import pickle
    gc.disable()        # (this process ends with it: looking for cycles among millions of small counts is a third of the time)
    v = Vanilla()
    out, same = {}, {}      # (many tiers hold the same rooms: a look's own, and the looser ones no other room joins)
    for what, maps in [(("every",), list(v.pairs))] + [(("tier", key), maps) for key, maps in v.by_key.items()]:
        if tuple(maps) in same:
            out[what] = same[tuple(maps)]
            continue

        def learn_it(maps=maps):
            t = Tiles()
            for m in maps:
                learn(v.us, v.pairs[m], into=t)
            return t
        t, reg = v._recorded(learn_it)
        out[what] = same[tuple(maps)] = pickle.dumps(t, protocol=pickle.HIGHEST_PROTOCOL), reg
    return out


_vanilla = None


def vanilla():
    global _vanilla
    if _vanilla is None:
        _vanilla = Vanilla()
    return _vanilla


def _rank(stack, how):
    """How well a rule of Model's knows a cell: 0 its neighbours too, 1 its picture, 2 its two tiles, 3 BG1's alone."""
    return 9 if stack is None else 1 if how >= 30 else (0, 2, 3)[how % 3]


class Model:
    """A room's converter: tiers of Tiles (closest look first) writing into one map group. A tile
    no tier shows is drawn as the most alike tile that one does (`formation`: the room's SNES
    tileset; most 8x8 parts in common, at least 2 of 4)."""

    def __init__(self, tier_tiles, every, group, exclude=None, formation=None, look=None):
        self.tiers, self.every, self.group = tier_tiles, every, group
        self.textures = group_textures(group) if group else None
        self.exclude = exclude or {}   # a held-out map's own counts per tier key (None: every room)
        self.cells = sum(t.cells for _, t in tier_tiles)
        self.formation = formation
        self.look = look               # the room's own Look: cells matched by their SNES picture
        self._alike, self._near, self._within, self._opened, self._overs, self._mines = {}, {}, {}, {}, {}, {}
        self._oks, self._twins_oks = {}, {}

    def ok(self, stack):
        if stack not in self._oks:
            self._oks[stack] = self.textures is None or all(not r or self.mine(r) for r in stack)
        return self._oks[stack]

    def mine(self, ref):
        """The tile of this group's atlases that a learned name stands for, or None."""
        if ref not in self._mines:
            tile = _mine(ref, self.group)
            self._mines[ref] = tile if tile and (self.textures is None or tile[0] in self.textures) else None
        return self._mines[ref]

    def void(self):
        """The void's tiles, as the tables and as this group's rooms name them."""
        void = self.every.void()
        return void | {tile for tile in map(self.mine, void) if tile}

    def twin(self, ref):
        """A learned `ref` in this group: its own tile, or the same picture (as good as) in one of its atlases (the
        remaster's castles repeat most of their tiles in atlases of their own), or None."""
        if not ref or self.mine(ref):
            return ref and self.mine(ref)
        twins = _twins_of.setdefault((self.group, frozenset(self.textures)), {})
        if ref not in twins:
            import numpy as np
            if None not in twins:
                own = [((name, n), px) for name in sorted(self.textures) if _group_entry(name, self.group)     # a map can load it
                       for n, px in _atlas_tiles(group_atlas(self.group, name))]
                pictures = np.array([px for _, px in own]).reshape(-1, 256, 4)
                twins[None] = [k for k, _ in own], pictures, pictures.mean(1)
            refs, pictures, means = twins[None]
            if ref[0] not in _tiles_of:
                _tiles_of[ref[0]] = dict(_atlas_tiles(_image(ref[0])))
            mine, twins[ref] = _tiles_of[ref[0]].get(ref[1]), None
            if mine is not None and refs:
                near = np.flatnonzero(np.abs(means - mine.mean(0)).mean(1) <= TWIN)      # no other can be
                if len(near):
                    seen = ((pictures[near][..., 3] > 0) | (mine[:, 3] > 0)).sum(1)
                    far = np.abs(pictures[near] - mine).mean(2).sum(1)
                    far = np.where(far <= SPARSE * seen, far / 256, 255)
                    if far.min() <= TWIN:
                        twins[ref] = refs[int(near[far.argmin()])]
        return twins[ref]

    def twins_ok(self, stack):
        if stack not in self._twins_oks:
            self._twins_oks[stack] = all(not r or self.twin(r) for r in stack)
        return self._twins_oks[stack]

    def shows(self, a, b, ok=None):
        """ok() (or that `ok`) for a cell: where the SNES shows more than the dark, a stack that is only the void's tile
        isn't one (no tile at all can be: the sky behind the map)."""
        ok = ok or self.ok
        if not self.look or max(self.look.signature(a, b)) < 96:
            return ok
        void = self.every.void()
        return lambda stack: ok(stack) and (not any(stack) or any(r and r not in void for r in stack))

    def within(self, atlases):
        """This model drawing with `atlases` only (those a map loads already)."""
        atlases = frozenset(atlases)
        if atlases not in self._within:
            m = copy.copy(self)
            m.textures, m._alike, m._near, m._within, m._overs, m._mines = atlases, {}, {}, {}, {}, {}
            m._oks, m._twins_oks = {}, {}
            m.__dict__.pop("_pics", None)
            self._within[atlases] = m
        return self._within[atlases]

    def redraw(self, a, b, around, shape, atlases):
        """stack() for a cell of a map that loads `atlases`: one of theirs (a room keeps one painting's style), unless
        only another atlas of the group has more than the nearest picture for it."""
        s, how = self.within(atlases).stack(a, b, around, shape)
        if s is None or how >= 40:
            s2, how2 = self.stack(a, b, around, shape)
            if s2 is not None and (s is None or how2 < 40):
                return s2, how2
        return s, how

    def _stack(self, a, b, around, shape=None, ok=None):
        """Each rule over every tier before the next, looser rule: an exact (BG1, BG2) pair from a
        room with the same tilesets beats BG1 alone from one with the same graphics (BG2 can carry
        the wall). Rules that read BG2 only from tiers that share the BG2 tileset."""
        levels = (("ctx", (a, b) + around if around else None, 0), ("shape", (a, b) + shape if shape else None, 1),
                  ("pair", (a, b), 1), ("single", a, 2))
        for table, k, how in levels:
            if k is None:
                continue
            for i, (key, t) in enumerate(self.tiers):
                if table != "single" and key[0] == "bg1":
                    continue
                c = t._get(table, k, self.exclude.get(key))
                st = _most(c, ok or self.ok) if c else None
                if st is not None:
                    return st, how + 3 * i
        return None, 99

    def alike(self, a):
        """The known tiles most like tile a (by SNES tile parts), best first."""
        if a not in self._alike:
            out = []
            if self.formation:
                f = self.formation[a]
                known = {k for key, t in self.tiers for k in t.single if t._get("single", k, self.exclude.get(key))}
                scored = sorted(((SM.tile_likeness(f, self.formation[k]), k) for k in known if k != a and 0 <= k < 256),
                                reverse=True)
                out = [k for sc, k in scored if sc >= 2][:4]
            self._alike[a] = out
        return self._alike[a]

    def _visual(self, vis, shape, ok=None):
        """A stack for a cell by its SNES picture (with which neighbours are walls, then alone): in
        the rooms that look like this one first (tier by tier), then in every vanilla room."""
        sources = [(key, t) for key, t in self.tiers] + [(None, self.every)]
        for table, k, how in (("vis_shape", (vis,) + shape if shape else None, 30), ("vis", vis, 31)):
            if k is None:
                continue
            for i, (key, t) in enumerate(sources):
                c = t._get(table, k, self.exclude.get(key))
                st = _most(c, ok or self.ok) if c else None
                if st is not None:
                    return st, how + (2 if key is None else 0)
        return None, 99

    def _pictures(self):
        """[(coarse picture, stack)] of every vanilla picture this group's atlases can draw (once)."""
        if not hasattr(self, "_pics"):
            ex = self.exclude.get(None)
            exv = ex.vis if ex is not None else {}
            self._pics = []
            for k, c in self.every.vis.items():
                if k in exv:
                    c = c - exv[k]
                    if not c:
                        continue
                st = _best_for(self.every, k, c, (self.group, self.textures and frozenset(self.textures)),
                               self.ok) if k not in exv else _most(c, self.ok)
                if st is not None:
                    self._pics.append((self.every.signatures[k], st))
        return self._pics

    def nearest(self, vis, sig):
        """The stack of the vanilla picture nearest to `sig` (coarse colours) among those this
        group's atlases can draw."""
        if vis not in self._near:
            best = None
            for ksig, st in self._pictures():
                d = sum((x - y) * (x - y) for x, y in zip(sig, ksig))
                if best is None or d < best[0]:
                    best = (d, st)
            # no room of this look to learn from: the nearest picture whatever its distance
            cap = 48 * 24 * 24 if self.tiers else None
            self._near[vis] = best[1] if best and (cap is None or best[0] <= cap) else None
        return self._near[vis]

    def _over(self, b, ok):
        """The upper layers' tiles most vanilla cells with BG2 tile b have, whatever their BG1 (a table, a column)."""
        if (b, ok) not in self._overs:
            void, seen, count = set(self.every.void()), collections.defaultdict(set), collections.Counter()
            under = LAYERS.index("UpperLayer")
            for i, (key, t) in enumerate(self.tiers):
                if key[0] == "bg1" or not hasattr(t, "pair"):
                    continue
                if not hasattr(t, "_by_bg2"):
                    t._by_bg2 = collections.defaultdict(list)
                    for a2, b2 in t.pair:
                        t._by_bg2[b2].append(a2)
                for a2 in t._by_bg2.get(b, ()):
                    for st, n in (t._get("pair", (a2, b), self.exclude.get(key)) or {}).items():
                        over = (0,) * under + st[under:]
                        if any(over) and not void.intersection(over) and ok(over):
                            seen[over].add(a2)
                            count[over] += n
                if count:
                    break
            self._overs[b, ok] = max(count, key=lambda o: (len(seen[o]), count[o], str(o)), default=None)
        return self._overs[b, ok]

    def _beside(self, a, b):
        """Whether BG2 tile b shows in a cell with BG1 tile a, in more than a corner."""
        both, alone = self.look.signature(a, b), self.look.signature(a, None)
        return sum(sum(abs(both[i + k] - alone[i + k]) for k in range(3)) >= 48 for i in range(0, 48, 3)) >= 3

    def _known(self, a, b, around, shape, vis, ok):
        """The rules that know the cell; one that knows its BG1 tile alone takes what BG2 has over it from other cells."""
        s, how = self._ruled(a, b, around, shape, vis, ok)
        under = LAYERS.index("UpperLayer")
        if s is not None and how < 30 and how % 3 == 2 and b is not None and self.look and not any(s[under:]) \
                and self._beside(a, b):
            over = self._over(b, self.ok) or self._over(b, self.twins_ok)
            if over:
                s = s[:under] + over[under:]
        return s, how

    def _ruled(self, a, b, around, shape, vis, ok):
        s, how = self._stack(a, b, around, None, ok) if around else (None, 99)
        if s is not None and how % 3 == 0:
            return s, how
        if vis is not None:
            s, how = self._visual(vis, shape, ok)
            if s is not None:
                return s, how
        return self._stack(a, b, None, shape, ok)

    def stack(self, a, b, around, shape=None):
        """The rules in order: the BG1 tile with its 4 neighbours (same look); the cell's SNES picture
        (with which neighbours are walls, then alone: any vanilla room); the tile rules (`_stack`);
        a better one of these from a room of another atlas, where this group has the same tiles (`twin`);
        the nearest picture; the most alike tile."""
        s, how = self._found(a, b, around, shape)
        return s and tuple(self.twin(ref) for ref in s), how

    def _found(self, a, b, around, shape):
        ok = self.shows(a, b)
        vis = self.look.key(a, b) if self.look else None
        s, how = self._known(a, b, around, shape, vis, ok)
        if self.group and self.textures is not None and _rank(s, how):
            s2, how2 = self._known(a, b, around, shape, vis, self.shows(a, b, self.twins_ok))
            if _rank(s2, how2) < _rank(s, how):
                s, how = s2, how2
        if s is None and vis is not None:
            sig = self.look.signature(a, b)
            if not any(sig):                # black: nothing is drawn there
                return (0,) * len(LAYERS), 34
            s = self.nearest(vis, sig)
            if s is not None:
                return s, 40
        if s is None:
            for k in self.alike(a):
                s, how = self._stack(k, b, None, None, ok)
                if s is not None:
                    return s, 50 + how
        return s, how

    def collision(self, a, b, prop):
        for key, t in self.tiers:
            c = t.collision(a, b, prop, self.exclude.get(key))
            if c is not None:
                return c
        c = self.every.collision(a, b, prop, self.exclude.get(None), props_only=True)
        return 1 if c is None else c

    def convert(self, bg1, bg2=None, props=None, trim=3):
        """A room's PR layers (refs) and collision from its BG1 (and BG2) rows; `props`: its
        tile_props. Cells more than `trim` tiles from anywhere walkable are left empty (None keeps
        them), but not a high wall or the rock between two paths, where the screen reaches it and the
        room's look is known; nor the void's own tile, which the PR draws just as far."""
        h, w = len(bg1), len(bg1[0])
        layers = {n: [[0] * w for _ in range(h)] for n in LAYERS}
        coll = [[self.collision(bg1[y][x], bg2[y][x] if bg2 and y < len(bg2) and x < len(bg2[0]) else None,
                                props[bg1[y][x]] if props else None) for x in range(w)] for y in range(h)]
        shown, void = None, set()
        if trim is not None:
            walk = [(x, y) for y in range(h) for x in range(w) if coll[y][x] == 0]
            shown = {(x + a, y + b) for x, y in walk for a in range(-trim, trim + 1) for b in range(-trim, trim + 1)}
            if self.look and self.tiers:
                far = _reached(coll, *self.SCREEN) - shown
                void = {(x, y) for x, y in far if not self.drawn(
                    bg1[y][x], bg2[y][x] if bg2 and y < len(bg2) and x < len(bg2[0]) else None)}
                shown |= far
        unknown = guessed = 0
        holes, dark = [], collections.Counter()
        for y in range(h):
            for x in range(w):
                if shown is not None and (x, y) not in shown:
                    coll[y][x] = 1
                    continue
                b = bg2[y][x] if bg2 and y < len(bg2) and x < len(bg2[0]) else None
                s, how = self.stack(bg1[y][x], b, _around(bg1, x, y), _shape(bg1, props, x, y))
                if (x, y) in void:
                    coll[y][x] = 1
                    if s is None or any(r and r not in self.void() for r in s):
                        continue
                    void.discard((x, y))
                    dark[s] += 1
                if s is None:
                    holes.append((x, y))
                    continue
                guessed += how in (2, 5, 8, 11, 32, 33, 40) or how >= 50
                for n, v in zip(LAYERS, s):
                    layers[n][y][x] = v
        for x, y in void if dark else ():
            for n, v in zip(LAYERS, _most(dark)):
                layers[n][y][x] = v
        for (x, y), s in self.filled(holes, layers, coll, shown).items():
            if s is None:
                unknown += 1
                continue
            guessed += 1
            for n, v in zip(LAYERS, s):
                layers[n][y][x] = v
        for (x, y), ref in self.backed(bg1, bg2, layers).items():
            layers[LAYERS[0]][y][x] = ref
        room = Room(w, h, layers, coll, unknown, guessed)
        room.shown = len(shown & {(x, y) for y in range(h) for x in range(w)}) if shown is not None else w * h
        return room

    SCREEN = 10, 8  # how far from the party the screen reaches, in cells

    def drawn(self, a, b):
        """Whether the SNES shows something in a cell: not one dark color, the void around a room."""
        sig = self.look.signature(a, b)
        return max(sig) >= DARK or any(max(sig[i::3]) != min(sig[i::3]) for i in range(3))

    FILL = 3        # how far a cell without a tile looks for one

    def filled(self, holes, layers, coll, shown):
        """{a cell no rule has a tile for: the stack of the nearest cell, its own row's first, or None}: a gap in a wall
        is that wall, not black. One as walkable, if there is one near."""
        h, w = len(coll), len(coll[0])
        out, holes = {}, set(holes)
        steps = [(d * s, 0) for d in range(1, self.FILL + 1) for s in (-1, 1)] + \
                [(0, d * s) for d in range(1, self.FILL + 1) for s in (-1, 1)]
        for x, y in holes:
            near = [(tuple(layers[n][y + b][x + a] for n in LAYERS), (coll[y + b][x + a] == 0) == (coll[y][x] == 0))
                    for a, b in steps if 0 <= x + a < w and 0 <= y + b < h and (x + a, y + b) not in holes
                    and (shown is None or (x + a, y + b) in shown)]
            near = [(s, same) for s, same in near if any(s)]
            out[x, y] = next((s for s, same in near if same), near[0][0] if near else None)
        return out

    def _open(self, stack, solid_at=.5):
        """The 4x4 blocks (0-15, as Look.signature's) a stack's tiles leave see-through (less than `solid_at` of them
        is there)."""
        if (stack, solid_at) not in self._opened:
            import numpy as np
            solid = np.zeros((4, 4))
            for ref in stack:
                a = group_atlas(self.group, ref[0]) if ref and self.group else None
                if ref and a is None:       # no picture of it: taken as whole
                    solid[:] = 1
                elif ref:
                    cols, n = a[0] // 16, ref[1] & ~FLIPS
                    alpha = np.frombuffer(a[2], np.uint8).reshape(a[1], a[0], 4)[::-1, :, 3]    # from the top
                    tile = alpha[n // cols * 16:n // cols * 16 + 16, n % cols * 16:n % cols * 16 + 16]
                    solid = np.maximum(solid, tile.reshape(4, 4, 4, 4).mean((1, 3)) / 255)
            self._opened[stack, solid_at] = frozenset(int(i) for i in np.flatnonzero(solid.ravel() < solid_at))
        return self._opened[stack, solid_at]

    def backed(self, bg1, bg2, layers):
        """{a cell: the tile to put behind it}: a ledge's edge the mod sets before a rock wall came from a room with the
        sky there, and is clear where the SNES shows the wall (its BG2). The near cell most like it there gives its tile.
        A gap of a pixel or two counts where the SNES shows no dark beside it."""
        if not self.look:
            return {}
        h, w = len(bg1), len(bg1[0])
        stack = [[tuple(layers[n][y][x] for n in LAYERS) for x in range(w)] for y in range(h)]

        def picture_at(x, y):
            return self.look.signature(bg1[y][x], bg2[y][x] if bg2 and y < len(bg2) and x < len(bg2[0]) else None)
        out, void = {}, self.void()
        for y in range(h):
            for x in range(w):
                loose = self._open(stack[y][x], .9) if any(stack[y][x]) and not stack[y][x][0] else ()
                if not loose:
                    continue
                sig = picture_at(x, y)
                gaps = [i for i in loose if max(sig[3 * i:3 * i + 3]) >= DARK]
                if len(gaps) < len(loose):
                    gaps = [i for i in gaps if i in self._open(stack[y][x])]
                if len(gaps) < 2:
                    continue
                best = None
                for b in range(max(0, y - self.FILL), min(h, y + self.FILL + 1)):
                    for a in range(max(0, x - self.FILL), min(w, x + self.FILL + 1)):
                        ref = next((r for r in stack[b][a] if r and r not in void and not self._open((r,))), None)
                        if ref:
                            other = picture_at(a, b)
                            far = sum(abs(sig[k] - other[k]) for i in gaps for k in range(3 * i, 3 * i + 3))
                            if best is None or (far, abs(a - x) + abs(b - y)) < best[0]:
                                best = (far, abs(a - x) + abs(b - y)), ref
                if best:
                    out[x, y] = best[1]
        return out

    def coverage(self, rows, group):
        """How many of the cells in `rows` (BG1) some tier can draw with `group`'s atlases."""
        tex = group_textures(group)
        ok = lambda st: all(not r or (_mine(r, group) or (None,))[0] in tex for r in st)
        counts = collections.Counter(v for row in rows for v in row)
        return sum(n for a, n in counts.items()
                   if any(c and any(ok(st) for st in c)
                          for c in (t._get("single", a, self.exclude.get(key)) for key, t in self.tiers)))


def _reached(coll, dx, dy):
    """The cells within dx across and dy down of a walkable one."""
    import numpy as np
    near = np.array(coll) == 0
    for axis, n in ((1, dx), (0, dy)):
        out = near.copy()
        for k in range(1, n + 1):
            a, b = [slice(None)] * 2, [slice(None)] * 2
            a[axis], b[axis] = slice(k, None), slice(None, -k)
            out[tuple(a)] |= near[tuple(b)]
            out[tuple(b)] |= near[tuple(a)]
        near = out
    return {(int(x), int(y)) for y, x in zip(*np.nonzero(near))}


# Cyan's dream of Doma Castle has the castle's art, and an area, a step count and a sepia look of its own: a mod's room
# drawn like the castle goes to the castle's group, not the dream's
COPY_GROUPS = {"map_30850", "map_30851"}


def groups_by_cells(counts):
    """The map groups of a count ({group: cells}), the one with the most cells first; another place's copy (COPY_GROUPS) last."""
    return sorted(counts, key=lambda gr: (gr in COPY_GROUPS, -counts[gr]))


def model(rom, m, props=SM.PROPS, group=None, exclude_map=None, min_cells=200, rows=None, t=None, rows2=None):
    """The converter for map m of `rom` (a mod's map, read at its own properties table `props`):
    the vanilla tiers that share its look; the map group (or `group`) is the one whose atlases
    draw most of `rows` (the room's BG1, when given), else the one most of the closest tier's
    cells come from. A look no vanilla room the PR drew has (a mod's own graphics) is drawn from
    the nearest SNES pictures, in the group whose pictures are nearest (`group_by_pictures`; needs
    `rows`, and `rows2` = its BG2)."""
    v = vanilla()
    g = graphics(rom, m, props)
    tier_tiles = [(key, v.tiles(key)) for key in tiers(g) if v.by_key.get(key)]
    exclude = None
    if exclude_map is not None:
        exclude = {key: v.own(exclude_map, key) for key, _ in tier_tiles}
        exclude[None] = v.own(exclude_map)
    if group is None:
        for key, tt in tier_tiles:   # not `t`: that's the Tables argument, used below
            counts = tt.groups.copy()
            if exclude is not None:
                counts.subtract(exclude[key].groups)
            counts = +counts
            if sum(counts.values()) >= min_cells:
                group = groups_by_cells(counts)[0]
                break
        else:
            group = next((groups_by_cells(t.groups)[0] for _, t in tier_tiles if t.groups), None)
    lk = look(g)
    try:
        formation = SM.tileset(rom, lk["ts1"])
    except (IndexError, ValueError):
        formation = None
    try:
        lk_obj = look_of(rom, m, t or (SM.US if props == SM.PROPS else SM.Tables(props=props)))
    except (IndexError, ValueError):
        lk_obj = None
    if not tier_tiles and group is None and rows is not None and lk_obj is not None:
        group = group_by_pictures(lk_obj, rows, rows2, v.every())
    mdl = Model(tier_tiles, v.every(), group, exclude, formation, lk_obj)
    if rows is not None and tier_tiles:
        cands = []
        for _, tt in tier_tiles:
            cands += [gr for gr in groups_by_cells(tt.groups) if gr not in cands]
        best = max(cands, key=lambda gr: (mdl.coverage(rows, gr), -cands.index(gr)), default=None)
        if best and best != mdl.group:
            mdl = Model(tier_tiles, v.every(), best, exclude, formation, lk_obj)
    return mdl


def group_by_pictures(lk, rows, rows2, every, k=12):
    """The map group whose vanilla cells look most like a room's: each of the room's distinct cell
    pictures votes (all alike: a floor counts as much as the void around it) for the atlases of its
    k nearest vanilla pictures (by coarse colours), nearer ones more."""
    cells = collections.Counter((rows[y][x], rows2[y][x] if rows2 and y < len(rows2) and x < len(rows2[0]) else None)
                                for y in range(len(rows)) for x in range(len(rows[0])))
    pics = [(sig, key) for key, sig in every.signatures.items()]
    groups_of = {}
    votes = collections.Counter()
    for (a, b), n in cells.most_common(64):
        sig = lk.signature(a, b)
        near = sorted(pics, key=lambda p: sum((x - y) * (x - y) for x, y in zip(sig, p[0])))[:k]
        for rank, (_, key) in enumerate(near):
            if key not in groups_of:
                groups_of[key] = {r[0].partition("@")[0] for st in every.vis[key] for r in st if r}
            for atlas in groups_of[key]:
                votes[atlas] += k - rank
    if not votes:
        return None
    # the atlas most voted for, and the group that has it
    for atlas, _ in votes.most_common():
        for gr in sorted(every.groups):
            if atlas in group_textures(gr):
                return gr
    return None


def evaluate(maps=None, border=1):
    """Held-out accuracy: each vanilla SNES map with PR pairs, converted by a model that leaves its
    own rooms out, against the PR's drawing of it (its first PR map; cells the PR shows: walkable
    and `border` around). Returns ({map: [cells, collision right, stack right, bottom+ground right,
    no tile, tier counts]}, totals)."""
    v = vanilla()
    out = {}
    for m in sorted(maps or v.pairs):
        if not v.pairs.get(m):
            continue
        _, pr, dx, dy = v.pairs[m][0]
        mdl = model(v.us, m, exclude_map=m, group=group_of(pr))   # redrawn in the room's own atlases
        if not mdl.cells:
            continue
        bg1, bg2, tp = SM.layout(v.us, m, 0), SM.layout(v.us, m, 1), tile_props(v.us, m)
        if bg1 is None:
            continue
        cells, _ = _cells(pr)
        wk = SM.pr_walkable(pr)
        r = [0, 0, 0, 0, 0, collections.Counter(), 0]
        # the stacks the room itself draws each SNES tile with (the PR scatters variants of a wall
        # or floor): a prediction among them looks right even when it isn't the variant at that cell
        variants = collections.defaultdict(set)
        for (x, y) in active(cells, border):
            sx, sy = x - dx, y - dy
            if 0 <= sy < len(bg1) and 0 <= sx < len(bg1[0]):
                variants[(bg1[sy][sx], bg2[sy][sx] if bg2 and sy < len(bg2) and sx < len(bg2[0]) else None)].add(
                    cells[y][x][0])
        for (x, y) in active(cells, border):
            refs, coll = cells[y][x]
            sx, sy = x - dx, y - dy
            if not (0 <= sy < len(bg1) and 0 <= sx < len(bg1[0])) or not any(refs):
                continue
            a = bg1[sy][sx]
            b = bg2[sy][sx] if bg2 and sy < len(bg2) and sx < len(bg2[0]) else None
            pred, how = mdl.stack(a, b, _around(bg1, sx, sy), _shape(bg1, tp, sx, sy))
            c = mdl.collision(a, b, tp[a])
            r[0] += 1
            if coll != 0 and cut(bg1, tp, wk, sx, sy, dx, dy):
                r[5]["cut"] += 1
                r[1] += 1          # blocked only where the PR's room ends: not a collision question
            else:
                r[1] += (c == 0) == (coll == 0)
            r[2] += pred == refs
            r[3] += pred is not None and pred[:2] == refs[:2]
            r[4] += pred is None
            r[5][how] += 1
            r[6] += pred is not None and pred in variants[(a, b)]
        if r[0]:
            out[m] = r
    tot = [sum(v[i] for v in out.values()) for i in range(5)]
    tot.append(sum((v[5] for v in out.values()), collections.Counter()))
    tot.append(sum(v[6] for v in out.values()))
    return out, tot


# --- writing ---------------------------------------------------------------------------------------
def _group_entry(name, group):
    """_tileset_entry(name) as a map of `group` has it ("tileset" is another image in each of 12 groups), or None."""
    if group not in _group_entries:
        _group_entries[group] = found = {}
        for pr, path in SM.pr_tilemaps().items():
            if group_of(pr) == group:
                with open(path, encoding="utf-8") as f:
                    for ts in json.load(f).get("tilesets", []):
                        found.setdefault(atlas_of(ts), ts)
    return _group_entries[group].get(name)


_group_entries = {}


def _tileset_entry(name):
    """The PR's tilemap "tilesets" entry of atlas `name`. pr_cells fills the table as it reads PR maps, but
    with the learned Tiles read from disk (Vanilla._load) no PR map may have been read: then the PR's tilemaps
    are read for their entries until `name` turns up."""
    if name not in _tileset_entries:
        for path in SM.pr_tilemaps().values():
            with open(path, encoding="utf-8") as f:
                for ts in json.load(f).get("tilesets", []):
                    _tileset_entries.setdefault(atlas_of(ts), ts)
            if name in _tileset_entries:
                break
    return _tileset_entries[name]


def room_tilesets(room):
    """The tilemap "tilesets" for a room's atlases (the PR's own entries, firstgids renumbered)
    and its layers as gids."""
    out, first, gid_of = [], 1, {}
    for name in room.atlases():
        e = copy.deepcopy(_tileset_entry(name))
        e["firstgid"] = first
        gid_of[name] = first
        first += e["tilecount"]
        out.append(e)
    layers = {n: [[(gid_of[r[0]] + (r[1] & ~FLIPS)) | (r[1] & FLIPS) if r else 0 for r in row] for row in rows]
              for n, rows in room.layers.items()}
    return out, layers


def _tilelayer(src, rows):
    out = copy.deepcopy(src)
    out["data"] = [v for r in rows for v in r]
    out["width"], out["height"] = len(rows[0]), len(rows)
    return out


def is_doorway(obj):
    """An arrival point or a door (object_type 0, 3): by its type, the world maps' have Japanese names."""
    return any(p.get("name") == "object_type" and p.get("value") in (0, 3) for p in obj.get("properties") or [])


def object_layer(map_dir):
    """The entity layer a PR map keeps its doors and arrivals on (GroundObject, UpperObject or
    BottomObject: the level its rooms are walked on), else the one matching its collision layer."""
    counts = collections.Counter()
    path = os.path.join(map_dir, "entity_default.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)

        def walk(ls):
            for lay in ls:
                if lay.get("type") == "objectgroup":
                    for o in lay.get("objects") or []:
                        if is_doorway(o):
                            counts[lay.get("name")] += 1
                walk(lay.get("layers", []))
        walk(d.get("layers", []))
    if counts:
        return counts.most_common(1)[0][0]
    cpath = os.path.join(map_dir, "collision.json")
    if os.path.exists(cpath):
        with open(cpath, encoding="utf-8") as f:
            c = json.load(f)
        names = []

        def walk2(ls):
            for lay in ls:
                if lay.get("type") == "tilelayer":
                    names.append(lay["name"])
                walk2(lay.get("layers", []))
        walk2(c.get("layers", []))
        for n in names:
            if n.endswith("Collision"):
                return n.replace("Collision", "Object")
    return "GroundObject"


def put_objects(ent, layer_name, objects):
    """Append Tiled objects (already built) to the entity file's layer `layer_name`, making the layer
    (like the file's other object layers) when it has none."""
    found = []

    def walk(ls, parent):
        for lay in ls:
            if lay.get("type") == "objectgroup":
                if lay.get("name") == layer_name:
                    found.append(lay)
                elif not found and parent is not None:
                    found_parent.append(parent)
            walk(lay.get("layers", []), lay)
    found_parent = []
    walk(ent.get("layers", []), None)
    if found:
        found[0]["objects"] = (found[0].get("objects") or []) + objects
        return
    proto = None

    def first(ls, parent):
        nonlocal proto
        for lay in ls:
            if lay.get("type") == "objectgroup" and proto is None:
                proto = (lay, parent)
            first(lay.get("layers", []), lay)
    first(ent.get("layers", []), ent)
    if proto is None:
        ent.setdefault("layers", []).append({"draworder": "topdown", "id": 900, "name": layer_name, "objects": objects,
                                             "opacity": 1, "type": "objectgroup", "visible": True, "x": 0, "y": 0})
        return
    lay, parent = proto
    new = {k: v for k, v in lay.items() if k not in ("objects", "id", "name")}
    new.update({"id": 900 + len(parent.get("layers", [])), "name": layer_name, "objects": objects})
    parent["layers"].append(new)


def save_point_templates():
    """The native save trigger and its sparkle from the Narshe caves."""
    path = os.path.join(SM.pr_map_dirs()["Map_20011_2"], "entity_default.json")
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    objects = {o["name"]: o for layer in doc["layers"] for o in layer.get("objects", [])}
    return objects["SavePoint"], objects["savepoint"]


def _objects(objects, first_id=1):
    out = []
    for i, o in enumerate(objects):
        obj = {"height": 16, "id": first_id + i, "name": o["name"], "rotation": 0, "type": "", "visible": True,
               "width": 16, "x": 16 * o["x"], "y": 16 * (o["y"] + (1 if "gid" in o else 0)) + o.get("pixel_y_offset", 0),
               "properties": [{"name": k, "type": "string" if isinstance(v, str) else "bool" if isinstance(v, bool)
                               else "int", "value": v} for k, v in sorted(o["properties"].items())]}
        if "gid" in o:
            obj["gid"] = o["gid"]
        out.append(obj)
    return out


@functools.lru_cache(maxsize=None)
def _any_map_script(*under):
    import glob
    return min(glob.glob(os.path.join(*under, "*", "sc_map_*.json")), default=None)


def map_script_file(src, like):
    """The map script a copy of room `like` (its folder: src) takes its format from: the room's own, else any."""
    path = os.path.join(src, f"sc_map_{like[4:].lower()}.json")
    if os.path.exists(path):
        return path
    return _any_map_script(os.path.dirname(src)) or _any_map_script(P.VANILLA, "map_*", *RES.split("/"), "*")


def _map_script(src, like, name):
    """An empty map script (`like`'s format): the map script runs when the map loads; `like`'s sets
    its story flags and entity layers, a new map's caller adds its own."""
    with open(map_script_file(src, like), encoding="utf-8") as f:
        sc = json.load(f)
    keep = [x for x in sc["Mnemonics"] if x["mnemonic"] in ("Nop", "Exit")]
    sc["Mnemonics"] = [keep[0], keep[-1]] if len(keep) >= 2 else keep
    sc["Mnemonics"][0]["label"] = "Main"
    sc["Segments"] = [{"Label": "Main", "EntryPoint": 0, "Count": len(sc["Mnemonics"])}]
    sc["ScriptLocal"], sc["ScriptLocalValue"] = [], []
    sc["Name"] = f"sc_{name}"
    return sc


ROOM_EXTRAS = ("hidden_passage",)   # a package entry's files a copy of its map uses too: the roofs one walks under
STEP = "109"    # map.csv subtract_steps: what a step takes off the counter in most rooms with battles


def counts_steps(row):
    """A room with monsters whose host has none keeps the host's subtract_steps 0: no step brings a battle nearer, so it
    never has one (18 rooms a mod added, 2026-12-26)."""
    if int(row.get("monster_set_id") or 0) > 0 and int(row.get("subtract_steps") or 0) <= 0:
        row["subtract_steps"] = STEP
    return row


def _register(out, group, name, map_id, script_id, like, sc, map_row, extras=(), rows=None):
    """A new map's package.json entry, keys and master rows. extras: the ROOM_EXTRAS files of the map it copies
    (`like`, of the same group), which its entry names where they are: they are the game's, and no mod ships them.
    rows: a dict that takes the {table: [row]} instead of the csv files under out/master/."""
    sc_name = f"sc_map_{name[4:].lower()}"
    folder_name = name.rsplit("_", 1)[0]
    dest = os.path.join(out, group, *RES.split("/"), folder_name, name)
    with open(os.path.join(dest, sc_name + ".json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(sc, ensure_ascii=False))
    pkg_out = os.path.join(out, group, *RES.split("/"), folder_name, "package.json")
    pkg_src = pkg_out if os.path.exists(pkg_out) else os.path.join(P.VANILLA, group, *RES.split("/"), folder_name,
                                                                    "package.json")
    with open(pkg_src, encoding="utf-8") as f:
        pkg = json.load(f)
    pkg["map"] = [e for e in pkg["map"] if e["name"] != name] + [{
        "name": name, "tilemap": f"{name}/tilemap", "collision": f"{name}/collision",
        "entity_default": f"{name}/entity_default", "entity": [],
        "script": [{"name": sc_name, "asset": f"{name}/{sc_name}"}], "route_instruction": [],
        **{x: f"{like}/{x}" for x in extras}}]
    with open(pkg_out, "w", encoding="utf-8") as f:
        f.write(json.dumps(pkg, ensure_ascii=False))
    folder = f"{RES}/{folder_name}"
    assets = [(f"{name}/tilemap", f"{folder}/{name}/tilemap"), (f"{name}/collision", f"{folder}/{name}/collision"),
              (f"{name}/entity_default", f"{folder}/{name}/entity_default"),
              (f"{name}/{sc_name}", f"{folder}/{name}/{sc_name}"), ("package", f"{folder}/package")]
    add_keys(out, group, "new_maps", assets)
    maps = P.Table("map")
    row = dict(maps[int(next(r["id"] for r in maps if r["map_name"] == like))])
    row.update({"id": str(map_id), "map_name": name, "script_id": str(script_id)})
    row.update({k: str(v) for k, v in (map_row or {}).items()})
    counts_steps(row)
    script = {"id": str(script_id), "script_name": sc_name}
    if rows is not None:
        rows.setdefault("map", []).append(row)
        rows.setdefault("map_script", []).append(script)
        return assets
    add_rows(out, "map", [row])
    add_rows(out, "map_script", [script])
    return assets


def water_group(tm):
    """A map's WaterGroup (its shader's settings and an empty layer of each kind), or None."""
    group = next((copy.deepcopy(lay) for lay in tm["layers"] if lay.get("name") == "WaterGroup"), None)
    for lay in group["layers"] if group else ():
        lay["data"] = [0] * len(lay["data"])
    return group


def add_layer(tm, name, water=None):
    """The tile layer `name` a map doesn't have, empty: beside its others, or for one of WATER in its WaterGroup (`water`,
    another map's water_group(), where it has none). Returns it, or None where the map has no place for it."""
    home = next((lay for lay in tm["layers"] if lay.get("type") == "group" and lay.get("layers")
                 and (lay.get("name") == "WaterGroup") == (name in WATER)), None)
    proto = next((lay for lay in home["layers"] if lay.get("type") == "tilelayer"), None) if home else None
    if name in WATER and home is None and water:
        home = copy.deepcopy(water)
        proto = next(lay for lay in home["layers"] if lay.get("type") == "tilelayer")
        home["layers"], home["id"] = [], tm.get("nextlayerid", 100)
        tm["nextlayerid"] = home["id"] + 1
        at = next((i for i, lay in enumerate(tm["layers"]) if lay.get("name") == "TileGroup"), len(tm["layers"]) - 1)
        tm["layers"].insert(at + 1, home)
    if proto is None:
        return None
    new = _tilelayer(proto, [[0] * tm["width"] for _ in range(tm["height"])])
    new["name"], new["id"] = name, tm.get("nextlayerid", 100)
    tm["nextlayerid"] = new["id"] + 1
    home["layers"].append(new)
    home["layers"].sort(key=lambda lay: LAYERS.index(lay["name"]) if lay["name"] in LAYERS else 9)
    return new


def add_layers(tm, wanted, water=None):
    """The tile layers a room draws on ({name: its rows of gids}), added to a PR tilemap where it has none by that name:
    many of the game's maps leave out a layer they don't use (a cave without a CeilLayer...). water: add_layer's."""
    have = set()

    def names(ls):
        for lay in ls:
            if lay.get("type") == "tilelayer":
                have.add(lay["name"])
            names(lay.get("layers", []))
    names(tm["layers"])
    for n in LAYERS:
        if n in wanted and n not in have:
            new = add_layer(tm, n, water)
            if new:
                new["data"] = [v for r in wanted[n] for v in r]


def drawn_map(tm, room, tilesets=None, far=None, water=None):
    """A PR map's tilemap document made into `room`'s: its size, layers and tilesets. far: the far and near pictures
    (imagelayers) to have in place of its own; water: the water_group() its water is drawn like."""
    if far is not None:
        tm["layers"] = [lay for lay in far if lay["name"].startswith("Far")] + \
            [lay for lay in tm["layers"] if lay.get("type") != "imagelayer"] + \
            [lay for lay in far if not lay["name"].startswith("Far")]
    tm["width"], tm["height"] = room.width, room.height
    if water:
        tm["layers"] = [lay for lay in tm["layers"] if lay.get("name") != "WaterGroup"]
    layers = room.layers
    if any(r for rows in room.layers.values() for row in rows for r in row if isinstance(r, tuple)):
        tilesets, layers = room_tilesets(room)
    if tilesets:
        tm["tilesets"] = tilesets

    def redo(ls):
        for lay in ls:
            if lay.get("type") == "tilelayer":
                lay.update(_tilelayer(lay, layers.get(lay["name"]) or [[0] * room.width for _ in range(room.height)]))
            redo(lay.get("layers", []))
    redo(tm["layers"])
    add_layers(tm, {n: layers[n] for n in LAYERS if any(any(r) for r in layers.get(n, []))}, water)
    if not any(any(r) for rows in layers.values() for r in rows):
        bare(tm["layers"])
    return tm


def bare(layers):
    """A room without a tile has no tile layers, as the remaster's own black rooms (FF IV's Map_40003): with layers of
    nothing but zeros the game never gets out of loading it."""
    layers[:] = [lay for lay in layers if lay.get("type") != "tilelayer"]
    for lay in layers:
        bare(lay.get("layers", []))


def walled(coll, room):
    """A PR map's collision document with `room`'s cells."""
    def redo(ls):
        for lay in ls:
            if lay.get("type") == "tilelayer":
                lay.update(_tilelayer(lay, room.collision))
            redo(lay.get("layers", []))
    redo(coll["layers"])
    return coll


def write_map(out, group, name, map_id, script_id, like, room, objects, tilesets=None, map_row=None,
              keep_backdrop=True):
    """A new map `name` (Map_<group number>_<n>) in `group`, made like the PR map `like` (its layer
    setup, map script, map.csv row): files under out/<group>/, its package.json entry, keys, and the
    map.csv / map_script.csv rows under out/master/. `room`: a converted Room (refs: its tilesets
    are made from the atlases it uses) or one with gid layers and `tilesets`. `objects`: Tiled
    objects (in tile units, with an optional pixel_y_offset) for the entity layer `like` keeps its
    doors on (`object_layer`).
    Returns the assets written."""
    src = os.path.dirname(SM.pr_tilemaps()[like])
    with open(os.path.join(src, "tilemap.json"), encoding="utf-8") as f:
        tm = json.load(f)
    if not keep_backdrop:
        tm["layers"] = [layer for layer in tm["layers"] if layer.get("type") != "imagelayer"]
    drawn_map(tm, room, tilesets)
    with open(os.path.join(src, "collision.json"), encoding="utf-8") as f:
        coll = json.load(f)
    walled(coll, room)
    with open(os.path.join(src, "entity_default.json"), encoding="utf-8") as f:
        ent = json.load(f)
    ent["width"], ent["height"] = room.width, room.height

    def redo_ent(ls):
        for lay in ls:
            if lay.get("type") == "objectgroup":
                lay["objects"] = []
            redo_ent(lay.get("layers", []))
    redo_ent(ent["layers"])
    put_objects(ent, object_layer(src), _objects(objects))
    dest = os.path.join(out, group, *RES.split("/"), name.rsplit("_", 1)[0], name)
    os.makedirs(dest, exist_ok=True)
    for fname, doc in (("tilemap.json", tm), ("collision.json", coll), ("entity_default.json", ent)):
        with open(os.path.join(dest, fname), "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False))
    return _register(out, group, name, map_id, script_id, like, _map_script(src, like, name), map_row)


# the PR objects a copy of a map keeps: its geometry and decoration (z-level changes, animated
# tiles, door-opening triggers, minimap marks, fires...), not its doors, arrivals, chests, people or
# events (a copy gets the mod's own)
DROP_PROPS = ("map_id", "point_id", "content_id", "message_key", "product_group_id", "title_id", "goto_entity_id")
DROP_NAMES = ("GotoMap", "PointIn", "EventGotoMap", "SavePoint", "savepoint", "TelepoPoint")


def keep_object(o):
    p = {x["name"]: x["value"] for x in o.get("properties", [])}
    if o.get("name") in DROP_NAMES or any(k in p for k in DROP_PROPS):
        return False
    if p.get("script_id"):      # runs an event of the original map
        return False
    return True


def clone_map(out, src_pr, name, map_id, script_id, objects, map_row=None, patch=None, keep=keep_object, map_range=None,
              rows=None):
    """A copy of the vanilla PR map `src_pr` as a new map `name` in the same group: its tiles and
    collision as the PR drew them (`patch`: {(x, y): (refs stack, collision)} cells to redraw), the
    objects `keep` accepts (it may return a changed object to put there), plus `objects` (tile units, as
    write_map) on their requested or default entity layer.
    `map_range` replaces the retained camera and collision bounds with (x, y, width, height) in tile units.
    `rows`: a dict that takes the new map.csv / map_script.csv rows ({table: [row]}) instead of files.
    Returns the assets written."""
    group = group_of(src_pr)
    src = os.path.dirname(SM.pr_tilemaps()[src_pr])
    with open(os.path.join(src, "tilemap.json"), encoding="utf-8") as f:
        tm = json.load(f)
    with open(os.path.join(src, "collision.json"), encoding="utf-8") as f:
        coll = json.load(f)
    if patch:
        _put_patch(tm, coll, patch, group, object_layer(src))
    with open(os.path.join(src, "entity_default.json"), encoding="utf-8") as f:
        ent = json.load(f)
    ids = []

    def all_ids(ls):
        for lay in ls:
            ids.extend(o["id"] for o in lay.get("objects") or [])
            all_ids(lay.get("layers", []))
    all_ids(ent["layers"])
    next_id = [1 + max(ids or [0])]

    def redo_ent(ls):
        for lay in ls:
            if lay.get("type") == "objectgroup":
                kept = [(o, keep(o)) for o in lay.get("objects") or []]
                lay["objects"] = [new if isinstance(new, dict) else o for o, new in kept if new]
                for obj in lay["objects"]:
                    if map_range is not None and obj.get("name") == "MapRange":
                        x, y, width, height = map_range
                        obj.update(x=x * 16, y=y * 16, width=width * 16, height=height * 16)
            redo_ent(lay.get("layers", []))
    redo_ent(ent["layers"])
    default = object_layer(src)
    layers = collections.defaultdict(list)
    for obj, tiled in zip(objects, _objects(objects, next_id[0])):
        layers[obj.get("object_layer", default)].append(tiled)
    for layer, tiled in layers.items():
        put_objects(ent, layer, tiled)
    dest = os.path.join(out, group, *RES.split("/"), name.rsplit("_", 1)[0], name)
    os.makedirs(dest, exist_ok=True)
    for fname, doc in (("tilemap.json", tm), ("collision.json", coll), ("entity_default.json", ent)):
        with open(os.path.join(dest, fname), "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False))          # json.dump writes the same six times slower
    extras = [x for x in ROOM_EXTRAS if os.path.exists(os.path.join(src, x + ".json"))]
    return _register(out, group, name, map_id, script_id, src_pr, _map_script(src, src_pr, name), map_row, extras, rows)


def with_atlases(tilesets, patch, group):
    """A PR map's "tilesets" with those of the map group's atlases that a patch ({cell: (refs stack, collision)}) draws from
    and the map lacks."""
    out = list(tilesets or ())
    for name in sorted({r[0] for refs, _ in patch.values() for r in refs if r} - {atlas_of(ts) for ts in out}):
        entry = _group_entry(name, group) if group else None
        if entry is not None:
            out.append(dict(copy.deepcopy(entry), firstgid=max(t["firstgid"] + t["tilecount"] for t in out)))
    return out


def _put_patch(tm, coll, patch, group=None, level="GroundObject", water=None):
    """Cells of a PR tilemap and its collision redrawn: {(x, y): (refs stack, collision)}. An atlas of the map's
    group the map didn't use joins its "tilesets"; a ref on any other keeps the map's tile on that layer. A layer the
    map left out is added when the patch draws on it.
    A room the game made for a scene alone has no collision layer: a patch that opens floor there gives it one, all
    wall but for the patch, on the level its doors and arrivals are on (`level`: object_layer). water: the
    water_group() that new water in a map without any is drawn like."""
    tm["tilesets"] = with_atlases(tm["tilesets"], patch, group)
    first = {atlas_of(ts): ts["firstgid"] for ts in tm["tilesets"]}
    W = tm["width"]
    empty = [[0] * W for _ in range(tm["height"])]
    add_layers(tm, {n: empty for i, n in enumerate(LAYERS) if any(refs[i] and refs[i][0] in first for refs, _ in patch.values())},
               water)

    def put(ls):
        for lay in ls:
            if lay.get("type") == "tilelayer" and lay["name"] in LAYERS:
                i = LAYERS.index(lay["name"])
                for (x, y), (refs, _) in patch.items():
                    r = refs[i]
                    if r and r[0] not in first:
                        continue
                    lay["data"][y * W + x] = ((first[r[0]] + (r[1] & ~FLIPS)) | (r[1] & FLIPS)) if r else 0
            put(lay.get("layers", []))
    put(tm["layers"])

    def put_coll(ls):
        for lay in ls:
            if lay.get("type") == "tilelayer":
                for (x, y), (_, c) in patch.items():
                    lay["data"][y * lay["width"] + x] = c
            put_coll(lay.get("layers", []))
    if any(c != 1 for _, c in patch.values()) and not any(lay.get("type") == "tilelayer" for lay in coll["layers"]):
        coll["layers"].append({"data": [1] * (W * tm["height"]), "height": tm["height"], "id": coll["id"] + 1,
                               "name": level.replace("Object", "Collision"), "opacity": 1, "type": "tilelayer",
                               "visible": True, "width": W, "x": 0, "y": 0})
    put_coll(coll["layers"])


def patch_map(out, pr, patch, keys_name="mod_maps", water=None):
    """Vanilla PR map `pr` kept under its own name and id, with cells redrawn in place
    ({(x, y): (refs stack, collision)}, as clone_map's patch): its tilemap and collision written
    under out/<group>/ at the vanilla path and named in keys/<keys_name>.json. A cell on a layer
    whose atlas the map's group doesn't have keeps the map's tile there. Returns the assets written."""
    group = group_of(pr)
    src = os.path.dirname(SM.pr_tilemaps()[pr])
    rel = os.path.relpath(src, os.path.join(P.VANILLA, group)).replace("\\", "/")
    dest = os.path.join(out, group, rel)
    docs = {}
    for fname in ("tilemap.json", "collision.json"):
        here = os.path.join(dest, fname)    # a step's earlier edit of the same file is the one to change
        with open(here if os.path.exists(here) else os.path.join(src, fname), encoding="utf-8") as f:
            docs[fname] = json.load(f)
    _put_patch(docs["tilemap.json"], docs["collision.json"], patch, group, object_layer(src), water)
    os.makedirs(dest, exist_ok=True)
    for fname, doc in docs.items():
        with open(os.path.join(dest, fname), "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False))
    folder = rel.rsplit("/", 1)[0]
    assets = [(f"{pr}/tilemap", f"{folder}/{pr}/tilemap"), (f"{pr}/collision", f"{folder}/{pr}/collision")]
    add_keys(out, group, keys_name, assets)
    return assets


def add_keys(out, group, keys_name, assets):
    """Name assets in out/<group>/keys/<keys_name>.json (Magicite: key -> address), merged."""
    path = os.path.join(out, group, "keys", keys_name + ".json")
    doc = {"keys": [], "values": []}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    for k, v in assets:
        if k not in doc["keys"]:
            doc["keys"].append(k)
            doc["values"].append(v)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)


def add_rows(out, table, rows):
    """New rows for a master table in out/master/ (header + rows; merged with rows written before)."""
    t = P.Table(table)
    cols = list(next(iter(t.rows.values())).keys())
    path = os.path.join(out, "master", *MASTER.split("/"), table + ".csv")
    have = {}
    if os.path.exists(path):
        import csv
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                have[r["id"]] = r
    for r in rows:
        have[r["id"]] = {c: r.get(c, "0") for c in cols}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(",".join(cols) + "\n")
        for r in sorted(have.values(), key=lambda r: int(r["id"])):
            f.write(",".join(str(r[c]) for c in cols) + "\n")
    add_keys(out, "master", "new_rows", [(table, f"{MASTER}/{table}")])


# --- pictures --------------------------------------------------------------------------------------
GAME = os.environ.get("FF6_PR_DIR") or r"D:/SteamLibrary/steamapps/common/FINAL FANTASY VI PR"
_atlas = {}


_tiles_of = {}      # atlas -> {tile number: its pixels}
_twins_of = {}      # (map group, its atlases) -> {None: their tiles, a ref of another's: its twin} (Model.twin)


def _atlas_tiles(texture):
    """(tile number, its 256 pixels) of an atlas texture, without the empty ones."""
    if texture is None:
        return
    import numpy as np
    w, h, rgba = texture
    sheet = np.frombuffer(rgba, np.uint8).reshape(h, w, 4)[::-1]       # Tiled counts tiles from the top
    for y in range(h // 16):
        for x in range(w // 16):
            px = sheet[y * 16:y * 16 + 16, x * 16:x * 16 + 16]
            if px[..., 3].any():        # colors by their alpha: what shows
                yield y * (w // 16) + x, np.dstack([px[..., :3] * (px[..., 3:] / 255), px[..., 3]]).reshape(256, 4).astype(np.float32)


def group_atlas(group, name, game=None):
    """An atlas texture (w, h, rgba) as a map group has it: "tileset" is another image in each of 12 groups."""
    import pr_images
    if group not in _group_atlases:
        try:
            _group_atlases[group] = pr_images.textures(pr_images.bundle_for(game or GAME, group))
        except FileNotFoundError:
            _group_atlases[group] = {}
    return _group_atlases[group].get(name) or atlas(name, game)


_group_atlases = {}


@functools.lru_cache(None)
def _packages():
    """[(map group, its package.json's text)], the vanilla game's."""
    import glob
    out = []
    for p in glob.glob(os.path.join(P.VANILLA, "map_*", *RES.split("/"), "*", "package.json")):
        with open(p, encoding="utf-8") as f:
            out.append((os.path.relpath(p, P.VANILLA).replace("\\", "/").split("/")[0], f.read()))
    return out


def atlas(name, game=None):
    """An atlas texture (w, h, rgba) from the game's map bundles (read only)."""
    if name not in _atlas:
        import pr_images
        for g in [group for group, text in _packages() if f'"{name}"' in text]:
            try:
                tex = pr_images.textures(pr_images.bundle_for(game or GAME, g))
            except FileNotFoundError:
                continue
            for k, v in tex.items():
                _atlas.setdefault(k, v)
            if name in _atlas:
                break
    return _atlas.get(name)


def picture(cells, group=None):
    """Map cells (rows of ref stacks) as the remaster draws them, Bottom to Ceil: an array of rows of RGB, 16 a cell;
    `group`: the map group whose atlases they are."""
    import numpy as np
    h, w = len(cells), len(cells[0])
    img = np.zeros((h * 16, w * 16, 3), dtype=np.float32)
    tiles = {}

    def tile(ref):
        if ref not in tiles:
            a = group_atlas(group, ref[0]) if group else atlas(ref[0])
            if a is None:
                tiles[ref] = None
            else:
                aw, ah, rgba = a
                arr = np.frombuffer(rgba, dtype=np.uint8).reshape(ah, aw, 4)[::-1]   # Tiled counts tiles from the top
                n = ref[1] & ~FLIPS
                cols = aw // 16
                t = arr[(n // cols) * 16:(n // cols) * 16 + 16, (n % cols) * 16:(n % cols) * 16 + 16].astype(np.float32)
                if ref[1] & 0x80000000:
                    t = t[:, ::-1]
                if ref[1] & 0x40000000:
                    t = t[::-1]
                tiles[ref] = t
        return tiles[ref]
    shaded = {}

    def water(ref):
        """A tile of a water layer: its mask's red, green and blue as the shore, the falls and the water."""
        if ref not in shaded:
            t = tile(ref)
            shaded[ref] = t if t is None else np.concatenate(
                [(t[..., :3] / 255) @ np.array(WATER_LOOK, np.float32), t[..., 3:]], 2)
        return shaded[ref]
    for y in range(h):
        for x in range(w):
            for i, ref in enumerate(cells[y][x]):
                t = (water if WATER and LAYERS[i] in WATER else tile)(ref) if ref else None
                if t is None:
                    continue
                al = t[..., 3:4] / 255
                dst = img[y * 16:y * 16 + 16, x * 16:x * 16 + 16]
                dst[...] = dst * (1 - al) + t[..., :3] * al
    return img


def render(cells, path, coll=None, scale=1, tint=False, box=None, group=None):
    """A PNG of map cells: `cells` rows of ref stacks (or a Room, or a PR map name), drawn Bottom to
    Ceil; with `tint`, blocked cells (`coll` rows) tinted red; `box` (x0, y0, x1, y1): only those
    cells; `group`: the map group whose atlases they are (a PR map name knows its own). Needs numpy
    (any Python that has it)."""
    import numpy as np
    import pr_images
    if isinstance(cells, str):
        group = group or group_of(cells)
        rows, _ = pr_cells(cells)
        cells, coll = [[r[0] for r in row] for row in rows], [[r[1] for r in row] for row in rows]
    elif isinstance(cells, Room):
        coll = coll or cells.collision
        cells = [[tuple(cells.layers[n][y][x] for n in LAYERS) for x in range(cells.width)] for y in range(cells.height)]
    if box:
        x0, y0, x1, y1 = box
        cells = [row[x0:x1] for row in cells[y0:y1]]
        coll = [row[x0:x1] for row in coll[y0:y1]] if coll else None
    img = picture(cells, group)
    if tint and coll:
        for y, row in enumerate(coll):
            for x, blocked in enumerate(row):
                if blocked != 0:
                    dst = img[y * 16:y * 16 + 16, x * 16:x * 16 + 16]
                    dst[..., 0] = dst[..., 0] * 0.6 + 255 * 0.4
    out = np.dstack([img.clip(0, 255), np.full(img.shape[:2], 255.0)]).astype(np.uint8)
    if scale != 1:
        out = out[::int(1 / scale), ::int(1 / scale)] if scale < 1 else out.repeat(scale, 0).repeat(scale, 1)
    with open(path, "wb") as f:
        f.write(pr_images.png(out.shape[1], out.shape[0], out.tobytes()))
    return path


# --- an event's tile change on a PR map --------------------------------------------------------------
def stack_gids(tilesets, stack):
    """A stack (atlas refs per layer) -> gids (Bottom, Ground, Upper, Ceil; 0 = none) in a tilemap whose "tilesets"
    are `tilesets`, or None when one of the atlases isn't among them."""
    first = {atlas_of(ts): ts["firstgid"] for ts in tilesets or ()}
    out = []
    for r in stack:
        if not r:
            out.append(0)
        elif r[0] in first:
            out.append((first[r[0]] + (r[1] & ~FLIPS)) | (r[1] & FLIPS))
        else:
            return None
    return tuple(out)


@functools.lru_cache(16)
def _showing(bg1, bg2, two, drawn1, drawn2):
    """The SNES cells by (BG1, BG2) and by BG1 as a map loads, where what the PR drew (`two`: drawn1, drawn2) agrees."""
    def line(layer, sy, n):
        """Row sy of a layer, n long: None where it has no tile."""
        row = layer[sy][:min(n, len(layer[0]))] if layer and sy < len(layer) else ()
        return row + (None,) * (n - len(row))
    pairs, ones = collections.defaultdict(list), collections.defaultdict(list)
    for sy, row in enumerate(bg1):
        n = len(row)
        for sx, (t1, t2, d1, d2) in enumerate(zip(row, line(bg2, sy, n), line(drawn1, sy, n), line(drawn2, sy, n))):
            if not two or (d1 == t1 and d2 == t2):
                pairs[(t1, t2)].append((sx, sy))
            if not two or d1 == t1:
                ones[t1].append((sx, sy))
    return pairs, ones


def tile_plan(cells, offset, bg1, bg2, props, x, y, w, h, tiles, drawn=None, model=None, tilesets=None, writes=None,
              exits=()):
    """An SNES tile change (event commands 73/74: x, y | layer << 6, w, h, w*h tiles) drawn on a PR map, as cells
    to copy: {"tag": "passability" | "cosmetic" | "none" | why not, "cells": [(px, py, source, attr)], "why": Counter}.

    cells: the PR map as it loads (pr_cells rows); offset: (dx, dy) SNES tile -> PR tile; bg1, bg2: the SNES layouts
    as the map loads; props: tile_props; drawn: (BG1, BG2) the PR drew, when that may differ from bg1/bg2 (a mod's
    vanilla map: vanilla's layouts), else None; model: a callable giving the map's Model (asked only when needed);
    tilesets: the PR tilemap's "tilesets" (for gids); writes: {(layer, x, y): True if some write there changes the
    BG1 tile's SNES properties} for the cells other tile changes write (put back when this one restores them); exits:
    the SNES tiles the map's exits are on.

    A changed cell's source: a cell (sx, sy) of the same PR map that shows the new look as the map loads (cells of
    the SNES layout with the same new (BG1, BG2), with the same 4 neighbours if any, where `drawn` agrees; for a BG1
    change on a mod's map one with the same BG1 alone; else a cell with the stack the model draws for it); else that
    stack as gids (("gids", (b, g, u, c))); else None. A cell the PR map already shows that way is left out unless
    `writes` has it (then its own cell: put back). Passability: a BG1 change between tiles with different SNES
    properties (walls, z-level, bridges, stairs, exits: the field code walks on BG1's only), or where the SNES has a
    floor and the PR a wall; attr = the model's PR collision for the new tile (a put-back cell: the map's own). A door
    drawn on an exit is floor: a closed one is a wall tile on the SNES, but the PR walks into all of its own."""
    layer, y = y >> 6, y & 0x3F
    why = collections.Counter()
    if layer > 1:
        return {"tag": "bg3", "cells": [], "why": why}
    if bg1 is None or (layer == 1 and bg2 is None):
        return {"tag": "no layout", "cells": [], "why": why}
    a1, a2 = [r[:] for r in bg1], [r[:] for r in bg2] if bg2 else None
    L = a1 if layer == 0 else a2
    for j in range(h):
        for i in range(w):
            if j * w + i < len(tiles):
                L[(y + j) % len(L)][(x + i) % len(L[0])] = tiles[j * w + i]
    at = lambda R_, i, j: R_[j][i] if R_ and 0 <= j < len(R_) and 0 <= i < len(R_[0]) else None
    dx, dy = offset
    H, W = len(cells), len(cells[0])
    writes = writes or {}
    out, passab, mdl = [], False, None

    def shows():
        rows = lambda layer: tuple(map(tuple, layer)) if layer else None
        two = drawn if drawn is not None and drawn[0] is not None else None
        return _showing(rows(bg1), rows(bg2), two is not None, *(map(rows, two[:2]) if two else (None, None)))

    @functools.lru_cache(None)
    def unseen():
        """(what the PR fills the parts of its map with that nobody sees, the cells it shows): the SNES map may have a
        whole room there, and the fill (a black tile, on some maps) says nothing of its look."""
        seen = active(cells)
        fill = collections.Counter(cells[qy][qx][0] for qy in range(H) for qx in range(W) if (qx, qy) not in seen)
        return fill.most_common(1)[0][0] if fill else None, seen
    for j in range(h):
        for i in range(w):
            cx, cy = (x + i) % len(L[0]), (y + j) % len(L)
            shown = drawn if drawn is not None and at(drawn[0], cx, cy) is not None else (bg1, bg2)
            old, new = (at(shown[0], cx, cy), at(shown[1], cx, cy)), (at(a1, cx, cy), at(a2, cx, cy))
            px, py = cx + dx, cy + dy
            if new[0] is None or not (0 <= px < W and 0 <= py < H):
                why["off the PR map"] += 1
                continue
            back = writes.get((layer, cx, cy))
            if old == new:
                if back is None:
                    why["unchanged"] += 1
                else:
                    why["put back"] += 1
                    out.append((px, py, (px, py), cells[py][px][1] if back else None))
                    passab |= bool(back)
                continue
            around = _around(a1, cx, cy)
            src, how = None, None
            # floor nobody can get to on the vanilla map (its empty tiles are often floor), which the PR made a wall
            shut = drawn is not None and old[0] != new[0] and props[old[0]][0] != SM.WALL and cells[py][px][1] != 0
            alike = shows()
            rules = {"ctx": [q for q in alike[0][new] if _around(bg1, *q) == around], "pair": alike[0][new]}
            if drawn is not None and layer == 0:    # a floor or wall under other scenery: without it, rather than a hole
                rules["bg1"] = alike[1][new[0]]
            for rule, places in rules.items():
                cand, pos = collections.Counter(), collections.defaultdict(list)
                for sx, sy in places:
                    qx, qy = sx + dx, sy + dy
                    if 0 <= qx < W and 0 <= qy < H and any(cells[qy][qx][0]) and \
                            (drawn is None or cells[qy][qx][0] != unseen()[0] or (qx, qy) in unseen()[1]):
                        cand[cells[qy][qx][0]] += 1
                        pos[cells[qy][qx][0]].append((qx, qy))
                if cand:
                    st = cand.most_common(1)[0][0]
                    src, how = min(pos[st], key=lambda q: abs(q[0] - px) + abs(q[1] - py)), rule
                    break
            if src is None and model is not None:
                mdl = mdl or model()
                st, _ = mdl.stack(new[0], new[1], around, _shape(a1, props, cx, cy))
                if tilesets and st and stack_gids(tilesets, st) is None:     # in another atlas than the map loads
                    st, _ = mdl.within(map(atlas_of, tilesets)).stack(new[0], new[1], around, _shape(a1, props, cx, cy))
                st = tuple(st) if st else None
                hits = [(qx, qy) for qy in range(H) for qx in range(W) if st and cells[qy][qx][0] == st]
                if hits:
                    src, how = min(hits, key=lambda q: abs(q[0] - px) + abs(q[1] - py)), "model"
                elif st and stack_gids(tilesets, st):
                    src, how = ("gids", stack_gids(tilesets, st)), "gids"
            if src is not None and src[0] != "gids" and cells[src[1]][src[0]][0] == cells[py][px][0] and back is None:
                why["PR already shows it"] += 1
                continue
            attr = None
            if layer == 0 and (cx, cy) in exits and old[0] != new[0] and cells[py][px][1] != 0:
                passab, attr = True, 0
            elif layer == 0 and (shut or props[old[0]] != props[new[0]]):
                passab = True
                if model is not None:
                    mdl = mdl or model()
                    attr = mdl.collision(new[0], new[1], props[new[0]])
            why[how or "no source"] += 1
            out.append((px, py, src, attr))
    tag = "none" if not out else "passability" if passab else "cosmetic"
    return {"tag": tag, "cells": out, "why": why}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "eval":
        per, tot = evaluate()
        n, cr, sr, gr, unk, how, var = tot
        got = n - unk
        print(f"{len(per)} held-out SNES maps, {n} cells (walkable and 1 around): collision {cr / n:.1%}; "
              f"a PR tile for {got / n:.1%}, of those: exact stack {sr / got:.1%}, one the room itself uses for "
              f"that SNES tile {var / got:.1%}, bottom+ground {gr / got:.1%}; rule used "
              f"(tier*3 + 0 neighbourhood / 1 pair / 2 BG1; 50+: an alike tile's): {dict(sorted(how.items(), key=str))}")
        worst = sorted(per.items(), key=lambda kv: kv[1][1] / kv[1][0])[:10]
        print("lowest collision:", ", ".join(f"{m} {r[1] / r[0]:.0%} of {r[0]}" for m, r in worst))
    else:
        sys.exit(__doc__)


# --- the SNES side's picture ------------------------------------------------------------------------
def map_palette(rom, number, t=None):
    """Map palette `number`: 128 rows of (red, green, blue), 0-248 (256 bytes at `palettes`)."""
    import numpy as np
    at = (t or SM.US).palettes + 256 * number
    c = np.frombuffer(bytes(rom[at:at + 256]), dtype="<u2").astype(int)
    return np.stack([(c & 31) << 3, (c >> 5 & 31) << 3, (c >> 10 & 31) << 3], 1).astype(np.uint8)


def snes_picture(rom, m, path, bg1=None, bg2=None, t=None, box=None, scale=1):
    """A PNG of SNES map m as the SNES draws it (BG2 under BG1, no sprites, no animation), in the map
    palette (props byte 25). `bg1`/`bg2`: rows to draw instead of the map's layouts (an entrance event's
    tiles applied). Needs numpy. For checking a conversion against the original."""
    import numpy as np
    import pr_images
    t = t or SM.US
    idx = snes_colors(rom, m, bg1, bg2, t, box)
    if idx is None:
        return None
    img = np.full(idx.shape + (4,), 255, dtype=np.uint8)
    img[..., :3] = map_palette(rom, SM.properties(rom, m, t.props)["palette"], t)[idx]
    img[idx == 0] = (0, 0, 0, 255)
    if scale != 1:
        img = img.repeat(scale, 0).repeat(scale, 1)
    with open(path, "wb") as fh:
        fh.write(pr_images.png(img.shape[1], img.shape[0], img.tobytes()))
    return path


def snes_colors(rom, m, bg1=None, bg2=None, t=None, box=None):
    """SNES map m's picture as palette colors: an array of 0-127 (0: neither layer draws there), straight
    from the ROM: its four graphics sets in VRAM as the field code loads them (C0/2690: set 0 at
    chars 0-255, 1 at 256-383, 2 at 384-511, 3 at 512-767; data DF/DB00 + the 3-byte pointers at
    `gfx_ptrs`), the tilesets' 16x16 formations (DF/BA00). `bg1`/`bg2` as snes_picture."""
    import numpy as np
    t = t or SM.US
    lk = look(graphics(rom, m, t.props))
    vram = bytearray(0x6000)
    for k, (at, size) in enumerate(((0, 0x2000), (0x2000, 0x1000), (0x3000, 0x1000), (0x4000, 0x2000))):
        ptr = int.from_bytes(rom[t.gfx_ptrs + 3 * lk["sets"][k]:t.gfx_ptrs + 3 * lk["sets"][k] + 3], "little")
        src = SM._file_offset(((0xDFDB00 + ptr) >> 16 & 0xFF) << 16 | (0xDFDB00 + ptr) & 0xFFFF)
        vram[at:at + size] = rom[src:src + size].ljust(size, b"\0")
    chars = {}

    def char(n):
        if n not in chars:
            b = vram[32 * n:32 * n + 32] if 32 * n + 32 <= len(vram) else bytes(32)
            px = np.zeros((8, 8), dtype=np.uint8)
            for y in range(8):
                p0, p1, p2, p3 = b[2 * y], b[2 * y + 1], b[16 + 2 * y], b[16 + 2 * y + 1]
                for x in range(8):
                    s = 7 - x
                    px[y, x] = (p0 >> s & 1) | (p1 >> s & 1) << 1 | (p2 >> s & 1) << 2 | (p3 >> s & 1) << 3
            chars[n] = px
        return chars[n]
    layers = []
    for rows, ts in ((bg2 if bg2 is not None else SM.layout(rom, m, 1, t=t), lk["ts2"]),
                     (bg1 if bg1 is not None else SM.layout(rom, m, 0, t=t), lk["ts1"])):
        if rows:
            layers.append((rows, SM.tileset(rom, ts)))
    if not layers:
        return None
    rows0 = layers[-1][0]
    if box:
        x0, y0, x1, y1 = box
    else:
        x0, y0, x1, y1 = 0, 0, len(rows0[0]), len(rows0)
    img = np.zeros(((y1 - y0) * 16, (x1 - x0) * 16), dtype=np.uint8)

    def tile(f, front):
        """A tile's 16x16 colors with that priority, and where it has any (None: nowhere)."""
        out, on = np.zeros((16, 16), dtype=np.uint8), np.zeros((16, 16), dtype=bool)
        for q in range(4):
            w = f[q] | f[q + 4] << 8
            if w >> 13 & 1 != front:
                continue
            px = char(w & 0x3FF)
            if w & 0x4000:
                px = px[:, ::-1]
            if w & 0x8000:
                px = px[::-1]
            at = np.s_[8 * (q // 2):8 * (q // 2) + 8, 8 * (q % 2):8 * (q % 2) + 8]
            out[at], on[at] = (w >> 10 & 7) * 16 + px, px > 0
        return (out, on) if on.any() else None
    for front, (rows, form) in ((front, layer) for front in (0, 1) for layer in layers):
        drawn = functools.lru_cache(None)(lambda n: tile(form[n], front))
        for y in range(y0, min(y1, len(rows))):
            for x in range(x0, min(x1, len(rows[0]))):
                if drawn(rows[y][x]):
                    px, on = drawn(rows[y][x])
                    np.copyto(img[(y - y0) * 16:(y - y0) * 16 + 16, (x - x0) * 16:(x - x0) * 16 + 16], px, where=on)
    return img
