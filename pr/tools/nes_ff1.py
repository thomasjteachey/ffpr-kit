"""Reader for the NES ROM of Final Fantasy (USA): maps, map tiles, map objects, the party, enemies
and battle backdrops, as pictures the way the console shows them.

Offsets are into the PRG data (nes_common.load_prg(1)); the ROM has no CHR ROM, all art is in PRG.
The layout follows Disch's disassembly of this same dump (bank n starts at n * 0x4000).

Looks
-----
A look is the tuple ``(kind, tileset, palette, inroom)``:

* ``kind``     0 = the world map, 1 = a field ("standard") map.
* ``tileset``  0-7 for field maps (0 for the world, which has its own single tileset).
* ``palette``  the lowest field map number whose two background palettes (outside and in-room)
               are the same as this map's (0 for the world).
* ``inroom``   0 = the outside view, 1 = the view while the party is inside a room.

Every look has 128 tiles of 16x16 (2x2 characters and one palette per tile).

Rooms: a field map holds its building interiors in the same 64x64 cells as everything else. The
game hides or shows them with the background palette alone: each map has two 16-colour background
palettes and switches to the second while the party stands inside a room (it steps through a door
tile, property ``TP_SPEC_DOOR`` / ``TP_SPEC_LOCKED``, and leaves over a "close room" tile). The
tile numbers and characters do not change. ``maps[n].look`` is the outside look;
``Game.inroom(look)`` gives the in-room one and ``Game.room_tiles(look)`` says which tile numbers
draw differently between the two (the "room" tiles: interiors and their walls, which are a flat
"roof" colour outside, plus in dungeons the corridor tiles that go dark while inside);
``Game.interior_tiles(look)`` narrows that to the tiles hidden under the flat roof colour. All
rooms of a map open together. Towns have no rooms (both palettes are the same; their doors are
shops). The one map change the game makes itself: the door the party walked through is redrawn
as tile 0x37 (open door) in place of 0x36 (closed) or 0x3B (locked) while inside.
Objects with ``extra["inroom"]`` are drawn only in the in-room view, the others only outside
(inside a room entered through a locked door the game keeps drawing the outside set).

    python tools/nes_ff1.py --preview      writes the check pictures to build/nes/ff1/
"""

from collections import namedtuple
from functools import lru_cache

import numpy as np

import nes_common
from nes_common import chars, rgba

Map = namedtuple("Map", "id name kind tiles look")
Obj = namedtuple("Obj", "x y graphic palette extra")
Enemy = namedtuple("Enemy", "name image palette info")

WORLD = 0x8000
WORLD_LOOK = (0, 0, 0, 0)

# --- where things are (PRG offsets) ---------------------------------------------------------
OW_TILESET = 0x0000          # 0x100 properties, 4 x 0x80 characters, 0x80 attributes, 0x20 palette
MAPMAN_PALETTES = 0x03A0     # 12 classes x 2 colours (top half, bottom half)
SM_ATTR = 0x0400             # 8 tilesets x 0x80
SM_PROP = 0x0800             # 8 tilesets x 0x100 (2 bytes per tile)
SM_TSA = 0x1000              # 8 tilesets x 4 x 0x80 (UL, UR, DL, DR)
SM_PALETTES = 0x2000         # per map 0x30: background, sprites, in-room background
ENTR_X, ENTR_Y, ENTR_MAP = 0x2C00, 0x2C20, 0x2C40     # world -> field, 32 entries
EXIT_X, EXIT_Y = 0x2C60, 0x2C70                        # field -> world, 16 entries
TILESET_OF_MAP = 0x2CC0
NORM_X, NORM_Y, NORM_MAP = 0x2D00, 0x2D40, 0x2D80     # field -> field, 64 entries
OBJ_GRAPHIC = 0x2E00         # object id -> graphic
INIT_FLAGS = 0x2F00          # object id -> bit 0: visible at the start of the game
BACKDROP_PALETTES = 0x3200   # backdrop id x 4
BACKDROP_OF_TILE = 0x3300    # world tile -> backdrop id
MAP_OBJECTS = 0x3400         # per map 15 x (id, x | flags, y) + 3 unused bytes
OW_ROWS = 0x4000             # 256 row pointers (CPU addresses in bank 1), rows follow
OW_CHR = 0x8000              # 256 characters
MAPMAN_CHR = 0x9000          # 12 classes x 16 characters
OW_OBJ_CHR = 0x9C00          # 96 characters: shadow/bridge/canal, ship, airship, canoe
OBJ_CHR = 0xA200             # graphic x 16 characters
TILESET_CHR = 0xC000         # 8 tilesets x 128 characters
SM_MAPS = 0x10000            # 61 pointers (offsets from here), RLE maps follow, banks 4-6
BATTLE_CHR = 0x1C000         # 16 pages x 0x800: 18 backdrop characters, then the enemy characters
BATTLE_SPRITE_CHR = 0x25000  # 12 classes x 32 characters
FORMATIONS = 0x2C400         # 128 x 16
FIEND_TSA = 0x2D2E0          # 4 x (8x8 characters + 4x4 attribute bytes)
CHAOS_TSA = 0x2D420          # 14x12 characters + 4x4 attribute bytes
ENEMY_NAMES = 0x2D4E0        # 128 pointers (CPU addresses in bank 0B), text follows
BATTLE_PALETTES = 0x30F20    # 64 x 4

