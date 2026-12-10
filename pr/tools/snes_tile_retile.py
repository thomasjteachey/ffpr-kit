"""Build the SNES Tiles table: the SNES tile each PR field cell shows.

snes_tile_register.py says which SNES map and offset a PR layout is a crop of.
For every cell this takes the tile numbers the ROM has there and writes them down
(snes_tile_table.py: snes_tiles.bin, no art in it). The plugin draws each named
tile from the player's own ROM into a spare slot of the layout's texture and
points the cell at the slot. No art is matched by similarity and no PR pixels
are mixed in.

Per cell:
  exact       the SNES tile at the aligned cell
  usual       the SNES tile this PR tile stack has in rooms that are aligned for sure (the
              cell is outside the SNES map, the PR changed the layout there, or its own room's
              alignment is only "weak")
  kept        left as the PR draws it, with the reason:
                water, animated       the PR's water renderer or an animated/scripted PR tile
                SNES tile incomplete  the tile uses characters the ROM reader does not have
                unsure room           the room's alignment is weak and no sure room uses the tile
                patchy room           a room is one look: sure rooms confirm only part of a weak
                                      room, or the reader misses part of a sure room's floor, so
                                      all of it stays PR
                SNES never showed it  further from anywhere the party can stand than the SNES
                                      screen reaches (REACH): the SNES map holds filler out there
                                      and the remaster drew its own for the wider screen. Taken
                                      from the SNES map only as a pairing the screen does show
                                      somewhere; else the usual tile; else kept
                SNES draws nothing here, SNES floor not drawn
                                      the PR shows something and the SNES picture is nothing: a
                                      backdrop the SNES scrolls by itself, or (under the party's
                                      feet) a layer the reader has not drawn
                unknown, no SNES map, texture full

Cells are the layout's as the game keeps it (snes_tile_register.map_ranges: FFVI shows a rectangle
of a sheet, and numbers its cells inside the rectangle: Layout.index).

A SNES tile that moves (water, a torch) is redrawn by the plugin through its cycle.

The PR's own dressing for a replaced tile goes with it: a flame object over a torch whose cells
show the SNES picture is listed for the plugin to hide (data/snes_tile_effects.json says which
objects are dressing), and a map with SNES water loses the highlights of the PR's water shader.

Layers: one layer of a cell takes the whole SNES picture (the PR's lowest tile
there, or the bottom layer under it when that tile lets a character below it
show). Every PR layer above takes the picture's pixels inside that layer's own
PR tile, as solid as the PR's tile is there, so a character is hidden by exactly
the pixels the PR hides it by. The SNES's priority bit does not decide this, the
remaster's own layering does, and it has two parts:

- A character is drawn above the layer it stands on (a room's people are on the
  ground or on the upper layer: the object groups of entity_default.json) and is
  hidden by the layers above that one. A shopkeeper stands on the upper layer, on
  the counter's own cell, and the PR hides the legs with a copy of the counter's
  back edge on the ceiling layer: SNES priority put on the upper layer left the
  legs showing (Jidoor's shops).
- The game draws a character twice, body then head (the top of the sprite), and a
  layer's pixels in two passes: alpha 255 before both, hiding the whole
  character, and any fainter pixel between them, over the body and under the
  head. The remaster's bush tops, counter edges and tall grass are alpha 252:
  that is how it has the SNES's "legs behind, head in front". A picture that
  replaces one at 255 cut the head off of someone standing below a bush
  (Kohlingen).

tools/snes_tile_order.py checks a table against this, cell by cell.

Output: snes_tiles.bin and tile_parity.json, the audit of every layout: how many
cells show the SNES picture, and why the others do not. --audit measures a table,
or one of the older packs of pictures (tile_atlases.bin), the same way.
"""

import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha1
import json
from pathlib import Path
import struct

import numpy as np

import snes_tile_table as table
from snes_tile_atlases import native_cells, native_tile
from snes_tile_register import (ROOT, alignment_path, effect_objects, is_field, map_ranges, object_cells, pins,
                                plain_objects, pr_fields, stacks, trigger_cells, walkable_cells)
from snes_tile_seams import LAYER_ORDER
from snes_tile_sources import Source

LOW = ("BottomLayer", "GroundLayer")
HIGH = ("UpperLayer", "CeilLayer")
DRAWN = LOW + HIGH
WATER = ("BottomWater", "GroundWater", "UpperWater")     # drawn by the PR's water renderer
BLANK = np.zeros((16, 16, 4), np.uint8)


def tileset_of(data):
    return next((ts for ts in data["tilesets"] if ts.get("tilewidth") == 16), None)


def distance(first, second):
    """Mean colour difference where both pictures have pixels."""
    shared = (first[..., 3] > 32) & (second[..., 3] > 32)
    if shared.sum() < 32:
        return 255.0
    return float(np.abs(first[..., :3][shared].astype(np.int16) - second[..., :3][shared]).mean())


def layer_names(data):
    """The names of a layout's tile layers, empty ones too."""
    names = set()

    def walk(layers):
        for layer in layers:
            if layer["type"] == "group":
                walk(layer["layers"])
            elif layer["type"] == "tilelayer":
                names.add(layer["name"])
    walk(data["layers"])
    return names


