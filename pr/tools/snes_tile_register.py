"""Find the SNES map and offset behind every Pixel Remaster field layout.

The remasters kept the original tile placement: a PR room is a crop of a SNES
map, redrawn tile for tile, at its own offset. Two kinds of evidence find it,
and a room is only called "aligned" when they do not contradict each other.

Structure, with no art compared:
1. Pairs of PR cells a few steps apart vote for every SNES map and offset:
   two cells with the same PR picture must land on the same SNES picture.
2. The best-voted offsets are checked cell by cell, both ways: does a repeated
   PR picture sit on one SNES picture, and a repeated SNES picture under one
   look of PR tile ("fit").

Colours, over the whole room (class Colours):
3. Each cell is boiled down to its mean colour and the room is correlated
   with every SNES map at every offset. The PR's art is a redraw of the SNES's,
   so the right place stands out as one sharp peak ("colour", 1 = the same
   pattern of colours). This finds rooms the votes miss (a town in a forest),
   tells a map from its copy under another palette or tile sheet, and exposes
   a structural match that is only an accident (a plain clearing laid over an
   empty map fits anything).

The choice (decide). The tile structure leads: the best fit, told from its
near equals by colour. The colours overturn it only for a place whose structure
fits about as well and whose colours are far ahead (the same room on another
tile sheet; a clearing that "fits" an empty map), or, when no place fits soundly,
for the one place the colours single out (a town whose redrawn tiles repeat less
than the SNES's is found this way); and where they know the structural choice
and put one other layout far ahead of it and of every other (a small room on a
big black map, whose black is most of the fit). A colour match counts for less by the share
of the room that lies on nothing. The colours do not veto: the remasters
recoloured whole areas (FFIV's underground town is olive on the SNES and brown
in the PR, with every tile in place), and two unrelated rooms that are both a
bright block on dark ground correlate well. The room is "aligned" when the
choice fits soundly and stands clear of the others, "weak" when it only fits
fairly or most of it lies on nothing the SNES draws (the table builder then
uses it only where a sure room confirms a tile), "unmatched" otherwise.

Doors (FFVI, paired). The kit's map pairing (data/snes_pr_maps.json) follows
the game's own doors and pairs chests by contents: it says which SNES map a
room is, to a cell or so, with no art in it. A place it names that the other
evidence can live with is the room, unless the structure is sound somewhere
else and the colours are no worse there; among maps of one layout the room is
the one it names, unless another's art is clearly nearer. The cells around a
door's place are measured too, and the exact place wins unless a neighbour
clearly fits better.

The room the game shows (map_ranges). FFVI keeps most rooms on a sheet the size
of the SNES map and shows a rectangle of it. The whole sheet is measured (more
of the same SNES map is more evidence), but whether BG2 belongs to the picture
is read off the room's own cells: the other rooms on a sheet are often wiped.

Measuring (the votes, the checks and the colour search) is slow and cached; the
choice is redone from the cache on every run. --fresh measures again; --recolour
does so from the cached votes, after a change to the colour rules only; --bundles
also reads the PR's files again. data/snes_tile_alignment_hints.json
names places to measure as well (FFVI: the map table of the earlier art-matching
releases). A room checked by hand can be pinned in
data/snes_tile_alignment_pins.json; snes_tile_room_view.py draws a room beside
its SNES map for that.

"Picture" is what a cell shows with all its layers drawn. On the SNES side
BG2 counts when it is locked to BG1 (a moat, a floor under a walkway) and not
when it is a backdrop that scrolls on its own; the PR's cells say which
(Register.bg2_shows).

Writes data/snes_tile_alignment_ff<N>.json: for each PR layout the SNES map,
the offset (SNES cell = PR cell + offset), and the evidence.
"""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import pickle
import sys

import numpy as np

from snes_tile_sources import Source

ROOT = Path(__file__).resolve().parents[1]
POOL = .08           # offsets whose fit is this close to the best are told apart by colour
KEEP = 16            # at most this many of them


def alignment_path(game):
    return ROOT / "data" / f"snes_tile_alignment_ff{game}.json"


def _tilemaps(game):
    """(map id, layout name, asset group, tilemap) for every layout the map table names."""
    import csv
    if game == 6:
        import prdata
        import snes_maps
        paths = snes_maps.pr_tilemaps()
        for mid, row in prdata.Table("map").rows.items():
            path = paths.get(row["map_name"])
            if path:
                group = Path(path).relative_to(prdata.VANILLA).parts[0]
                yield mid, row["map_name"], group, json.loads(Path(path).read_bytes())
        return
    import pr_bundle
    from snes_art_45 import bundles
    master = next(bundles(game).glob("master_assets_all_*.bundle"))
    table = next(raw for path, raw in pr_bundle.text_assets(master) if path.lower().endswith("/map.csv"))
    ids = defaultdict(list)
    for row in csv.DictReader(table.decode("utf-8-sig").splitlines()):
        ids[row["map_name"]].append(int(row["id"]))
    extracted = ROOT / "build" / f"ff{game}_extract"
    if extracted.exists():
        records = ((path.relative_to(extracted).parts[0], path.parent.name, path.read_bytes())
                   for path in sorted(extracted.glob("map_*/**/tilemap.json")))
    else:
        records = ((bundle.name.split("_assets_all_")[0], path.split("/")[-2], raw)
                   for bundle in sorted(bundles(game).glob("map_*_assets_all_*.bundle"))
                   for path, raw in pr_bundle.text_assets(bundle) if path.endswith("/tilemap.json"))
    for group, name, raw in records:
        for mid in ids.get(name, ()):
            yield mid, name, group, json.loads(raw)


def pr_fields(game, fresh=False):
    """Every PR layout, and for each map id the texture its tiles draw from: (texture name, texture).

    A layout has one 16-pixel tile set. Its texture is the tile set's image file in the layout's
    own asset group; the tile set's "name" is often another map's and is not what the game loads.
    """
    cache = ROOT / "build" / "snes_tile_cache" / f"pr_fields_ff{game}.pkl"
    if cache.exists() and not fresh:
        return pickle.loads(cache.read_bytes())
    import pr_images
    if game == 6:
        import snes_rooms
        find = lambda group: pr_images.bundle_for(snes_rooms.GAME, group)
    else:
        from snes_art_45 import bundles
        find = lambda group: next(bundles(game).glob(f"{group}_assets_all_*.bundle"))
    textures = {}
    layouts, atlas_of = [], {}
    for mid, name, group, data in sorted(_tilemaps(game), key=lambda row: row[0]):
        layouts.append((mid, name, data))
        if group not in textures:
            try:
                textures[group] = {key.lower(): (key, value) for key, value in pr_images.textures(find(group)).items()}
            except (FileNotFoundError, StopIteration):
                textures[group] = {}
        for tileset in data["tilesets"]:
            if tileset.get("tilewidth") != 16:
                continue
            stems = (Path(tileset.get("image", "")).stem.lower(), tileset["name"].lower())
            found = next((textures[group][stem] for stem in stems if stem in textures[group]), None)
            if found:
                atlas_of[mid] = found
                break
    result = layouts, atlas_of
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(result, protocol=pickle.HIGHEST_PROTOCOL))
    return result


def _layout_files(game):
    """(layout name, file name, bytes) for every JSON file beside a layout's tilemap."""
    if game == 6:
        import snes_maps
        for name, path in snes_maps.pr_tilemaps().items():
            for other in sorted(Path(path).parent.glob("*.json")):
                yield name, other.name, other.read_bytes()
        return
    import pr_bundle
    from snes_art_45 import bundles
    extracted = ROOT / "build" / f"ff{game}_extract"
    if extracted.exists():
        for tilemap in sorted(extracted.glob("map_*/**/tilemap.json")):
            for other in sorted(tilemap.parent.glob("*.json")):
                yield tilemap.parent.name, other.name, other.read_bytes()
        return
    for bundle in sorted(bundles(game).glob("map_*_assets_all_*.bundle")):
        for path, raw in pr_bundle.text_assets(bundle):
            parts = path.split("/")
            if len(parts) >= 2 and parts[-1].endswith(".json"):
                yield parts[-2], parts[-1], raw


