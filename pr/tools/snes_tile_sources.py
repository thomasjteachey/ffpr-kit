"""The original SNES field maps of FFIV, FFV and FFVI behind one interface.

Each game's ROM gives, for every map, the tile numbers at every cell of its
background layers and the pixels of every tile. `Source(game)` reads them once:

    source.fields[m]              Field(mid, look, layers, shift)
    source.tile(look, layer, n)   (low, high): the tile's pixels under and over sprites
    source.late(look, layer, n)   the tile is animated: the game swaps or redraws its characters
                                  while it runs. FFIV: `tile` gives the first step of its cycle and
                                  `steps` every step. FFV: its picture here is incomplete.
                                  FFVI: not known (animated tiles look like any other).

    source.missing(look, layer, n)  the tile uses characters this reader cannot supply
    source.look_key(look), source.look_crc(look)   a look's name and checksum in the tile table

FFIV loads each sheet's characters from several places in the ROM, by rules that
differ by sheet. data/snes_tile_ff4_chars.json lists where each character is; it
is made from a recording of the emulator's video memory (snes_tile_vram.py).

`look` names a tile sheet with its palette. Maps with the same look draw a
tile number with the same pixels. Layer 0 is BG1, layer 1 is BG2.

The world maps are fields too: source.fields[WORLD + n], one layer, look World(game, graphics).
They wrap (Source.cell repeats a map past its edges), nothing of theirs is drawn over the party,
and they are read still: the sea does not move.

    FFIV   0 overworld, 1 underworld, 2 moon (64 x 64)
    FFV    0 Bartz's world, 1 Galuf's, 2 the merged world, 3 and 4 the sea floors
    FFVI   0 World of Balance, 1 World of Ruin
"""

from collections import namedtuple
from functools import lru_cache
import json
import struct
import zlib

import numpy as np

TILE = 16
Field = namedtuple("Field", "mid look layers shift")
World = namedtuple("World", "game graphics")     # a world map's look: its tile graphics
WORLD = 0x8000                                    # Source.fields[WORLD + n] is world map n
WORLD_KEY = 0xFFFF                                # a world look's name in the tile table: (WORLD_KEY, graphics)
FF5_WORLD_GRAPHICS = (0, 1, 0, 2, 2)
NES = (1, 2, 3)                                   # the games read from NES ROMs (Source._nes)


def _split(tiles):
    return tiles["low"], tiles["high"]


FF6_ANIMATED = 640          # FFVI: the first of the 64 characters a map's animation set fills


# game: (ticks in an animation cycle, video frames in a tick). FFIV's sheets with flowing water take
# snes_tile_vram.FLOW_STEPS ticks: Source.ticks(look) is the count for a look.
TICKS = {4: (4, 8), 5: (1, 0), 6: (16, 2)}


def ff6_animated(rom, number, tick=0):
    """FFVI's characters 640-703 as the field code loads them (C0/8EDC): one frame of sixteen entries
    of the map's animation set (map properties byte 27, low five bits), four characters each, from
    E6/0000. An entry at C0/91FF + the set's pointer at C0/91D5 is a speed and four frame offsets.
    Every second video frame (a tick) the game adds each of the first eight entries' speed to its
    counter and shows frame (counter >> 9) & 3 (C0/9050): at speed 0x100 a frame lasts four video
    frames, as the emulator shows. The other eight entries, which are the next set's, stay on their
    first frame."""
    at = 0x91FF + struct.unpack_from("<H", rom, 0x91D5 + 2 * number)[0]
    out = bytearray()
    for entry in range(16):
        speed, = struct.unpack_from("<H", rom, at + 10 * entry)
        frame = (tick * speed >> 9) & 3 if entry < 8 else 0
        start, = struct.unpack_from("<H", rom, at + 10 * entry + 2 + 2 * frame)
        out += bytes(rom[0x260000 + (start + n & 0xFFFF)] for n in range(0x80))
    return bytes(out)