class Layout:
    """One PR layout: its cells, what the SNES has under each, and the plan for each."""

    def __init__(self, mid, name, data, texture, row, source, triggers=((), ()), span=None, walk=None):
        self.mid, self.name, self.data = mid, name, data
        # Where the current carries the party counts as standing room: the map makers' notes on FFVI's
        # Lethe River (layers the game never loads, "流れ確認": arrows along the raft's way).
        rides = [(x, y) for x, y, _, _, _, layer in native_cells(data, with_layer=True) if layer.startswith("流れ")]
        self.reach = self._reach(data, span, list(walk or ()) + rides)
        self.floor = set(walk or ())        # the cells the party can stand on
        # The part of the layout the game keeps (snes_tile_register.map_ranges): its layers are that
        # rectangle only. Cells keep the coordinates of the layout here; `index` numbers them as the game does.
        self.span = left, top, wide, high = span or (0, 0, data["width"], data["height"])
        # cells in an event's animation region and cells of a hidden passage (snes_tile_register.trigger_cells)
        self.triggers, self.hidden = (set(cells) for cells in triggers)
        self.texture_name, self.atlas = texture
        self.cells = {xy: layers for xy, layers in stacks(data).items()
                      if left <= xy[0] < left + wide and top <= xy[1] < top + high}
        tileset = tileset_of(data)
        self.slots = tileset["tilecount"]
        animated = [tile for tile in tileset.get("tiles", ()) if tile.get("animation")]
        self.animated = {tile["id"] for tile in animated}
        self.frames = {tile["id"]: [frame["tileid"] for frame in tile["animation"]] for tile in animated}
        self.reserved = self.animated | {frame["tileid"] for tile in animated for frame in tile["animation"]}
        # An animation with no time between its frames is a door, a chest or a switch: an event plays
        # it, as it does every animated tile in `triggers`. Everything else animated loops by itself
        # (torches, water, banners).
        self.scripted = {tile["id"] for tile in animated if all(frame["duration"] <= 1 for frame in tile["animation"])}
        self.layers = layer_names(data)
        self.row = row or {}
        self.field = source.fields.get(self.row.get("snes")) if self.row.get("status") in ("aligned", "weak") else None
        self.strict = self.row.get("status") != "aligned"
        self.under = set()     # cells under an object of the PR's that stays (FF I-III: see load)
        self.targets = {}      # (x, y) -> (look, upper, lower)
        self.kind = {}         # (x, y) -> why
        self.played = set()    # cells with a tile an event plays that show the SNES picture while it rests (`resting`)
        self._shows = {}
        self._lit = {}
        self._cover = {}
        self._look = None
        self.bounds = getattr(source, "bounds", {}).get(self.row.get("snes")) if self.field is not None else None

    @staticmethod
    def _reach(data, span, walk):
        """The cells the SNES screen could show: within REACH of a cell the party can stand on in this
        room. None where the layout has no collision data to speak of (a scene the game plays by itself)."""
        wide, high = data["width"], data["height"]
        left, top, across, down = span or (0, 0, wide, high)
        inside = [(x, y) for x, y in walk or () if left <= x < left + across and top <= y < top + down and x < wide and y < high]
        if len(inside) < 4:
            return None
        floor = np.zeros((high, wide), bool)
        xs, ys = np.array(inside).T
        floor[ys, xs] = True
        reach = np.zeros_like(floor)
        for y in np.flatnonzero(floor.any(axis=1)):
            row = np.convolve(floor[y], np.ones(2 * REACH[0] + 1, int))[REACH[0]:REACH[0] + wide] > 0
            reach[max(0, y - REACH[1]):y + REACH[1] + 1] |= row
        return reach

    def seen(self, xy):
        """Could the SNES screen ever show this cell?"""
        if self.bounds:         # not past where the SNES map stops the camera (Source.bounds)
            x, y = xy[0] + self.row["offset"][0], xy[1] + self.row["offset"][1]
            if x < 0 or y < 0 or x > self.bounds[0] + 1 or y > self.bounds[1]:
                return False
        return self.reach is None or bool(self.reach[xy[1], xy[0]])

    @property
    def size(self):
        """(cells wide, cells high) of the layers the running game has."""
        return self.span[2], self.span[3]

    def index(self, x, y):
        """The number of a cell in the layers of the running game."""
        left, top, wide, _ = self.span
        return (y - top) * wide + x - left

    def stack(self, xy):
        return tuple(sorted(self.cells[xy].items()))

    def native(self, xy):
        image = BLANK
        for layer in ("BottomLayer", "BottomWater", "GroundLayer", "GroundWater", "UpperLayer", "UpperWater", "CeilLayer"):
            if layer in self.cells[xy]:
                tile = native_tile(self.atlas, self.cells[xy][layer][0])
                if tile.shape == (16, 16, 4):
                    image = np.where(tile[..., 3:] > 32, tile, image)
        return image

    def cover(self, stack):
        """The pixels the PR's tiles in these slots have something in."""
        if stack not in self._cover:
            cover = np.zeros((16, 16), bool)
            for slot in stack:
                tile = native_tile(self.atlas, slot)
                if tile.shape == (16, 16, 4):
                    cover |= tile[..., 3] > 32
            self._cover[stack] = cover
        return self._cover[stack]

    def lit(self, xy):
        """Does the PR draw something bright enough to miss here (not its near-black filler)?"""
        stack = self.stack(xy)
        if stack not in self._lit:
            image = self.native(xy)
            self._lit[stack] = self.shows(xy) and int(image[..., :3][image[..., 3] > 32].max(initial=0)) >= LIT
        return self._lit[stack]

    def shows(self, xy):
        """Does the cell show something? Not the plain filler around a small room (one flat colour, or nothing)."""
        stack = self.stack(xy)
        if stack not in self._shows:
            image = self.native(xy)
            pixels = image[..., :3][image[..., 3] > 32]
            self._shows[stack] = any(name in WATER for name in self.cells[xy]) or bool(len(pixels) and (pixels != pixels[0]).any())
        return self._shows[stack]

    def colours_apart(self, source, look, sample):
        """How far the PR's art is from the SNES map under a look, as (colour, hue): the mean difference
        of the two pictures' average colours over the sample's cells (where both have something), and
        the same with each average's own brightness taken off (the PR's sepia is lighter than the
        SNES's, and still sepia)."""
        colour = hue = count = 0
        for xy in sample:
            (_, upper, lower), _ = self.snes_cell(source, xy, look)
            mine, theirs = self.native(xy), source.picture(look, upper, lower)
            both = (mine[..., 3] > 32) & (theirs[..., 3] > 0)
            if both.sum() >= 64:
                mine, theirs = mine[..., :3][both].mean(axis=0), theirs[..., :3][both].mean(axis=0)
                colour += np.abs(mine - theirs).mean()
                hue += np.abs((mine - mine.mean()) - (theirs - theirs.mean())).mean()
                count += 1
        return (colour / count, hue / count) if count else (0.0, 0.0)

    def look(self, source):
        """The look the room is drawn with: its SNES map's, or the map under another palette the game
        shows it in (Source.variants: an entrance event's tint, a scene's grey), where the PR's own art
        is clearly nearer that. The PR paints a few rooms the way an event shows them on the SNES
        (the grey rooms of the ending, the sepia mine of Cyan's dream) and tints the rest itself."""
        if self._look is None:
            self._look = self.field.look
            others = getattr(source, "variants", {}).get(self.row.get("snes"), ())
            if others:
                cells = sorted(xy for xy, layers in self.cells.items() if not any(name in WATER for name in layers)
                               and self.snes_cell(source, xy, self._look)[1])
                sample = cells[::max(1, len(cells) // RECOLOUR_SAMPLE)]
                pinned = PALETTE_PINS.get(source.game, {}).get(self.mid)
                plain = self.colours_apart(source, self._look, sample)
                apart = [self.colours_apart(source, other, sample) for other in others]
                self.recolour = {"plain": [round(float(v), 2) for v in plain],
                                 "others": [[round(float(v), 2) for v in pair] for pair in apart]}
                nearer = [n for n, pair in enumerate(apart)
                          if any(there <= RECOLOUR * here and here - there >= RECOLOUR_BY for here, there in zip(plain, pair))]
                if pinned is not None:
                    self._look = others[pinned]
                elif nearer:
                    self._look = others[min(nearer, key=lambda n: apart[n][1])]
        return self._look

    def snes_cell(self, source, xy, look=None):
        """(look, upper, lower) at the aligned cell and whether it lies inside the SNES map."""
        ox, oy = self.row["offset"]
        x, y = xy[0] + ox, xy[1] + oy
        height, width = self.field.layers[0].shape
        inside = bool(self.row.get("wraps")) or (0 <= x < width and 0 <= y < height)      # (a world map wraps: every cell is on it)
        fill = getattr(getattr(source, "reader", None), "fill", {}).get(self.field.mid) if not inside else None
        if fill is not None:
            # FF II and III on the NES: past a room's 32 x 32 cells the game draws the room's fill tile.
            # That is the room's picture there, as sure as a cell of the map (a remaster room wider than
            # the NES map kept a dark tile of its own at such a cell: a black square in the cave wall).
            return (self.look(source) if look is None else look, int(fill), None), True
        upper, lower = source.cell(self.field, x, y)
        return (self.look(source) if look is None else look, upper, lower if self.row["bg2"] else None), inside


def incomplete(source, target):
    """Is part of this cell's SNES picture missing from the ROM reader (FFV's run-time characters)?"""
    look, upper, lower = target
    return source.missing(look, 0, upper) or source.missing(look, 1, lower)


_WRONG = {}


def wrong(source, target):
    """Has the emulator shown that the SNES never draws the reader's picture of this cell?
    (data/snes_tile_emu_ff<N>.json, from snes_tile_emu_check.py: a layer the game blends, not lays on top.)"""
    if source.game not in _WRONG:
        path = ROOT / "data" / f"snes_tile_emu_ff{source.game}.json"
        _WRONG[source.game] = set(json.loads(path.read_text(encoding="utf-8"))["wrong"]) if path.exists() else set()
    look, upper, lower = target
    if lower is None or not _WRONG[source.game]:
        return False
    return f"{look[0]},{look[1]}:{upper},{lower}" in _WRONG[source.game]


PATCHY = .05         # the share of a room's visible cells that may be left without a SNES picture it should have
REACH = (8, 7)       # how far from the party the SNES screen shows, in cells across and up or down (256 x 224 pixels)
DARK, LIT = 32, 40   # a picture no brighter than DARK and of one shade is nothing; a PR cell as bright as LIT shows something
FLAT = 8
RECOLOUR = .6        # a map under another palette is the room's look if the PR's art is this much nearer it
RECOLOUR_BY = 3      # ... and by this much of a colour's 0-255, on average (in colour or in hue)
# ... or where it is said so by hand, {game: {PR map: which of the SNES map's palettes}}: the PR draws
# nothing under the opera's rafters, so its art cannot tell; the SNES dims the stage below as the
# room is entered (CA/F14E), every time.
PALETTE_PINS = {6: {117: 0, 295: 0}}
RECOLOUR_SAMPLE = 500    # cells looked at to tell
HOLES = 24           # a cell the PR does not cover whole keeps its PR pixels where the SNES has none if they are this many
_NOTHING = {}


def nothing(source, target):
    """Is this SNES picture nothing to look at: no pixels, or one dark shade (the black around a room)?

    Never on the NES (FF I-III): it has one background layer and its backdrop colour is opaque, so a
    black tile is the room's picture there, not a layer the reader has left out. The cell shows it,
    and the remaster's own art (the rails beside a bridge, stars in the dark) does not stay behind as
    a patch of another style."""
    if source.game < 4:
        return False
    key = (source.game, source.picture_id(*target))
    if key not in _NOTHING:
        image = source.picture(*target)
        pixels = image[..., :3][image[..., 3] > 0]
        _NOTHING[key] = not len(pixels) or (int(pixels.max()) < DARK and int(np.ptp(pixels, axis=0).max()) <= FLAT)
    return _NOTHING[key]


_FIELD_EVENTS = {}


def field_events(source, field):
    """{(x, y): ({BG1 tiles}, {BG2 tiles})}: the tiles FFVI's entrance events put on a field map.

    The SNES keeps one layout for a place and repaints part of it as the map is entered, by the story's
    flags. Thamasa's layout holds the burnt house; the entrance event of the map the party first visits
    draws the house whole over it (CB/D524: a block of 14 x 13 tiles, while event bit 142 is clear). The
    remaster has one map there, with tiles of two frames. Every SNES map with this very layout speaks
    (Thamasa is five maps), each branch of its entrance event, calls followed. Command 73/74: x, y, width,
    height, tiles; y's two top bits are the layer.
    """
    key = id(field)
    if key not in _FIELD_EVENTS:
        found = defaultdict(lambda: (set(), set()))
        if source.game == 6:
            import snes_events
            rom = snes_events.load("us")
            entrance = {number: event for event, _, number, _ in snes_events.entry_points(rom, kind="entrance")}
            def same(first, second):
                if first is None or second is None:
                    return first is second
                return first.shape == second.shape and np.array_equal(first, second)

            twins = [number for number, other in source.fields.items()
                     if len(other.layers) == len(field.layers) and all(map(same, other.layers, field.layers))]
            seen = set()
            todo = [entrance[number] for number in twins if number in entrance]
            while todo and len(seen) < 4000:
                at = todo.pop()
                while at not in seen and len(seen) < 4000:
                    seen.add(at)
                    step = snes_events.decode(rom, at, None, None, "field")
                    if step is None:
                        break
                    if step.op in (0x73, 0x74):
                        x, y, wide, high = (step.args[name] for name in "xywh")
                        tiles = rom.ev(at, step.size)[5:]
                        layer, y, wide = y >> 6, y & 63, wide & 63
                        if layer < 2:
                            for n, tile in enumerate(tiles[:wide * high]):
                                found[x + n % wide, y + n // wide][layer].add(int(tile))
                    todo.extend(target for _, target in step.targets)
                    if step.flow in ("end", "choice", "jump") or step.next_mode not in ("field", None):
                        break
                    at += step.size
        _FIELD_EVENTS[key] = dict(found)
    return _FIELD_EVENTS[key]


def resting(layout, source, xy, events):
    """The SNES picture of a cell with a tile an event plays (a door, a chest, a house that burns), for the
    state the layout has it in; None where there is none (the cell stays the PR's).

    Such a tile has a frame per state and the game shows the one the story stands at. The table draws the
    state the layout was made in, its first frame: the plugin redirects the cell while the tile is the
    layout's and gives every layer its own tile back when the game puts another frame there (an opened
    chest is the remaster's open chest). The layout's state is the ROM's: the remaster's maps were made
    from the SNES's, doors shut and chests closed. Only where an entrance event repaints the cell
    (`field_events`: the SNES keeps Thamasa's house burnt and draws it whole until it burns) are there two
    SNES pictures, and the nearer to the PR's own art in its first state is the one. (Likeness cannot be
    asked which state a lone SNES picture is: a SNES door, darker than the remaster's, is nearer the
    remaster's open doorway than its door.)
    """
    if layout.field is None or layout.strict or layout.row.get("wraps") or not layout.seen(xy):
        return None
    target, inside = layout.snes_cell(source, xy)
    if not inside:
        return None
    look, upper, lower = target
    ox, oy = layout.row["offset"]
    first, second = field_events(source, layout.field).get((xy[0] + ox, xy[1] + oy), ((), ()))
    choices = [(look, above, below) for above in [upper, *sorted(set(first) - {upper})]
               for below in ([lower, *sorted(set(second) - {lower})] if lower is not None else [None])]
    choices = [choice for choice in choices if not incomplete(source, choice) and not wrong(source, choice)
               and not nothing(source, choice)]
    if len(choices) > 1:
        mine = layout.native(xy)
        return min(choices, key=lambda choice: distance(mine, source.picture(*choice)))
    return choices[0] if choices and choices[0] == target else None


def choose_targets(layouts, source):
    """Decide each cell's SNES picture from the alignment, then from what its tile stack usually shows."""
    atlas_ids = {}

    def atlas_id(layout):
        key = id(layout.atlas)
        if key not in atlas_ids:
            atlas_ids[key] = sha1(layout.atlas[2]).digest()
        return atlas_ids[key]

    shown = defaultdict(Counter)        # (texture, stack) -> SNES picture ids, over every aligned layout
    sample = {}                         # picture id -> one (look, upper, lower) that draws it
    local = {}
    for layout in layouts:
        if layout.field is None or layout.row.get("keep_pr"):
            continue
        pairs = local[layout.mid] = defaultdict(Counter)
        for xy in layout.cells:
            target, inside = layout.snes_cell(source, xy)
            if not inside or not layout.seen(xy) or incomplete(source, target) or wrong(source, target):
                continue
            picture = source.picture_id(*target)
            sample.setdefault(picture, target)
            pairs[layout.stack(xy)][picture] += 1
        if not layout.strict:
            for stack, counts in pairs.items():
                shown[atlas_id(layout), stack].update(counts)

    def usual(layout, stack):
        """The picture a stack shows at its other cells: this room if it is aligned for sure, then every sure room on the texture."""
        own = None if layout.strict else local.get(layout.mid, {}).get(stack)
        for counts in (own, shown.get((atlas_id(layout), stack))):
            if counts:
                picture, count = counts.most_common(1)[0]
                if count >= 2 and count >= .6 * counts.total():
                    return picture
        return None

    for layout in layouts:
        if layout.row.get("keep_pr"):
            layout.kind.update(dict.fromkeys(layout.cells, "kept: PR tiles pinned"))
            continue
        pairs = local.get(layout.mid, {})
        # On a world map an animation of two frames is an event's before and after, whatever its timing
        # says (the land that sinks when FFVI's Floating Continent rises: the game holds those tiles
        # until the event, with no region in the layout's files to say so). `in_place` draws them.
        staged = {slot for slot, frames in layout.frames.items() if len(frames) == 2} if layout.row.get("wraps") else set()
        for xy, layers in layout.cells.items():
            events = {slot for slot, _ in layers.values() if slot in layout.scripted or slot in staged
                      or (xy in layout.triggers and slot in layout.animated)}
            if xy in layout.hidden or events:
                target = None if xy in layout.hidden or staged else resting(layout, source, xy, events)
                if target is None:
                    layout.kind[xy] = "kept: scripted"
                else:
                    layout.targets[xy], layout.kind[xy] = target, "exact"
                    layout.played.add(xy)
                continue
            if not any(name in DRAWN for name in layers) and "BottomLayer" not in layout.layers:
                layout.kind[xy] = "kept: water"
                continue
            stack = layout.stack(xy)
            common = usual(layout, stack)
            # Where the PR shows something, the SNES picture is never nothing: the reader has not drawn a
            # layer the SNES shows there, or the remaster painted over a part of the map the SNES never showed.
            dark = layout.lit(xy)
            if common is not None and dark and nothing(source, sample[common]):
                common = None
            if layout.field is not None and not layout.strict and not layout.seen(xy):
                # Further from anywhere the party can stand than the SNES screen reaches: what the SNES
                # map holds out there was never shown. Often it is more of the same (a town's woods), and
                # then it is a pairing the screen does show somewhere; often it is filler or leftovers
                # of other rooms, where the remaster, with its wider screen, drew something of its own.
                target, inside = layout.snes_cell(source, xy)
                if inside and not incomplete(source, target) and not wrong(source, target):
                    picture = source.picture_id(*target)
                    if pairs[stack][picture] or shown.get((atlas_id(layout), stack), {}).get(picture):
                        layout.targets[xy], layout.kind[xy] = target, "exact"
                        continue
                if common is not None:
                    layout.targets[xy], layout.kind[xy] = sample[common], "usual"
                elif source.game < 4 and inside and not incomplete(source, target):
                    # (FF I-III: the room's own tile there all the same. The remaster's art at the edge
                    # of a room drawn in NES tiles would be a patch of another style.)
                    layout.targets[xy], layout.kind[xy] = target, "exact"
                else:
                    layout.kind[xy] = "kept: SNES never showed it"
                continue
            if layout.field is not None and not layout.strict:
                target, inside = layout.snes_cell(source, xy)
                if inside and incomplete(source, target):
                    layout.kind[xy] = "kept: SNES tile incomplete"
                    continue
                if inside and wrong(source, target):
                    layout.kind[xy] = "kept: SNES shows it differently"
                    continue
                if inside and dark and nothing(source, target):
                    if common is not None:
                        layout.targets[xy], layout.kind[xy] = sample[common], "usual"
                    else:
                        # under the party's feet it is a floor the reader has not drawn; elsewhere mostly a
                        # backdrop the SNES scrolls by itself, which the remaster drew as tiles
                        layout.kind[xy] = "kept: SNES floor not drawn" if xy in layout.floor else "kept: SNES draws nothing here"
                    continue
                # (not under an object of the PR's that stays, a statue an event takes away: the NES had the
                # thing in the tile itself and changed the tile; the cell shows what its PR tiles usually
                # show, the ground, under the PR's object)
                if inside and xy not in layout.under:
                    picture = source.picture_id(*target)
                    confirmed = pairs[stack][picture] >= 2 or shown.get((atlas_id(layout), stack), {}).get(picture, 0) >= 2
                    if common is None or picture == common or confirmed:
                        layout.targets[xy], layout.kind[xy] = target, "exact"
                        continue
                    # One odd cell: a SNES detail the PR dropped, or a PR change to the layout.
                    # Both pictures are real SNES tiles; the PR's own art says which it drew.
                    native = layout.native(xy)
                    if distance(native, source.picture(*target)) <= distance(native, source.picture(*sample[common])):
                        layout.targets[xy], layout.kind[xy] = target, "exact"
                        continue
            if common is not None:
                layout.targets[xy], layout.kind[xy] = sample[common], "usual"
            else:
                layout.kind[xy] = ("kept: no SNES map" if layout.field is None else
                                   "kept: unsure room" if layout.strict else "kept: unknown")

    # A room is one look. An unsure room that the sure rooms confirm only in part keeps the PR's
    # tiles altogether: no patchwork of the two styles. (A sure room wider than its SNES map still
    # has a margin of PR tiles the SNES never had; that is a seam at the edge, not a patchwork.)
    # The same for a sure room with holes in its floor, where the SNES picture is nothing under tiles
    # the party walks on: the reader is missing a layer of that map, and the rest of its picture is
    # not to be trusted either. And for a room much of which the PR draws on a layer the table does
    # not handle (three FFVI maps over a chasm).
    for layout in layouts:
        kinds = Counter(kind for xy, kind in layout.kind.items() if layout.shows(xy))
        blind = kinds["kept: unsure room"] + kinds["kept: SNES floor not drawn"]
        if layout.targets and blind > PATCHY * (blind + kinds["exact"] + kinds["usual"]):
            for xy in layout.targets:
                layout.kind[xy] = "kept: patchy room"
            layout.targets.clear()


SLIVER = 16          # the PR's outline may be this many pixels wider than the SNES's shape and is cut to it


def paint(layout, source):
    """{(x, y): {layer: picture}} for the cells with a target; a picture is a spec snes_tile_table.draw can draw.

    The picture goes on one layer whole and again on every PR layer above it, there inside the PR tile's
    own outline and as solid as the PR's tile (table.COVER): a character is hidden by the pixels the
    PR hides it by (the module's "Layers"). In the SNES games only by those of them the SNES draws over its
    sprites (table.HIGH, 0.4.75): the remaster's tile over Narshe's south gate is solid over the dark archway,
    which the SNES draws under the party, and hid Cyan's head there (the user, 2026-12-04: "follow the SNES").
    Verified foreground tiles can use the full SNES outline. Terrain above retained water keeps its original
    coverage so the water still stops at the shoreline."""
    blank = ("blank", None, (), 0)
    plan = {}
    wet = bg3_water(layout, source)
    foreground = set(layout.row.get("foreground_bg2_tiles", ()))
    for xy, target in layout.targets.items():
        layers = layout.cells[xy]
        low, high, mine = source.parts(*target)
        full = (low[..., 3] > 0) | (high[..., 3] > 0)
        drawn = [name for name in DRAWN if name in layers]
        stack = tuple(layers[name][0] for name in drawn)
        # (the PR's water stays where the SNES draws its water on BG3: bg3_water)
        cell = {name: blank for name in layers if not (wet and name in WATER)}
        water_level = len(LAYER_ORDER)
        if wet:
            water_level = min((LAYER_ORDER[name] for name in WATER if name in layers), default=water_level)
        # Where the PR's own tiles cover a pixel and the SNES picture read here has nothing (a backdrop
        # the SNES scrolls by itself behind the room, which the remaster drew into its tiles: the
        # wall of the tower FFVI opens on), the PR's pixel stays: under the whole picture, and in each
        # layer's own. (A few pixels at the edge of a shape the PR drew a little wider are the SNES's
        # shape, and stay empty.)
        fill, shown = 0, full
        if stack:
            cover = layout.cover(stack)
            holes = cover & ~full
            if holes.any() and (cover.all() or holes.sum() >= HOLES):
                fill, shown = table.FILL, full | cover
        # The whole picture: on the PR's lowest tile if there is nobody that tile does not hide (it is
        # on the map's lowest layer, or solid wherever the picture has a pixel); else on the map's
        # lowest layer, where the PR has no tile, and the PR's lowest tile is one more layer above it.
        # A cell with only the PR's water has it on the lowest layer too, and the water's tiles go blank.
        lowest = next((name for name in DRAWN if name in layout.layers), "BottomLayer")
        base = drawn[0] if drawn else lowest
        if base != lowest:
            tile = native_tile(layout.atlas, layers[base][0])
            if tile.shape != (16, 16, 4) or (shown & (tile[..., 3] != 255)).any():
                base = lowest
        cell[base] = ("full", target, stack if fill else (), fill)
        for name in drawn:
            if name == base:
                continue
            # A verified foreground tile uses the actual SNES silhouette on the PR's
            # existing over-character layers, even where their original art was transparent.
            if name in HIGH and target[2] in foreground and (high[..., 3] > 0).any():
                cell[name] = ("high", target, (), 0)
                continue
            slot = layers[name][0]
            # The remaster puts shorelines, bridges and banks above the retained water
            # on different layers. Keep their outlines, including pixels of low SNES
            # priority and pixels the SNES would have filled on BG3.
            covers_water = LAYER_ORDER[name] > water_level
            flags = table.COVER | fill
            if covers_water:
                flags |= table.FILL
            elif source.game in (4, 5, 6):
                flags |= table.HIGH
            # Where BG1 draws part of the cell over a BG2 floor and the PR's outline is a little wider
            # than BG1's shape, only BG1's pixels. (More than a little: the SNES has the thing on BG2,
            # under the sprites, and the remaster on a layer over them. The remaster's way stays.)
            tile = native_tile(layout.atlas, slot)
            if not covers_water and tile.shape == (16, 16, 4) and target[2] is not None and not ((high[..., 3] > 0) & ~mine).any():
                wider = (tile[..., 3] >= table.COVERS) & full & ~mine
                if mine.any() and 0 < wider.sum() < SLIVER:
                    flags |= 1
            over = ("outline", target, (slot,), flags)
            if (table.draw(over, layout.atlas, source)[..., 3] > 0).any():
                cell[name] = over
        plan[xy] = cell
    return plan


def allocate(layout, plan, source):
    """Give each distinct picture a spare slot of the texture; returns ({slot: spec}, {slot: pixels}, redirects).

    A texture with too little room gives up, in this order: the pictures over characters (the layers above
    a cell's lowest) of the cells nobody can stand in or just below; the least used of the other pictures
    over characters, whose cells then hide a character less than the PR's tiles do; the cells of the least
    used pictures, which stay PR. layout.bare says which cells lost their pictures over characters, and why."""
    drawn = {}
    blank = ("blank", None, (), 0)
    layout.bare = {}
    stage = 0
    retained_water = {}
    if layout.layers.intersection(WATER):
        for xy, cell in plan.items():
            layers = layout.cells[xy]
            slots = [layers[name][0] for name in WATER if name in layers and name not in cell]
            if slots:
                retained_water[xy] = slots

    def pixels(spec):
        if spec not in drawn:
            drawn[spec] = table.draw(spec, layout.atlas, source)
        return drawn[spec]

    def strip(why, wanted):
        for xy, cell in plan.items():
            if xy in retained_water:
                continue
            for name, spec in cell.items():
                if spec[0] == "outline" and wanted(xy, spec):
                    cell[name] = blank
                    layout.bare[xy] = why

    # An event may restore any layer of its cell to the native tile ID. Keep the
    # original pixels at those IDs, including the static backdrop behind a door.
    reserved = layout.reserved | {slot for xy in layout.played for slot, _ in layout.cells[xy].values()}
    reserved.update(slot for slots in retained_water.values() for slot in slots)
    while True:
        kept = set(reserved)
        for xy, layers in layout.cells.items():
            if xy not in plan:
                kept.update(slot for slot, _ in layers.values())
        images, specs, uses, over = {}, {}, Counter(), {}
        for xy, cell in plan.items():
            for name, spec in cell.items():
                slot = layout.cells[xy].get(name, (None,))[0]
                image = pixels(spec)
                if slot is None:
                    if not image[..., 3].any():
                        continue
                elif np.array_equal(image, native_tile(layout.atlas, slot)):
                    kept.add(slot)
                    continue
                key = image.tobytes()
                images[key] = image
                specs.setdefault(key, spec)
                uses[key] += 1
                over[key] = over.get(key, True) and spec[0] == "outline" and xy not in retained_water
        # Slot 0 stays as it is: a cell with no tile draws from it (tile id 0), in every layer.
        free = [slot for slot in range(1, layout.slots) if slot not in kept]
        if len(images) <= len(free):
            break
        if stage == 0:
            stage = 1
            if layout.floor:
                near = layout.stand | {(x, y - 1) for x, y in layout.stand}      # a sprite's top lies over the cell above
                strip("nobody near", lambda xy, spec: xy not in near)
                continue
        if stage == 1:
            least = {key for key in sorted((key for key in images if over[key]), key=lambda key: (uses[key], key))
                     [:len(images) - len(free)]}
            if least:
                strip("no room", lambda xy, spec: pixels(spec).tobytes() in least)
                continue
            stage = 2
        # Still not enough room: the cells of the least used pictures stay PR.
        drop = {key for key, _ in uses.most_common()[len(free):]}
        for xy in [xy for xy, cell in plan.items() if any(pixels(spec).tobytes() in drop for spec in cell.values())]:
            del plan[xy]
            layout.kind[xy] = "kept: texture full"
            layout.targets.pop(xy, None)
    order = sorted(images, key=lambda key: (-uses[key], key))
    slot_of = dict(zip(order, free))
    redirects = defaultdict(list)
    for (x, y), cell in sorted(plan.items(), key=lambda item: (item[0][1], item[0][0])):
        for name, spec in cell.items():
            slot = layout.cells[x, y].get(name, (-1,))[0]          # -1: the PR has no tile here (tile id 0)
            key = pixels(spec).tobytes()
            if key in slot_of and not (slot < 0 and not pixels(spec)[..., 3].any()):
                redirects[name].append((layout.index(x, y), slot + 1, slot_of[key] + 1))
    return {slot_of[key]: specs[key] for key in order}, {slot_of[key]: images[key] for key in order}, redirects


OWN = .9            # a world map's PR tile stands for one SNES tile if this share of its cells say so


def world_events(source, world):
    """{(x, y): the SNES tiles an event puts at that cell of a world map} (FFV and FFVI; FFIV's are not read)."""
    if source.game == 6 and world < 2:
        from snes_tile_atlases import world_event_tiles
        return {xy: {tile for _, tile in changes} for xy, changes in world_event_tiles(source.rom, world).items()}
    if source.game == 5:
        from snes_tile_atlases_45 import ff5_world_event_tiles
        return {(cell % 256, cell // 256): set(tiles) for cell, tiles in ff5_world_event_tiles(source.rom, world).items()}
    return {}


def in_place(layout, source, taken, redirects, detail=None):
    """World maps: ({slot: spec} of SNES pictures drawn into the PR's own slots, what that covers).

    Where an event changes the world (the land that sinks when FFVI's Floating Continent rises, the towns
    FFV's Void swallows, FFIV's Damcyan), the PR's tile has two frames and the game shows one or the
    other, so such a cell is not redirected ("kept: scripted"). The tiles those cells play are redrawn
    where they are instead: every other cell is redirected, so a tile's own slot is seen only there.

    A scripted cell has two states, one per frame, and in each the tile on top (`states`). The SNES has
    the tile the ROM's map holds there and, where its events are read (FFV, FFVI: `world_events`), the
    tile an event puts there. Which frame is which the PR does not say (Damcyan's first frame is the
    ruin), and a PR tile need not be the same SNES tile here as on the rest of the map (FFVI draws the
    woods that sink with tiles of their own). So each cell says what its two tiles are, and a tile is
    settled by nine in ten of the cells that speak for it (OWN; the PR has one tile here and there where
    the SNES has two, and the odd cell then shows the tile's usual picture, as a `usual` cell does).
    A cell tells its two pictures apart by, in this order:
      - the tiles already settled;
      - a hint: the picture a tile has in the plain cells that show it too (nine in ten), or that of a
        tile with the very same PR art (an event's own copy of a mountain);
      - the PR's art: which of the cell's two SNES pictures is nearer which frame (both are SNES
        tiles of that very cell, or of the two places that share the PR tile).
    A tile no cell settles has its hint; one without keeps the PR's art. Slots given to other pictures
    (`taken`) are left. `detail`, a list, gets a row per scripted cell for a closer look: its place, its
    two tiles, the SNES tiles known there (the ROM's first) and the SNES tiles drawn.

    A state that shows nothing (the PR's sea is blank tiles over its own water) is the lowest of its
    tiles that no cell keeps where it is once the table's redirects are made: the SNES sea is drawn
    into it, for the cells whose land has sunk. Its hint is what the SNES has under the plain cells
    that show nothing (the sea, nine in ten). Such a blank tile is left alone if, in some other cell,
    it is the frame that uncovers the land beneath: drawn into, it would hide that land. Then, and
    where every blank tile of the state is one some cell keeps, the state stays the PR's own (NOTHING).
    """
    from snes_tile_seams import LAYER_ORDER
    from snes_tile_sources import WORLD
    art, sample = {}, {}
    NOTHING = -1        # a state with no tile to draw into

    def native(slot):
        if slot not in art:
            art[slot] = native_tile(layout.atlas, slot) if slot >= 0 else np.zeros((16, 16, 4), np.uint8)
        return art[slot]

    def shows(slot):
        return native(slot).shape == (16, 16, 4) and bool(native(slot)[..., 3].any())

    def picture(tile):
        target = (look, tile, None)
        number = source.picture_id(*target)
        sample.setdefault(number, target)
        return number

    def apart(slot, number):
        return distance(native(slot), source.picture(*sample[number]))

    events = world_events(source, layout.row["snes"] - WORLD)
    ox, oy = layout.row["offset"]
    height, width = layout.field.layers[0].shape
    look = layout.field.look
    moved = {name: {(cell, old - 1) for cell, old, _ in rows} for name, rows in redirects.items()}
    # the tiles some cell keeps as they are: not an animation's, not redirected
    fixed = {slot for (x, y), layers in layout.cells.items() for name, (slot, _) in layers.items()
             if slot not in layout.frames and (layout.index(x, y), slot) not in moved.get(name, ())}
    usual, cells, where, skipped = defaultdict(Counter), [], [], 0
    empty, stacks = Counter(), []
    for xy, layers in layout.cells.items():
        here = picture(layout.snes_cell(source, xy)[0][1])
        ordered = [layers[name] for name in sorted(layers, key=LAYER_ORDER.get)]
        states, both = [], []
        for state in (0, 1):
            shown = [layout.frames[slot][state] if len(layout.frames.get(slot, ())) == 2 else
                     layout.frames.get(slot, (slot,))[0] for slot, _ in ordered]
            top = next((slot for slot in reversed(shown) if shows(slot)), None)
            if top is None:
                empty[None if state else here] += 0 if state else layout.kind.get(xy) != "kept: scripted"
                top = next((slot for slot in shown if slot and slot not in fixed), NOTHING)
            states.append(top)
            both.append(shown)
        flipped = any(flip for _, flip in ordered)
        if layout.kind.get(xy) != "kept: scripted":
            if states[0] != NOTHING:
                usual[states[0]][None if flipped else here] += 1
            continue
        stacks.append((states, both))
        if flipped or states == [NOTHING, NOTHING]:
            skipped += 1
        else:
            changed = {picture(tile) for tile in events.get(((xy[0] + ox) % width, (xy[1] + oy) % height), ())}
            cells.append((tuple(states), here, changed | {here}))
            where.append(xy)
    played = {slot for states, _, _ in cells for slot in states}
    hints = {}
    for slot, counts in usual.items():
        choice, count = counts.most_common(1)[0]
        if choice is not None and count >= OWN * counts.total():
            hints[slot] = choice
    same_art = defaultdict(set)
    for slot, number in hints.items():
        same_art[native(slot).tobytes()].add(number)
    for slot in played - hints.keys():
        twins = same_art.get(native(slot).tobytes(), ())
        if len(twins) == 1:
            hints[slot] = next(iter(twins))
    empty = +empty
    if empty and empty.most_common(1)[0][1] >= OWN * empty.total():
        for slot in played - hints.keys():
            if not shows(slot):
                hints[slot] = empty.most_common(1)[0][0]
    settled, blocked = {}, set()

    def told(states, here, pictures, oracle):
        """{slot: picture} if the oracle tells the cell's two states apart."""
        first, second = states
        if len(pictures) == 2:
            other = next(iter(pictures - {here}))
            straight = (oracle.get(first) == here) + (oracle.get(second) == other)
            crossed = (oracle.get(first) == other) + (oracle.get(second) == here)
            if straight != crossed:
                return {first: here, second: other} if straight > crossed else {first: other, second: here}
        elif len(pictures) == 1:
            # the ROM's tile is one of the two states; nothing says what the other is
            if oracle.get(first) == here or (second in oracle and first not in oracle and oracle.get(second) != here):
                return {first: here}
            if oracle.get(second) == here or (first in oracle and second not in oracle):
                return {second: here}
        return None

    def nearer(states, first, second):
        straight = apart(states[0], first) + apart(states[1], second)
        crossed = apart(states[0], second) + apart(states[1], first)
        return {states[0]: first, states[1]: second} if straight <= crossed else {states[0]: second, states[1]: first}

    def ask(by_art):
        proposals, pairs = defaultdict(Counter), defaultdict(set)
        for states, here, pictures in cells:
            if all(slot in settled or slot in blocked for slot in states):
                continue
            if states[0] == states[1]:
                found = {states[0]: here}
            else:
                found = told(states, here, pictures, settled) or told(states, here, pictures, {**hints, **settled})
                if found is None and by_art and not any(slot in settled for slot in states):
                    if len(pictures) == 2:
                        found = nearer(states, here, next(iter(pictures - {here})))
                    elif len(pictures) == 1:
                        pairs[states].add(here)
            for slot, number in (found or {}).items():
                proposals[slot][number] += 1
        for states, numbers in pairs.items():
            if states[0] in proposals or states[1] in proposals:
                continue
            if len(numbers) == 2:
                for slot, number in nearer(states, *sorted(numbers)).items():
                    proposals[slot][number] += len(numbers)
            elif len(numbers) == 1:
                number = next(iter(numbers))
                proposals[min(states, key=lambda slot: apart(slot, number))][number] += 1
        news = False
        for slot, counts in proposals.items():
            if slot in settled or slot in blocked:
                continue
            number, count = counts.most_common(1)[0]
            if count >= OWN * counts.total():
                settled[slot] = number
                news = True
            else:
                blocked.add(slot)
        return news

    while ask(False) or ask(True):
        pass
    for slot in played - settled.keys():
        if slot in hints:
            settled[slot] = hints[slot]
    for slot in [slot for slot in played & settled.keys() if not shows(slot)]:
        if any(slot in shown and top != slot and any(shows(other) for other in shown)
               for states, both in stacks for top, shown in zip(states, both)):
            del settled[slot]
    played.discard(NOTHING)
    specs = {slot: ("full", sample[settled[slot]], (), 0) for slot in played if slot in settled}
    report = {"cells": len(cells) + skipped, "slots": len(played), "drawn": len(specs),
              "both": sum(states[0] in specs and states[1] in specs for states, _, _ in cells),
              "one": sum((states[0] in specs) != (states[1] in specs) for states, _, _ in cells),
              # cells where a drawn tile is not the SNES's own there (the ROM's, the event's) but the tile's usual picture
              # (where no event is read, only the ROM's tile is known: one of the two states must be it)
              "odd": sum(any(slot in specs and settled[slot] not in pictures for slot in states) if len(pictures) > 1
                         else any(slot in specs for slot in states) and here not in {settled.get(slot) for slot in states}
                         for states, here, pictures in cells),
              "left": sorted(played - specs.keys())}
    if detail is not None:
        detail.extend((xy, states, [sample[here][1], *sorted(sample[number][1] for number in pictures - {here})],
                       [sample[settled[slot]][1] if slot in settled else None for slot in states])
                      for xy, (states, here, pictures) in zip(where, cells))
    return {slot: spec for slot, spec in specs.items()
            if slot and slot not in taken and slot < layout.slots
            and not np.array_equal(table.draw(spec, layout.atlas, source), native(slot))}, report


def read_pack(path):
    """{key: (width, height, exact, {slot: pixels}, {layer: [(cell, old + 1, new + 1)]})} for pack versions 1-3."""
    atlases = {}
    with gzip.open(path, "rb") as stream:
        if stream.read(8) != b"SNESTILE":
            raise ValueError(f"{path} is not a terrain pack")
        version, count = struct.unpack("<BH", stream.read(3))
        for _ in range(count):
            name = stream.read(ord(stream.read(1))).decode()
            width, height = struct.unpack("<HH", stream.read(4))
            exact = struct.unpack("<H", stream.read(2))[0] & 1 if version == 3 else 0
            tiles = {}
            for _ in range(struct.unpack("<H", stream.read(2))[0]):
                slot, = struct.unpack("<H", stream.read(2))
                tiles[slot] = np.frombuffer(stream.read(1024), np.uint8).reshape(16, 16, 4)
            redirects = {}
            if version == 2:
                for layer in ("BottomLayer", "GroundLayer"):
                    n, = struct.unpack("<I", stream.read(4))
                    rows = np.frombuffer(stream.read(n * 6), "<u2").reshape(-1, 3)
                    if n:
                        redirects[layer] = [tuple(int(v) for v in row) for row in rows]
            elif version == 3:
                for _ in range(ord(stream.read(1))):
                    layer = stream.read(ord(stream.read(1))).decode()
                    n, = struct.unpack("<I", stream.read(4))
                    rows = np.frombuffer(stream.read(n * 6), "<u2").reshape(-1, 3)
                    redirects[layer] = [tuple(int(v) for v in row) for row in rows]
            atlases[name] = (width, height, exact, tiles, redirects)
    return atlases


def write_pack(path, atlases):
    with gzip.GzipFile(filename=path, mode="wb", mtime=0) as out:
        out.write(b"SNESTILE\x03" + struct.pack("<H", len(atlases)))
        for name, (width, height, exact, tiles, redirects) in sorted(atlases.items()):
            key = name.encode("utf-8")
            out.write(struct.pack("<B", len(key)) + key + struct.pack("<HHHH", width, height, int(exact), len(tiles)))
            for slot, pixels in sorted(tiles.items()):
                out.write(struct.pack("<H", slot) + np.ascontiguousarray(pixels, np.uint8).tobytes())
            layers = {layer: rows for layer, rows in redirects.items() if rows}
            out.write(struct.pack("<B", len(layers)))
            for layer, rows in sorted(layers.items()):
                label = layer.encode("ascii")
                out.write(struct.pack("<B", len(label)) + label + struct.pack("<I", len(rows)))
                out.write(np.asarray(rows, dtype="<u2").tobytes())


def shown_pictures(layout, pack):
    """What each cell shows once the game applies a pack to this layout (what the plugin does)."""
    entry = pack.get(f"{layout.texture_name}#{layout.mid}") or pack.get(layout.texture_name)
    if entry and entry[:2] != layout.atlas[:2]:
        entry = None
    tiles = entry[3] if entry else {}
    exact = entry[2] if entry else 0
    redirects = {layer: {(cell, old - 1): new - 1 for cell, old, new in rows}
                 for layer, rows in (entry[4] if entry else {}).items()}
    cache = {}

    def tile(slot):
        if slot not in cache:
            stock = native_tile(layout.atlas, slot)
            patch = tiles.get(slot)
            if patch is None:
                cache[slot] = stock
            elif exact:
                cache[slot] = patch
            else:                                   # older packs: SNES colours inside the PR tile's outline
                merged = np.where((patch[..., 3:] > 0) & (stock[..., 3:] > 0), patch, stock).copy()
                merged[..., 3] = stock[..., 3]
                cache[slot] = merged
        return cache[slot]

    for (x, y), layers in layout.cells.items():
        image = BLANK
        for name in ("BottomLayer", "BottomWater", "GroundLayer", "GroundWater", "UpperLayer", "UpperWater", "CeilLayer"):
            slot = layers[name][0] if name in layers else -1          # -1: no PR tile on this layer
            slot = redirects.get(name, {}).get((layout.index(x, y), slot), slot)
            if slot < 0:
                continue
            piece = tile(slot)
            if piece.shape == (16, 16, 4):
                image = np.where(piece[..., 3:] > 32, piece, image)
        yield (x, y), image


def parity(layouts, source, pack):
    """Per layout: of the cells whose SNES picture is known, how many the pack shows exactly."""
    rows = []
    for layout in layouts:
        counts = Counter(layout.kind.values())
        shown = Counter(kind for xy, kind in layout.kind.items() if layout.shows(xy))
        same = pixels = known = 0
        kinds = defaultdict(lambda: [0, 0])          # the plan's reason -> [cells with a known SNES picture, shown exactly]
        for xy, image in shown_pictures(layout, pack):
            target = layout.truth.get(xy)
            if target is None:
                continue
            original = source.picture(*target)
            drawn = original[..., 3] > 0
            equal = (image[..., :3] == original[..., :3]).all(axis=-1) & (image[..., 3] > 32) | ~drawn
            known += 1
            same += bool(equal.all())
            pixels += float(equal.mean())
            kinds[layout.kind[xy]][0] += 1
            kinds[layout.kind[xy]][1] += bool(equal.all())
        rows.append({"id": layout.mid, "map": layout.name, "texture": layout.texture_name,
                     "status": layout.row.get("status", "none"), "snes": layout.row.get("snes"),
                     "cells": len(layout.cells), "known": known, "same": same, "pixels": round(pixels, 1),
                     "plan": dict(counts), "plan_shown": dict(shown), "known_by_plan": dict(kinds)})
    return rows


def totals(rows):
    cells = sum(row["cells"] for row in rows)
    known = sum(row["known"] for row in rows)
    same = sum(row["same"] for row in rows)
    pixels = sum(row["pixels"] for row in rows)
    kinds = defaultdict(lambda: [0, 0])
    for row in rows:
        for kind, (count, exact) in row["known_by_plan"].items():
            kinds[kind][0] += count
            kinds[kind][1] += exact
    plain = [sum(v[n] for kind, v in kinds.items() if kind not in ("kept: water", "kept: animated")) for n in (0, 1)]
    return {"layouts": len(rows), "cells": cells, "known": known, "same": same,
            "same_of_known": round(100 * same / known, 2) if known else 0,
            "pixels_of_known": round(100 * pixels / known, 2) if known else 0,
            "same_of_all": round(100 * same / cells, 2) if cells else 0,
            # leaving out the cells the PR animates or hands to its water renderer
            "plain_known": plain[0], "plain_same": plain[1],
            "same_of_plain": round(100 * plain[1] / plain[0], 2) if plain[0] else 0,
            "known_by_plan": {kind: values for kind, values in sorted(kinds.items())}}


def load(game):
    source = Source(game)
    fields, atlas_of = pr_fields(game)
    triggers = trigger_cells(game)
    ranges = map_ranges(game)
    floors = walkable_cells(game)
    effects = effect_objects(game)
    alignment = json.loads(alignment_path(game).read_text(encoding="utf-8"))
    for name, pin in pins(game).items():
        if pin.get("keep_pr") or "foreground_bg2_tiles" in pin:
            alignment.setdefault(name, {}).update(pin)
    layouts = []
    for mid, name, data in fields:
        # (the world maps too, where snes_tile_register.register_worlds placed them; every cell of a world
        # is one the SNES screen showed, from a ship or an airship: no standing room to reckon the reach from)
        world = not is_field(name)
        if (not world or f"{name}#{mid}" in alignment) and mid in atlas_of and tileset_of(data):
            layouts.append(Layout(mid, name, data, atlas_of[mid], alignment.get(f"{name}#{mid}"), source,
                                  triggers.get(name, ((), ())), ranges.get(name), None if world else floors.get(name)))
    rule = json.loads((ROOT / "data" / "snes_tile_effects.json").read_text(encoding="utf-8"))["assets"].get(str(game), {})
    standing = plain_objects(game)
    for layout in layouts:
        for x, y, wide, high, asset, _ in standing.get(layout.name, ()):
            if not rule.get(str(asset), {}).get("hide"):
                layout.under |= {(cx, cy) for cx in range(int(x // 16), int((x + wide - 1) // 16) + 1)
                                 for cy in range(int((y - high) // 16), int((y - 1) // 16) + 1)}
    choose_targets(layouts, source)
    objects = object_cells(game)
    for layout in layouts:
        layout.effects = effects.get(layout.name, ())
        # where a character can be: the standing room and the cells the layout's own objects are put on
        layout.stand = layout.floor | {xy for cells in objects.get(layout.name, {}).values() for xy in cells}
        # The SNES picture is "known" wherever the alignment itself is trusted, whatever the plan does there.
        layout.truth = {}
        if layout.field is not None and not layout.strict and not layout.row.get("keep_pr"):
            for xy in layout.cells:
                target, inside = layout.snes_cell(source, xy)
                if inside and layout.seen(xy) and not incomplete(source, target):
                    layout.truth[xy] = layout.targets[xy] if layout.kind.get(xy) == "exact" else target
    return source, layouts


def hidden_effects(layout, rule):
    """[(x, y)] of the PR effect objects that dress tiles the table replaces (data/snes_tile_effects.json).

    An object is drawn in the cell its place falls in or the one above; it goes only if every one of
    those the layout has shows a SNES picture, so a PR torch that stays keeps its flame.
    """
    hide = []
    for x, y, asset, name in layout.effects:
        choice = rule["assets"].get(str(asset))
        if not (choice["hide"] if choice else name in rule["names"]):
            continue
        cx, cy = int((x + 8) // 16), int((y + 8) // 16)
        cells = [xy for xy in ((cx, cy), (cx, cy - 1)) if xy in layout.cells]
        if cells and all(xy in layout.targets for xy in cells):
            # as the running game reports it: counted from the corner of the part of the layout it keeps
            hide.append((round(x) - 16 * layout.span[0], round(y) - 16 * layout.span[1]))
    return sorted(set(hide))


BG3_WATER = {8}     # FFVI's BG3 graphics sets that are water (rivers and lakes in towns)


def bg3_water(layout, source):
    """Does the SNES draw this map's water on BG3, which the reader does not draw? Then the PR keeps its own
    water layers there (with their highlights) over the SNES picture of the bed: the reader's BG1/BG2 of
    such a river is its dry bed, brown, which SNES Tiles showed in Kohlingen and Mobliz until 0.4.58 (the
    user's Deck, 2026-12-03). Which BG3 graphics sets are water was checked in the emulator (the screen
    against the reader on a water cell: build/shots/prio/bg3): set 8 differs on 36-44% of the water's
    pixels (Kohlingen, map 103); the sets of maps whose SNES water is on BG1/BG2 (16: Figaro's moat,
    Narshe's) differ on 8% or less, and their water stays the SNES's."""
    if source.game != 6 or layout.field is None:
        return False
    key = ("bg3", layout.field.mid)
    if key not in _FIELD_EVENTS:
        import snes_maps
        import snes_rooms
        try:
            props = snes_maps.properties(source.rom, layout.field.mid)
        except IndexError:      # not a field map of the property table (the world maps' layouts)
            props = None
        _FIELD_EVENTS[key] = bool(props and props["layouts"][2]) and snes_rooms.look(props["raw"][7:13])["bg3"] in BG3_WATER
    return _FIELD_EVENTS[key]


def plain_water(layout, source=None):
    """Does any cell the PR's water renderer draws show a SNES picture? Its highlights go with it (not on a
    map whose water the PR keeps: bg3_water)."""
    if source is not None and bg3_water(layout, source):
        return False
    return any(xy in layout.targets for xy, layers in layout.cells.items() if any(name in WATER for name in layers))


def layer_checksums(layout, redirects):
    """((cells wide, cells high), {layer: CRC-32 of its PR tile ids}): what the plugin checks before it
    redirects a layer, so a layout another mod has changed is left alone."""
    import zlib
    width, height = layout.size
    ids = {name: np.zeros(width * height, "<u2") for name in redirects}
    for (x, y), layers in layout.cells.items():
        for name, (slot, _) in layers.items():
            if name in ids:
                ids[name][layout.index(x, y)] = slot + 1
    return (width, height), {name: zlib.crc32(row.tobytes()) for name, row in ids.items()}


def build(game, out):
    source, layouts = load(game)
    atlases = {}
    rule = json.loads((ROOT / "data" / "snes_tile_effects.json").read_text(encoding="utf-8"))
    rule = {"names": set(rule["names"]), "assets": rule["assets"].get(str(game), {})}
    dressing = {}
    for layout in layouts:
        specs, _, redirects = allocate(layout, paint(layout, source), source)
        bare = Counter(layout.bare.values())
        staged = None
        if specs and layout.row.get("wraps"):
            more, staged = in_place(layout, source, set(specs), redirects)
            specs.update(more)
        if specs:
            flags = table.PLAIN_WATER if plain_water(layout, source) else 0
            hide = hidden_effects(layout, rule)
            dressing[layout.mid] = {"effects": len(layout.effects), "hidden": len(hide), "plain_water": bool(flags)}
            if bare:
                # cells whose pictures over characters the texture had no room for (allocate)
                dressing[layout.mid]["bare"] = dict(bare)
            if staged and staged["cells"]:
                dressing[layout.mid]["staged"] = staged
            atlases[f"{layout.texture_name}#{layout.mid}"] = (*layout.atlas[:2], specs, redirects,
                                                              *layer_checksums(layout, redirects), flags, hide)
    out.mkdir(parents=True, exist_ok=True)
    table.write(out / table.NAME, game, source.rom, source, atlases)
    # Measured on the table as written, drawn the way the plugin draws it.
    pack = table.as_pack(out / table.NAME, game, source, {layout.mid: (layout.texture_name, layout.atlas) for layout in layouts})
    rows = parity(layouts, source, pack)
    for row in rows:
        row.update(dressing.get(row["id"], {}))
    report = {"game": game, "totals": totals(rows), "plan": dict(sum((Counter(row["plan"]) for row in rows), Counter())),
              # the same, leaving out the plain filler around small rooms: the cells a player sees something in
              "plan_shown": dict(sum((Counter(row["plan_shown"]) for row in rows), Counter())),
              "dressing": {"effect_objects": sum(row["effects"] for row in dressing.values()),
                           "hidden": sum(row["hidden"] for row in dressing.values()),
                           "maps_with_plain_water": sum(row["plain_water"] for row in dressing.values())},
              # cells that lost their pictures over characters to a full texture, by why (allocate)
              "bare": dict(sum((Counter(row.get("bare", {})) for row in dressing.values()), Counter())),
              "maps": rows}
    (out / "tile_parity.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    return report


def read_any(path, game):
    """A SNES Tiles table (drawn from the ROM) or an older pack of pictures, in read_pack's shape."""
    return table.as_pack(path, game) if table.is_table(path) else read_pack(path)


def audit(game, pack_path):
    source, layouts = load(game)
    rows = parity(layouts, source, read_any(pack_path, game))
    return {"game": game, "pack": str(pack_path), "totals": totals(rows), "maps": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=int, choices=(1, 2, 3, 4, 5, 6))
    parser.add_argument("out", type=Path)
    parser.add_argument("--audit", type=Path, help="measure this table, or an older pack of pictures, against the ROM instead of building one")
    args = parser.parse_args()
    if args.audit:
        report = audit(args.game, args.audit)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "tile_parity_audit.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    else:
        report = build(args.game, args.out)
        print(f"FF{args.game} plan: {report['plan']}")
        print(f"FF{args.game} plan, cells that show something: {report['plan_shown']}")
        print(f"FF{args.game} dressing: {report['dressing']}")
        print(f"FF{args.game} cells without their pictures over characters (texture full): {report['bare']}")
    print(f"FF{args.game}: {report['totals']}")


if __name__ == "__main__":
    main()