def trigger_cells(game, fresh=False):
    """{layout name: (cells in an event's animation region, cells of a hidden passage)}.

    The PR marks doors, chests, switches and bridges with TileAnimRegion objects in the layout's
    entity files (entity_default.json and the per-event ev_e_*.json): a rectangle in pixels, top
    left first, often a little off the cell grid. An animated tile inside one stands still until its
    event starts it; every other animated tile loops by itself. The cells of hidden_passage.json's
    layers are the second set: the PR fades their tiles out as the party walks under them.
    """
    cache = ROOT / "build" / "snes_tile_cache" / f"pr_triggers_ff{game}.pkl"
    if cache.exists() and not fresh:
        return pickle.loads(cache.read_bytes())
    found = defaultdict(lambda: (set(), set()))

    def walk(layers, cells):
        regions, hidden = cells
        for layer in layers:
            if layer.get("type") == "group":
                walk(layer.get("layers", ()), cells)
            elif layer.get("type") == "tilelayer" and "HiddenPassage" in layer.get("name", ""):
                wide = layer["width"]
                hidden.update((n % wide, n // wide) for n, value in enumerate(layer.get("data", ())) if value)
            elif layer.get("type") == "objectgroup":
                for item in layer.get("objects", ()):
                    if item.get("name") != "TileAnimRegion":
                        continue
                    left, top = round(item["x"] / 16), round(item["y"] / 16)
                    right = max(left + 1, round((item["x"] + item.get("width", 16)) / 16))
                    bottom = max(top + 1, round((item["y"] + item.get("height", 16)) / 16))
                    regions.update((x, y) for x in range(left, right) for y in range(top, bottom))

    for name, file, raw in _layout_files(game):
        if file in ("tilemap.json", "collision.json") or (b"TileAnimRegion" not in raw and b"HiddenPassage" not in raw):
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if isinstance(data, dict):
            walk([data] if data.get("type") == "group" else data.get("layers", ()), found[name])
    result = dict(found)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(result, protocol=pickle.HIGHEST_PROTOCOL))
    return result


def effect_objects(game, fresh=False):
    """{layout name: [(x, y, asset id, name)]}: the effect objects a layout shows from the start.

    The PR draws torch flames, hearth fires and water glints as effect objects over its tiles
    (entity_default.json: object_type 11 with play_on_awake). x, y is the object's place in pixels
    as the file has it, which is also what the running game reports as its tile position; the
    effect is drawn in that cell or the one above it.
    """
    cache = ROOT / "build" / "snes_tile_cache" / f"pr_effects_ff{game}.pkl"
    if cache.exists() and not fresh:
        return pickle.loads(cache.read_bytes())
    found = defaultdict(list)

    def walk(layers, out):
        for layer in layers:
            if layer.get("type") == "group":
                walk(layer.get("layers", ()), out)
            elif layer.get("type") == "objectgroup":
                for item in layer.get("objects", ()):
                    values = {entry.get("name"): entry.get("value") for entry in item.get("properties", ()) or ()}
                    # (the remasters of the NES games also stand their world maps' castles and towers on the
                    # tiles as plain objects, object_type 5 with an asset: the NES drew those in its tiles)
                    if values.get("object_type") == 11 and values.get("play_on_awake") or (
                            game < 4 and values.get("object_type") == 5 and values.get("asset_id")):
                        out.append((item.get("x", 0), item.get("y", 0), values.get("asset_id"), item.get("name", "")))

    for name, file, raw in _layout_files(game):
        if file != "entity_default.json":
            continue
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            continue
        if isinstance(data, dict):
            walk(data.get("layers", ()), found[name])
    result = {name: rows for name, rows in found.items() if rows}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(result, protocol=pickle.HIGHEST_PROTOCOL))
    return result


def plain_objects(game):
    """{layout name: [(x, y, wide, high, asset id, name)]}: the plain objects with a picture of their own
    that a layout of FF I-III stands on its tiles (entity_default.json: object_type 5 with an asset), in
    pixels. Such an object covers the cells from (x, y - high) to (x + wide, y): its place is its lower
    left corner. On the world maps these are the castles, towers and towns the NES drew in its tiles
    (data/snes_tile_effects.json lists the ones to hide), and things an event takes away (FF III's
    statues, a rock): the NES had those in its tiles too and changed the tile, which the table cannot."""
    found = defaultdict(list)
    if game >= 4:
        return found

    def walk(layers, out):
        for layer in layers:
            if layer.get("type") == "group":
                walk(layer.get("layers", ()), out)
            for item in layer.get("objects", ()) or ():
                values = {entry.get("name"): entry.get("value") for entry in item.get("properties", ()) or ()}
                if values.get("object_type") == 5 and values.get("asset_id"):
                    out.append((item.get("x", 0), item.get("y", 0), item.get("width", 16), item.get("height", 16),
                                values["asset_id"], item.get("name", "")))

    for name, file, raw in _layout_files(game):
        if file == "entity_default.json":
            try:
                data = json.loads(raw.decode("utf-8-sig"))
            except ValueError:
                continue
            if isinstance(data, dict):
                walk(data.get("layers", ()), found[name])
    return found


def map_ranges(game, fresh=False):
    """{layout name: (x, y, wide, high)}: the part of a layout the running game keeps, in cells.

    FFVI stores most rooms on a sheet the size of the SNES map (64 x 64, many rooms to a sheet) and
    marks the room with a MapRange object (entity_default.json, object_type 27; a pixel or two off
    the grid in three layouts). The layers of the running game are that rectangle only, and a cell
    is numbered inside it: Layout.index. Layouts without one, and all of FFIV and FFV, are kept whole.
    """
    cache = ROOT / "build" / "snes_tile_cache" / f"pr_ranges_ff{game}.pkl"
    if cache.exists() and not fresh:
        return pickle.loads(cache.read_bytes())
    found = {}

    def walk(layers):
        for layer in layers:
            if layer.get("type") == "group":
                yield from walk(layer.get("layers", ()))
            elif layer.get("type") == "objectgroup":
                yield from layer.get("objects", ())

    for name, file, raw in _layout_files(game):
        if file != "entity_default.json" or b"MapRange" not in raw:
            continue
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            continue
        for item in walk(data.get("layers", ())) if isinstance(data, dict) else ():
            values = {entry.get("name"): entry.get("value") for entry in item.get("properties", ()) or ()}
            if item.get("name") == "MapRange" and values.get("object_type") == 27 and item.get("width") and item.get("height"):
                found[name] = tuple(round(item.get(key, 0) / 16) for key in ("x", "y", "width", "height"))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(found, protocol=pickle.HIGHEST_PROTOCOL))
    return found


