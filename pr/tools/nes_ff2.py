"""Reader for the NES (Famicom) ROM of Final Fantasy II: maps, map tiles, map objects, vehicles,
battle sprites, portraits, enemies and battle backdrops, as numpy arrays.

The ROM is build/nes/roms/ff2.nes (the Japanese game, any translation patch; mapper 1 or its
mapper-2 hack, 16 PRG banks of 16K, graphics in PRG). Offsets below are bank/address pairs as the
game sees them (bank * $4000 + address - $8000; bank $0F sits at $C000), after everything8215's
disassembly (github.com/everything8215/ff2), each one checked by rendering.

    python tools/nes_ff2.py --preview     # writes build/nes/ff2/*.png
"""

from collections import namedtuple
from pathlib import Path

import numpy as np

import nes_common as nc

Map = namedtuple("Map", "id name kind tiles look")     # tiles: (h, w) of 16x16-tile numbers
Obj = namedtuple("Obj", "x y graphic palette extra")   # a map object at a cell
Enemy = namedtuple("Enemy", "name image palette")      # palette: dict (see Game.enemies)

WORLD = 0x8000                 # the world map's id in Game.maps
FILL_TILE = 0x38               # the tile the field engine draws outside a map's 32x32 cells
OPEN_CHEST = 0x7F              # the tile an opened chest becomes

FRAME_KEYS = ("down0", "down1", "up0", "up1", "left0", "left1", "right0", "right1")


def at(bank, address):
    """PRG offset of a bank/address pair."""
    return bank * 0x4000 + (address & 0x3FFF)