FIELD_MAPS = 61
CLASSES = ("Fighter", "Thief", "Black Belt", "Red Mage", "White Mage", "Black Mage",
           "Knight", "Ninja", "Master", "Red Wizard", "White Wizard", "Black Wizard")
MAP_NAMES = (
    "Coneria", "Pravoka", "Elfland", "Melmond", "Crescent Lake", "Gaia", "Onrac", "Lefein",
    "Coneria Castle 1F", "Elfland Castle", "Northwest Castle", "Castle of Ordeals 1F",
    "Temple of Fiends", "Earth Cave B1", "Gurgu Volcano B1", "Ice Cave B1", "Cardia",
    "Bahamut's Cave B1", "Waterfall", "Dwarf Cave", "Matoya's Cave", "Sarda's Cave",
    "Marsh Cave B1", "Mirage Tower 1F", "Coneria Castle 2F", "Castle of Ordeals 2F",
    "Castle of Ordeals 3F", "Marsh Cave B2", "Marsh Cave B3", "Earth Cave B2", "Earth Cave B3",
    "Earth Cave B4", "Earth Cave B5", "Gurgu Volcano B2", "Gurgu Volcano B3", "Gurgu Volcano B4",
    "Gurgu Volcano B5", "Ice Cave B2", "Ice Cave B3", "Bahamut's Cave B2", "Mirage Tower 2F",
    "Mirage Tower 3F", "Sea Shrine B5", "Sea Shrine B4", "Sea Shrine B3", "Sea Shrine B2",
    "Sea Shrine B1", "Sky Palace 1F", "Sky Palace 2F", "Sky Palace 3F", "Sky Palace 4F",
    "Sky Palace 5F", "Temple of Fiends 1F (past)", "Temple of Fiends 2F (past)",
    "Temple of Fiends 3F (past)", "Temple of Fiends Earth (past)", "Temple of Fiends Fire (past)",
    "Temple of Fiends Water (past)", "Temple of Fiends Air (past)", "Temple of Fiends Chaos (past)",
    "Titan's Tunnel")

# Field tile properties (first byte); the second byte is the teleport, shop, chest or battle number.
TP_NOMOVE = 0x01
TP_SPEC_MASK = 0x1E
TP_SPEC_DOOR, TP_SPEC_LOCKED, TP_SPEC_CLOSEROOM, TP_SPEC_TREASURE = 0x02, 0x04, 0x06, 0x08
TP_TELE_MASK, TP_TELE_EXIT, TP_TELE_NORM, TP_TELE_WARP = 0xC0, 0xC0, 0x80, 0x40
TILE_CLOSED_DOOR, TILE_OPEN_DOOR, TILE_LOCKED_DOOR = 0x36, 0x37, 0x3B
# World tile properties: first byte bit 0 = no walking, 1 = no canoe, 2 = no ship, 3 = no airship
# landing, 4 = forest (hides the party's legs), 5 = ship can dock, 6-7 = chime / caravan / floater;
# second byte bit 7 = entrance (low 6 bits: entrance number), bit 6 = random battles.
OWTP_NOWALK, OWTP_FOREST = 0x01, 0x10

# Tables inside the game's code. A 2x2 sprite layout is 8 frames (right 0/1, left 0/1, up 0/1,
# down 0/1) of 8 bytes: character and sprite attribute (bit 6 = mirrored, bits 0-1 = palette) for
# the upper-left, lower-left, upper-right and lower-right quarter. People use one palette for the
# top half and the next one for the bottom half.
PLAYER_LAYOUT = 0x3E427      # palettes 0 (top) and 1 (bottom)
VEHICLE_LAYOUT = 0x3E467     # palette 2; characters are relative to the vehicle's first one
WORLD_OBJECT_LAYOUT = 0x3E4A7  # 3 x 8 bytes: airship shadow, bridge, canal; palette 3
OBJECT_LAYOUT = 0x3E7AB      # palettes 2 (top) and 3 (bottom)
POSE_ROWS = 0x3200C          # 8 poses x (first character of each of 3 rows, 1 unused byte)
BATTLE_SPRITE_PALETTES = 0x3EBA5   # 4 x 4; the last is the grey "stone" palette
CLASS_BATTLE_PALETTE = 0x3ECA4     # class -> 0 or 1
BACKDROP_COLUMNS = 0x3F3B1   # 14 bytes: which backdrop column (1-4) each screen column shows
START_VEHICLES = 0x3000      # new-game values: ship, airship, bridge, canal x (visible, x, y, unused)

LAYOUT_KEYS = ("right0", "right1", "left0", "left1", "up0", "up1", "down0", "down1")
FRAME_KEYS = ("down0", "down1", "up0", "up1", "left0", "left1", "right0", "right1")
POSE_KEYS = ("stand", "walk", "attack0", "attack1", "cheer", "cheer2", "crouch", "crouch2")
_BORDER_PALETTE = (0x0F, 0x00, 0x0F, 0x30)