def object_cells(game, fresh=False):
    """{layout name: {object group: [(x, y)]}}: the cells of everything a layout's entity_default.json puts in
    its BottomObject, GroundObject, UpperObject and CeilObject groups (people, doors, triggers; not the
    regions over two cells wide or high: the room's range, an event's area). The group is the layer a
    character stands on: the game draws it above that tile layer and under the ones above.
    A Tiled object's y is its bottom edge."""
    cache = ROOT / "build" / "snes_tile_cache" / f"pr_object_cells_ff{game}.pkl"
    if cache.exists() and not fresh:
        return pickle.loads(cache.read_bytes())
    groups = ("BottomObject", "GroundObject", "UpperObject", "CeilObject")
    found = defaultdict(lambda: defaultdict(list))

    def walk(layers, out):
        for layer in layers:
            if layer.get("type") == "group":
                walk(layer.get("layers", ()), out)
            elif layer.get("type") == "objectgroup" and layer.get("name") in groups:
                for item in layer.get("objects", ()):
                    left, bottom = item.get("x", 0), item.get("y", 0)
                    wide, high = max(item.get("width", 16), 1), max(item.get("height", 16), 1)
                    if wide > 32 or high > 32:
                        continue
                    out[layer["name"]] += [(cx, cy) for cx in range(int(left // 16), int((left + wide - 1) // 16) + 1)
                                           for cy in range(int((bottom - high) // 16), int((bottom - 1) // 16) + 1)]

    for name, file, raw in _layout_files(game):
        if file != "entity_default.json":
            continue
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            continue
        if isinstance(data, dict):
            walk(data.get("layers", ()), found[name])
    result = {name: {group: sorted(set(cells)) for group, cells in groups.items()} for name, groups in found.items()}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(result, protocol=pickle.HIGHEST_PROTOCOL))
    return result


def walkable_cells(game, fresh=False):
    """{layout name: {(x, y)}}: the cells the party can stand on, from the layout's collision.json
    (every collision layer; 1 is a wall, 0 and the special kinds - stairs, counters - are not)."""
    cache = ROOT / "build" / "snes_tile_cache" / f"pr_walk_ff{game}.pkl"
    if cache.exists() and not fresh:
        return pickle.loads(cache.read_bytes())
    found = defaultdict(set)

    def walk(layers, cells):
        for layer in layers:
            if layer.get("type") == "group":
                walk(layer.get("layers", ()), cells)
            elif layer.get("type") == "tilelayer" and layer.get("data") and layer.get("width"):
                wide = layer["width"]
                cells.update((n % wide, n // wide) for n, value in enumerate(layer["data"]) if value != 1)

    for name, file, raw in _layout_files(game):
        if file != "collision.json":
            continue
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            continue
        if isinstance(data, dict):
            walk([data] if data.get("type") in ("group", "tilelayer") else data.get("layers", ()), found[name])
    result = dict(found)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(result, protocol=pickle.HIGHEST_PROTOCOL))
    return result


def is_field(name):
    return not name.startswith(("Map_100", "Map_000"))


def stacks(data):
    """{(x, y): {layer: (slot, flip)}} for the tile layers the game draws.

    Only the seven layers the game makes: a layout can hold others, the map makers' notes (FFVI's
    Lethe River has "流れ確認" and "滝確認", arrows for the current and the falls), which the game
    never loads."""
    from snes_tile_atlases import native_cells
    from snes_tile_seams import LAYER_ORDER
    cells = defaultdict(dict)
    for x, y, _, slot, flip, layer in native_cells(data, with_layer=True):
        if layer in LAYER_ORDER and 0 <= x < data["width"] and 0 <= y < data["height"]:
            cells[x, y][layer] = (slot, flip)
    return cells


def pr_picture(cells, atlas):
    """A cell's picture drawn from the PR's own texture."""
    from snes_tile_atlases import native_tile
    from snes_tile_seams import LAYER_ORDER, displayed_tile

    def picture(x, y):
        image = np.zeros((16, 16, 4), np.uint8)
        if atlas is None:
            return image
        for layer, (slot, flip) in sorted(cells[x, y].items(), key=lambda item: LAYER_ORDER.get(item[0], 99)):
            if layer not in LAYER_ORDER:
                continue
            tile = native_tile(atlas, slot)
            if tile.shape != (16, 16, 4):
                continue
            tile = displayed_tile(tile, flip)
            image = np.where(tile[..., 3:] > 32, tile, image)
        return image

    return picture


def labels(data, cells, picture):
    """Two numbers per cell: its distinct visible picture, and its rough look. -1 where nothing is drawn.

    The rough look (mean colour, share of the cell drawn) groups the many variants the PR
    drew of one SNES tile, for the check from the SNES side.
    """
    grid = -np.ones((data["height"], data["width"]), np.int32)
    rough = grid.copy()
    names, looks, seen = {}, {}, {}
    for (x, y), layers in cells.items():
        key = tuple(sorted(layers.items()))
        if key not in seen:
            image = picture(x, y)
            solid = image[..., 3] > 32
            if not solid.any():
                seen[key] = -1, -1
            else:
                mean = image[..., :3][solid].mean(axis=0)
                look = tuple(int(v) for v in mean // 40), int(solid.mean() * 3.99)
                seen[key] = names.setdefault(image.tobytes(), len(names)), looks.setdefault(look, len(looks))
        grid[y, x], rough[y, x] = seen[key]
    return grid, rough


class Register:
    """Vote for offsets, then check them, against the SNES pictures with BG2 ("both") and without ("bg1").

    A vote is one pair of PR cells a few steps apart. Two cells with the same PR
    picture must land on two cells with the same SNES picture (a PR picture may
    be a variant the SNES did not have, never the reverse). Neighbours with
    different PR pictures usually land on different SNES pictures too.
    """
    STEPS = [(dy, dx) for dy in range(4) for dx in range(-3, 4) if dy or dx > 0]
    WRONG = 3            # cost of two equal PR cells on different SNES pictures

    def __init__(self, source):
        self.source = source
        self.ids = sorted(source.fields)
        self.grids = {mode: [source.picture_grid(source.fields[m], mode == "both") for m in self.ids]
                      for mode in ("both", "bg1")}
        shapes = defaultdict(list)
        for i, grid in enumerate(self.grids["both"]):
            shapes[grid.shape].append(i)
        # Per map size: the transform of "equal to the cell one step away" for each step, so a
        # room's pairs correlate against every map and offset at once.
        self.groups = {}
        for mode, grids in self.grids.items():
            for shape, members in shapes.items():
                stack = np.stack([grids[i] for i in members])
                equal = [stack == np.roll(stack, (-dy, -dx), axis=(1, 2)) for dy, dx in self.STEPS]
                same = np.stack([np.fft.rfft2(np.where(e, 1, -self.WRONG).astype(np.float32)).astype(np.complex64)
                                 for e in equal])
                differ = np.stack([np.fft.rfft2(np.where(e, -1, 1).astype(np.float32)).astype(np.complex64)
                                   for e in equal[:2]])
                self.groups[mode, shape] = (members, same, differ)
        self._opens = {}

    def pairs(self, grid):
        """A room's votes: per step the cells equal to the cell one step away, and the unequal neighbours."""
        h, w = grid.shape
        uses = np.bincount(grid[grid >= 0]) if (grid >= 0).any() else np.zeros(1)
        same, differ = [], []
        for n, (dy, dx) in enumerate(self.STEPS):
            if dy >= h or abs(dx) >= w:
                same.append(None)
                continue
            ys, xs = np.mgrid[0:h - dy, max(0, -dx):w - max(0, dx)]
            first, second = grid[ys, xs], grid[ys + dy, xs + dx]
            ok = (first >= 0) & (first == second)
            # A big plain floor is one fact, not a thousand.
            same.append((ys[ok], xs[ok], uses[first[ok]] ** -.5))
            if n < 2:                                   # the steps (0, 1) and (1, 0) come first
                ok = (first >= 0) & (second >= 0) & (first != second)
                differ.append((ys[ok], xs[ok], np.ones(int(ok.sum()))))
        return same, differ

    def candidates(self, grid, mode, keep=60):
        h, w = grid.shape
        found = []
        windows = {}
        for (group_mode, shape), (members, same_hat, differ_hat) in self.groups.items():
            if group_mode != mode:
                continue
            # A PR room wider than the SNES map has cells that lie outside it. Vote with windows
            # no larger than the map (start, middle, end) so those cells do not wrap onto others.
            height, width = min(h, shape[0]), min(w, shape[1])
            for y0 in sorted({0, (h - height) // 2, h - height}):
                for x0 in sorted({0, (w - width) // 2, w - width}):
                    key = y0, x0, height, width
                    if key not in windows:
                        windows[key] = self.pairs(grid[y0:y0 + height, x0:x0 + width])
                    same, differ = windows[key]
                    spectrum = np.zeros(same_hat.shape[1:], np.complex64)
                    for rows, hats in ((same, same_hat), (differ, differ_hat)):
                        total = sum(row[2].sum() for row in rows if row) or 1
                        for n, row in enumerate(rows):
                            if not row or not len(row[0]):
                                continue
                            image = np.zeros(shape, np.float32)
                            np.add.at(image, (row[0] % shape[0], row[1] % shape[1]), row[2] / total)
                            spectrum += hats[n] * np.conj(np.fft.rfft2(image)).astype(np.complex64)
                    votes = np.fft.irfft2(spectrum, s=shape)
                    # Each map's best offsets, so one busy map cannot fill the list with its neighbours.
                    flat = votes.reshape(len(members), -1)
                    order = np.argsort(flat, axis=1)[:, ::-1][:, :3]
                    for k in range(len(members)):
                        for rank, cell in enumerate(order[k]):
                            oy, ox = divmod(int(cell), shape[1])
                            # A crop usually starts inside the map; a wider room starts before its edge.
                            if ox + width > shape[1] and ox > shape[1] // 2:
                                ox -= shape[1]
                            if oy + height > shape[0] and oy > shape[0] // 2:
                                oy -= shape[0]
                            found.append((float(flat[k, cell]) - rank, members[k], ox - x0, oy - y0))
        found.sort(reverse=True)
        seen = set()
        for score, i, ox, oy in found:
            if (i, ox, oy) not in seen:
                seen.add((i, ox, oy))
                yield score, i, ox, oy
                if len(seen) == keep:
                    return

    @staticmethod
    def _usual(first, second):
        """Of the cells where `first` repeats a picture, the share on that picture's usual `second` picture."""
        _, first = np.unique(first, return_inverse=True)
        _, second = np.unique(second, return_inverse=True)
        span = int(second.max()) + 1
        pairs, counts = np.unique(first.astype(np.int64) * span + second, return_counts=True)
        best = np.zeros(int(first.max()) + 1, np.int64)
        np.maximum.at(best, pairs // span, counts)
        repeats = len(first) - len(best)
        return ((best - 1).sum() / repeats if repeats else 0.0), int(repeats)

    def consistency(self, grid, rough, mode, i, ox, oy):
        """How well a room fits a map at an offset, over the cells inside the map.

        forward  where the PR repeats a picture, the share on that picture's usual SNES picture.
                 In a small room on a big black map the black is most of this number, and the
                 SNES map has all sorts of things out there that the remaster painted over:
                 the right place can score lower than an accident (decide lets the colours say so)
        back     where the SNES repeats a picture, the share on that picture's usual rough PR
                 look. A room laid over plain filler passes forward (everything lands on one
                 picture) and fails back.
        cover    the share of the room inside the map, a much repeated picture (the filler a
                 room has past the map's edge) counting little
        Also the repeats counted, the cells inside the map, and the SNES pictures under them.
        """
        original = self.grids[mode][i]
        ys, xs = np.nonzero(grid >= 0)
        weight = np.bincount(grid[ys, xs])[grid[ys, xs]] ** -.5
        inside = (ys + oy >= 0) & (ys + oy < original.shape[0]) & (xs + ox >= 0) & (xs + ox < original.shape[1])
        cover = float(weight[inside].sum() / weight.sum())
        ys, xs = ys[inside], xs[inside]
        if len(ys) < 2:
            return 0.0, 0.0, 0.0, 0, 0, np.zeros(0, np.int64)
        there = original[ys + oy, xs + ox]
        forward, repeats = self._usual(grid[ys, xs], there)
        back, _ = self._usual(there, rough[ys, xs])
        return forward, back, cover, repeats, int(len(ys)), there

    def same_layout(self, first, second):
        """Do two candidates put the same arrangement of pictures under the room (another palette or sheet)?"""
        if len(first) != len(second) or len(first) < 2:
            return False
        return min(self._usual(first, second)[0], self._usual(second, first)[0]) >= .9

    def _open(self, i):
        """Per cell of a map: BG1 draws nothing there and BG2 does. None for a map without BG2."""
        if i not in self._opens:
            field = self.source.fields[self.ids[i]]
            first, second = field.layers
            if second is None:
                self._opens[i] = None
            else:
                def drawn(layer, numbers):
                    table = np.zeros(int(numbers.max()) + 1, bool)
                    for n in np.unique(numbers):
                        low, high = self.source.tile(field.look, layer, int(n))
                        table[n] = bool(low[..., 3].any() or high[..., 3].any())
                    return table[numbers]
                sx, sy = field.shift
                rows = (np.arange(first.shape[0]) + sy) % second.shape[0]
                cols = (np.arange(first.shape[1]) + sx) % second.shape[1]
                self._opens[i] = ~drawn(0, first) & drawn(1, second[np.ix_(rows, cols)])
        return self._opens[i]

    def bg2_shows(self, grid, i, ox, oy, room=None):
        """Is the map's BG2 part of this room's picture?

        Where only BG2 has something, either the PR draws tiles too (a layer locked to BG1, like a
        castle's moat) or it leaves the cells empty (a backdrop that scrolls on its own, which the
        PR draws another way). A map whose BG2 never shows alone keeps it: it fills BG1's gaps.
        room: the cells the game keeps (map_ranges). FFVI's sheets hold the whole SNES map with the
        other rooms often wiped, and an empty cell out there says nothing about this room's floor.
        """
        gaps = self._open(i)
        if gaps is None:
            return False
        ys, xs = np.mgrid[0:grid.shape[0], 0:grid.shape[1]]
        inside = (ys + oy >= 0) & (ys + oy < gaps.shape[0]) & (xs + ox >= 0) & (xs + ox < gaps.shape[1])
        if room is not None:
            inside &= room
        ys, xs = ys[inside], xs[inside]
        there = gaps[ys + oy, xs + ox]
        return there.sum() < 4 or (grid[ys, xs][there] >= 0).mean() >= .5


class Colours:
    """Find a room on the SNES maps by its colours.

    A cell is boiled down to its mean colour; a room is then a small picture, one pixel a cell, and
    so is every SNES map. The room is laid on each map at every offset and the two pictures are
    correlated over the cells they share (each side's own average taken off first, so a brighter
    redraw of the same art still matches). The right map and offset stand out as one sharp peak:
    a town's streets and roofs line up at one place only. No single tile is matched by its art;
    the whole room is.

    Cells that say nothing are left out of the room: empty ones, and ones of one flat colour (the
    black around a small room, which the PR draws with a grain of a shade or two; the mask colours
    its water renderer reads). On the SNES side too, and a cell the ROM reader cannot draw all of.
    `shared` is the cells a placement was judged on. `bare` is the room's drawn cells that lie on
    the SNES's nothing (a flat dark cell, or none): a room that is mostly bare is not there, however
    well its tiles "fit". A flat cell of another colour (sand, sky) or one the reader cannot draw
    is neither: it leaves the colours without a say and the structure to decide.
    """
    NEED = .6            # the share of the room's cells that must lie on the map
    PLAIN = 36.0         # a stretch of map whose colours vary less than this per cell says nothing
    CHUNK = 96
    FLAT = 8             # a PR cell whose colours span no more than this is one flat colour
    DARK = 32            # a flat SNES cell darker than this is the nothing around a room;
    LIT = 40             # ... and a PR cell at least this bright on it is bare

    def __init__(self, source, ids):
        self.source = source
        self.ids = ids
        self.maps = {}          # (i, mode) -> (colours (H, W, 3) float32, drawable (H, W) bool)
        self.voids = {}         # (i, mode) -> (H, W) bool: nothing is drawn there
        self.groups = defaultdict(list)
        self._spectra = {}      # (map shape, transform shape) -> the maps' transforms, for the next room of that size
        for i, snes in enumerate(ids):
            field = source.fields[snes]
            for mode in (("both", "bg1") if field.layers[1] is not None else ("bg1",)):
                colours, valid, self.voids[i, mode] = self._map(field, mode == "both")
                if valid.sum() >= 12:
                    self.maps[i, mode] = colours, valid
                    self.groups[valid.shape].append((i, mode))

    def _map(self, field, both):
        first, second = field.layers
        h, w = first.shape
        pair = first.astype(np.int64) * 65536
        if both and second is not None:
            sx, sy = field.shift
            rows = (np.arange(h) + sy) % second.shape[0]
            cols = (np.arange(w) + sx) % second.shape[1]
            pair += second[np.ix_(rows, cols)] + 1
        values, inverse = np.unique(pair, return_inverse=True)
        colours = np.zeros((len(values), 3), np.float32)
        valid = np.zeros(len(values), bool)
        void = np.zeros(len(values), bool)
        for n, value in enumerate(values):
            upper, lower = divmod(int(value), 65536)
            lower = lower - 1 if lower else None
            if self.source.missing(field.look, 0, upper) or self.source.missing(field.look, 1, lower):
                continue
            image = self.source.picture(field.look, upper, lower)
            seen = image[..., 3] > 0
            pixels = image[..., :3][seen]
            if seen.sum() >= 64 and (pixels != pixels[0]).any():
                colours[n] = pixels.mean(axis=0)
                valid[n] = True
            else:                                       # one flat colour, or next to nothing: dark, it is the filler around a room
                void[n] = not len(pixels) or int(pixels.max()) < self.DARK
        return colours[inverse].reshape(h, w, 3), valid[inverse].reshape(h, w), void[inverse].reshape(h, w)

    @staticmethod
    def room(cells, picture):
        """(colours (h, w, 3), telling (h, w), (x0, y0)): the room's cells that say something, cut to their bounds."""
        found = {}
        cache = {}
        for (x, y), layers in cells.items():
            key = tuple(sorted(layers.items()))
            if key not in cache:
                image = picture(x, y)
                solid = image[..., 3] > 32
                colour = None
                if solid.sum() >= 64:
                    pixels = image[..., :3][solid]
                    if int(np.ptp(pixels, axis=0).max()) > Colours.FLAT:
                        colour = pixels.mean(axis=0)
                cache[key] = colour
            if cache[key] is not None:
                found[x, y] = cache[key]
        if len(found) < 12:
            return None
        x0, y0 = min(x for x, _ in found), min(y for _, y in found)
        wide, high = max(x for x, _ in found) - x0 + 1, max(y for _, y in found) - y0 + 1
        colours = np.zeros((high, wide, 3), np.float32)
        telling = np.zeros((high, wide), bool)
        for (x, y), colour in found.items():
            colours[y - y0, x - x0] = colour
            telling[y - y0, x - x0] = True
        return colours, telling, (x0, y0)

    def search(self, room, keep=8):
        """[(score, i, mode, ox, oy, cells)] best first: every map's two best offsets, the `keep` best of them all.
        SNES cell = PR cell + offset; score 1 is a room whose colours follow the map's exactly."""
        from scipy import fft
        colours, telling, (x0, y0) = room
        h, w = telling.shape
        count = int(telling.sum())
        a = (colours - colours[telling].mean(axis=0)) * telling[..., None]
        found = []
        for (H, W), members in self.groups.items():
            shape = (fft.next_fast_len(H + h - 1, real=True), fft.next_fast_len(W + w - 1, real=True))
            forward = lambda image: fft.rfft2(image, shape, workers=-1)
            back = lambda spectrum: fft.irfft2(spectrum, shape, workers=-1)
            fa = np.conj(forward(np.moveaxis(a, -1, 0)))                 # (3, ...)
            faa = np.conj(forward((a * a).sum(axis=-1)))
            fma = np.conj(forward(telling.astype(np.float32)))
            if ((H, W), shape) not in self._spectra:
                if sum(sum(part[0].nbytes for part in parts) * 5 // 3 for parts in self._spectra.values()) > 1 << 30:
                    self._spectra.clear()
                parts = self._spectra[(H, W), shape] = []
                for start in range(0, len(members), self.CHUNK):
                    part = members[start:start + self.CHUNK]
                    mb = np.stack([self.maps[key][1] for key in part])
                    # each map's own average off first: the sums stay small, and the score does not change
                    b = np.stack([(self.maps[key][0] - self.maps[key][0][self.maps[key][1]].mean(axis=0)) * self.maps[key][1][..., None]
                                  for key in part])                                 # (M, H, W, 3)
                    parts.append((forward(np.moveaxis(b, -1, 1)), forward((b * b).sum(axis=-1)), forward(mb.astype(np.float32))))
            for start, (fb, fbb, fmb) in zip(range(0, len(members), self.CHUNK), self._spectra[(H, W), shape]):
                part = members[start:start + self.CHUNK]
                n = back(fma * fmb)
                sab = back((fa[None] * fb).sum(axis=1))
                sa = back(fa[None] * fmb[:, None])                       # (M, 3, ...)
                sb = back(fma[None, None] * fb)
                saa = back(faa[None] * fmb)
                sbb = back(fma[None] * fbb)
                n = np.maximum(n, 1e-3)
                num = sab - (sa * sb).sum(axis=1) / n
                da = saa - (sa * sa).sum(axis=1) / n
                db = sbb - (sb * sb).sum(axis=1) / n
                score = num / np.sqrt(np.maximum(da * db, 1e-6))
                score[(n < max(12, self.NEED * count)) | (da < self.PLAIN * n) | (db < self.PLAIN * n)] = -1
                # only offsets that lay the room on the map: -(h - 1) .. H - 1
                ys = np.arange(shape[0])
                xs = np.arange(shape[1])
                oys = np.where(ys < H, ys, ys - shape[0])
                oxs = np.where(xs < W, xs, xs - shape[1])
                score[:, oys <= -h, :] = -1
                score[:, :, oxs <= -w] = -1
                flat = score.reshape(len(part), -1)
                order = np.argpartition(flat, -2, axis=1)[:, -2:]
                for k, (i, mode) in enumerate(part):
                    for cell in order[k]:
                        value = float(flat[k, cell])
                        if value <= 0:
                            continue
                        iy, ix = divmod(int(cell), shape[1])
                        found.append((value, i, mode, int(oxs[ix]) - x0, int(oys[iy]) - y0, int(round(float(n[k, iy, ix])))))
        found.sort(reverse=True)
        return found[:keep]

    def at(self, room, i, mode, ox, oy, need=.3):
        """(score, cells, bare) of one map and offset: the colour match, the cells it was judged on, and the
        room's lit cells that lie on nothing the SNES draws. Score 0 when too little of the room lies on the map."""
        colours, telling, (x0, y0) = room
        void = self.voids[i, mode]
        ys, xs = np.nonzero(telling)
        sy, sx = ys + y0 + oy, xs + x0 + ox
        inside = (sy >= 0) & (sy < void.shape[0]) & (sx >= 0) & (sx < void.shape[1])
        ys, xs, sy, sx = ys[inside], xs[inside], sy[inside], sx[inside]
        bare = int((void[sy, sx] & (colours[ys, xs].max(axis=1) >= self.LIT)).sum())
        if (i, mode) not in self.maps:
            return 0.0, 0, bare
        b, mb = self.maps[i, mode]
        ok = mb[sy, sx]
        ys, xs, sy, sx = ys[ok], xs[ok], sy[ok], sx[ok]
        if len(ys) < max(12, need * telling.sum()):
            return 0.0, int(len(ys)), bare
        first = colours[ys, xs] - colours[telling].mean(axis=0)
        second = b[sy, sx]
        first = first - first.mean(axis=0)
        second = second - second.mean(axis=0)
        da, db = float((first * first).sum()), float((second * second).sum())
        if min(da, db) < self.PLAIN * len(ys):
            return 0.0, int(len(ys)), bare
        return float((first * second).sum() / np.sqrt(da * db)), int(len(ys)), bare


def art_distance(source, field, ox, oy, cells, picture_of, both=True, sample=240):
    """Mean colour difference between the SNES picture and the PR's own art over the room's cells inside the map."""
    height, width = field.layers[0].shape
    keys = sorted((x, y) for x, y in cells if 0 <= x + ox < width and 0 <= y + oy < height)
    step = max(1, len(keys) // sample)
    total = count = 0
    for x, y in keys[::step]:
        native = picture_of(x, y)
        upper, lower = source.cell(field, x + ox, y + oy)
        original = source.picture(field.look, upper, lower if both else None)
        shared = (native[..., 3] > 32) & (original[..., 3] > 0)
        if shared.sum() < 64:
            continue
        total += np.abs(native[..., :3][shared].astype(np.int16) - original[..., :3][shared]).mean()
        count += 1
    return total / count if count else 255.0


def measure(game, fresh=False, only=None, bundles=False, recolour=False):
    """The slow half: for every PR layout, the offsets worth deciding between, each with its fit and
    its colour distance. Kept in build/snes_tile_cache/measured_ff<N>.pkl so the decision can be redone at once.

    recolour: after a change to the colour rules only (class Colours). The places are taken from the
    cache, since the votes do not change, and every place is measured again; the colour search (most
    of the time) is run again only for a room whose telling cells changed.
    """
    cache = ROOT / "build" / "snes_tile_cache" / f"measured_ff{game}.pkl"
    kept = pickle.loads(cache.read_bytes()) if cache.exists() and not fresh else {}
    if kept and not only and not recolour:
        return kept
    if not recolour:
        kept = {}
    source = Source(game)
    register = Register(source)
    colours = Colours(source, register.ids)
    index = {snes: i for i, snes in enumerate(register.ids)}
    layouts, atlas_of = pr_fields(game, bundles)
    hinted = hints(game)
    doors = paired(game)
    ranges = map_ranges(game)
    result = {}
    for done, (mid, name, data) in enumerate(layouts):
        if not is_field(name) or (only and name not in only):
            continue
        if done % 50 == 0:
            print(f"FF{game}: measuring layout {done} of {len(layouts)}", file=sys.stderr, flush=True)
        cells = stacks(data)
        row = {"id": mid, "size": [data["width"], data["height"]], "cells": len(cells)}
        result[f"{name}#{mid}"] = row
        if mid not in atlas_of:
            row["status"] = "no texture" if cells else "empty"
            continue
        picture = pr_picture(cells, atlas_of[mid][1])
        grid, rough = labels(data, cells, picture)
        row["cells"] = int((grid >= 0).sum())
        if row["cells"] < 12:
            row["status"] = "empty"
            continue
        # Offsets are voted for with and without BG2; whether BG2 belongs to the picture is then
        # read off the PR's own cells, not left to the scores.
        offsets = {}
        room = colours.room(cells, picture)
        row["telling"] = int(room[1].sum()) if room else 0
        before = kept.get(f"{name}#{mid}", {}).get("candidates")
        if before:
            for old in before:
                offsets[index[old["snes"]], old["offset"][0], old["offset"][1]] = old["votes"]
            located = colours.search(room) if room and row["telling"] != kept[f"{name}#{mid}"].get("telling") else []
        else:
            for mode in ("both", "bg1"):
                for votes, i, ox, oy in register.candidates(grid, mode):
                    offsets[i, ox, oy] = max(votes, offsets.get((i, ox, oy), votes))
            # ... and the places the room's colours point at are always looked at.
            located = colours.search(room) if room else []
        for _, i, _, ox, oy, _ in located:
            offsets.setdefault((i, ox, oy), 0.0)
        # ... and so are the places an earlier table had for the room: looked at, not believed.
        told = [(index[snes], ox, oy) for snes, ox, oy in hinted.get(str(mid), ()) if snes in index]
        # ... and the places the game's own doors and chests give it (a door can be a cell off).
        # (FF I-III: a floor's place is exact)
        near = (0,) if game < 4 else (-1, 0, 1)
        told += [(index[snes], ox + dx, oy + dy) for snes, ox, oy, _ in doors.get(mid, ()) if snes in index
                 for dx in near for dy in near]
        told = list(dict.fromkeys(told))
        if any(sure for *_, sure in doors.get(mid, ())):
            row["told"] = [[snes, ox, oy] for snes, ox, oy, sure in doors[mid] if sure]
        for key in told:
            offsets.setdefault(key, 0.0)
        checked = {}
        room_only = None
        if name in ranges:
            left, top, wide, high = ranges[name]
            room_only = np.zeros(grid.shape, bool)
            room_only[max(top, 0):top + high, max(left, 0):left + wide] = True
        for (i, ox, oy), votes in offsets.items():
            mode = "both" if register.bg2_shows(grid, i, ox, oy, room_only) else "bg1"
            forward, back, cover, repeats, inside, footprint = register.consistency(grid, rough, mode, i, ox, oy)
            checked[i, ox, oy, mode] = (forward * (back * cover) ** .5, votes, repeats, inside, footprint, forward, back)
        if not checked:
            row["status"] = "no candidate"
            continue
        top = max(c[0] for c in checked.values())
        if before:
            pool = list(checked)        # the places chosen last time, in their order, and any the colours now add
        else:
            pool = sorted((key for key, c in checked.items() if c[0] >= top - POOL), key=lambda key: -checked[key][0])[:KEEP]
            for place in [(i, ox, oy) for _, i, _, ox, oy, _ in located] + told:
                pool.extend(key for key in checked if key[:3] == place and key not in pool)
        row["candidates"] = []
        for i, ox, oy, mode in pool:
            fit, votes, repeats, inside, _, forward, back = checked[i, ox, oy, mode]
            colour = art_distance(source, source.fields[register.ids[i]], ox, oy, cells, picture, mode == "both")
            match, shared, bare = colours.at(room, i, mode, ox, oy) if room else (0.0, 0, 0)
            row["candidates"].append({"snes": register.ids[i], "offset": [ox, oy], "bg2": mode == "both",
                                      "fit": round(float(fit), 4), "consistency": round(float(forward), 4),
                                      "back": round(float(back), 4), "repeats": repeats, "inside": inside,
                                      "votes": round(float(votes), 3), "art_distance": round(float(colour), 2),
                                      "colour": round(match, 4), "shared": shared, "bare": bare})
        pairs = [(a, b) for a in range(len(pool)) for b in range(a + 1, len(pool))]
        row["twins"] = [(a, b) for a, b in pairs if register.same_layout(checked[pool[a]][4], checked[pool[b]][4])]
        # the very same pictures under the room: a copy of the map, or the same place with and without BG2
        row["same"] = [(a, b) for a, b in pairs if len(checked[pool[a]][4]) == len(checked[pool[b]][4]) >= 2
                       and (checked[pool[a]][4] == checked[pool[b]][4]).mean() >= .9]
    if not only:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(pickle.dumps(result, protocol=pickle.HIGHEST_PROTOCOL))
    return result


SINGLED = .6         # a colour match this good can speak for a place
AHEAD = .3           # ... if it is this far above the structural choice's colour match
CLOSE = .15          # ... and its fit is no further than this below the structural choice's
LEAD = .1            # with no sound structure: the colours' place must lead every other by this much
AGREES = .45         # a colour match this good is noted as agreeing ("both")
DOORS = .15          # a place the doors name with fair structure needs no more colour match than this
TELLING = 30         # cells that say something, for the colours to have a say at all
COVER = .4           # the share of a room's telling cells that must not lie on the SNES's black nothing
SHIFT = 2            # offsets of one map this near each other are told apart by fit, not by colour
LOOSE = .5           # a place the colours single out against a sound fit must be at least this consistent


def decide(row):
    """Choose among a room's candidates and say how sure the choice is."""
    candidates = row["candidates"]
    twins = set(map(tuple, row["twins"]))
    copies = set(map(tuple, row.get("same", ())))
    count = range(len(candidates))
    telling = row.get("telling", 0)
    judged = telling >= TELLING and any("colour" in c for c in candidates)
    top = candidates[0]["fit"]

    def place(n):
        return candidates[n]["snes"], candidates[n]["offset"]

    def same(a, b):                     # the same arrangement of pictures under another palette or map number,
        if a == b or (min(a, b), max(a, b)) in twins:       # or the same map and offset with and without BG2
            return True
        return place(a) == place(b)

    def copy(a, b):                     # the very same pictures: nothing to choose between
        return a == b or (min(a, b), max(a, b)) in copies or place(a) == place(b)

    def shifted(a, b):                  # the same map a cell or two over: their colours are much alike
        (first, (ax, ay)), (second, (bx, by)) = place(a), place(b)
        return first == second and abs(ax - bx) <= SHIFT and abs(ay - by) <= SHIFT

    def nearer(a, b):                   # a's pictures are clearly nearer the PR's colours than b's, and the
        if judged and match(a) < match(b) - LEAD:           # room's pattern of colours does not say otherwise
            return False                # (around a small room the black filler is most of the distance)
        return candidates[b]["art_distance"] >= 1.2 * candidates[a]["art_distance"] + 2

    def fit(n):
        return candidates[n]["fit"]

    def match(n):                       # the colour match, less the share of the room that lies on nothing:
        if not telling:                 # a fine match over the half of a room that is on the map says less
            return 0.0
        return candidates[n].get("colour", 0.0) * (1 - min(1.0, candidates[n].get("bare", 0) / telling))

    def fair(n):
        return candidates[n]["consistency"] >= .6 and fit(n) >= .3

    def sound(n):
        return candidates[n]["consistency"] >= .8 and fit(n) >= .5 and candidates[n]["repeats"] >= 12

    def known(n):                       # the colours could be judged there (0 is "could not", never a score)
        return candidates[n].get("colour", 0.0) != 0.0

    def colours(n):                     # among equals: the better colour match, then the nearer art
        return -round(match(n), 1) if judged else 0, candidates[n]["art_distance"], n

    def covered(n):                     # the room does not mostly lie on nothing the SNES draws
        return not judged or candidates[n].get("bare", 0) < (1 - COVER) * telling

    doors = [tuple(spot) for spot in row.get("told", ())]

    def told(n):                        # the game's own doors or chests put the room on this map, about here
        snes, (ox, oy) = place(n)
        return any(snes == other and abs(ox - x) <= 1 and abs(oy - y) <= 1 for other, x, y in doors)

    def bearable(n):                    # ... and what is seen there does not speak against it
        if not covered(n):
            return False
        if sound(n) or not judged or not known(n):
            return fair(n)
        return (fair(n) and match(n) >= DOORS) or (match(n) >= AGREES and fit(n) >= .3)

    # By structure: the best fit, told from its near equals (the places the votes found; a place only the
    # colour search brought in has to earn its way below). A place that leaves most of the room on
    # nothing comes after any that does not: a plain clearing "fits" an empty map.
    ranked = sorted((n for n in count if covered(n)), key=lambda n: (-fit(n), n)) or list(count)
    top = fit(ranked[0])
    pool = [n for n in ranked if fit(n) >= top - POOL]
    pick = min((n for n in pool if same(n, ranked[0])), key=colours)
    # An offset that fits a little less well but is clearly nearer in colour is the room: the PR's
    # tile at a cell is a redraw of the SNES tile at that cell.
    better = [n for n in pool if not same(n, pick) and nearer(n, pick)]
    if better:
        pick = min(better, key=colours)
        pick = min((n for n in pool if same(n, pick)), key=colours)
    by = "structure"
    lead = None
    singled = False
    elsewhere = False
    if judged:
        best = max(count, key=lambda n: (match(n), fit(n)))
        lead = match(best) - max((match(n) for n in count if not copy(n, best) and not shifted(n, best)), default=0.0)
        if sound(pick):
            # Overturned only by a place that fits about as well and whose colours are far ahead.
            rivals = [n for n in count if not copy(n, pick) and fair(n) and fit(n) >= fit(pick) - CLOSE
                      and match(n) >= SINGLED and match(n) >= match(pick) + AHEAD]
            best = max(rivals, key=lambda n: (match(n), fit(n))) if rivals else None
            if best is None and known(pick):
                # ... or the colours know this place and say the room is elsewhere: one layout far ahead of
                # every other, this one among them. (A small room on a big black map: the black is most of
                # the fit, and the SNES map has things out there that the remaster painted over.)
                other = max(count, key=lambda n: (match(n), fit(n)))
                rest = max((match(n) for n in count if not same(n, other) and not shifted(n, other)), default=0.0)
                if not same(other, pick) and not shifted(other, pick) and match(other) >= match(pick) + AHEAD:
                    if match(other) >= SINGLED and match(other) >= rest + AHEAD and candidates[other]["consistency"] >= LOOSE:
                        best = other
                    elif match(other) >= AGREES:
                        elsewhere = True
        elif not (match(best) >= SINGLED and lead >= LEAD and fair(best)):
            best = None
        elif copy(best, pick):
            best, singled = None, True  # the colours single out the very place the structure chose
        if best is not None:
            # among that place's copies and its neighbours a cell or two over, the one that fits best
            pick = max((n for n in count if copy(n, best) or (shifted(n, best) and match(n) >= match(best) - .15)),
                       key=lambda n: (fit(n), match(n), -n))
            by = "colours"
        elif match(pick) >= AGREES:
            by = "both"
    # The game's own doors and chests say which SNES map a room is, to a cell or so (the kit's map
    # pairing: no art in it). A place they name that the evidence can live with is the room, unless the
    # structure is sound somewhere else and the colours are far better there; and among maps of one
    # layout the room is the one they name, unless another's art is clearly nearer.
    named = [n for n in count if told(n) and bearable(n)]
    corroborated = False
    if named:
        if not any(same(n, pick) for n in named):
            other = min(named, key=lambda n: (-round(fit(n), 2), *colours(n)))
            # (a sound choice gives way only to a place that is sound too, or whose colours are no worse)
            if not sound(pick) or sound(other) or not judged or match(other) >= match(pick) - LEAD:
                pick = other
                by = "doors"
        kin = [n for n in named if same(n, pick) and place(n)[1] == place(pick)[1]]
        if kin and pick not in kin:
            other = min(kin, key=lambda n: (-round(fit(n), 2), *colours(n)))
            if not nearer(pick, other):
                pick = other
        corroborated = pick in named
        # A door can be a cell off, so the cells around its place were looked at too. One of them is the
        # room only where it clearly fits better there and the colours are no worse.
        exact = [n for n in named if shifted(n, pick) and (place(n)[0], *place(n)[1]) in doors]
        if corroborated and exact and pick not in exact:
            spot = max(exact, key=lambda n: (fit(n), match(n)))
            if not (fit(pick) > fit(spot) + .05 and match(pick) >= match(spot) - .15):
                pick = spot
    chosen = candidates[pick]
    rivals = [n for n in count if not same(n, pick)]
    undecided = [n for n in rivals if fit(pick) - fit(n) < .05 and not nearer(pick, n) and fit(n) >= top - POOL
                 and not (judged and match(pick) >= match(n) + AHEAD)]
    if by == "colours" or singled or corroborated:
        undecided = []                  # the colours, or the doors, have told it from the others
    out = dict(chosen)
    out["by"] = by if by == "doors" or not corroborated else by + "+doors"
    if lead is not None:
        out["colour_lead"] = round(lead, 4)
    out["runner_up"] = max((fit(n) for n in rivals), default=0.0)
    out["same_layout"] = [[candidates[n]["snes"], *candidates[n]["offset"], candidates[n]["art_distance"]]
                          for n in sorted((n for n in count if n != pick and same(n, pick)), key=colours)
                          if place(n) != place(pick)][:6]
    if undecided:
        other = candidates[undecided[0]]
        out["rival"] = [other["snes"], *other["offset"], other["fit"], other["art_distance"]]
    if by == "colours" or singled:
        status = "aligned" if fair(pick) else "weak"
    else:
        status = "aligned" if sound(pick) and not undecided else "weak" if fair(pick) else "unmatched"
    # A room that mostly lies on nothing (a plain clearing over an empty map fits anything) is not known
    # well enough.
    if status == "aligned" and not covered(pick):
        status, out["doubt"] = "weak", "most of the room is on nothing the SNES draws"
    if status == "aligned" and elsewhere:
        status, out["doubt"] = "weak", "the colours point elsewhere"
    if corroborated:
        status = "aligned"
        out.pop("doubt", None)
    elif doors and status == "aligned" and not any(same(n, pick) for n in count if told(n)):
        out["doors_say"] = [list(spot) for spot in doors][:3]      # for the report: evidence against the doors
    out["status"] = status
    return out


def hints(game):
    """Places worth a look from data/snes_tile_alignment_hints.json: {"ff6": {"<PR map id>": [[SNES map, ox, oy]]}}.
    A hint is measured like any other place and has to win on the evidence."""
    path = ROOT / "data" / "snes_tile_alignment_hints.json"
    return json.loads(path.read_text(encoding="utf-8")).get(f"ff{game}", {}) if path.exists() else {}


LOGIC = ("chests", "exits", "door", "door-in", "manual")


def paired(game):
    """{PR map id: [(SNES map, ox, oy, sure)]} from the kit's map pairing (data/snes_pr_maps.json, FFVI):
    SNES cell = PR cell + (ox, oy). `sure` pairs come from the game's own logic (a chest's contents, a
    door followed to its destination, a hand pair) and are evidence of their own; the others (tiles,
    layout) are places to look at. Pairs marked lookalike are another place's room and are left out."""
    if game < 4:
        return floor_paired(game)
    path = ROOT / "data" / "snes_pr_maps.json"
    if game != 6 or not path.exists():
        return {}
    found = defaultdict(list)
    for snes, rows in json.loads(path.read_text(encoding="utf-8"))["maps"].items():
        for row in rows:
            if not row.get("lookalike"):
                found[row["pr_id"]].append((int(snes), -row["dx"], -row["dy"], row["how"] in LOGIC and not row.get("cross")))
    return dict(found)


FLOOR_SURE = .9      # FF I-III: a floor overlap this good names the room, with every floor plan within FLOOR_LEAD of the
                     # best (the pictures tell those apart) and the rest further off than that
FLOOR_LEAD = .05
FLOOR_LOOK = .6      # ... and one this good is a place to look at
FLOOR_PLACES = 12    # ... at most this many per room
FLOOR = .8           # ... and no room is called aligned whose floor overlaps the NES map's less than this


def floor_paired(game):
    """{PR map id: [(NES map, ox, oy, sure)]} for FF I-III from data/nes_floor_pairs_ff<N>.json
    (tools/nes_floor_pairs.py): the NES maps whose floor, where the party can stand, lies under the
    room's. The remasters redrew every tile but a room that is the NES room kept its floor, so a
    clear overlap is evidence of its own, like FFVI's doors and chests; the pictures then say which
    of the maps with that floor plan (other colours, another way in) it is."""
    path = ROOT / "data" / f"nes_floor_pairs_ff{game}.json"
    if not path.exists():
        return {}
    found = defaultdict(list)
    for name, row in json.loads(path.read_text(encoding="utf-8")).items():
        places = row.get("places") or ()
        best = places[0][3] if places else 0.0
        for snes, ox, oy, iou in places[:FLOOR_PLACES]:
            if iou >= FLOOR_LOOK:
                found[int(name.rsplit("#", 1)[1])].append(
                    (snes, ox, oy, iou >= FLOOR_SURE and iou >= best - FLOOR_LEAD and row.get("lead", 0.0) >= FLOOR_LEAD))
    return dict(found)


def floor_overlaps(game, result):
    """FF I-III: note each room's floor overlap at its chosen place, and doubt a room whose floors differ."""
    import importlib
    import nes_floor_pairs
    reader = importlib.import_module(f"nes_ff{game}").Game()
    walk = walkable_cells(game)
    layouts = {f"{name}#{mid}": (name, data) for mid, name, data in pr_fields(game)[0]}
    floors = {}
    for key, row in result.items():
        if row.get("snes") is None or row["snes"] >= 0x8000 or key not in layouts:
            continue
        name, data = layouts[key]
        if row["snes"] not in floors:
            entry = reader.maps[row["snes"]]
            floors[row["snes"]] = np.asarray(reader.walkable(entry.look), bool)[np.asarray(entry.tiles)]
        row["floor"] = round(nes_floor_pairs.at(nes_floor_pairs.pr_floor(data, walk.get(name)), floors[row["snes"]], *row["offset"]), 4)
        if row.get("status") == "aligned" and not row.get("pinned") and row["floor"] < FLOOR:
            row["status"], row["doubt"] = "weak", "the floors differ"


def reachable_twins(game, result, measures):
    """FF III: a room put on a map the game never goes to moves to the reachable map with the very same tiles.

    The ROM numbers 512 field maps and the game walks into about 380 (the reader's `parent`: the
    entrances followed down from the world maps). The other numbers still point at some room's tiles, in
    whatever colours their bytes happen to give, so one of them matches that room's tiles exactly and can
    win on colours by a hair: the cave the game opens in came out green (map 358) instead of Altar
    Cave's own 22. A map the game can reach beats one it cannot; among several, the better colours."""
    import importlib
    reader = importlib.import_module(f"nes_ff{game}").Game()
    reach = getattr(reader, "parent", None)
    if not reach:
        return
    for key, row in result.items():
        snes = row.get("snes")
        if row.get("status") != "aligned" or row.get("pinned") or snes is None or snes >= 0x8000 or snes in reach:
            continue
        tiles = np.asarray(reader.maps[snes].tiles)

        def twin(other):
            return other in reach and other in reader.maps and np.array_equal(np.asarray(reader.maps[other].tiles), tiles)

        measured = [c for c in measures.get(key, {}).get("candidates", ())
                    if list(c["offset"]) == list(row["offset"]) and twin(c["snes"])]
        if measured:
            best = max(measured, key=lambda c: (c.get("colour", 0.0), -c["art_distance"]))
            row.update(best)
        else:
            told = [other for other, ox, oy in row.get("told", ()) if [ox, oy] == list(row["offset"]) and twin(other)]
            if len(told) != 1:
                continue
            row["snes"] = told[0]
        row["by"], row["unreachable"] = row.get("by", "") + "+reachable", snes


def pins(game):
    """Hand-checked room alignments and rooms that need to keep PR tiles."""
    path = ROOT / "data" / "snes_tile_alignment_pins.json"
    return json.loads(path.read_text(encoding="utf-8")).get(f"ff{game}", {}) if path.exists() else {}


def register_game(game, fresh=False, only=None, bundles=False, recolour=False):
    result, measures = {}, {}
    pinned = pins(game)
    for name, measured in measure(game, fresh or bundles, only, bundles, recolour).items():
        row = {key: value for key, value in measured.items() if key not in ("candidates", "twins")}
        if "candidates" in measured:
            row.update(decide(measured))
        if name in pinned:
            pin = pinned[name]
            row.update(pin)
            if "snes" in pin:
                row.update(status="aligned", pinned=True)
        result[name] = row
        measures[name] = measured
    if game < 4:
        reachable_twins(game, result, measures)
        floor_overlaps(game, result)
    # A room far off its game's usual colour distance is suspect unless it fits very well.
    distances = [row["art_distance"] for row in result.values() if row.get("status") == "aligned" and not row.get("pinned")]
    if len(distances) >= 20:
        low, high = np.percentile(distances, [25, 75])
        for row in result.values():
            # (not one the doors vouch for, nor one whose pattern of colours singles the place out: the
            # distance is taken colour by colour, and a recoloured area or the PR's water mask is far off)
            telling = row.get("telling", 0)
            pattern = row.get("colour", 0.0) * (1 - min(1.0, row.get("bare", 0) / telling)) if telling else 0.0
            if (row.get("status") == "aligned" and not row.get("pinned") and "doors" not in row.get("by", "")
                    and not (pattern >= SINGLED and row.get("colour_lead", 0.0) >= LEAD)
                    and row["fit"] < .75 and row["art_distance"] > high + 1.5 * (high - low)):
                row["status"], row["doubt"] = "weak", "colours"
    return result


WORLD_WINDOW = 16            # a world map's origin is looked for this many cells either way
WORLD_FIT = .8


def register_worlds(game, source=None):
    """A row for each world map layout (the worlds, and the scenes that fly over them).

    A world map is one layer of one tile set, and the remasters kept its grid: every PR tile stands
    for one SNES tile, at an origin of the remaster's own (FFIV's are turned a few cells; the SNES
    world wraps, so nothing is lost). For each SNES world and each origin within WORLD_WINDOW, `fit`
    is the share of cells whose PR tile stack sits on the SNES picture it mostly sits on. The best
    is the world if it is a good one (WORLD_FIT) and stands alone.
    """
    from snes_tile_sources import WORLD, Source
    source = source or Source(game)
    worlds = {key: source.picture_grid(field) for key, field in sorted(source.fields.items()) if key >= WORLD}
    layouts, atlas_of = pr_fields(game)
    result = {}
    for mid, name, data in layouts:
        if is_field(name) or mid not in atlas_of:
            continue
        cells = stacks(data)
        if not cells:
            continue
        numbers = {}
        xs, ys, ids = [], [], []
        for (x, y), layers in cells.items():
            xs.append(x)
            ys.append(y)
            ids.append(numbers.setdefault(tuple(sorted(layers.items())), len(numbers)))
        xs, ys, ids = np.array(xs), np.array(ys), np.array(ids, np.int64)

        def fit(grid, ox, oy, pick=slice(None)):
            pictures = grid[(ys[pick] + oy) % grid.shape[0], (xs[pick] + ox) % grid.shape[1]]
            pairs, counts = np.unique(ids[pick] * (int(grid.max()) + 1) + pictures, return_counts=True)
            best = np.zeros(len(numbers), np.int64)
            np.maximum.at(best, pairs // (int(grid.max()) + 1), counts)
            return best.sum() / len(pictures)

        def told(grid, ox, oy, pick=slice(None)):
            """How much a cell's PR tile stack says about its SNES picture, in bits (their mutual
            information). `fit` alone is fooled by a world that is all one picture: FF III's flooded
            world is sea from end to end, and every stack "always sits on" the sea."""
            top = int(grid.max()) + 1
            pictures = grid[(ys[pick] + oy) % grid.shape[0], (xs[pick] + ox) % grid.shape[1]]
            pairs, counts = np.unique(ids[pick] * top + pictures, return_counts=True)
            share = counts / counts.sum()
            stack = np.bincount(pairs // top, counts, len(numbers)) / counts.sum()
            picture = np.bincount(pairs % top, counts, top) / counts.sum()
            return float((share * np.log2(share / (stack[pairs // top] * picture[pairs % top]))).sum())

        some = slice(None, None, max(1, len(ids) // 6000))
        found = []
        for key, grid in worlds.items():
            if data["width"] > grid.shape[1] or data["height"] > grid.shape[0]:
                continue
            ox, oy = 0, 0
            if game < 4:
                # FF I-III: the place and the world that tell the most, then judged by its fit as the others are
                _, ox, oy = max((told(grid, x, y, some), x, y) for y in range(-WORLD_WINDOW, WORLD_WINDOW + 1)
                                for x in range(-WORLD_WINDOW, WORLD_WINDOW + 1))
                found.append((told(grid, ox, oy), key, ox, oy, float(fit(grid, ox, oy))))
                continue
            if fit(grid, 0, 0, some) < WORLD_FIT:
                _, ox, oy = max((fit(grid, x, y, some), x, y) for y in range(-WORLD_WINDOW, WORLD_WINDOW + 1)
                                for x in range(-WORLD_WINDOW, WORLD_WINDOW + 1))
            found.append((float(fit(grid, ox, oy)), key, ox, oy, float(fit(grid, ox, oy))))
        found.sort(reverse=True)
        row = {"cells": len(ids), "by": "world", "bg2": False, "wraps": True}
        if found:
            _, key, ox, oy, best = found[0]
            # (FFV's two sea floors are one map but for the passages that open: either will do)
            rival = next((other for other in found[1:] if not np.array_equal(worlds[other[1]], worlds[key])), None)
            row.update(snes=key, offset=[ox, oy], fit=round(best, 4),
                       status="aligned" if best >= WORLD_FIT else "unmatched")
            if rival:
                row["runner_up"] = [rival[1], rival[2], rival[3], round(rival[4], 4)]
        else:
            row["status"] = "unmatched"
        result[f"{name}#{mid}"] = row
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game", type=int, choices=(1, 2, 3, 4, 5, 6))
    parser.add_argument("--worlds", action="store_true",
                        help="place only the world maps again, and keep the rooms as the file has them (a minute)")
    parser.add_argument("--fresh", action="store_true", help="measure every room again (after a change to this tool or the ROM decoding)")
    parser.add_argument("--recolour", action="store_true",
                        help="measure again from the cached votes (after a change to the colour rules only: much quicker)")
    parser.add_argument("--bundles", action="store_true", help="also read the PR's bundles again (after a game update)")
    parser.add_argument("--only", nargs="*", help="measure just these layouts and print them")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    out = args.out or alignment_path(args.game)
    if args.worlds:
        result = {name: row for name, row in json.loads(alignment_path(args.game).read_text(encoding="utf-8")).items()
                  if row.get("by") != "world"}
        worlds = register_worlds(args.game)
        for name, row in sorted(worlds.items()):
            print(name, row.get("status"), row.get("snes"), row.get("offset"), row.get("fit"), row.get("runner_up"))
    else:
        result = register_game(args.game, args.fresh, args.only, args.bundles, args.recolour)
        worlds = {} if args.only else register_worlds(args.game)
    result.update(worlds)
    if not args.only:
        out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    states = Counter(row.get("status") for row in result.values())
    cells = Counter()
    for row in result.values():
        cells[row.get("status")] += row["cells"]
    print(f"FF{args.game}: {len(result)} field layouts {dict(states)}; cells {dict(cells)}")
    if args.only:
        print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