class Game:
    """The ROM's maps and pictures.

    maps: id -> Map. Field maps are 0-255 (all 256 ids are used; several ids can share one
    layout and differ in where the party arrives, e.g. the four shops of a town), each 32x32
    cells, the true size: beyond them the game draws tile fill[id] (always $38, whose picture
    the map picks). The world map is id 0x8000, 256x256, and wraps. A look is a tuple of small
    ints: (0,) for the world, (1, tileset byte, fill graphics, 3 palette numbers) for a field
    map. Tile numbers run 0-127.

    Story state: the ROM data is the new-game state. What changes later is which npcs are
    there (Obj.extra["shown"] is the new-game value of the npc's switch; events flip them) and
    chests (tiles $40-$4F become OPEN_CHEST once taken). No code that swaps map tiles by story
    state was found; the world map's rows are unpacked as they are."""

    def __init__(self, prg=None):
        self.prg = bytes(prg) if prg is not None else nc.load_prg(2)
        if len(self.prg) != 0x40000:
            raise ValueError("ff2.nes: expected 256K of PRG")
        self.fill = {}
        self.maps = {}
        self._cache = {}
        self._read_tables()
        self._read_world()
        self._read_fields()

    # ---- raw access -------------------------------------------------------------------------

    def _bytes(self, bank, address, count):
        start = at(bank, address)
        return np.frombuffer(self.prg[start:start + count], np.uint8)

    def _chars(self, bank, address, count):
        return nc.chars(self.prg, at(bank, address), count)

    def _unpack(self, bank, address, limit):
        """The map compression (0F/D39F): a byte below $80 is itself; $80-$FE is (byte & $7F)
        repeated by the next byte (0 = 256 times); $FF ends."""
        out = bytearray()
        pos = at(bank, address)
        prg = self.prg
        while len(out) < limit:
            value = prg[pos]
            pos += 1
            if value == 0xFF:
                break
            if value & 0x80:
                out += bytes([value & 0x7F]) * (prg[pos] or 256)
                pos += 1
            else:
                out.append(value)
        return bytes(out[:limit])

    # ---- tables -----------------------------------------------------------------------------

    def _read_tables(self):
        b = self._bytes
        self.map_props = b(0, 0xA000, 0x1000).reshape(256, 16)   # see _read_fields
        self.map_x = b(0, 0xB000, 256) & 0x1F                    # where the party appears
        self.map_fill = b(0, 0xB000, 256) >> 5                   # fill tile graphics 0-7
        self.map_y = b(0, 0xB100, 256)
        self.map_layout = b(0, 0xB200, 256)                      # bit 7: bank 5, else bank 4
        self.map_tileset = b(0, 0xB300, 256)                     # lllsssst
        self.map_palettes = b(0, 0x8E00, 0x180).reshape(3, 128).T   # 128 palettes of 3 colours
        self.npc_graphic = b(0, 0x8D00, 256)                     # graphics of each npc id
        self.npc_speed = b(3, 0xBE00, 256)                       # high: movement, low: animation
        self.switches = b(0, 0x8AC0, 0x20)                       # npc shown at the start: bit id
        self.world_palette = b(0, 0x8380, 0x20)                  # 4 bg + 4 sprite palettes
        self.leader_colours = b(0, 0x83A0, 18).reshape(9, 2)     # colour 2 of sprite palettes 0, 1
        self.map_battle_bg = b(0, 0x9400, 256)
        self.world_battle_bg = b(0, 0x9500, 128)

    # ---- world map --------------------------------------------------------------------------

    def _read_world(self):
        pointers = self._bytes(1, 0x8000, 0x200).astype(np.uint16)
        rows = []
        for row in range(256):
            address = int(pointers[row * 2]) | int(pointers[row * 2 + 1]) << 8
            rows.append(np.frombuffer(self._unpack(1, address, 256), np.uint8))
        tiles = np.stack(rows)
        self.maps[WORLD] = Map(WORLD, "World map", "world", tiles, (0,))
        self.world_entrances = [
            (int(m), int(x), int(y)) for x, y, m in zip(
                self._bytes(0, 0xB400, 32), self._bytes(0, 0xB440, 32), self._bytes(0, 0xB480, 32))]
        self.world_exits = list(zip(self._bytes(0, 0xB4C0, 16).tolist(),
                                    self._bytes(0, 0xB4E0, 16).tolist()))

    # ---- field maps -------------------------------------------------------------------------

    def _layout(self, number):
        """The 16x16 grid of 32x32-tile numbers of layout `number` (bit 7: the second bank)."""
        key = ("layout", number)
        if key not in self._cache:
            bank = 5 if number & 0x80 else 4
            index = number & 0x7F
            pointer = self._bytes(bank, 0x8000 + index * 2, 2)
            data = self._unpack(bank, int(pointer[0]) | int(pointer[1]) << 8, 256)
            self._cache[key] = np.frombuffer(data.ljust(256, b"\0"), np.uint8).reshape(16, 16)
        return self._cache[key]

    def _tileset_tables(self, interior):
        """(32x32 tiles as 4 16x16 numbers, 16x16 tiles as 4 characters, attributes) of a tileset
        with the common half behind it, as 00/9E3B builds them. Tile numbers run $00-$7F."""
        own = 0x100 if interior else 0

        def four(address, common):
            a = self._bytes(0, address + own, 0x100).reshape(4, 0x40)
            c = self._bytes(0, common, 0x100).reshape(4, 0x40)
            return np.concatenate([a, c], axis=1).T            # (128, 4): TL TR BL BR

        big = four(0x8700, 0x8900)
        small = four(0x8400, 0x8600)
        attributes = np.concatenate([self._bytes(0, 0x8A40 if interior else 0x8A00, 0x40),
                                     self._bytes(0, 0x8A80, 0x40)])
        return big, small, attributes

    def _read_fields(self):
        base_props = self._bytes(0, 0x8B00, 0x100).reshape(128, 2)
        self.map_tile_props = {}
        for m in range(256):
            props = self.map_props[m]
            tileset = int(self.map_tileset[m])
            big, _, _ = self._tileset_tables(tileset & 1)
            layout = self._layout(int(self.map_layout[m]))
            cells = big[layout & 0x7F].reshape(16, 16, 2, 2).transpose(0, 2, 1, 3).reshape(32, 32)
            cells = cells.copy()
            # Tiles $39-$3F stand for "the next chest / door / stairs of this map" (00/9DD0): in
            # reading order each takes the next of the map's 8 trigger ids and becomes its own
            # tile number ($40.. chests, $50.. $58.. doors, $60.. $68.. $70.. $78.. warps).
            tile_props = base_props.copy()
            tile_props[0x26, 1] = tile_props[0x37, 1] = props[6]       # exit to the world map
            next_slot = {0x39: 0x40, 0x3A: 0x50, 0x3B: 0x58, 0x3C: 0x60, 0x3D: 0x68, 0x3E: 0x70,
                         0x3F: 0x78}
            count = 0
            for y, x in zip(*np.nonzero(cells >= 0x39)):
                kind = int(cells[y, x])
                trigger = int(props[7 + (count & 7)]) if count < 8 else 0
                count += 1
                tile = next_slot[kind]
                next_slot[kind] += 1
                tile_props[tile & 0x7F, 1] = trigger
                cells[y, x] = tile & 0x7F
            self.map_tile_props[m] = tile_props
            look = (1, tileset, int(self.map_fill[m]), int(props[1]), int(props[2]), int(props[3]))
            self.maps[m] = Map(m, MAP_NAMES.get(m, f"Map {m:02X}"), "field", cells, look)
            self.fill[m] = FILL_TILE

    # ---- tiles ------------------------------------------------------------------------------

    def _look_parts(self, look):
        """(characters (256, 8, 8), 16x16 tiles as 4 characters, attribute per tile,
        4 background palettes) of a look."""
        key = ("look", look)
        if key in self._cache:
            return self._cache[key]
        if look[0] == 0:
            chars = self._chars(2, 0x8000, 256)
            small = self._bytes(0, 0x8100, 0x200).reshape(4, 0x80).T
            attributes = self._bytes(0, 0x8300, 0x80)
            palettes = self.world_palette[:16].reshape(4, 4)
        else:
            _, tileset, fill, p1, p2, p3 = look
            interior = tileset & 1
            chars = np.zeros((256, 8, 8), np.uint8)
            # The background character table of a field map (0F/E528): 2 fill-tile characters,
            # 36 common to the tileset, 12 "small" and 60 "large" sets picked by the map, then
            # the window frame and font from $6E.
            chars[0:2] = self._chars(3, 0x9EC0 + fill * 0x20, 2)
            chars[2:38] = self._chars(3, 0x8240 if interior else 0x8000, 36)
            chars[38:50] = self._chars(3, 0x8480 + ((tileset >> 1) & 0x0F) * 0xC0, 12)
            chars[50:110] = self._chars(3, 0x8C00 + (tileset >> 5) * 0x3C0, 60)
            chars[0x6E:0x100] = self._chars(9, 0x8A00, 0x92)
            _, small, attributes = self._tileset_tables(interior)
            attributes = attributes.copy()
            attributes[0x38] = attributes[0x16] = self._bytes(0, 0x83C2, 8)[fill]
            palettes = np.full((4, 4), 0x0F, np.uint8)
            for i, p in enumerate((p1, p2, p3)):
                palettes[i, 1:] = self.map_palettes[p & 0x7F]
            palettes[3] = (0x0F, 0x00, 0x02, 0x30)             # the window's palette
        self._cache[key] = (chars, small, attributes & 3, palettes)
        return self._cache[key]

    def tiles(self, look):
        """(128, 16, 16, 4) RGBA: every 16x16 tile of a look as the NES shows it."""
        key = ("tiles", look)
        if key not in self._cache:
            chars, small, attributes, palettes = self._look_parts(look)
            pixels = chars[small].reshape(-1, 2, 2, 8, 8).transpose(0, 1, 3, 2, 4).reshape(-1, 16, 16)
            colours = palettes[attributes][:, None, None, :]
            index = np.take_along_axis(np.broadcast_to(colours, pixels.shape + (4,)),
                                       pixels[..., None], axis=3)[..., 0]
            self._cache[key] = nc.rgba(index, np.arange(64))
        return self._cache[key]

    def props(self, look, map_id=None):
        """(128, 2) raw tile property bytes. The field tables are one for all maps, but the second
        byte of chest/door/warp/exit tiles is the map's own: pass map_id to get those."""
        if look[0] == 0:
            return self._bytes(0, 0x8000, 0x100).reshape(128, 2)
        if map_id is not None:
            return self.map_tile_props[map_id]
        return self._bytes(0, 0x8B00, 0x100).reshape(128, 2)

    def walkable(self, look):
        """(128,) bool: can the party walk onto the tile (world: on foot)."""
        first = self.props(look)[:, 0].astype(int)
        if look[0] == 0:
            return (first & 1) == 0
        # 0F/CBFC: $40 and up are exits and warps; $20/$30 doors open; $10 is a chest; below
        # that bit 0 blocks unless bit 3 (an event tile) is set with it clear.
        return np.where(first >= 0x40, True,
                        np.where(first >= 0x10, (first & 0x30) >= 0x20, (first & 9) != 1))

    # ---- objects ----------------------------------------------------------------------------

    _BEHAVIOUR = {0x00: "wander", 0x80: "still", 0xA0: "fixed", 0xC0: "step", 0xE0: "swap"}

    def objects(self, map_id):
        """The map's npcs at their starting cells (the sprite is drawn 3 pixels above the cell).
        graphic: the npc graphics number (0-31 people, 32-46 things); palette: the two sprite
        palettes (top half, bottom half) as 3 colours each; extra: "npc" id (the game's npc
        switch and dialogue number), "shown": whether it is there in a new game (events switch
        the others on), "behaviour": "wander" (walks at random), "still" (stands facing down,
        turns to the party when spoken to), "fixed" (never turns), "step" (stands marching in
        place: down0/down1) or "swap" (a thing swapping its two pictures), the raw "flags" and
        speeds."""
        if map_id == WORLD:
            return []
        props = self.map_props[map_id]
        first = int(props[0]) & 0x7F
        if first >= 0x40:
            rows = self._bytes(0, 0xBE00 + (first & 0x3F) * 3, 3).reshape(1, 3)
        else:
            rows = self._bytes(0, 0xB500 + first * 36, 36).reshape(12, 3)
        palette = (tuple(int(c) for c in self.map_palettes[props[4] & 0x7F]),
                   tuple(int(c) for c in self.map_palettes[props[5] & 0x7F]))
        out = []
        for slot, (npc, x, y) in enumerate(rows.tolist()):
            if not npc:
                continue
            shown = bool(self.switches[npc >> 3] >> (npc & 7) & 1)
            speed = int(self.npc_speed[npc])
            out.append(Obj(x & 0x1F, y & 0x1F, int(self.npc_graphic[npc]), palette,
                           {"npc": npc, "slot": slot, "shown": shown, "flags": x & 0xE0,
                            "behaviour": self._BEHAVIOUR.get(x & 0xE0, "still"),
                            "move_speed": speed >> 4, "animation_mask": speed & 0x0F}))
        return out

    def exits(self, map_id):
        """(x, y, dest_map, dest_x, dest_y) of every tile that leads elsewhere.

        Field maps: doors and warps lead to another map at its arrival cell; tiles that lead back
        ("exit to the previous map") give the map and cell the party came from when only one map
        leads here, else dest_map None; exits to the world give dest_map 0x8000 and the world
        cell. World map: its entrances."""
        tiles = self.maps[map_id].tiles
        out = []
        if map_id == WORLD:
            props = self.props((0,))
            for y, x in zip(*np.nonzero(props[tiles & 0x7F, 0] & 0x80)):
                entrance = int(props[tiles[y, x] & 0x7F, 1]) & 0x1F
                dest, dx, dy = self.world_entrances[entrance]
                out.append((int(x), int(y), dest, dx, dy))
            return out
        back = self._arrivals().get(map_id, [])
        for x, y, first, second in self._leading(map_id):
            if first >= 0xC0:
                wx, wy = self.world_exits[second & 0x0F]
                out.append((x, y, WORLD, wx, wy))
            elif first >= 0x80 or first < 0x40:
                out.append((x, y, second, int(self.map_x[second]), int(self.map_y[second]) & 0x1F))
            elif len(back) == 1:
                out.append((x, y) + back[0])
            else:
                out.append((x, y, None, None, None))
        return out

    def _leading(self, map_id):
        """(x, y, first property byte, second) of a field map's doors, warps and exits. A room
        shows the door it was entered by under its "exit to the previous map" tile: that door
        has no destination of its own (id 0) and is left out."""
        props = self.map_tile_props[map_id]
        tiles = self.maps[map_id].tiles
        for y, x in zip(*np.nonzero(props[tiles, 0] >= 0x20)):
            first, second = (int(v) for v in props[tiles[y, x]])
            if first < 0x40 and not second and y and 0x40 <= props[tiles[y - 1, x], 0] < 0x80:
                continue
            yield int(x), int(y), first, second

    def _arrivals(self):
        """map id -> [(map, x, y)] of the doors/warps/world entrances that lead to it."""
        if "arrivals" not in self._cache:
            found = {}
            for m in range(256):
                for x, y, first, second in self._leading(m):
                    if first >= 0x80 and first < 0xC0 or first < 0x40:
                        found.setdefault(second, []).append((m, x, y))
            for x, y, dest, _, _ in self.exits(WORLD):
                found.setdefault(dest, []).append((WORLD, x, y))
            self._cache["arrivals"] = {k: sorted(set(v)) for k, v in found.items()}
        return self._cache["arrivals"]


    # ---- map sprites ------------------------------------------------------------------------

    # A 16x16 map sprite is 4 hardware sprites in the order top-left, bottom-left, top-right,
    # bottom-right, each (character, flags); flags bit 6 mirrors, bits 0-1 pick the palette.
    # People (03/B22F, npcs) and the party leader (0F/E32F) share one layout of 16 characters:
    # 0-3 facing down, 4-7 up, 8-B and C-F the two steps facing left; the second step down/up
    # swaps and mirrors the legs; right is left mirrored. The top half and the bottom half use
    # two different palettes.
    _PERSON = {
        "down0": ((0, 0), (2, 0), (1, 0), (3, 0)),
        "down1": ((0, 0), (3, 1), (1, 0), (2, 1)),
        "up0": ((4, 0), (6, 0), (5, 0), (7, 0)),
        "up1": ((4, 0), (7, 1), (5, 0), (6, 1)),
        "left0": ((8, 0), (10, 0), (9, 0), (11, 0)),
        "left1": ((12, 0), (14, 0), (13, 0), (15, 0)),
        "right0": ((9, 1), (11, 1), (8, 1), (10, 1)),
        "right1": ((13, 1), (15, 1), (12, 1), (14, 1)),
    }
    # Vehicles (0F/E36F): 24 characters, every frame its own four, one palette.
    _VEHICLE = {
        "down0": ((0, 0), (2, 0), (1, 0), (3, 0)),
        "down1": ((4, 0), (6, 0), (5, 0), (7, 0)),
        "up0": ((8, 0), (10, 0), (9, 0), (11, 0)),
        "up1": ((12, 0), (14, 0), (13, 0), (15, 0)),
        "left0": ((16, 0), (18, 0), (17, 0), (19, 0)),
        "left1": ((20, 0), (22, 0), (21, 0), (23, 0)),
        "right0": ((17, 1), (19, 1), (16, 1), (18, 1)),
        "right1": ((21, 1), (23, 1), (20, 1), (22, 1)),
    }
    # Where the 15 "thing" graphics (numbers 32-46) start in 02/BB00, from 0F/E6C3.
    _THINGS = (0x000, 0x080, 0x100, 0x180, 0x200, 0x240, 0x280, 0x2C0, 0x300, 0x340, 0x380,
               0x3C0, 0x400, 0x440, 0x480)

    @staticmethod
    def _sprite16(chars, layout, top, bottom):
        """Assemble a 16x16 RGBA sprite. top/bottom: 4-colour palettes of the two halves."""
        index = np.zeros((16, 16), np.uint8)
        for (char, mirror), (x, y) in zip(layout, ((0, 0), (0, 8), (8, 0), (8, 8))):
            cell = chars[char]
            index[y:y + 8, x:x + 8] = cell[:, ::-1] if mirror else cell
        out = np.empty((16, 16, 4), np.uint8)
        out[:8] = nc.rgba(index[:8], top, 0)
        out[8:] = nc.rgba(index[8:], bottom, 0)
        return out

    def object_frames(self, graphic, palette=None):
        """The 8 frames of an npc graphics number. palette: (top 3 colours, bottom 3 colours) as
        Obj.palette gives it (default: Altair's). Things (32 and up) do not face: every key holds
        what the game shows. Things 32-35 have two pictures the game swaps every 16 frames (npc
        flags $E0): all "*0" keys hold the first, all "*1" keys the second. Things 36-46 have
        one picture."""
        if palette is None:
            palette = self.objects(5)[0].palette if self.objects(5) else ((0x16, 0x27, 0x30),) * 2
        top = (0x0F,) + tuple(palette[0])
        bottom = (0x0F,) + tuple(palette[1])
        if graphic < 0x20:
            chars = self._chars(2, 0x9B00 + graphic * 0x100, 16)
            return {k: self._sprite16(chars, v, top, bottom) for k, v in self._PERSON.items()}
        start = self._THINGS[graphic - 0x20]
        end = self._THINGS[graphic - 0x1F] if graphic - 0x1F < len(self._THINGS) else start + 0x40
        chars = self._chars(2, 0xBB00 + start, 16)
        first = self._sprite16(chars, self._PERSON["down0"], top, bottom)
        second = self._sprite16(chars, self._PERSON["up0"], top, bottom) \
            if end - start >= 0x80 else first
        return {k: second if k.endswith("1") else first for k in FRAME_KEYS}

    PLAYERS = ("Firion", "Maria", "Guy", "Minwu", "Josef", "Gordon", "Leila", "Ricard", "Leon")

    def _who(self, who):
        if isinstance(who, str):
            names = [n.lower() for n in self.PLAYERS] + ["gareth", "leonhart", "frioniel"]
            index = names.index(who.lower())
            return {9: 7, 10: 8, 11: 0}.get(index, index)
        return int(who)

    def player_palette(self, who):
        """The two sprite palettes (top, bottom; 4 colours each) of a character leading the party
        on a map: the fixed sprite palettes 0 and 1 with the character's own third colour."""
        who = self._who(who)
        top = self.world_palette[16:20].copy()
        bottom = self.world_palette[20:24].copy()
        top[2], bottom[2] = self.leader_colours[who]
        return tuple(int(c) for c in top), tuple(int(c) for c in bottom)

    def player_frames(self, who):
        """The 8 map frames of a character (0-8 or a name from PLAYERS): the first living party
        member is the one shown, so any of the nine can lead."""
        who = self._who(who)
        top, bottom = self.player_palette(who)
        chars = self._chars(2, 0x9B00 + who * 0x100, 16)
        return {k: self._sprite16(chars, v, top, bottom) for k, v in self._PERSON.items()}

    # World-map sprite characters start at $10 in 02/9000; the party's ship lives apart in
    # 00/9580 and is loaded to $C0.
    _VEHICLES = {"ship": 0x10, "airship": 0x28, "canoe": 0x40, "snowcraft": 0x58, "chocobo": 0x70}

    def vehicles(self):
        """name -> the 8 frames (16x16 RGBA) of each vehicle, in the world's sprite palette 2."""
        palette = tuple(int(c) for c in self.world_palette[24:28])
        out = {}
        for name, first in self._VEHICLES.items():
            chars = self._chars(2, 0x9000 + (first - 0x10) * 16, 24)
            out[name] = {k: self._sprite16(chars, v, palette, palette)
                         for k, v in self._VEHICLE.items()}
        chars = self._chars(0, 0x9580, 24)
        out["ferry"] = {k: self._sprite16(chars, v, palette, palette)
                        for k, v in self._VEHICLE.items()}
        return out

    # ---- battle -----------------------------------------------------------------------------

    def battle_palette(self, number):
        """Battle palette `number` (0-127) as 4 colours (0 is black)."""
        table = self._bytes(0, 0x9700, 0x180).reshape(3, 128)
        return (0x0F,) + tuple(int(c) for c in table[:, number & 0x7F])

    # The poses of a party member in battle (0B/9288): six of the character's 32 characters,
    # two wide and three tall; the last (dead) is three wide and two tall, drawn low.
    _POSES = ("stand", "step", "attack0", "attack_left", "cast", "attack1", "crouch", "dead")

    def party_battle(self, who):
        """Battle poses of a character (0-8 or a name), RGBA facing left as the game shows them:
        16x24, "dead" 24x16.

        stand; step (the second walking frame); attack0 (weapon hand raised) and attack1 (arm
        forward: the strike of the off hand, fists and bows); attack_left (off hand raised);
        cast (both arms up: also the victory pose, under "victory" too); crouch (weak, low HP or
        a status); dead. "mini0".."mini3" and "toad0".."toad3" are the 8x8 figures of a shrunk
        character (in his own colours) and of a toad (grey palette $7D), four frames each, shared
        by everyone (09/9D80, 09/9DC0)."""
        who = self._who(who)
        chars = self._chars(9, 0x9E00 + who * 0x200, 32)
        mask = int(self._bytes(0x0B, 0x925A, 1)[0]) | int(self._bytes(0x0B, 0x925B, 1)[0]) << 8
        palette = self.battle_palette(0x7F if mask >> who & 1 else 0x7E)
        table = self._bytes(0x0B, 0x9288, 48).reshape(8, 6)
        out = {}
        for name, row in zip(self._POSES, table):
            wide = 3 if name == "dead" else 2
            index = chars[row].reshape(6 // wide, wide, 8, 8).transpose(0, 2, 1, 3)
            out[name] = nc.rgba(index.reshape(-1, wide * 8), palette, 0)
        out["victory"] = out["cast"]
        small = self._chars(9, 0x9D80, 8)
        for i in range(4):
            out[f"mini{i}"] = nc.rgba(small[i], palette, 0)
            out[f"toad{i}"] = nc.rgba(small[4 + i], self.battle_palette(0x7D), 0)
        return out

    def portraits(self):
        """name -> 24x32 RGBA face of each character as the menus draw it (sprites, colour 0
        see-through), plus "dead" (the cross) and "toad"; a petrified character is his own face
        in portrait_palette(3)."""
        chosen = self._bytes(0x0E, 0x890B, 12)
        out = {}
        for i, name in enumerate(self.PLAYERS + ("dead", "toad")):
            index = self._chars(9, 0x8000 + i * 0xC0, 12).reshape(4, 3, 8, 8).transpose(0, 2, 1, 3)
            row = {9: 11, 10: 9}.get(i, i)
            out[name] = nc.rgba(index.reshape(32, 24), self.portrait_palette(int(chosen[row])), 0)
        return out

    def portrait_palette(self, number):
        """Menu sprite palette 0-3 (00/83B2)."""
        return (0x0F,) + tuple(int(c) for c in self._bytes(0, 0x83B3 + number * 4, 3))

    def enemy_names(self):
        """The 128 enemy names from the ROM's text (05/AC44)."""
        names = []
        for i in range(128):
            pointer = self._bytes(5, 0xAC44 + i * 2, 2)
            pos = at(5, int(pointer[0]) | int(pointer[1]) << 8)
            text = ""
            while self.prg[pos] and len(text) < 16:
                text += TEXT.get(self.prg[pos], "?")
                pos += 1
            names.append(text.strip())
        return names

    # Enemy pictures live in 8 sets of 224 characters (banks 7 and 8, $E00 each), loaded as
    # background characters $20-$FF; a set holds 9 fixed slots (0B/9FA5 first character, 0B/8DBE
    # width, 0B/8DCE height, in characters) and bosses are 12x12 (the last 18x12) tile maps over
    # the whole set (0B/8DDE) with their own 2-palette layout (0B/9216).
    _SLOT_FIRST = (0x20, 0x30, 0x40, 0x58, 0x70, 0x94, 0xB8, 0xDC, 0xB8)

    def battles(self):
        """The 128 battle formations (0B/8620): dicts with the graphics set, the two palettes,
        and per enemy kind (up to 4): enemy id, graphics slot, which palette, and the count as
        (most, fewest) in the "A" and "B" variants; (0, 0) in both: the kind is not fielded."""
        if "battles" in self._cache:
            return self._cache["battles"]
        table = self._bytes(0x0B, 0x8620, 0x400).reshape(128, 8)
        sets = self._bytes(0x0B, 0x8AA0, 0x100).reshape(64, 4)
        counts = self._bytes(0x0B, 0x8BA0, 0x1E8).reshape(122, 4)
        out = []
        for row in table.tolist():
            slots = (row[1] >> 4, row[1] & 15, row[2] >> 4, row[2] & 15)
            kinds = []
            for i in range(4):
                a = int(counts[row[6] % 122][i])
                b = int(counts[row[7] % 122][i])
                kinds.append({"enemy": int(sets[row[5] & 63][i]), "slot": slots[i],
                              "palette": row[3 + (row[0] >> (7 - i) & 1)],
                              "count_a": (a >> 4, a & 15), "count_b": (b >> 4, b & 15)})
            out.append({"set": row[0] & 7, "palettes": (row[3], row[4]), "flag": row[0] >> 3 & 1,
                        "kinds": kinds})
        self._cache["battles"] = out
        return out

    def _enemy_set(self, number):
        return self._chars(7 + (number >> 2), 0x8000 + (number & 3) * 0xE00, 224)

    def enemy_image(self, graphics_set, slot, palette, palette2=None):
        """RGBA picture of graphics slot `slot` (0-8, bosses 9-15) of a set, colour 0
        see-through. Bosses use both battle palettes."""
        chars = np.concatenate([np.zeros((0x20, 8, 8), np.uint8), self._enemy_set(graphics_set)])
        width = int(self._bytes(0x0B, 0x8DBE, 16)[slot])
        height = int(self._bytes(0x0B, 0x8DCE, 16)[slot])
        colours = [self.battle_palette(palette),
                   self.battle_palette(palette if palette2 is None else palette2)]
        if slot < 9:
            first = self._SLOT_FIRST[slot]
            tiles = np.arange(first, first + width * height).reshape(height, width)
            which = np.zeros((height // 2, width // 2), np.uint8)
        else:
            boss = slot - 9
            tiles = self._bytes(0x0B, 0x8DDE + boss * 0x90, width * height).reshape(height, width)
            bits = np.unpackbits(self._bytes(0x0B, 0x9216 + boss * 9, 14))
            pairs = bits[0::2] << 1 | bits[1::2]
            which = pairs[:(width // 2) * (height // 2)].reshape(height // 2, width // 2)
        index = chars[tiles].transpose(0, 2, 1, 3).reshape(height * 8, width * 8)
        which = np.repeat(np.repeat(which, 16, axis=0), 16, axis=1) & 1
        table = np.array(colours, np.uint8)
        out = nc.rgba(table[which, index], np.arange(64))
        out[index == 0] = 0
        return out

    def enemies(self):
        """id -> Enemy(name, image, palette) for the 128 entries of the enemy table (0C/87C3).

        The table itself does not say what an enemy looks like: the battle formations do. Each
        enemy takes the look of the formations that field it; palette is a dict with the
        graphics "set" and "slot", the battle palette number(s) and colours, the formations
        ("battles") it was found in, and "looks": how many different looks the formations give
        it: 1 for all but KilrFish and SeaDragn, which some formations field in another
        palette; the picture is the commonest look, "variants" lists them all as
        (set, slot, palette number) -> formations (draw one with enemy_image)."""
        if "enemies" in self._cache:
            return self._cache["enemies"]
        names = self.enemy_names()
        seen = {}
        for number, battle in enumerate(self.battles()):
            boss = battle["kinds"][0]["slot"] >= 9
            for i, kind in enumerate(battle["kinds"]):
                fielded = any(kind["count_a"] + kind["count_b"])
                if boss and i:
                    continue
                if not fielded and not boss:
                    continue
                other = [p for p in battle["palettes"] if p != kind["palette"]]
                look = (battle["set"], kind["slot"], kind["palette"],
                        other[0] if boss and other else kind["palette"])
                seen.setdefault(kind["enemy"], {}).setdefault(look, []).append(number)
        out = {}
        for enemy in range(128):
            looks = seen.get(enemy)
            if not looks:
                out[enemy] = Enemy(names[enemy], None, {"looks": 0})
                continue
            look = max(looks, key=lambda k: len(looks[k]))
            graphics_set, slot, palette, palette2 = look
            image = self.enemy_image(graphics_set, slot, palette, palette2)
            info = {"set": graphics_set, "slot": slot, "number": palette,
                    "colours": self.battle_palette(palette), "battles": looks[look],
                    "looks": len(looks),
                    "variants": {k[:3]: v for k, v in looks.items()}}
            if slot >= 9:
                info["number2"] = palette2
                info["colours2"] = self.battle_palette(palette2)
            out[enemy] = Enemy(names[enemy], image, info)
        self._cache["enemies"] = out
        return out

    def backdrops(self):
        """backdrop id (0-15) -> 256x32 RGBA strip as the battle screen lays it out (0B/9E9F):
        16 characters, each row of 4 drawn as 0 1 2 3 2 3 0 1 across (backdrop 7: 0 1 2 3),
        in battle palette = backdrop id. See backdrop_of() for who uses which."""
        out = {}
        for number in range(16):
            chars = self._chars(7 + (number >> 3), 0xB800 + (number & 7) * 0x100, 16)
            order = (0, 1, 2, 3) * 2 if number == 7 else (0, 1, 2, 3, 2, 3, 0, 1)
            rows = [np.concatenate([chars[row * 4 + c] for c in order * 4], axis=1)
                    for row in range(4)]
            out[number] = nc.rgba(np.concatenate(rows), self.battle_palette(number))
        return out

    def backdrop_of(self, map_id, tile=None):
        """The backdrop id of a field map, or of a world map tile number."""
        if map_id == WORLD:
            return int(self.world_battle_bg[tile & 0x7F]) & 0x0F
        return int(self.map_battle_bg[map_id]) & 0x0F


# The font of the English patch as far as names need it (digits, letters, the squeezed pairs).
TEXT = {0xFF: " ", 0xBE: "'", 0xBF: ",", 0xC0: ".", 0xC1: ":", 0xC2: "-", 0xC4: "!", 0xC5: "?"}
TEXT.update({0x80 + i: str(i) for i in range(10)})
TEXT.update({0x8A + i: chr(65 + i) for i in range(26)})
TEXT.update({0xA4 + i: chr(97 + i) for i in range(26)})


# Best-effort English names. The ROM has no map names: these come from following the world map's
# entrances and the maps' doors, and from who stands in them. The first map of each row bears
# the plain name, the others the name and their number.
_AREAS = (
    ("Altair", "05 00-04 0F-11 5E"), ("Gatrea", "06 12 13"), ("Paloom", "07 14-16"),
    ("Poft", "08 18"), ("Bafsk", "09 1C-1E"), ("Bafsk Cave", "2F 2D 2E 30"),
    ("Salamand", "0A 17 19-1B"), ("Mysidia", "0B 24-26 2A 86"), ("Chocobo Forest", "0C"),
    ("Rebel camp", "0D"), ("Ship deck", "0E"), ("Fynn", "40 1F-23 80 FB"),
    ("Shops", "27"), ("Inn", "2B"), ("Sanctuary", "2C"),
    ("Fynn Castle", "41 31 42-57"), ("Deist Castle", "58 28 59-5D"),
    ("Tropical Island", "32 33-3E"), ("Giant Beaver village", "5F"), ("Empty", "3F"),
    ("Kashuan Keep", "60 61-6A"), ("Coliseum", "6B 6C-70 FC-FE"),
    ("Palamecia Castle", "71 72-7F"), ("Deist Cave", "81 82-85 87-91"),
    ("Mysidia Tower", "92 93-A5"), ("Cyclone", "A6 A7-B2"), ("Semitt Falls", "B3 B4-BC"),
    ("Leviathan", "BD BE BF"), ("Dreadnought", "C0 C1-CB"), ("Mysidia Cave", "CC 29 CD-D6"),
    ("Snow Cave", "D7 D8-DF"), ("Jade Passage", "E0 E1-EC"), ("Pandaemonium", "ED EE-FA"),
    ("Castle hall (ending)", "FF"),
)
_ROOMS = {0x00: "Altair: the room the party wakes in", 0x01: "Altair: rebel hideout",
          0x02: "Altair: king's room", 0x03: "Altair: Hilda's room", 0x04: "Altair: throne room",
          0x49: "Fynn Castle: throne room", 0x2A: "Mysidia: statue cave"}


def _map_names():
    names = {}
    for name, spans in _AREAS:
        first = True
        for span in spans.split():
            low, _, high = span.partition("-")
            for m in range(int(low, 16), int(high or low, 16) + 1):
                names[m] = name if first else f"{name} {m:02X}"
                first = False
    names.update(_ROOMS)
    return names


MAP_NAMES = _map_names()


# ---- previews -------------------------------------------------------------------------------

def _paste(canvas, picture, x, y, fade=False):
    """Draw an RGBA picture on a canvas where it is not see-through (fade: half strength)."""
    h = min(picture.shape[0], canvas.shape[0] - y)
    w = min(picture.shape[1], canvas.shape[1] - x)
    y0, x0 = max(0, -y), max(0, -x)
    if h <= y0 or w <= x0:
        return
    part = picture[y0:h, x0:w]
    target = canvas[y + y0:y + h, x + x0:x + w]
    mask = part[..., 3] > 0
    if fade:
        target[mask] = (target[mask].astype(int) + part[mask]) // 2
        target[mask, 3] = 255
    else:
        target[mask] = part[mask]


def _big(picture, scale):
    return np.repeat(np.repeat(picture, scale, axis=0), scale, axis=1)


def _label(canvas, notes):
    """Write small text on a canvas: notes is [(x, y, text)]."""
    from PIL import Image, ImageDraw
    image = Image.fromarray(canvas)
    draw = ImageDraw.Draw(image)
    for x, y, text in notes:
        draw.text((x, y), text, fill=(255, 255, 255, 255))
    return np.array(image)


def render_map(game, map_id, objects=True):
    """The whole map as RGBA at 1:1, with its objects (down0) where they start: 3 pixels above
    their cell as the game draws them; those not there in a new game are drawn faded."""
    entry = game.maps[map_id]
    picture = game.tiles(entry.look)[entry.tiles & 0x7F]
    h, w = entry.tiles.shape
    picture = picture.transpose(0, 2, 1, 3, 4).reshape(h * 16, w * 16, 4).copy()
    if objects:
        for o in game.objects(map_id):
            frame = game.object_frames(o.graphic, o.palette)["down0"]
            _paste(picture, frame, o.x * 16, o.y * 16 - 3, fade=not o.extra["shown"])
    return picture


def _canvas(width, height, colour=(24, 24, 40)):
    canvas = np.empty((height, width, 4), np.uint8)
    canvas[:] = colour + (255,)
    return canvas


def preview(out=None):
    out = Path(out) if out else nc.ROOT / "build" / "nes" / "ff2"
    game = Game()
    nc.save_png(out / "world.png", render_map(game, WORLD))
    for m in range(256):
        nc.save_png(out / "maps" / f"map_{m:02X}.png", render_map(game, m))

    # Every object graphic, its 8 frames in FRAME_KEYS order, in Altair's colours.
    canvas = _canvas(8 * 36 + 60, 47 * 36 + 16)
    notes = [(60 + i * 36, 2, key) for i, key in enumerate(FRAME_KEYS)]
    for graphic in range(47):
        frames = game.object_frames(graphic)
        notes.append((2, 26 + graphic * 36, f"{graphic:02X}"))
        for i, key in enumerate(FRAME_KEYS):
            _paste(canvas, _big(frames[key], 2), 60 + i * 36, 16 + graphic * 36)
    nc.save_png(out / "objects.png", _label(canvas, notes))

    # The party: map frames, then the battle poses.
    poses = list(Game._POSES)
    canvas = _canvas(70 + 8 * 36 + 20 + len(poses) * 56 + 8 * 20, 9 * 60 + 16)
    notes = [(70 + i * 36, 2, key) for i, key in enumerate(FRAME_KEYS)]
    notes += [(70 + 8 * 36 + 20 + i * 56, 2, key[:8]) for i, key in enumerate(poses)]
    notes += [(70 + 8 * 36 + 20 + len(poses) * 56, 2, "mini"),
              (70 + 8 * 36 + 20 + len(poses) * 56 + 80, 2, "toad")]
    for who, name in enumerate(Game.PLAYERS):
        y = 16 + who * 60
        notes.append((2, y + 16, name))
        for i, frame in enumerate(game.player_frames(who).values()):
            _paste(canvas, _big(frame, 2), 70 + i * 36, y + 8)
        battle = game.party_battle(who)
        for i, key in enumerate(poses):
            _paste(canvas, _big(battle[key], 2), 70 + 8 * 36 + 20 + i * 56, y + 4)
        for i in range(8):
            key = f"mini{i}" if i < 4 else f"toad{i - 4}"
            _paste(canvas, _big(battle[key], 2), 70 + 8 * 36 + 20 + len(poses) * 56 + i * 20, y + 20)
    nc.save_png(out / "players.png", _label(canvas, notes))

    vehicles = game.vehicles()
    canvas = _canvas(80 + 8 * 36, len(vehicles) * 36 + 16)
    notes = [(80 + i * 36, 2, key) for i, key in enumerate(FRAME_KEYS)]
    for row, (name, frames) in enumerate(vehicles.items()):
        notes.append((2, 26 + row * 36, name))
        for i, key in enumerate(FRAME_KEYS):
            _paste(canvas, _big(frames[key], 2), 80 + i * 36, 16 + row * 36)
    nc.save_png(out / "vehicles.png", _label(canvas, notes))

    portraits = game.portraits()
    canvas = _canvas(len(portraits) * 60, 86, (0, 0, 0))
    notes = []
    for i, (name, face) in enumerate(portraits.items()):
        notes.append((i * 60 + 2, 2, name))
        _paste(canvas, _big(face, 2), i * 60 + 4, 18)
    nc.save_png(out / "portraits.png", _label(canvas, notes))

    enemies = game.enemies()
    canvas = _canvas(12 * 150, 11 * 112, (0, 0, 0))
    notes = []
    for number, enemy in enemies.items():
        x, y = number % 12 * 150, number // 12 * 112
        notes.append((x + 2, y + 1, f"{number:02X} {enemy.name}"))
        if enemy.image is not None:
            _paste(canvas, enemy.image, x + 2, y + 14)
    nc.save_png(out / "enemies.png", _label(canvas, notes))

    backdrops = game.backdrops()
    users = {}
    for m in range(256):
        users.setdefault(game.backdrop_of(m), []).append(f"{m:02X}")
    world = {}
    for tile in range(128):
        world.setdefault(game.backdrop_of(WORLD, tile), []).append(f"{tile:02X}")
    canvas = _canvas(256 + 8 + 700, 16 * 44, (0, 0, 0))
    notes = []
    for number, strip in backdrops.items():
        _paste(canvas, strip, 0, number * 44 + 6)
        notes.append((264, number * 44 + 2, f"{number}: {len(users.get(number, []))} maps "
                      + " ".join(users.get(number, [])[:24])))
        notes.append((264, number * 44 + 18, "world tiles " + " ".join(world.get(number, []))))
    nc.save_png(out / "backdrops.png", _label(canvas, notes))
    return out


if __name__ == "__main__":
    import sys
    if "--preview" in sys.argv:
        print(preview())
    else:
        print(__doc__)