def ff6_graphics(rom, mid):
    """FFVI's characters 0-767 as the field code loads a map's four graphics sets (C0/2690): 0x2000
    bytes of each, at characters 0, 256, 384 and 512, a later set over the one before. The fourth is
    not loaded where it is the third again (80 maps: the opera house, most rooms of towns): there
    characters 512-639 are the third set's second half, and 640-767 are whatever the map before
    left (nothing here). No layout of those maps uses a tile drawn from them, as it happens.
    tools/snes_tile_emu_ff6.py checks all of it against the game."""
    import snes_maps
    import snes_rooms
    sets = snes_rooms.look(snes_rooms.graphics(rom, mid))["sets"]
    pointers = snes_maps.US.gfx_ptrs
    vram = bytearray(0x6000)
    for k, at in enumerate((0, 0x2000, 0x3000, 0x4000)):
        if k == 3 and sets[3] == sets[2]:
            break
        snes = 0xDFDB00 + int.from_bytes(rom[pointers + 3 * sets[k]:pointers + 3 * sets[k] + 3], "little")
        start = snes_maps._file_offset((snes >> 16 & 0xFF) << 16 | snes & 0xFFFF)
        data = bytes(rom[start:start + 0x2000])
        vram[at:at + len(data)] = data
    return vram