_TEXT = {**{0x80 + i: c for i, c in enumerate("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                                               "abcdefghijklmnopqrstuvwxyz")},
         0xBE: "'", 0xBF: ",", 0xC0: ".", 0xC1: " ", 0xC2: "-", 0xC3: "..", 0xC4: "!", 0xC5: "?",
         0xFF: " "}


def _sprite(characters, layout, colours, base=0):
    """A 16x16 RGBA sprite from one 8-byte layout; `colours` = the 16 sprite colours."""
    out = np.zeros((16, 16, 4), np.uint8)
    for i, (x, y) in enumerate(((0, 0), (0, 8), (8, 0), (8, 8))):
        number, attribute = layout[i * 2], layout[i * 2 + 1]
        cell = characters[base + number]
        if attribute & 0x40:
            cell = cell[:, ::-1]
        palette = (attribute & 3) * 4
        out[y:y + 8, x:x + 8] = rgba(cell, colours[palette:palette + 4], 0)
    return out


def _grid(characters, numbers):
    """Colour numbers of a picture built from a 2D array of character numbers."""
    numbers = np.asarray(numbers)
    h, w = numbers.shape
    return characters[numbers].transpose(0, 2, 1, 3).reshape(h * 8, w * 8)


class Game:
    def __init__(self, prg=None):
        self.prg = bytes(prg if prg is not None else nes_common.load_prg(1))
        p = self.prg
        self.tileset_of_map = list(p[TILESET_OF_MAP:TILESET_OF_MAP + FIELD_MAPS])
        self._palette_id = {}
        first = {}
        for m in range(FIELD_MAPS):
            raw = self._map_palette_bytes(m)
            self._palette_id[m] = first.setdefault(raw[:16] + raw[32:], m)
        self.backdrop_of_world_tile = np.frombuffer(p, np.uint8, 128, BACKDROP_OF_TILE).copy()
        self.maps = {}
        for m in range(FIELD_MAPS):
            look = (1, self.tileset_of_map[m], self._palette_id[m], 0)
            self.maps[m] = Map(m, MAP_NAMES[m], "field", self._field_map(m), look)
        self.maps[WORLD] = Map(WORLD, "World", "world", self._world_map(), WORLD_LOOK)
        self.backdrop_of_map = self._map_backdrops()

    # --- maps -------------------------------------------------------------------------------
    def _field_map(self, m):
        """64x64 cells. A byte below 0x80 is one tile; 0x80-0xFE is a tile (low 7 bits) repeated
        by the next byte (0 = 256 times); 0xFF ends the map."""
        p = self.prg
        at = SM_MAPS + int.from_bytes(p[SM_MAPS + m * 2:SM_MAPS + m * 2 + 2], "little")
        out = bytearray()
        while len(out) < 4096:
            b = p[at]
            at += 1
            if b == 0xFF:
                break
            if b < 0x80:
                out.append(b)
            else:
                out += bytes([b & 0x7F]) * (p[at] or 256)
                at += 1
        out = bytes(out[:4096]).ljust(4096, b"\0")
        return np.frombuffer(out, np.uint8).reshape(64, 64).copy()

    def _world_map(self):
        """256 rows of 256 cells, each row compressed like a field map and found by a pointer."""
        p = self.prg
        rows = np.zeros((256, 256), np.uint8)
        for y in range(256):
            at = OW_ROWS + int.from_bytes(p[OW_ROWS + y * 2:OW_ROWS + y * 2 + 2], "little") - 0x8000
            out = bytearray()
            while len(out) < 256:
                b = p[at]
                at += 1
                if b == 0xFF:
                    break
                if b < 0x80:
                    out.append(b)
                else:
                    out += bytes([b & 0x7F]) * (p[at] or 256)
                    at += 1
            rows[y] = np.frombuffer(bytes(out[:256]).ljust(256, b"\0"), np.uint8)
        return rows

    # --- palettes ---------------------------------------------------------------------------
    def _map_palette_bytes(self, m):
        return self.prg[SM_PALETTES + m * 0x30:SM_PALETTES + m * 0x30 + 0x30]

    def map_palette(self, map_id, inroom=0):
        """(background 16 colours, sprite 16 colours) of a map as NES colour numbers. The sprite
        palettes 0-1 belong to the party (their second colour of each comes from the class), 2-3
        to the map's objects."""
        if map_id == WORLD:
            raw = self.prg[OW_TILESET + 0x380:OW_TILESET + 0x3A0]
            return tuple(raw[:16]), tuple(raw[16:32])
        raw = self._map_palette_bytes(map_id)
        return tuple(raw[32:48] if inroom else raw[:16]), tuple(raw[16:32])

    def object_palette(self, map_id):
        """The two 4-colour palettes (top half, bottom half) a map gives its objects."""
        sprites = self.map_palette(map_id)[1]
        return (sprites[8:12], sprites[12:16])

    # --- map tiles --------------------------------------------------------------------------
    def inroom(self, look, flag=1):
        """The same look with the in-room flag set (or cleared)."""
        return look[:3] + (flag if look[0] else 0,)

    def _tileset(self, look):
        """(characters, 4 x 128 character numbers, 128 palette numbers, 16 colours, properties)."""
        p = self.prg
        kind, tileset, palette, inroom = look
        if kind == 0:
            base = OW_TILESET
            characters = chars(p, OW_CHR, 256)
            props = np.frombuffer(p, np.uint8, 256, base).reshape(128, 2)
            tsa = np.frombuffer(p, np.uint8, 512, base + 0x100).reshape(4, 128)
            attr = np.frombuffer(p, np.uint8, 128, base + 0x300) & 3
            colours = self.map_palette(WORLD)[0]
        else:
            characters = np.zeros((256, 8, 8), np.uint8)
            characters[:128] = chars(p, TILESET_CHR + tileset * 0x800, 128)
            props = np.frombuffer(p, np.uint8, 256, SM_PROP + tileset * 0x100).reshape(128, 2)
            tsa = np.frombuffer(p, np.uint8, 512, SM_TSA + tileset * 0x200).reshape(4, 128)
            attr = np.frombuffer(p, np.uint8, 128, SM_ATTR + tileset * 0x80) & 3
            colours = self.map_palette(palette, inroom)[0]
        return characters, tsa, attr, colours, props

    @lru_cache(maxsize=None)
    def _tiles(self, look):
        characters, tsa, attr, colours, _ = self._tileset(look)
        index = np.zeros((128, 16, 16), np.uint8)
        index[:, :8, :8] = characters[tsa[0]]
        index[:, :8, 8:] = characters[tsa[1]]
        index[:, 8:, :8] = characters[tsa[2]]
        index[:, 8:, 8:] = characters[tsa[3]]
        # colour 0 of every background palette is the one shared backdrop colour
        full = np.where(index == 0, 0, attr[:, None, None] * 4 + index)
        out = rgba(full, colours)
        out.setflags(write=False)
        return out

    def tiles(self, look):
        """(128, 16, 16, 4) RGBA, alpha 255: every map tile of that look as the NES shows it."""
        return self._tiles(tuple(look))

    def props(self, look):
        """(128, 2) raw tile property bytes (see the TP_ / OWTP_ constants)."""
        return self._tileset(tuple(look))[4].copy()

    def walkable(self, look):
        """(128,) bool: the party can step onto the tile on foot. World: bit 0 of the first
        property byte clear. Field maps follow the game's own test: blocked when the no-move bit
        is set on a tile with no special kind, and on treasure chests (opened from the next cell);
        doors (shop doors and locked doors too), stairs, damage floors and the tiles that need an
        item (crown, cube, orbs) count as walkable."""
        first = self.props(look)[:, 0]
        if look[0] == 0:
            return (first & OWTP_NOWALK) == 0
        special = first & TP_SPEC_MASK
        return ~(((first & TP_NOMOVE) != 0) & (special == 0)) & (special != TP_SPEC_TREASURE)

    def room_tiles(self, look):
        """(128,) bool: tiles that draw differently between the outside and the in-room view."""
        if look[0] == 0:
            return np.zeros(128, bool)
        a, b = self.tiles(self.inroom(look, 0)), self.tiles(self.inroom(look, 1))
        return (a != b).any(axis=(1, 2, 3))

    def interior_tiles(self, look):
        """(128,) bool: the room tiles that are hidden from outside: one flat colour in the
        outside view (the "roof") and something else in the in-room view. Worked out from the
        pictures, not read from a table."""
        if look[0] == 0:
            return np.zeros(128, bool)
        outside = self.tiles(self.inroom(look, 0))
        flat = (outside == outside[:, :1, :1]).all(axis=(1, 2, 3))
        return flat & self.room_tiles(look)

    def render(self, map_id, inroom=0):
        """The whole map as one RGBA picture (16 pixels per cell)."""
        entry = self.maps[map_id]
        tiles = self.tiles(self.inroom(entry.look, inroom))
        h, w = entry.tiles.shape
        return tiles[entry.tiles].transpose(0, 2, 1, 3, 4).reshape(h * 16, w * 16, 4)

    # --- map objects ------------------------------------------------------------------------
    def objects(self, map_id):
        """The map's objects at their starting cells. `graphic` indexes object_frames; `palette`
        is the map's object palette pair (pass it on to object_frames). `extra`: id (the object
        number: dialogue, events), slot, inroom (drawn only in the in-room view), stationary (does
        not wander; animates in place facing down), visible (shown at the start of a new game;
        the others appear through events)."""
        if map_id == WORLD:
            return []
        p = self.prg
        out = []
        palette = self.object_palette(map_id)
        for slot in range(15):
            ident, x, y = p[MAP_OBJECTS + map_id * 0x30 + slot * 3:][:3]
            if ident == 0:
                continue
            out.append(Obj(x & 0x3F, y & 0x3F, p[OBJ_GRAPHIC + ident], palette, {
                "id": ident, "slot": slot, "inroom": bool(x & 0x80), "stationary": bool(x & 0x40),
                "visible": bool(p[INIT_FLAGS + ident] & 1)}))
        return out

    def object_graphics(self):
        """{graphic: map number of the first map that uses it} for every graphic an object uses.
        The ROM holds 30 graphics (0-29); the ones no object uses are not listed."""
        seen = {}
        for m in range(FIELD_MAPS):
            for obj in self.objects(m):
                seen.setdefault(obj.graphic, m)
        return dict(sorted(seen.items()))

    def _layouts(self, at):
        return {key: self.prg[at + i * 8:at + i * 8 + 8] for i, key in enumerate(LAYOUT_KEYS)}

    def object_frames(self, graphic, palette=None):
        """The eight 16x16 frames of an object graphic (0-29). `palette`: an Obj.palette, a map
        number, or None for the palette of the first map that uses the graphic. Left and right are
        separate pictures in the ROM's layout table, which mirrors the left characters for right;
        the second up and down frame mirrors the legs of the first. Every graphic has all sixteen
        characters, so objects that never turn (bats, orbs, plates, the fiends' statues) hold the
        same picture for every facing and the keys are filled with what the game would draw.
        Wandering objects step with frame 0/1 as they move; stationary ones (extra["stationary"]),
        bats and the sky warriors alternate the two down frames every 16 screen frames."""
        if palette is None:
            palette = self.object_graphics().get(graphic, 0)
        if isinstance(palette, (int, np.integer)):
            palette = self.object_palette(int(palette))
        colours = (0,) * 8 + tuple(palette[0]) + tuple(palette[1])
        characters = chars(self.prg, OBJ_CHR + graphic * 0x100, 16)
        layouts = self._layouts(OBJECT_LAYOUT)
        return {key: _sprite(characters, layouts[key], colours) for key in FRAME_KEYS}

    def player_palette(self, cls, map_id=WORLD):
        """The 16 sprite colours of a map with the class's two colours put in, as the game does."""
        sprites = list(self.map_palette(map_id)[1])
        sprites[2] = self.prg[MAPMAN_PALETTES + cls * 2]
        sprites[6] = self.prg[MAPMAN_PALETTES + cls * 2 + 1]
        return tuple(sprites)

    def player_frames(self, cls, map_id=WORLD):
        """The party leader on the map: class 0-11 (CLASSES order: six classes, then their six
        promotions). The other colours come from the map; every map of the unmodified game has
        the same ones. In a world-map forest the game hides the lower 8 pixel rows."""
        characters = chars(self.prg, MAPMAN_CHR + cls * 0x100, 16)
        colours = self.player_palette(cls, map_id)
        layouts = self._layouts(PLAYER_LAYOUT)
        return {key: _sprite(characters, layouts[key], colours) for key in FRAME_KEYS}

    def vehicles(self):
        """ship, canoe and airship (eight 16x16 frames each; the airship's two frames per facing
        are its propeller, which always turns), plus the one-frame world sprites under the key
        "still": "airship_shadow" (drawn 32 pixels below the flying airship, every other frame),
        "bridge" and "canal" (the strip of land that plugs the canal until it is blown open).
        See world_objects() for where they start."""
        characters = chars(self.prg, OW_OBJ_CHR, 96)
        colours = self.map_palette(WORLD)[1]
        layouts = self._layouts(VEHICLE_LAYOUT)
        out = {}
        # the sprite page holds the party's 16 characters first, so character n here is n + 16 there
        for name, base in (("ship", 0x20), ("airship", 0x38), ("canoe", 0x50)):
            out[name] = {key: _sprite(characters, layouts[key], colours, base - 0x10)
                         for key in FRAME_KEYS}
        for i, name in enumerate(("airship_shadow", "bridge", "canal")):
            layout = self.prg[WORLD_OBJECT_LAYOUT + i * 8:WORLD_OBJECT_LAYOUT + i * 8 + 8]
            out[name] = {"still": _sprite(characters, layout, colours)}
        return out

    def world_objects(self):
        """{name: (x, y, visible)} for the ship, airship, bridge and canal sprites at the start of
        a new game (world cells; the game shows the others once their events have happened)."""
        p = self.prg
        return {name: (p[START_VEHICLES + i * 4 + 1], p[START_VEHICLES + i * 4 + 2],
                       bool(p[START_VEHICLES + i * 4]))
                for i, name in enumerate(("ship", "airship", "bridge", "canal"))}

    # --- exits ------------------------------------------------------------------------------
    def exits(self, map_id, warps=False):
        """(x, y, dest_map, dest_x, dest_y) for every teleport cell. World: its entrances into
        field maps. Field maps: stairs and doors to other field maps, and exits to the world
        (dest_map 0x8000, world cell). With `warps`, also the "warp" cells, which return the
        party to where it came from (the floor before, or the world cell it entered by) and so
        have no destination of their own: (x, y, None, None, None). Towns leave only that way:
        the ground around a town is all warp cells. See warp_cells()."""
        p = self.prg
        entry = self.maps[map_id]
        props = self.props(entry.look)
        out = []
        ys, xs = np.nonzero((props[entry.tiles, 1] & 0x80) != 0 if map_id == WORLD
                            else (props[entry.tiles, 0] & TP_TELE_MASK) != 0)
        for y, x in zip(ys.tolist(), xs.tolist()):
            first, second = (int(v) for v in props[entry.tiles[y, x]])
            if map_id == WORLD:
                n = second & 0x3F
                if n < 32:
                    out.append((x, y, p[ENTR_MAP + n], p[ENTR_X + n], p[ENTR_Y + n]))
            elif first & TP_TELE_MASK == TP_TELE_NORM and second < 64:
                out.append((x, y, p[NORM_MAP + second], p[NORM_X + second], p[NORM_Y + second]))
            elif first & TP_TELE_MASK == TP_TELE_EXIT and second < 16:
                out.append((x, y, WORLD, p[EXIT_X + second], p[EXIT_Y + second]))
            elif first & TP_TELE_MASK == TP_TELE_WARP and warps:
                out.append((x, y, None, None, None))
        return out

    def warp_cells(self, map_id):
        """(h, w) bool: cells of a field map that send the party back where it came from."""
        entry = self.maps[map_id]
        if map_id == WORLD:
            return np.zeros(entry.tiles.shape, bool)
        return (self.props(entry.look)[entry.tiles, 0] & TP_TELE_MASK) == TP_TELE_WARP

    def _map_backdrops(self):
        """{map: backdrop id}. The ROM has no table for this: a battle on a field map uses the
        backdrop of the world tile the party entered from, so this follows the entrances and
        stairs from the world. Maps reached from more than one world tile keep the first found."""
        found = {}
        queue = []
        world = self.maps[WORLD].tiles
        for x, y, dest, _, _ in self.exits(WORLD):
            backdrop = int(self.backdrop_of_world_tile[world[y, x]])
            if dest < FIELD_MAPS and dest not in found and backdrop != 0xFF:
                found[dest] = backdrop & 0x0F
                queue.append(dest)
        while queue:
            m = queue.pop(0)
            for _, _, dest, _, _ in self.exits(m):
                if dest < FIELD_MAPS and dest not in found:
                    found[dest] = found[m]
                    queue.append(dest)
        return dict(sorted(found.items()))

    # --- battle: the party ------------------------------------------------------------------
    def battle_sprite_palette(self, number):
        at = BATTLE_SPRITE_PALETTES + number * 4
        return tuple(self.prg[at:at + 4])

    def party_battle(self, cls):
        """Battle sprites of a class (0-11), 16x24: "stand", "walk" (the step forward to act),
        "attack0" (arm back), "attack1" (arm forward: the ROM gives it the same characters as
        walk), "cheer" (arms up: victory, and casting or using an item), "crouch" (weak, or
        poisoned / asleep / stunned), "stone" (crouch in the grey stone palette). The ROM's pose
        table repeats cheer and crouch once each ("cheer2", "crouch2": same pictures, not
        returned). "dead" is the lying figure, 24x16."""
        p = self.prg
        characters = chars(p, BATTLE_SPRITE_CHR + cls * 0x200, 32)
        colours = self.battle_sprite_palette(p[CLASS_BATTLE_PALETTE + cls])
        out = {}
        for i, name in enumerate(POSE_KEYS):
            rows = p[POSE_ROWS + i * 4:POSE_ROWS + i * 4 + 3]
            index = _grid(characters, [[row, row + 1] for row in rows])
            if name == "crouch":
                out["stone"] = rgba(index, self.battle_sprite_palette(3), 0)
            if not name.endswith("2"):
                out[name] = rgba(index, colours, 0)
        out["dead"] = rgba(_grid(characters, [[26, 27, 28], [29, 30, 31]]), colours, 0)
        return {key: out[key] for key in ("stand", "walk", "attack0", "attack1", "cheer",
                                          "crouch", "stone", "dead")}

    # --- battle: enemies --------------------------------------------------------------------
    def enemy_names(self):
        p = self.prg
        names = []
        for i in range(128):
            at = int.from_bytes(p[ENEMY_NAMES + i * 2:ENEMY_NAMES + i * 2 + 2], "little") - 0x8000 + 0x2C000
            text = ""
            while p[at] != 0:
                text += _TEXT.get(p[at], "?")
                at += 1
            names.append(text.strip())
        return names

    def formations(self):
        """The 128 battle formations: dicts with kind ("small" = up to 9 small, "large" = up to 4
        large, "mix" = 2 large + 6 small, "fiend", "chaos"), page (which of the 16 character pages),
        palettes (the two palette numbers) and slots: up to four (enemy, picture, palette bit,
        (min, max), (min, max) in the "B" form) where picture is 0 small A, 1 large A, 2 small B,
        3 large B, or the fiend number for a fiend formation."""
        p = self.prg
        out = []
        for f in range(128):
            d = p[FORMATIONS + f * 16:FORMATIONS + f * 16 + 16]
            kind = ("small", "large", "mix", "fiend", "chaos")[min(d[0] >> 4, 4)]
            slots = []
            for i in range(4):
                a = (d[6 + i] >> 4, d[6 + i] & 15)
                b = (d[14 + i] >> 4, d[14 + i] & 15) if i < 2 else (0, 0)
                slots.append((d[2 + i], d[1] >> (i * 2) & 3, d[13] >> (7 - i) & 1, a, b))
            out.append({"id": f, "kind": kind, "page": d[0] & 15, "palettes": (d[10], d[11]),
                        "slots": slots, "picture_byte": d[1], "no_run": bool(d[13] & 1)})
        return out

    def battle_palette(self, number):
        return tuple(self.prg[BATTLE_PALETTES + number * 4:BATTLE_PALETTES + number * 4 + 4])

    def _enemy_characters(self, page):
        return chars(self.prg, BATTLE_CHR + page * 0x800, 128)

    def _big_enemy(self, formation):
        """Fiends (8x8 characters) and Chaos (14x12): a character layout and 4x4 attribute bytes
        that sit on the screen's attribute grid, which starts 4 characters left of and above a
        fiend and 2 left of and above Chaos."""
        p = self.prg
        if formation["kind"] == "chaos":
            at, w, h, ox, oy = CHAOS_TSA, 14, 12, 2, 2
        else:
            at, w, h, ox, oy = FIEND_TSA + (formation["picture_byte"] & 3) * 0x50, 8, 8, 4, 4
        layout = np.frombuffer(p, np.uint8, w * h, at).reshape(h, w)
        attr = np.frombuffer(p, np.uint8, 16, at + w * h).reshape(4, 4)
        index = _grid(self._enemy_characters(formation["page"]), layout & 0x7F)
        which = np.zeros((h, w), np.uint8)
        for y in range(h):
            for x in range(w):
                ax, ay = x + ox, y + oy
                which[y, x] = attr[ay // 4, ax // 4] >> ((ay // 2 % 2) * 4 + (ax // 2 % 2) * 2) & 3
        return index, np.repeat(np.repeat(which, 8, 0), 8, 1)

    def enemies(self, transparent=True):
        """{enemy number 0-127: Enemy(name, image, palette, info)}. The picture and colours are
        those of the first formation that shows the enemy. `palette` is its 4 NES colours (for the
        fiends and Chaos, who use two palettes at once: a tuple of both). Colour 0 (black, the
        battle screen's background) is alpha 0 unless `transparent` is False.
        info: formation, kind, page, picture, size, and "other_palettes": the different colours
        the same enemy has in later formations (empty for all but a few)."""
        names = self.enemy_names()
        out = {}
        seen = {}
        for formation in self.formations():
            pair = tuple(self.battle_palette(n) for n in formation["palettes"])
            if formation["kind"] in ("fiend", "chaos"):
                enemy = formation["slots"][0][0]
                if enemy >= 128:
                    continue
                seen.setdefault(enemy, []).append(pair)
                if enemy in out:
                    continue
                index, which = self._big_enemy(formation)
                colours = [0x0F, 0, 0, 0, *pair[0], *pair[1], *_BORDER_PALETTE]
                image = rgba(np.where(index == 0, 0, which * 4 + index), colours,
                             0 if transparent else None)
                out[enemy] = Enemy(names[enemy], image, pair, {
                    "formation": formation["id"], "kind": formation["kind"],
                    "page": formation["page"], "picture": formation["picture_byte"] & 3,
                    "size": image.shape[1::-1], "palette_use": sorted(set(which.ravel().tolist()))})
                continue
            characters = self._enemy_characters(formation["page"])
            for enemy, picture, bit, a, b in formation["slots"]:
                if enemy >= 128 or (a[1] == 0 and b[1] == 0):
                    continue
                large = picture & 1
                if (formation["kind"] == "small" and large) or (formation["kind"] == "large" and not large):
                    continue        # no room for that size in this formation: never drawn
                seen.setdefault(enemy, []).append(pair[bit])
                if enemy in out:
                    continue
                size = 6 if large else 4
                start = (0x12, 0x32, 0x22, 0x56)[picture]
                index = _grid(characters, np.arange(start, start + size * size).reshape(size, size))
                image = rgba(index, pair[bit], 0 if transparent else None)
                out[enemy] = Enemy(names[enemy], image, pair[bit], {
                    "formation": formation["id"], "kind": "large" if large else "small",
                    "page": formation["page"], "picture": picture, "size": image.shape[1::-1]})
        for enemy, entry in out.items():
            entry.info["other_palettes"] = [c for c in dict.fromkeys(seen[enemy]) if c != entry.palette]
        return dict(sorted(out.items()))

    # --- battle: backdrops ------------------------------------------------------------------
    def backdrop_palette(self, backdrop):
        return tuple(self.prg[BACKDROP_PALETTES + backdrop * 4:BACKDROP_PALETTES + backdrop * 4 + 4])

    def backdrop_tiles(self, backdrop):
        """The backdrop's own 32x32 picture (4x4 characters); the screen repeats its two halves."""
        characters = chars(self.prg, BATTLE_CHR + backdrop * 0x800, 18)
        return rgba(_grid(characters, np.arange(1, 17).reshape(4, 4)), self.backdrop_palette(backdrop))

    def backdrops(self):
        """{backdrop id 0-15: 112x32 RGBA}: the strip behind the enemies as the battle screen lays
        it out (14 characters wide: halves A B B A A B B of the 32x32 picture). The party's side
        shows another 48 pixels (A B B). `backdrop_of_world_tile` (128 entries, 0xFF = no battles
        there) picks the id from the world tile the party stands on or entered a map from;
        `backdrop_of_map` is that worked out per field map."""
        out = {}
        for backdrop in range(16):
            characters = chars(self.prg, BATTLE_CHR + backdrop * 0x800, 18)
            columns = np.frombuffer(self.prg, np.uint8, 14, BACKDROP_COLUMNS).astype(int)
            layout = columns[None, :] + np.arange(4)[:, None] * 4
            out[backdrop] = rgba(_grid(characters, layout), self.backdrop_palette(backdrop))
        return out


# --- preview ------------------------------------------------------------------------------------
def _paste(sheet, picture, x, y):
    """Alpha-paste an RGBA picture onto an RGBA sheet, clipped."""
    h, w = picture.shape[:2]
    x0, y0 = max(x, 0), max(y, 0)
    x1, y1 = min(x + w, sheet.shape[1]), min(y + h, sheet.shape[0])
    if x1 <= x0 or y1 <= y0:
        return
    part = picture[y0 - y:y1 - y, x0 - x:x1 - x]
    mask = part[..., 3] > 0
    sheet[y0:y1, x0:x1][mask] = part[mask]


def _label(sheet, text, x, y, colour=(255, 255, 255, 255)):
    from PIL import Image, ImageDraw
    image = Image.fromarray(sheet)
    ImageDraw.Draw(image).text((x, y), text, fill=colour)
    sheet[:] = np.asarray(image)


def _sheet(w, h, colour=(40, 40, 48, 255)):
    sheet = np.empty((h, w, 4), np.uint8)
    sheet[:] = colour
    return sheet


def _slug(name):
    return "".join(c if c.isalnum() else "_" for c in name.lower()).strip("_").replace("__", "_")


def preview(out=None):
    """Write the check pictures; returns their paths."""
    from nes_common import save_png
    out = out or nes_common.ROOT / "build" / "nes" / "ff1"
    game = Game()
    written = []

    def save(name, pixels, scale=1):
        written.append(save_png(out / name, pixels, scale))

    def with_objects(map_id, inroom):
        """The map as the game shows it: outside objects on the outside view, room objects on
        the in-room view (objects that only appear after an event are drawn too)."""
        picture = game.render(map_id, inroom).copy()
        for obj in game.objects(map_id):
            if bool(inroom) != obj.extra["inroom"]:
                continue
            frame = game.object_frames(obj.graphic, obj.palette)["down0"]
            _paste(picture, frame, obj.x * 16, obj.y * 16 - 2)
        return picture

    world = game.render(WORLD).copy()
    vehicles = game.vehicles()
    for name, (x, y, _) in game.world_objects().items():
        frames = vehicles[name]
        _paste(world, frames.get("still", frames.get("right0")), x * 16, y * 16)
    save("world.png", world)
    save("world_small.png", world[::4, ::4])
    for m in range(FIELD_MAPS):
        save(f"maps/{m:02d}_{_slug(MAP_NAMES[m])}.png", with_objects(m, 0))
        look = game.maps[m].look
        if game.room_tiles(look)[np.unique(game.maps[m].tiles)].any():
            save(f"maps/{m:02d}_{_slug(MAP_NAMES[m])}_inroom.png", with_objects(m, 1))

    # tilesets: each look's 128 tiles, outside (left) and in-room (right)
    looks = sorted({game.maps[m].look for m in range(FIELD_MAPS)})
    for tileset in range(-1, 8):
        rows = [WORLD_LOOK] if tileset < 0 else [look for look in looks if look[1] == tileset]
        sheet = _sheet(16 * 17 * 2 + 8, len(rows) * (8 * 17 + 14))
        for row, look in enumerate(rows):
            y = row * (8 * 17 + 14)
            users = [m for m in range(FIELD_MAPS) if game.maps[m].look == look]
            _label(sheet, f"look {look}  maps {users}" if look[0] else "world", 2, y)
            for flag in ((0, 1) if look[0] else (0,)):
                tiles = game.tiles(game.inroom(look, flag))
                for t in range(128):
                    _paste(sheet, tiles[t], flag * (16 * 17 + 8) + (t % 16) * 17, y + 12 + (t // 16) * 17)
        save("tiles_world.png" if tileset < 0 else f"tiles_set{tileset}.png", sheet, 2)

    used = game.object_graphics()
    sheet = _sheet(8 * 18 + 80, 30 * 20 + 4)
    for graphic in range(30):
        m = used.get(graphic)
        _label(sheet, f"{graphic:02X} " + (f"map {m:02d}" if m is not None else "unused"), 2, graphic * 20 + 4)
        for i, frame in enumerate(game.object_frames(graphic).values()):
            _paste(sheet, frame, 80 + i * 18, graphic * 20 + 2)
    save("objects.png", sheet, 3)

    sheet = _sheet(8 * 18 + 90, 12 * 20 + 4)
    for cls in range(12):
        _label(sheet, CLASSES[cls], 2, cls * 20 + 4)
        for i, frame in enumerate(game.player_frames(cls).values()):
            _paste(sheet, frame, 90 + i * 18, cls * 20 + 2)
    save("classes_map.png", sheet, 3)

    poses = list(game.party_battle(0))
    sheet = _sheet(90 + len(poses) * 44, 12 * 28 + 16)
    for i, pose in enumerate(poses):
        _label(sheet, pose, 90 + i * 44, 2)
    for cls in range(12):
        _label(sheet, CLASSES[cls], 2, cls * 28 + 22)
        for i, frame in enumerate(game.party_battle(cls).values()):
            _paste(sheet, frame, 90 + i * 44, cls * 28 + 16)
    save("classes_battle.png", sheet, 3)

    sheet = _sheet(8 * 18 + 100, len(vehicles) * 20 + 4, (60, 100, 160, 255))
    for row, (name, frames) in enumerate(vehicles.items()):
        _label(sheet, name, 2, row * 20 + 4)
        for i, key in enumerate(FRAME_KEYS if len(frames) > 1 else ("still",)):
            _paste(sheet, frames[key], 100 + i * 18, row * 20 + 2)
    save("vehicles.png", sheet, 3)

    enemies = game.enemies()
    cw, ch = 116, 112
    sheet = _sheet(12 * cw, 11 * ch, (0, 0, 0, 255))
    for enemy in range(128):
        x, y = (enemy % 12) * cw, (enemy // 12) * ch
        entry = enemies.get(enemy)
        _label(sheet, f"{enemy:02X} {entry.name if entry else '(none)'}", x + 2, y + 1,
               (255, 255, 0, 255) if entry and entry.info["other_palettes"] else (255, 255, 255, 255))
        if entry:
            _paste(sheet, entry.image, x + 2, y + 14)
    save("enemies.png", sheet, 2)

    backdrops = game.backdrops()
    sheet = _sheet(112 + 40 + 40, 16 * 36 + 4)
    for backdrop, picture in backdrops.items():
        _label(sheet, f"{backdrop:X}", 2, backdrop * 36 + 12)
        _paste(sheet, picture, 20, backdrop * 36 + 2)
        _paste(sheet, game.backdrop_tiles(backdrop), 140, backdrop * 36 + 2)
    save("backdrops.png", sheet, 3)
    return written


if __name__ == "__main__":
    import sys
    if "--preview" in sys.argv:
        for path in preview():
            print(path)
    else:
        print(__doc__)