class Source:
    def __init__(self, game, rom=None, worlds=True, looks=()):
        """worlds: with the world maps' tiles too (a mod's ROM may keep those elsewhere). looks: FF IV's (tileset, palette)
        pairs to draw besides those the maps have."""
        self._more_looks = set(looks)
        self.game = game
        self.fields = {}
        self._ids = {}
        self._late = {}
        self._missing = {}
        self._moving = {}
        self._tick_looks = {}
        if game in NES:
            self._nes()
        else:
            getattr(self, f"_ff{game}")(rom)
            if worlds:
                self._worlds()

    def _nes(self):
        """FF I-III on the NES (tools/nes_ff<N>.py reads the ROM): one background layer, nothing drawn over
        the party, 16-pixel tiles of 2 x 2 characters. Every look is kept the way a world map's is (its
        tiles as drawn), so the table names it (WORLD_KEY, n) and the plugin needs no reader of its own:
        the art file has the pixels. `nes_looks` maps the reader's look to the one used here."""
        import importlib
        self.reader = importlib.import_module(f"nes_ff{self.game}").Game()
        self.rom = None
        self._world_art = {}
        # Every look gets its number here, in sorted order, so that a table and its art file made in
        # different runs name the same looks (FF I: each map's in-room look too).
        keys = {entry.look for entry in self.reader.maps.values()}
        if hasattr(self.reader, "inroom"):
            keys |= {self.reader.inroom(key) for key in list(keys)}
        self.nes_looks = {key: World(self.game, number) for number, key in enumerate(sorted(keys))}
        for key, look in self.nes_looks.items():
            low = np.ascontiguousarray(self.reader.tiles(key), np.uint8)
            self._world_art[look] = low, np.zeros_like(low)
        for mid, entry in sorted(self.reader.maps.items()):
            self.fields[mid] = Field(mid, self.nes_looks[entry.look], (np.array(entry.tiles, np.int16), None), (0, 0))

    def nes_look(self, key):
        """The look for one of the NES reader's looks (FF I: also a map's in-room look)."""
        return self.nes_looks[key]

    def _worlds(self):
        """The world maps (snes_tile_atlases.world_tiles, snes_tile_atlases_45.world_data read them)."""
        if self.game == 6:
            from snes_tile_atlases import world_tiles
            maps = [world_tiles(self.rom, world) for world in (0, 1)]
            graphics = (0, 1)
        else:
            from snes_tile_atlases_45 import world_data
            maps = list(world_data(self.rom, self.game))
            graphics = (0, 1, 2) if self.game == 4 else FF5_WORLD_GRAPHICS
        self._world_art = {}
        for index, ((layout, pixels), sheet) in enumerate(zip(maps, graphics)):
            look = World(self.game, sheet)
            if look not in self._world_art:
                low = np.ascontiguousarray(pixels, np.uint8)
                self._world_art[look] = low, np.zeros_like(low)
            self.fields[WORLD + index] = Field(WORLD + index, look, (np.array(layout, np.int16), None), (0, 0))

    def _ff4(self, rom):
        from snes_art_45 import rom_bytes, tile
        from snes_tile_atlases_45 import colors, ff4_sheet, field_tiles, lorom
        from snes_tile_vram import CHARS, FLOW_STEPS, STEP, STEPS, TABLE, flowed
        rom = rom or rom_bytes(4)
        self.rom = rom
        # Which ROM bytes the game loads as each sheet's characters: data/snes_tile_ff4_chars.json.
        table = json.loads(TABLE.read_text(encoding="utf-8"))["sheets"]
        props = lorom(0x159C84)
        self._art, self._steps, self._missing, self.step_frames = {}, {}, {}, STEP
        self.ff4_chars = table
        sheets = {}
        for sheet, pal in sorted({(rom[props + mid * 13 + 2], rom[props + mid * 13 + 5]) for mid in range(383)}
                                 | self._more_looks):
            if sheet >= 16 or pal >= 32:
                continue
            bpp, _, words = ff4_sheet(rom, sheet)
            row = table[str(sheet)]
            if sheet not in sheets:
                def char(at, bits):
                    return np.array(tile(rom, at, bits), np.uint8).reshape(8, 8) if at >= 0 else np.zeros((8, 8), np.uint8)
                first = np.zeros((1024, 8, 8), np.uint8)
                for start, count, at, bits in row["runs"]:
                    for n in range(count):
                        first[start + n] = char(at + n * bits * 8, bits)
                # Flowing water: pairs of characters whose rows the game turns a pixel at a time.
                flows = [(number, np.hstack([char(at, bits), char(at + bits * 8, bits)]), phases)
                         for number, at, bits, phases in row.get("flow", ())]
                frames = []
                for step in range(FLOW_STEPS if flows else STEPS):
                    graphics = first.copy()
                    if step % STEPS:
                        for number, offsets in row["steps"].items():
                            if offsets[step % STEPS][0] != -2:
                                graphics[int(number)] = char(*offsets[step % STEPS])
                    for number, pair, phases in flows:
                        now = flowed(pair, phases, step * STEP)
                        graphics[number], graphics[number + 1] = now[:, :8], now[:, 8:]
                    frames.append(graphics)
                sheets[sheet] = frames
            base = lorom(0x14DE00) + pal * 128
            rgba = np.zeros((8, 16, 4), np.uint8)
            rgba[:, :8] = colors(rom, base, 64).reshape(8, 8, 4)
            if bpp == 4:
                rgba[:, 8:] = colors(rom, base + 128, 64).reshape(8, 8, 4)
            steps = [dict(field_tiles(words, graphics, rgba.reshape(128, 4))) for graphics in sheets[sheet]]
            self._art[sheet, pal] = steps[0]
            self._steps[sheet, pal] = steps
            self._late[sheet, pal] = np.any([step["both"] != steps[0]["both"] for step in steps], axis=(0, 2, 3, 4))
            self._missing[sheet, pal] = np.isin(words & 0x3FF, row["unknown"]).any(axis=1)
        table = lorom(0x178000)

        @lru_cache(maxsize=None)
        def layout(index):
            # Maps 256 and up (underground, moon) keep their layouts in the next bank.
            address = (table if index < 256 else table + 0x8000) + struct.unpack_from("<H", rom, table + 2 * index)[0]
            cells = []
            while len(cells) < 1024:
                value = rom[address]
                address += 1
                if value & 0x80:
                    cells.extend([value & 0x7F] * (rom[address] + 1))
                    address += 1
                else:
                    cells.append(value)
            return np.array(cells[:1024], np.int16).reshape(32, 32)

        props = lorom(0x159C84)
        for mid in range(383):
            data = rom[props + mid * 13:props + mid * 13 + 13]
            look = (data[2], data[5])
            if look not in self._art:
                continue
            bank = 256 if mid >= 256 else 0
            try:
                self.fields[mid] = Field(mid, look, (layout(bank + data[1]), layout(bank + data[8])), (0, 0))
            except IndexError:
                continue

    def _ff5(self, rom):
        from snes_art_45 import rom_bytes
        from snes_art_45 import ff5_lz
        from snes_tile_atlases_45 import ff5_field_layout, ff5_fields
        rom = rom or rom_bytes(5)
        self.rom = rom
        self._art = {}
        pointers = struct.unpack_from("<40I", rom, 0x1C2D84)
        for look, maps, layers in ff5_fields(rom):
            self._art[look] = dict(layers)
            # Three character sheets of up to 256 fill pages 0-2; anything else is loaded while the map runs.
            tileset, *sheets, _ = look
            words = np.frombuffer(ff5_lz(rom, 0xF0000 + struct.unpack_from("<H", rom, 0xF0000 + tileset * 2)[0]),
                                  "<u2").reshape(4, 256).T & 0x3FF
            limit = np.array([min(256, (pointers[sheet + 1] - pointers[sheet]) // 32) for sheet in sheets] + [0])
            self._late[look] = (words % 256 >= limit[words // 256]).any(axis=1)
            self._missing[look] = self._late[look]
            for mid in maps:
                first = ff5_field_layout(rom, mid, 0)
                if first is None:
                    continue
                second = ff5_field_layout(rom, mid, 1)
                self.fields[mid] = Field(mid, look, (first.astype(np.int16),
                                                     None if second is None else second.astype(np.int16)), (0, 0))

    def _ff6(self, rom):
        import snes_art
        import snes_maps
        import snes_rooms
        from snes_tile_atlases import layer_tiles
        rom = rom or snes_art.rom()
        self.rom = rom
        self._layer_tiles = layer_tiles
        self._look_map = {}
        self.bounds = {}
        looks = {}
        for mid in range(snes_maps.MAPS):
            try:
                props = snes_maps.properties(rom, mid)
                first = snes_maps.layout_rows(rom, props["layouts"][0], *props["bg1_size"], pad=True)
                if not first:
                    continue
                second = snes_maps.layout_rows(rom, props["layouts"][1], *props["bg2_size"], pad=True) \
                    if props["layouts"][1] else None
                # A look of this reader's own: snes_rooms.look_of's has the graphics sets only, and the
                # game loads its animated characters over the top of them.
                key = snes_rooms.graphics(rom, mid), props["palette"], props["raw"][27] & 0x1F
                if key not in looks:
                    looks[key] = snes_rooms.Look(rom, mid)
                    looks[key].vram = ff6_graphics(rom, mid)
                    looks[key].vram[FF6_ANIMATED * 32:(FF6_ANIMATED + 64) * 32] = ff6_animated(rom, key[2])
                    looks[key].animation = key[2]
                look = looks[key]
            except Exception:
                continue
            shift = struct.unpack("bb", props["raw"][18:20])
            # Where the map stops the camera (properties bytes 30, 31; 0, 0: nowhere): the party's cell
            # counts for no more than that less 7, so the screen ends half a cell past column x + 1 and
            # a pixel into row y. Several maps are one layout with different stops (Mt. Kolts and the
            # Lethe River's landing): what lies past them the SNES never shows (the emulator agrees).
            if props["raw"][30] or props["raw"][31]:
                self.bounds[mid] = props["raw"][30] or 255, props["raw"][31] or 255
            self._look_map.setdefault(look, mid)
            self.fields[mid] = Field(mid, look, (np.array(first, np.int16),
                                                 np.array(second, np.int16) if second else None), shift)
        # A map under the other colours the game shows it in (an entrance event's tint, a scene's grey:
        # data/snes_tile_ff6_palettes.json, from the emulator): a look of its own, named in the tile
        # table by a map that has the look and the 128 colours. snes_tile_retile.py picks per room.
        self.variants = {}
        from pathlib import Path
        path = Path(__file__).resolve().parents[1] / "data" / "snes_tile_ff6_palettes.json"
        made = {}
        for mid, entries in (json.loads(path.read_text())["maps"] if path.exists() else {}).items():
            field = self.fields.get(int(mid))
            if field is None:
                continue
            for entry in entries:
                words = [0 if colour is None else colour[0] >> 3 | colour[1] >> 3 << 5 | colour[2] >> 3 << 10
                         for colour in field.look.pal]
                for number, word in entry["colours"].items():
                    words[int(number)] = int(word, 16)
                key = field.look, tuple(words)
                if key not in made:
                    import copy
                    other = made[key] = copy.copy(field.look)
                    other.pal = [None if n % 16 == 0 else bytes(((word & 31) << 3, (word >> 5 & 31) << 3, (word >> 10 & 31) << 3))
                                 for n, word in enumerate(words)]
                    other._cells, other._keys = {}, {}
                    other.shown = key[1]
                    self._look_map[other] = self._look_map[field.look]
                if made[key] not in self.variants.setdefault(int(mid), []):
                    self.variants[int(mid)].append(made[key])

    def tile(self, look, layer, number):
        """One tile's pixels in two parts: under the party sprites and over them."""
        if isinstance(look, World):
            low, high = self._world_art[look]
            return low[number], high[number]
        if self.game == 6:
            return self._layer_tiles(look, layer, int(number))
        art = self._art[look]
        return art["low"][number], art["high"][number]

    def steps(self, look, layer, number):
        """An animated tile's (low, high) pixels at each step of its cycle, `step_frames` frames apart; None if unknown."""
        if self.game != 4 or number is None or isinstance(look, World) or not self._late[look][number]:
            return None
        return [(step["low"][number], step["high"][number]) for step in self._steps[look]]

    def tick_tile(self, look, layer, number, tick):
        """One tile's (under sprites, over sprites) pixels at one tick of the look's animation cycle
        (TICKS: how many ticks, how long each)."""
        if tick == 0 or self.game == 5 or isinstance(look, World):
            return self.tile(look, layer, number)
        if self.game == 4:
            step = self._steps[look][tick]
            return step["low"][number], step["high"][number]
        characters = ff6_animated(self.rom, look.animation, tick)
        key = look, characters
        if key not in self._tick_looks:
            import copy
            other = copy.copy(look)
            other.vram = bytearray(look.vram)
            other.vram[FF6_ANIMATED * 32:(FF6_ANIMATED + 64) * 32] = characters
            other._chars, other._cells, other._keys = {}, {}, {}
            self._tick_looks[key] = other
        return self._layer_tiles(self._tick_looks[key], layer, int(number))

    def ticks(self, look):
        """How many ticks the look's animation cycle has."""
        if isinstance(look, World):
            return 1
        return len(self._steps[look]) if self.game == 4 else TICKS[self.game][0]

    def moving(self, look):
        """{layer: the tiles whose pixels change during the look's animation cycle}."""
        if isinstance(look, World):
            return {0: []}
        if look not in self._moving:
            count, two = self.look_tiles(look)
            ticks = self.ticks(look)
            self._moving[look] = {}
            for layer in ((0, 1) if two else (0,)):
                numbers = range(count)
                if self.game == 6:          # only the eight animated entries' characters can change
                    forms = np.array([[form[q] | form[q + 4] << 8 for q in range(4)] for form in look.forms[layer]])
                    chars = forms & 0x3FF
                    numbers = np.nonzero(((chars >= FF6_ANIMATED) & (chars < FF6_ANIMATED + 32)).any(axis=1))[0]
                self._moving[look][layer] = [
                    int(number) for number in numbers
                    if any(not np.array_equal(now, first)
                           for tick in range(1, ticks)
                           for now, first in zip(self.tick_tile(look, layer, number, tick), self.tile(look, layer, number)))]
        return self._moving[look]

    def look_steps_crc(self, look):
        """A checksum of the look's moving tiles at every tick after the first (0: nothing moves). The
        plugin animates the look only if it draws the same."""
        moving = self.moving(look)
        if not any(moving.values()):
            return 0
        crc = 0
        for tick in range(1, self.ticks(look)):
            for layer, numbers in sorted(moving.items()):
                for number in numbers:
                    low, high = self.tick_tile(look, layer, number, tick)
                    crc = zlib.crc32(np.ascontiguousarray(high).tobytes(), zlib.crc32(np.ascontiguousarray(low).tobytes(), crc))
        return crc

    def late(self, look, layer, number):
        """Is the tile animated (FFIV), or drawn from characters that are not in its sheets (FFV)?"""
        if number is None or isinstance(look, World):
            return False
        if self.game == 6:
            key = look, layer
            if key not in self._late:
                forms = np.array([[form[q] | form[q + 4] << 8 for q in range(4)] for form in look.forms[layer]])
                self._late[key] = ((forms & 0x3FF) >= 768).any(axis=1)
            return bool(self._late[key][number])
        return bool(self._late[look][number])

    def missing(self, look, layer, number):
        """Does the tile use characters the ROM reader cannot supply?"""
        if number is None or self.game == 6 or isinstance(look, World):
            return False
        return bool(self._missing[look][number])

    def look_key(self, look):
        """The numbers that name a look in the tile table: FFIV (sheet, palette), FFV (tileset, three
        sheets, palette), FFVI (a SNES map that has it); a world map's (WORLD_KEY, its graphics)."""
        if isinstance(look, World):
            return WORLD_KEY, look.graphics
        if self.game == 6:              # ... and the 128 colours of a look under another palette (variants)
            return (self._look_map[look], *getattr(look, "shown", ()))
        return tuple(int(v) for v in look)

    def looks(self):
        """Every look the reader has: the maps', and FFVI's under the other palettes."""
        out = {field.look for field in self.fields.values()}
        for others in getattr(self, "variants", {}).values():
            out.update(others)
        return out

    def look_tiles(self, look):
        """How many tiles a look's layers have and whether its two layers draw from different tilesets."""
        if isinstance(look, World):
            return len(self._world_art[look][0]), False
        return {4: (128, False), 5: (256, False), 6: (256, True)}[self.game]

    def look_crc(self, look):
        """A checksum of every tile of a look as drawn (under and over the sprites): the plugin
        draws the look from the player's ROM and uses it only if it gets the same number."""
        count, two = self.look_tiles(look)
        crc = 0
        for layer in ((0, 1) if two else (0,)):
            for number in range(count):
                low, high = self.tile(look, layer, number)
                crc = zlib.crc32(np.ascontiguousarray(high).tobytes(), zlib.crc32(np.ascontiguousarray(low).tobytes(), crc))
        return crc

    def cell(self, field, x, y):
        """The tile numbers a map shows at one cell (BG1, BG2), repeating past its edges like the SNES."""
        first, second = field.layers
        upper = int(first[y % first.shape[0], x % first.shape[1]])
        if second is None:
            return upper, None
        sx, sy = field.shift
        return upper, int(second[(y + sy) % second.shape[0], (x + sx) % second.shape[1]])

    def picture_grid(self, field, both=True):
        """A number per distinct visible picture at each cell (equal pictures share a number across maps)."""
        first, second = field.layers
        h, w = first.shape
        pair = first.astype(np.int64) * 65536
        if both and second is not None:
            sx, sy = field.shift
            rows = (np.arange(h) + sy) % second.shape[0]
            cols = (np.arange(w) + sx) % second.shape[1]
            pair += second[np.ix_(rows, cols)] + 1
        values, inverse = np.unique(pair, return_inverse=True)
        ids = np.empty(len(values), np.int32)
        for n, value in enumerate(values):
            upper, lower = divmod(int(value), 65536)
            image = self.picture(field.look, upper, lower - 1 if lower else None)
            ids[n] = self._ids.setdefault(image.tobytes(), len(self._ids))
        return ids[inverse].reshape(h, w)

    def map_picture(self, mid):
        """A whole map as the SNES shows it with no sprite on it, RGBA (a room backdrop: PrKit RoomBackdrops)."""
        field = self.fields[mid]
        h, w = field.layers[0].shape
        return np.vstack([np.hstack([self.picture(field.look, *self.cell(field, x, y)) for x in range(w)])
                          for y in range(h)]).astype(np.uint8)

    @lru_cache(maxsize=1 << 16)
    def parts(self, look, upper, lower):
        """A cell's picture: (under sprites, over sprites, the pixels BG1 drew)."""
        low, high = self.tile(look, 0, upper)
        mine = (low[..., 3] > 0) | (high[..., 3] > 0)
        if lower is not None:
            back_low, back_high = self.tile(look, 1, lower)
            low = np.where(low[..., 3:] > 0, low, back_low)
            high = np.where(high[..., 3:] > 0, high, back_high)
        return low, high, mine

    def picture(self, look, upper, lower):
        """What the SNES shows at a cell with no sprite on it."""
        low, high, _ = self.parts(look, upper, lower)
        return np.where(high[..., 3:] > 0, high, low)

    @lru_cache(maxsize=None)
    def picture_id(self, look, upper, lower):
        """The number `picture_grid` gives this picture."""
        return self._ids.setdefault(self.picture(look, upper, lower).tobytes(), len(self._ids))
