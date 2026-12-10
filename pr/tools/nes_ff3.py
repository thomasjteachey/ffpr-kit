"""Reader for the NES (Famicom) ROM of Final Fantasy III: maps, map tiles, objects, the party's map and
battle sprites, vehicles, enemies and battle backdrops, as pictures the way the console shows them.

The formats follow everything8215's disassembly of the Japanese game (github.com/everything8215/ff3:
ff3j.asm and rom-map.txt). The English translation in build/nes/roms/ff3.nes keeps every table read here
where the Japanese game has it (checked by rendering); only the text and font differ, and the text is read
through the translation's own letter-pair tables.

Addresses below are written as the disassembly writes them, bank/address ("3A/9267"), with banks of 8K;
`_at(bank, address)` turns one into an offset into the PRG data.

    python tools/nes_ff3.py --preview      writes pictures of everything into build/nes/ff3/
"""

import re
from collections import Counter, namedtuple
from functools import lru_cache

import numpy as np

from nes_common import ROOT, chars, load_prg, rgba, save_png

Map = namedtuple("Map", "id name kind tiles look")    # tiles: (h, w) uint8 of 16x16-tile numbers; kind "world" | "field"
Obj = namedtuple("Obj", "x y graphic palette extra")  # palette: (top, bottom) general-palette numbers; extra: dict
Enemy = namedtuple("Enemy", "name image palette")     # palette: ((number, (4 NES colours)), (number, (4 NES colours)))

WORLD = 0x8000                       # world maps are ids WORLD + the game's world number
WORLDS = {0: "Floating Continent", 2: "Surface World (flooded)", 3: "Surface World", 4: "Underwater"}
FACINGS = ("down", "up", "left", "right")            # the order of the 2-bit facing in an object's data
KEYS = tuple(f"{facing}{frame}" for facing in FACINGS for frame in (0, 1))
JOBS = 22                            # Onion Kid ... Ninja; map graphics 22 = toad, 23 = mini
TOAD, MINI = "toad", "mini"
BLACK = 0x0F

# Battle poses: frame numbers of the table at 32/972E (see `party_battle`).
POSES = {"stand": 2, "step": 1, "crouch": 3, "hit": 4, "cheer": 5, "attack0": 6, "attack1": 7, "cast": 8,
         "victory": 8, "dead": 9}
SMALL_POSES = {"stand": 0x0B, "step": 0x0A, "crouch": 0x0C, "alt": 0x0D, "cast": 0x0E, "hit": 0x0F, "dead": 0x10}

# Monster picture sizes in 8x8 characters by size class (2F/A4B4, 2F/A4CC): address of the first picture,
# characters across and down. Classes 6 and 7 are bosses: an 18x12 character map of their own.
MONSTER_SIZES = {0: ((0x20, 0x8000), 4, 4), 1: ((0x20, 0x9000), 4, 6), 2: ((0x22, 0x8000), 6, 6),
                 3: ((0x24, 0x8000), 6, 6), 4: ((0x26, 0x8000), 6, 12), 5: ((0x26, 0x9200), 12, 6)}
# Where each size class keeps its palette bits (2F/A8D8) and how many bytes one monster has there.
MONSTER_BITS = {0: (0x8F20, 1, 0), 1: (0x8F20, 1, 0x10), 2: (0x8F48, 2, 0), 3: (0x8F48, 2, 0x18),
                4: (0x8FA8, 3, 0), 5: (0x8FB4, 3, 0)}


def _at(bank, address):
    """Offset into the PRG data of an address in an 8K bank (either slot: $8000 or $A000)."""
    return bank * 0x2000 + (address & 0x1FFF)


def _unpack(data, offset, size):
    """A run-length packed tile map: a byte with the top bit set is a tile followed by its count."""
    out = np.zeros(size, np.uint8)
    at = 0
    while at < size:
        value = data[offset]
        offset += 1
        if value & 0x80:
            count = data[offset] or 256
            offset += 1
            out[at:at + count] = value & 0x7F
            at += count
        else:
            out[at] = value
            at += 1
    return out


def _cut_out(indices, palette):
    """A picture drawn on the black battle screen: colour 0 is see-through where it reaches the edge
    and stays black where the picture encloses it."""
    indices = np.asarray(indices)
    h, w = indices.shape
    outside = np.zeros((h + 2, w + 2), bool)
    empty = np.zeros((h + 2, w + 2), bool)
    empty[1:-1, 1:-1] = indices == 0
    empty[0, :] = empty[-1, :] = empty[:, 0] = empty[:, -1] = True
    outside[0, :] = outside[-1, :] = outside[:, 0] = outside[:, -1] = True
    while True:
        grown = outside.copy()
        grown[1:, :] |= outside[:-1, :]
        grown[:-1, :] |= outside[1:, :]
        grown[:, 1:] |= outside[:, :-1]
        grown[:, :-1] |= outside[:, 1:]
        grown &= empty
        if (grown == outside).all():
            break
        outside = grown
    out = rgba(indices, palette)
    out[outside[1:-1, 1:-1]] = 0
    return out


class Game:
    def __init__(self, prg=None):
        self.prg = bytes(prg if prg is not None else load_prg(3))
        self._pairs = (self.prg[_at(0x3F, 0xF4E1):][:52], self.prg[_at(0x3F, 0xF515):][:52])
        self.maps = {}
        self.fill = {}                # field map id -> the tile shown outside its 32x32 cells
        self.parent = {}              # field map id -> the map its entrance is on (a world or a field map)
        self.home = {}                # field map id -> the world map id it is reached from
        self.room = {}                # field map id -> its tile map's number: map ids that share one are
                                      # the same room entered at another cell (or with other colours)
        self._props = {}              # field map id -> its 16 property bytes
        self._load_maps()
        self._name_maps()

    # ---------------------------------------------------------------- bytes

    def _u8(self, offset, count):
        return np.frombuffer(self.prg, np.uint8, count, offset)

    def _word(self, offset):
        return self.prg[offset] | self.prg[offset + 1] << 8

    def _general(self, number):
        """Colours 1-3 of a "general use" palette (00/9100: three tables of 256): map tiles, objects and
        battle backdrops all pick theirs from here."""
        return [self.prg[0x1100 + number], self.prg[0x1200 + number], self.prg[0x1300 + number]]

    # ----------------------------------------------------------------- text

    def text(self, number):
        """String `number` of the ROM's text table (18/8000) as plain text; control codes dropped.

        The translation writes common letter pairs as one byte ($28-$5B, through the tables the Japanese
        game used for voiced kana at 3F/F4E1 and 3F/F515) and has squeezed tiles for narrow letters."""
        at = 0x30000 + self._word(0x30000 + 2 * number)
        out = []
        while self.prg[at]:
            code = self.prg[at]
            at += 1
            if code == 1:
                out.append("\n")
            elif code < 0x10:
                continue
            elif code < 0x28:
                at += 1               # codes $10-$27 take one byte
            elif code < 0x5C:
                out.append(self._letter(self._pairs[0][code - 0x28]) + self._letter(self._pairs[1][code - 0x28]))
            else:
                out.append(self._letter(code))
        return "".join(out)

    _LETTERS = {0x76: "I'", 0x7A: "'d", 0x7B: "'l", 0x7C: "'r", 0x7D: "'s", 0x7E: "'t", 0x7F: "'v",
                0xBE: "'", 0xBF: "'", 0xC0: ",", 0xC1: ".", 0xC2: "-", 0xC3: "~", 0xC4: "!", 0xC5: "?",
                0xC6: "%", 0xC7: "/", 0xC8: ":", 0xC9: "...", 0xCA: '"', 0xCB: '"', 0xCD: "il", 0xCE: "li",
                0xCF: "ll", 0xD0: "i", 0xD1: "li", 0xD2: "ll", 0xD3: "l", 0xD4: "il", 0xD5: "i", 0xD6: "te",
                0xD7: "l", 0xD8: "ac", 0xD9: "k", 0xDA: "o", 0xDB: "m", 0xDC: "an", 0xDD: "c", 0xDE: "e",
                0xDF: "r", 0xFF: " "}

    def _letter(self, code):
        if 0x80 <= code < 0x8A:
            return chr(48 + code - 0x80)
        if 0x8A <= code < 0xA4:
            return chr(65 + code - 0x8A)
        if 0xA4 <= code < 0xBE:
            return chr(97 + code - 0xA4)
        return self._LETTERS.get(code, "")          # the rest are item icons and window pieces

    def name(self, number):
        return " ".join(self.text(number).split())

    def job_name(self, job):
        if job in (TOAD, MINI):
            return job.capitalize()
        return self.name(0x1E2 + job)

    # ----------------------------------------------------------------- maps

    def _load_maps(self):
        prg = self.prg
        for world, name in WORLDS.items():
            table = _at(6, 0x9000) + (0, 0, 0x200, 0x400, 0x600)[world]     # 3E/CC42
            rows = np.zeros((256, 256), np.uint8)
            for row in range(256):
                rows[row] = _unpack(prg, _at(6, 0x9000) + self._word(table + 2 * row), 256)
            self.maps[WORLD + world] = Map(WORLD + world, name, "world", rows, (1, world >> 1))
        for number in range(0x200):
            props = bytes(prg[0x4000 + number * 16:][:16])                  # 02/A000: 16 bytes a map
            pointer = self._word(_at(0x11, 0x8000) + 2 * prg[0xA00 + number])
            try:
                cells = _unpack(prg, _at(0x11, 0x8000) + pointer, 1024).reshape(32, 32)
            except (IndexError, ValueError):
                continue
            look = (0, props[0] >> 5, prg[0xC00 + number], props[5], props[6], props[7])
            self._props[number] = props
            self.room[number] = prg[0xA00 + number]
            self.fill[number] = props[3] & 0x7F
            self.maps[number] = Map(number, "", "field", cells, look)

    def _name_maps(self):
        """Names: a map's own title (string $100 + property byte 2) where it has one, else the name of
        the map its entrance is on, numbered; a floor title ("B2F") is added to the place's name.
        Parents come from walking the entrances from the world maps down (`parent`, `home`): entrance
        tiles first, then the map changes in event scripts. Maps nothing leads to stay "Map xxx"."""
        order = []

        def reach(dest, parent):
            if dest not in self._props or dest in self.parent:
                return False
            self.parent[dest] = parent
            self.home[dest] = parent if parent >= WORLD else self.home[parent]
            order.append(dest)
            return True

        for world in (0, 3, 2, 4):
            for x, y, dest, _, _ in self._world_entrances(world):
                reach(dest, WORLD + world)
        done = 0
        while True:
            while done < len(order):               # doors and stairs first: they give the nearest parent
                for x, y, dest in self._doors(order[done]):
                    reach(dest, order[done])
                done += 1
            found = False                          # then what events lead to from the maps reached so far
            for world in (0, 3, 2, 4):
                for x, y, dest in self._world_events(world):
                    found |= reach(dest, WORLD + world)
            for number in list(order):
                for x, y, dest in self._event_doors(number):
                    found |= reach(dest, number)
            if not found:
                break
        place, names = {}, {}
        every = order + [n for n in self._props if n not in self.parent]
        for number in every:
            title = self._props[number][2]
            own = self.name(0x100 + title) if title != 0xFF else ""
            floor = own if re.fullmatch(r"B?\d+F", own) else ""
            place[number] = (own if not floor else "") or place.get(self.parent.get(number), "")
            names[number] = " ".join(filter(None, (place[number] or f"Map {number:03X}", floor)))
        seen = Counter()
        for number in every:
            seen[names[number]] += 1
            name = names[number] if seen[names[number]] == 1 else f"{names[number]} #{seen[names[number]]}"
            self.maps[number] = self.maps[number]._replace(name=name)

    def _start(self, number):
        """Where the party stands after entering a field map: every map has one such cell."""
        props = self._props[number]
        return props[0] & 0x1F, props[1] & 0x1F

    def _world_entrances(self, world):
        """(x, y, map, map x, map y) of a world's cells that lead into a field map: tiles whose first
        property byte has bit 7 without bit 6 and whose second is under $80 (3E/C1B0). The second byte
        picks the map from 00/8800 (floating continent) or 00/8840 (the other worlds: maps $100 up)."""
        cells = self.maps[WORLD + world].tiles
        props = self.props((1, world >> 1))
        out = []
        for tile in np.unique(cells):
            first, second = map(int, props[tile])
            if first & 0xC0 != 0x80 or second & 0x80:
                continue
            dest = self.prg[0x840 + second] + 0x100 if world else self.prg[0x800 + second]
            if dest not in self._props:
                continue
            for y, x in zip(*np.nonzero(cells == tile)):
                out.append((int(x), int(y), dest) + self._start(dest))
        return sorted(out, key=lambda e: (e[1], e[0]))

    def _doors(self, number):
        """(x, y, map) of a field map's entrance tiles. Tiles $70-$77 are entrances; the game numbers them
        in reading order as it loads the map (3A/9197) and the n-th leads to the n-th byte of the map's
        entrance list (property bytes 12-13, in bank 10)."""
        props = self._props[number]
        table = _at(0x10, props[12] | props[13] << 8)
        cells = self.maps[number].tiles
        out = []
        ys, xs = np.nonzero((cells >= 0x70) & (cells <= 0x77))
        for count, (y, x) in enumerate(zip(ys, xs)):
            if count >= 16:
                break
            dest = self.prg[table + count] | (number & 0x100)
            out.append((int(x), int(y), dest))
        return out

    def _script_events(self, at):
        """The event numbers a trigger script can start (3C/9319): runs of switch conditions, each
        ended by $FF and an event number; the run with no conditions is the last."""
        out = []
        end = at + 0x40
        while at < end:
            plain = self.prg[at] == 0xFF
            while self.prg[at] != 0xFF and at < end:
                at += 1
            out.append(self.prg[at + 1])
            at += 2
            if plain:
                break
        return [event for event in out if event]

    def _event_maps(self, script, entrances, half, mask=15):
        """The maps the events of a trigger script send the party to: event command $FA goes to the map
        in its second byte, $FB to an entry of the entrance list at `entrances`: the field map's own
        16, or on a world map the world's table of entrances (3B/B75E, 3B/B76C, 3F/E2AF, 3E/C1C8)."""
        out = []
        for event in self._script_events(script):
            at = _at(0x2C, 0x8000) + self._word(_at(0x2C, 0x8600) + event * 2) - 0x8000
            for _ in range(1024):
                command = self.prg[at]
                if command == 0xFF:
                    break
                if command == 0xFA:
                    out.append(self.prg[at + 1] | half)
                elif command == 0xFB:
                    out.append(self.prg[entrances + (self.prg[at + 1] & mask)] | half)
                at += 2 if 0xE4 <= command <= 0xFC or command == 0xFE else 1     # 3E/D257
        return list(dict.fromkeys(out))

    def _trigger_script(self, table, number):
        return _at(0x2C, 0x8000) + self._word(_at(0x2C, table) + number * 2) - 0x8000

    def _event_doors(self, number):
        """(x, y, map) of the map changes in a field map's events: its trigger tiles ($60-$63, numbered
        in reading order into the map's trigger list, property byte 15 and 10/8200; their scripts from
        2C/8880) and its objects' scripts (2C/8200, 2C/8400 for maps $100 up; x, y is the object).
        Whether an event runs depends on story switches: these are all the places it can lead."""
        props = self._props[number]
        half = number & 0x100
        entrances = _at(0x10, props[12] | props[13] << 8)
        triggers = _at(0x10, self._word(_at(0x10, 0x8300 if props[15] & 0x80 else 0x8200) + (props[15] & 0x7F) * 2))
        cells = self.maps[number].tiles
        out = []
        for count, (y, x) in enumerate(zip(*np.nonzero((cells >= 0x60) & (cells <= 0x63)))):
            script = self._trigger_script(0x8880, self.prg[triggers + (count & 15)] & 0x7F)
            out += [(int(x), int(y), dest) for dest in self._event_maps(script, entrances, half)]
        for obj in self.objects(number):
            if obj.extra["id"] & 0xFF < 0xE0:           # $E0 up are inns and shops
                script = self._trigger_script(0x8400 if half else 0x8200, obj.extra["id"] & 0xFF)
                out += [(obj.x, obj.y, dest) for dest in self._event_maps(script, entrances, half)]
        return out

    def _world_events(self, world):
        """(x, y, map) of a world's event tiles that send the party into a field map (3E/C6DF: first
        property byte bit 7, second byte bit 7 and the trigger script's number): Tozas and the other
        places that want the party small, Bahamut's nest, story scenes."""
        cells = self.maps[WORLD + world].tiles
        props = self.props((1, world >> 1))
        out = []
        for tile in np.unique(cells):
            first, second = map(int, props[tile])
            if first & 0x80 and second & 0x80:
                dests = self._event_maps(self._trigger_script(0x8880, second & 0x7F), 0x840 if world else 0x800,
                                         0x100 if world else 0, 0x3F)
                for y, x in zip(*np.nonzero(cells == tile)):
                    out += [(int(x), int(y), dest) for dest in dests]
        return out

    def exits(self, map_id):
        """(x, y, destination map, destination x, destination y).

        World maps: their entrances into field maps. Field maps: doors and stairs (tiles $70-$77), the
        map changes its events can make (trigger tiles and objects: see `_event_doors`), the
        tiles that leave to the world map (the cell comes from the map's exit number, 00/8880 and
        00/88C0) and the tiles that go back to the map the party came from: for those the destination is
        the door on the parent map when the map has one parent, else None, None, None."""
        if map_id >= WORLD:
            return list(dict.fromkeys(self._world_entrances(map_id - WORLD) + [
                (x, y, dest) + self._start(dest) for x, y, dest in self._world_events(map_id - WORLD)
                if dest in self._props]))
        props = self._props[map_id]
        out = []
        for x, y, dest in self._doors(map_id) + self._event_doors(map_id):
            out.append((x, y, dest) + (self._start(dest) if dest in self._props else (None, None)))
        tile_props = self.props(self.maps[map_id].look)
        cells = self.maps[map_id].tiles
        home = self.home.get(map_id, WORLD + (3 if map_id >= 0x100 else 0))
        parent = self.parent.get(map_id)
        back = (None, None, None)
        if parent is not None and parent < WORLD:
            back = next(((parent, x, y) for x, y, dest in self._doors(parent) + self._event_doors(parent)
                         if dest == map_id), back)
        elif parent is not None:
            back = next(((parent, x, y) for x, y, dest, _, _ in self.exits(parent) if dest == map_id), back)
        for tile in np.unique(cells):
            first, second = map(int, tile_props[tile])
            if not first & 0x80 or second >> 4 > 1 or 0x70 <= tile <= 0x77:
                continue
            for y, x in zip(*np.nonzero(cells == tile)):
                if second >> 4 == 1:
                    out.append((int(x), int(y), home, self.prg[0x880 + (props[11] & 0x3F)],
                                self.prg[0x8C0 + (props[11] & 0x3F)]))
                else:
                    out.append((int(x), int(y)) + back)
        return list(dict.fromkeys(out))

    # ---------------------------------------------------------------- tiles

    @lru_cache(None)
    def _tile_parts(self, look):
        """For a look: the 256 characters, the four character numbers of each of the 128 tiles
        (top left, top right, bottom left, bottom right), each tile's palette number and the 16 colours."""
        prg = self.prg
        if look[0] == 1:
            world = look[1]
            # 3E/DDC6: 128 characters every world shares, then 128 of the world's own.
            pixels = np.concatenate([chars(prg, _at(0xA, 0x8C00), 128),
                                     chars(prg, _at(0xA, 0x9400) + world * 0x800, 128)])
            # 3A/8F43: tiles 0-63 from the shared tables, 64-127 from the world's.
            quads = np.stack([np.concatenate([self._u8(q * 0x40, 0x40),
                                              self._u8(0x100 + world * 0x100 + q * 0x40, 0x40)])
                              for q in range(4)], 1)
            attributes = np.concatenate([self._u8(0x400, 0x40), self._u8(0x440 + world * 0x40, 0x40)])
            palette = np.array(self._u8(0x1640 + world * 16, 16))             # 3A/9091
            palette[[4, 8, 12]] = palette[0]
        else:
            _, tileset, subset, *colours = look
            # 3E/DE5A: eight runs of characters make up $00-$6F; the window and font follow from $70.
            runs = []
            for run, count in enumerate((0x1A, 8, 8, 0xE, 8, 0x10, 0x10, 0x10)):
                pointer = self._word(0xE00 + subset * 16 + run * 2)
                runs.append(chars(prg, _at(3 + (pointer >> 13), pointer), count))
            pixels = np.concatenate(runs + [chars(prg, _at(0xD, 0x9700), 144)])
            quads = np.stack([self._u8(_at(1, 0xA380) + tileset * 0x200 + q * 0x80, 0x80) for q in range(4)], 1)
            attributes = self._u8(_at(1, 0xB180) + tileset * 0x80, 0x80)
            palette = np.full(16, BLACK, np.uint8)                            # 3A/910B
            for slot, number in enumerate(colours):
                palette[slot * 4 + 1:slot * 4 + 4] = self._general(number)
            palette[13:16] = (0x00, 0x02, 0x30)                               # the window's palette
        return pixels, quads, attributes & 3, palette

    @lru_cache(None)
    def _tile_indices(self, look):
        pixels, quads, _, _ = self._tile_parts(look)
        out = np.zeros((128, 16, 16), np.uint8)
        out[:, :8, :8] = pixels[quads[:, 0]]
        out[:, :8, 8:] = pixels[quads[:, 1]]
        out[:, 8:, :8] = pixels[quads[:, 2]]
        out[:, 8:, 8:] = pixels[quads[:, 3]]
        return out

    @lru_cache(None)
    def tiles(self, look):
        """(128, 16, 16, 4) RGBA: every 16x16 tile of the look."""
        _, _, attributes, palette = self._tile_parts(look)
        return rgba(self._tile_indices(look) + attributes[:, None, None] * 4, palette)

    @lru_cache(None)
    def props(self, look):
        """(128, 2) uint8: the two property bytes of each tile.

        Field (01/B500): byte 0 bit 7 = byte 1 says what stepping here does, bit 6 = random battles,
        bits 5/4 = the lower/upper half of a sprite here goes behind the tile, bit 3 = damage floor,
        bits 0-2 = 0 stairs, 1/2 passable on that level only, 3 wall, 4+ bridge. Byte 1 (high nibble):
        0 back to the previous map, 1 out to the world map, 4 entrance, 5 door, 6 locked door, C-E
        treasure (solid), F event.
        World (00/8500): byte 0 bit 0 = no walking, bit 1 = no canoe (both = no chocobo), bit 2 = no ship,
        bit 4 = no airship landing, bit 5 = legs hidden (forest), bit 6 = battles (byte 1 = backdrop),
        bit 7 = entrance (byte 1 = entrance number) or event (byte 1 bit 7)."""
        if look[0] == 1:
            return self._u8(0x500 + look[1] * 0x100, 0x100).reshape(128, 2).copy()
        return self._u8(_at(1, 0xB500) + look[1] * 0x100, 0x100).reshape(128, 2).copy()

    @lru_cache(None)
    def walkable(self, look):
        """(128,) bool: can the party stand on the tile, on foot (3F/E396, 3E/C65D). Locked doors count
        as walkable; treasure chests do not."""
        first, second = self.props(look).T
        if look[0] == 1:
            return first & 1 == 0
        out = first & 7 != 3
        trigger = first & 0x80 != 0
        kind = second >> 4
        out[trigger & np.isin(kind, (0, 1, 4, 5, 6))] = True
        out[trigger & np.isin(kind, (0xC, 0xD, 0xE))] = False
        return out

    @lru_cache(None)
    def over(self, look):
        """(128, 16, 16) bool: the tile's pixels drawn in front of a sprite standing on it.

        The NES does this with the sprites' "behind the background" bit: the tile's property bits 5 and
        4 put the lower and the upper 8x16 half of the sprite behind every pixel of the tile that is not
        colour 0 (3E/D9A7). A sprite stands 3 pixels above its cell, so its lower half covers the tile's
        rows 5-12 and its upper half rows 0-4; the mask is cut the same way. Bridges (field byte 0
        bits 0-2 >= 4) cover the whole sprite, but only while the party walks under them."""
        first = self.props(look)[:, 0]
        solid = self._tile_indices(look) != 0
        out = np.zeros((128, 16, 16), bool)
        lower = first & 0x20 != 0
        upper = (first & 0x10 != 0) if look[0] == 0 else np.zeros(128, bool)
        if look[0] == 0:
            bridge = first & 4 != 0
            lower, upper = lower | bridge, upper | bridge
        out[lower, 5:] = solid[lower, 5:]
        out[upper, :5] = solid[upper, :5]
        return out

    @lru_cache(None)
    def animated(self, look, flags=3):
        """(128,) bool: tiles the game animates by rewriting their characters (3A/858F): characters
        $22-$25 flow sideways (sea, rivers), $26-$27 downwards (waterfalls); underwater it is characters
        $80, $81, $90 and $91. A field map only animates if its property byte 1 says so (bit 7 sideways,
        bit 6 downwards): pass `Game.animates(map_id)` as `flags`, bit 0 sideways and bit 1 downwards."""
        quads = self._tile_parts(look)[1]
        if look == (1, 2):
            moving = [0x80, 0x81, 0x90, 0x91]
        else:
            moving = [c for c in range(0x22, 0x26) if flags & 1] + [c for c in (0x26, 0x27) if flags & 2]
        return np.isin(quads, moving).any(1)

    def animates(self, map_id):
        if map_id >= WORLD:
            return 3
        return self._props[map_id][1] >> 7 | (self._props[map_id][1] >> 5 & 2)

    def picture(self, map_id):
        """The whole map as RGBA."""
        cells = self.maps[map_id].tiles
        h, w = cells.shape
        return self.tiles(self.maps[map_id].look)[cells].transpose(0, 2, 1, 3, 4).reshape(h * 16, w * 16, 4)

    # -------------------------------------------------------------- objects

    def objects(self, map_id):
        """The map's objects at their starting cells (3B/B2FD): four bytes each, ended by 0, from the
        list the map's property byte 4 picks in bank 2C.

        extra: id (the object's number: its script and its on/off switch), facing, move (the high nibble
        of byte 3: 0 walks about, others stand or animate in place), shown (the switch's state in a new
        game, 00/9600: objects that are off are not on the map until an event turns them on)."""
        if map_id >= WORLD:
            return []
        props = self._props[map_id]
        at = _at(0x2C, self._word(_at(0x2C, 0x8000) + 2 * props[4]))
        upper = map_id >= 0x100
        out = []
        while self.prg[at] and len(out) < 12:
            number, x, y, flags = self.prg[at:at + 4]
            at += 4
            graphic = self.prg[0x1400 + upper * 0x100 + number]
            pair = (props[8], props[9])
            palette = (pair[flags >> 3 & 1], pair[flags >> 2 & 1])
            switch = self.prg[0x1600 + upper * 0x20 + (number >> 3)] >> (number & 7) & 1
            out.append(Obj(x, y, graphic, palette, {"id": number + upper * 0x100, "facing": FACINGS[flags & 3],
                                                    "move": flags >> 4, "shown": bool(switch)}))
        return out

    @lru_cache(None)
    def _object_chars(self, graphic):
        """An object's 16 characters as the game loads them (3E/DF41): 16 of its own, or 8 loaded twice
        (things with two pictures), or 4 loaded four times (things with one)."""
        if graphic < 0x40:
            return chars(self.prg, _at(0xE, 0x8000) + graphic * 0x100, 16)
        if graphic < 0x58:
            return np.tile(chars(self.prg, _at(0xA, 0x8000) + (graphic - 0x40) * 0x80, 8), (2, 1, 1))
        return np.tile(chars(self.prg, _at(0xD, 0x8800) + (graphic - 0x58) * 0x40, 4), (4, 1, 1))

    def _sprite_frames(self, pixels, table, palettes, order=("right", "left", "up", "down")):
        """Frames from one of the game's 64-byte sprite tables: four facings of two frames, each frame
        four 8x8 sprites (top left, bottom left, top right, bottom right) as character, attributes."""
        out = {}
        for facing, name in enumerate(order):
            for frame in range(2):
                picture = np.zeros((16, 16, 4), np.uint8)
                for part, (y, x) in enumerate(((0, 0), (8, 0), (0, 8), (8, 8))):
                    number, attributes = self.prg[table + facing * 16 + frame * 8 + part * 2:][:2]
                    piece = pixels[number]
                    if attributes & 0x40:
                        piece = piece[:, ::-1]
                    picture[y:y + 8, x:x + 8] = rgba(piece, palettes[attributes & 3], 0)
                out[f"{name}{frame}"] = picture
        return out

    @lru_cache(None)
    def _usual_palette(self, graphic):
        """The palette an object graphic is most often shown with across all maps."""
        if not hasattr(self, "_palette_use"):
            use = {}
            for number in self._props:
                for obj in self.objects(number):
                    use.setdefault(obj.graphic, Counter())[obj.palette] += 1
            self._palette_use = use
        if graphic in self._palette_use:
            return self._palette_use[graphic].most_common(1)[0][0]
        return self._usual_palette(0x30) if graphic != 0x30 and 0x30 in self._palette_use else (0x78, 0x78)

    def object_frames(self, graphic, palette=None):
        """An object graphic's eight frames, RGBA 16x16.

        palette: (top, bottom) general-palette numbers as in Obj.palette (a map lends its objects two
        palettes, property bytes 8 and 9, and each object picks one for its top and one for its bottom
        half); None = the pair the graphic is most often shown with.
        Graphics $40 up do not face: the game stores two pictures ($40-$57) or one ($58 up) and shows
        them through the "left" frames, so every facing here is filled with those."""
        top, bottom = palette if palette is not None else self._usual_palette(graphic)
        palettes = {2: [BLACK] + self._general(top), 3: [BLACK] + self._general(bottom)}
        # 3B/B45A: the table for "top half palette 2, bottom half palette 3".
        frames = self._sprite_frames(self._object_chars(graphic), _at(0x3B, 0xB45A), palettes,
                                     ("right", "left", "down", "up"))
        if graphic >= 0x40:
            frames = {key: frames["left" + key[-1]] for key in KEYS}
        return {key: frames[key] for key in KEYS}

    def object_graphics(self):
        """Every object graphic number some map uses (those are the ones known to be pictures)."""
        self._usual_palette(0)
        return sorted(self._palette_use)

    # ---------------------------------------------------------------- party

    def player_frames(self, job, slot=0, underwater=False):
        """The party leader's map sprite: job 0-21, or "toad" / "mini".

        slot: the Onion Kid is red, and the game recolours it for party members 2-4 (3A/9050); other
        jobs look the same for everyone. A mini character keeps its job's colours."""
        number = {TOAD: 0x16, MINI: 0x17}.get(job, job)
        colours = {TOAD: 0x16, MINI: 0}.get(job, job)
        if colours == 0 and slot:
            colours = 0x16 + slot
        base = self._u8(0x1670 + underwater * 16, 16)
        own = self.prg[0x1690 + colours * 4:][:4]
        palettes = {0: [BLACK, base[1], own[0], own[1]], 1: [BLACK, base[5], own[2], own[3]]}
        return self._sprite_frames(self._object_chars(number), _at(0x3E, 0xDC2A), palettes)

    def vehicles(self):
        """chocobo, canoe, ship (the Enterprise at sea), enterprise (flying), cid_airship, nautilus:
        16x16 frames with the usual keys; invincible: its larger frames by the same keys. The Invincible
        flaps between two pictures, the others' second frames are their bobbing / wing frames."""
        prg = self.prg
        palette = {3: self._u8(0x1670, 16)[12:16].copy()}
        palette[3][0] = BLACK
        # 3D/BDE0: 96 characters at sprite character $20; a vehicle is 24 of them (3E/D93C).
        sheet = chars(prg, _at(0xB, 0x8800), 96)
        out = {}
        for name, first in (("canoe", 0), ("chocobo", 0x18), ("ship", 0x30), ("enterprise", 0x48)):
            out[name] = self._sprite_frames(sheet[first:first + 24], _at(0x3E, 0xDCAA), palette)
        for name, address in (("cid_airship", 0x8E00), ("nautilus", 0x8F80)):
            out[name] = self._sprite_frames(chars(prg, _at(0xB, address), 24), _at(0x3E, 0xDCAA), palette)
        out = {name: {key: frames[key] for key in KEYS} for name, frames in out.items()}
        # The Invincible: lists of sprites (dy, character, attributes, dx; each offset from the one
        # before; $FF ends), pointers at 3C/83E0 by facing bit * 2 (+ $20 for the second picture).
        big = chars(prg, _at(0xB, 0x9A80), 64)
        frames = {}
        for facing, bit in (("right", 1), ("left", 2), ("down", 4), ("up", 8)):
            for frame in range(2):
                at = _at(0x3C, self._word(_at(0x3C, 0x83E0) + bit * 2 + frame * 0x20))
                parts = []
                x = y = 0
                while prg[at] != 0xFF:
                    dy, number, attributes, dx = prg[at:at + 4]
                    at += 4
                    y += dy - 256 if dy & 0x80 else dy
                    x += dx - 256 if dx & 0x80 else dx
                    parts.append((x, y, number, attributes))
                frames[f"{facing}{frame}"] = parts
        left = min(p[0] for parts in frames.values() for p in parts)
        top = min(p[1] for parts in frames.values() for p in parts)
        right = max(p[0] for parts in frames.values() for p in parts) + 8
        bottom = max(p[1] for parts in frames.values() for p in parts) + 8
        invincible = {}
        for key, parts in frames.items():
            picture = np.zeros((bottom - top, right - left, 4), np.uint8)
            for x, y, number, attributes in reversed(parts):
                piece = big[(number - 0xC0) & 0x3F]
                if attributes & 0x40:
                    piece = piece[:, ::-1]
                if attributes & 0x80:
                    piece = piece[::-1]
                piece = rgba(piece, palette[3], 0)
                area = picture[y - top:y - top + 8, x - left:x - left + 8]
                area[piece[..., 3] > 0] = piece[piece[..., 3] > 0]
            invincible[key] = picture
        out["invincible"] = {key: invincible[key] for key in KEYS}
        return out

    def battle_palette(self, number):
        """A battle palette (2E/8C00: three colours each, colour 0 always black)."""
        return (BLACK,) + tuple(self.prg[_at(0x2E, 0x8C00) + number * 3:][:3])

    def party_battle(self, job, slot=0):
        """Battle poses, RGBA: 16x24 for jobs ("dead" lies down: 24x16), 8x8 for toad and mini
        ("dead": 16x8).

        stand, step (the walking frame), crouch (weak or ailing), hit, cheer, attack0 (left arm
        forward), attack1 (the other swing), cast (arms up: also guarding and the victory dance, which
        swaps it with stand; "victory" is the same picture), dead.
        A job owns 42 characters in bank 28: 14 standing/walking/crouching, 16 for the swings and the
        raised arms, 6 being hit, 6 dead (2F/AA00, 2F/A15F); the frames come from 32/972E.
        Colours: one of three party palettes ($FC-$FE) by job (2E/9E4E); the four Onion Kids take them
        by party slot (2E/9E4A), so slot matters only for job 0."""
        prg = self.prg
        if job in (TOAD, MINI):
            pixels = chars(prg, _at(0x29, 0xBF80 if job == TOAD else 0xBF00), 8)
            palette = self.battle_palette(0xFC + prg[_at(0x2E, 0x9E4A) + slot])
            out = {}
            for name, frame in SMALL_POSES.items():
                numbers = prg[_at(0x32, 0x972E) + frame * 6:][:6]
                shown = [n for n in numbers if not n & 0x80]
                out[name] = rgba(np.concatenate([pixels[n] for n in shown], 1), palette, 0)
            return out
        pixels = chars(prg, _at(0x28, 0x8000) + job * 0x2A0, 42)
        colours = prg[_at(0x2E, 0x9E4A) + slot] if job == 0 else prg[_at(0x2E, 0x9E4E) + job]
        palette = self.battle_palette(0xFC + colours)
        out = {}
        for name, frame in POSES.items():
            numbers = prg[_at(0x32, 0x972E) + frame * 6:][:6]
            # Characters with bit 7 are in the shared space at $39: the 16 swing characters, or the 6
            # "being hit" characters when that is what the game loaded there; the rest are the job's
            # first 14, or its 6 "dead" ones.
            shared = 30 if frame == 4 else 14
            own = 36 if frame == 9 else 0
            pieces = [pixels[(n & 0x7F) - 0x39 + shared] if n & 0x80 else pixels[n + own] for n in numbers]
            if frame == 9:          # three across, two down
                indices = np.concatenate([np.concatenate(pieces[:3], 1), np.concatenate(pieces[3:], 1)])
            else:                   # two across, three down
                indices = np.concatenate([np.concatenate(pieces[row * 2:row * 2 + 2], 1) for row in range(3)])
            out[name] = rgba(indices, palette, 0)
        return out

    # -------------------------------------------------------------- enemies

    @lru_cache(None)
    def _formation_palettes(self):
        """monster -> the two palettes it is drawn with. A battle loads two monster palettes and each
        monster's picture says which of the two each 16x16 block uses, so a monster's colours come
        from the formations it appears in (2E/8400: palette, palette, four monsters); the pair it is
        most often given wins."""
        use = {}
        for formation in range(256):
            entry = self.prg[_at(0x2E, 0x8400) + formation * 6:][:6]
            for monster in entry[2:]:
                if monster != 0xFF:
                    use.setdefault(monster, Counter())[(entry[0], entry[1])] += 1
        pairs = {monster: counts.most_common(1)[0][0] for monster, counts in use.items()}
        # The few named monsters that no formation uses (Hobgoblin, Captain ...) borrow the colours of
        # the first monster with the same picture.
        picture = _at(0x2E, 0x8B00)
        for monster in range(max(pairs)):
            if monster not in pairs:
                same = [m for m in sorted(use) if self.prg[picture + m] == self.prg[picture + monster]]
                if same:
                    pairs[monster] = pairs[same[0]]
        return pairs

    def unused_enemies(self):
        """Monsters that appear in no formation: their colours in `enemies` are borrowed."""
        used = {m for f in range(256) for m in self.prg[_at(0x2E, 0x8400) + f * 6 + 2:][:4]}
        return sorted(set(self._formation_palettes()) - used)

    def _palette_bits(self, table, count, flip):
        """One bit for each 16x16 block of a monster, reading order, top bit first (2F/A6FB)."""
        data = self._u8(table, (count + 7) // 8 + 1)
        bits = np.unpackbits(data)[:count]
        return bits ^ 1 if flip else bits

    def enemy(self, monster):
        """One enemy, or None if the monster table has no picture for the number."""
        prg = self.prg
        if monster not in self._formation_palettes():
            return None
        graphics = prg[_at(0x2E, 0x8B00) + monster]
        size, number = graphics >> 5, graphics & 0x1F
        pair = self._formation_palettes()[monster]
        # 2F/A0E7: a bit by monster flips which of the two palettes its blocks mean.
        flip = (prg[_at(0x2E, 0x8F00) + (monster >> 3)] << ((monster & 7) + 1)) & 0x80 != 0
        if size >= 6:
            # Bosses: 144 characters from a pointer (2E/9068: bank bits 7-6, bit 5 = from the summons'
            # bank and mirrored, character offset in the rest) and an 18x12 map of them (2A/8000).
            pointer = self._word(_at(0x2E, 0x9068) + number * 2)
            bank = 0x0C if pointer & 0x2000 else 0x20 + (pointer >> 14) * 2
            start = bank * 0x2000 + (pointer & 0x3FF) * 16
            pixels = chars(prg, start, min(0x90, (len(prg) - start) // 16))
            if pointer & 0x2000:
                pixels = pixels[:, :, ::-1]
            cells = self._u8(_at(0x2A, 0x8000) + number * 216, 216).reshape(12, 18).astype(int) - 0x70
            blank = (cells < 0) | (cells >= len(pixels))
            indices = pixels[np.where(blank, 0, cells)]
            indices[blank] = 0
            indices = indices.transpose(0, 2, 1, 3).reshape(96, 144)
            bits = self._palette_bits(_at(0x2E, 0x8FC0) + number * 7, 54, flip).reshape(6, 9)
        else:
            (bank, address), wide, high = MONSTER_SIZES[size]
            table, length, first = MONSTER_BITS[size]
            pixels = chars(prg, _at(bank, 0) + (address - 0x8000) + number * wide * high * 16, wide * high)
            indices = pixels.reshape(high, wide, 8, 8).transpose(0, 2, 1, 3).reshape(high * 8, wide * 8)
            bits = self._palette_bits(_at(0x2E, table) + (first + number) * length,
                                      (wide // 2) * (high // 2), flip).reshape(high // 2, wide // 2)
        palettes = (self.battle_palette(pair[0]), self.battle_palette(pair[1]))
        colours = np.array(palettes[0] + palettes[1], np.uint8)
        block = np.repeat(np.repeat(bits, 16, 0), 16, 1).astype(np.uint8)
        image = _cut_out(indices + block * 4 * (indices != 0), colours)
        # Trim empty rows and columns of the boss frame, keep ordinary monsters at their slot size.
        if size >= 6 and image[..., 3].any():
            rows, cols = np.nonzero(image[..., 3].any(1))[0], np.nonzero(image[..., 3].any(0))[0]
            image = image[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
        name = self.name(0x520 + monster) or f"Monster {monster:02X}"
        return Enemy(name, image, ((pair[0], palettes[0]), (pair[1], palettes[1])))

    @lru_cache(None)
    def enemies(self):
        """Every monster by its number in the monster table ($00-$E6, bosses included); names from
        string $520 + number. Pictures are RGBA at native size; the black of the battle screen around a
        monster is see-through, black inside its outline is kept. `unused_enemies` lists the few that
        no formation uses."""
        out = {}
        for monster in sorted(self._formation_palettes()):
            enemy = self.enemy(monster)
            if enemy is not None:
                out[monster] = enemy
        return out

    # ------------------------------------------------------------ backdrops

    @lru_cache(None)
    def backdrops(self):
        """Battle backdrops by number (0-23): the 256x32 strip along the top of the battle screen.

        16 characters each (0C/8000) in four 16x16 blocks, laid out by one of three patterns
        (2F/A502, 2F/A52A); colours from the general palette of the same number (3F/F877)."""
        prg = self.prg
        out = {}
        for number in range(24):
            pixels = chars(prg, _at(0xC, 0x8000) + number * 0x100, 16)
            pattern = self._u8(_at(0x2F, 0xA52A) + prg[_at(0x2F, 0xA502) + number] * 0x20, 0x20).reshape(2, 16)
            blocks = self._u8(_at(0x2F, 0xA51A), 16).reshape(4, 2, 2) - 0x60
            indices = pixels[blocks[pattern]]                     # (2, 16, 2, 2, 8, 8)
            indices = indices.transpose(0, 2, 4, 1, 3, 5).reshape(32, 256)
            out[number] = rgba(indices, [BLACK] + self._general(number))
        return out

    def backdrop_of(self, map_id):
        """Field map -> its backdrop number (39/BC00 for maps under $100, 39/BD00 for the rest)."""
        return self.prg[_at(0x39, 0xBC00) + map_id] & 0x1F

    def backdrop_tiles(self, look):
        """World look -> {tile: backdrop number} for the tiles where battles happen (3E/C19D)."""
        return {tile: int(second) & 0x1F for tile, (first, second) in enumerate(self.props(look))
                if first & 0xC0 == 0x40}


# ---------------------------------------------------------------------- preview

def _paste(sheet, picture, x, y):
    """Draw an RGBA picture onto a sheet, see-through pixels left alone; clipped at the edges."""
    h, w = picture.shape[:2]
    y0, x0 = max(y, 0), max(x, 0)
    y1, x1 = min(y + h, sheet.shape[0]), min(x + w, sheet.shape[1])
    if y1 <= y0 or x1 <= x0:
        return
    part = picture[y0 - y:y1 - y, x0 - x:x1 - x]
    area = sheet[y0:y1, x0:x1]
    mask = part[..., 3] > 0
    area[mask] = part[mask]


def _label(sheet, text, x, y, colour=(255, 255, 255, 255)):
    from PIL import Image, ImageDraw
    image = Image.fromarray(sheet)
    ImageDraw.Draw(image).text((x, y), text, fill=colour)
    sheet[:] = np.asarray(image)


def _sheet(h, w, colour=(40, 40, 56, 255)):
    sheet = np.empty((h, w, 4), np.uint8)
    sheet[:] = colour
    return sheet


def preview(out=None):
    game = Game()
    out = out or ROOT / "build" / "nes" / "ff3"
    written = []

    def save(name, pixels, scale=1):
        written.append(save_png(out / name, pixels, scale))

    # World maps at full size.
    for world, name in WORLDS.items():
        save(f"world_{WORLD + world:04X}.png", game.picture(WORLD + world))

    # Every field map 1:1 with the objects a new game shows on it.
    def field_picture(number):
        picture = game.picture(number).copy()
        for obj in game.objects(number):
            if obj.extra["shown"] and obj.x < 32 and obj.y < 32:
                frame = game.object_frames(obj.graphic, obj.palette)[obj.extra["facing"] + "0"]
                _paste(picture, frame, obj.x * 16, obj.y * 16 - 2)
        return picture

    fields = sorted(n for n in game.maps if n < WORLD)
    pictures = {}
    for old in (out / "field").glob("*.png"):       # the names in the file names can change
        old.unlink()
    for number in fields:
        pictures[number] = field_picture(number)
        safe = "".join(c if c.isalnum() else "_" for c in game.maps[number].name)
        save(f"field/{number:03X}_{safe}.png", pictures[number])
    for first in range(0, 0x200, 64):          # overview sheets: 8x8 maps at half size
        sheet = _sheet(8 * 268, 8 * 258)
        for number in range(first, first + 64):
            if number not in pictures:
                continue
            y, x = divmod(number - first, 8)
            _paste(sheet, pictures[number][::2, ::2], x * 258 + 1, y * 268 + 11)
            _label(sheet, f"{number:03X} {game.maps[number].name}"[:40], x * 258 + 2, y * 268)
        save(f"fields_{first:03X}.png", sheet)

    # Object graphics: all eight frames, with the palette each is most often shown in.
    graphics = game.object_graphics()
    sheet = _sheet(len(graphics) * 20 + 14, 40 + 8 * 18)
    _label(sheet, "id  " + " ".join(k[0] + k[-1] for k in KEYS), 2, 0)
    for row, graphic in enumerate(graphics):
        _label(sheet, f"{graphic:02X}", 2, 16 + row * 20)
        for column, key in enumerate(KEYS):
            _paste(sheet, game.object_frames(graphic)[key], 40 + column * 18, 14 + row * 20)
    save("objects.png", sheet, 3)

    # Every job on the map and in battle.
    jobs = list(range(JOBS)) + [TOAD, MINI]
    sheet = _sheet(len(jobs) * 20 + 3 * 20 + 14, 90 + 8 * 18)
    rows = [(job, 0) for job in jobs] + [(0, slot) for slot in (1, 2, 3)]
    for row, (job, slot) in enumerate(rows):
        _label(sheet, game.job_name(job)[:12] + (f" {slot + 1}" if slot else ""), 2, 4 + row * 20)
        for column, key in enumerate(KEYS):
            _paste(sheet, game.player_frames(job, slot)[key], 90 + column * 18, 2 + row * 20)
    save("jobs_map.png", sheet, 3)

    names = list(dict.fromkeys(POSES))
    sheet = _sheet(len(rows) * 28 + 14, 90 + len(names) * 28)
    _label(sheet, " ".join(n[:4] for n in names), 90, 0)
    for row, (job, slot) in enumerate(rows):
        _label(sheet, game.job_name(job)[:12] + (f" {slot + 1}" if slot else ""), 2, 20 + row * 28)
        poses = game.party_battle(job, slot)
        for column, pose in enumerate(names if job not in (TOAD, MINI) else poses):
            _paste(sheet, poses[pose], 90 + column * 28, 14 + row * 28)
    save("jobs_battle.png", sheet, 3)

    vehicles = game.vehicles()
    sheet = _sheet(len(vehicles) * 20 + 40, 90 + 8 * 50)
    y = 2
    for name, frames in vehicles.items():
        _label(sheet, name, 2, y + 2)
        step = max(f.shape[1] for f in frames.values()) + 2
        for column, key in enumerate(KEYS):
            _paste(sheet, frames[key], 90 + column * step, y)
        y += max(f.shape[0] for f in frames.values()) + 4
    save("vehicles.png", sheet[:y + 2], 3)

    # Enemies, labelled; 60 to a sheet.
    enemies = game.enemies()
    numbers = sorted(enemies)
    for first in range(0, len(numbers), 60):
        part = numbers[first:first + 60]
        sheet = _sheet(6 * 124, 10 * 150, (0, 0, 0, 255))
        for at, number in enumerate(part):
            y, x = divmod(at, 10)
            enemy = enemies[number]
            _paste(sheet, enemy.image, x * 150 + 2, y * 124 + 14)
            _label(sheet, f"{number:02X} {enemy.name}"[:22], x * 150 + 2, y * 124)
        save(f"enemies_{first // 60}.png", sheet, 2)

    backdrops = game.backdrops()
    sheet = _sheet(len(backdrops) * 36 + 2, 256 + 30)
    for number, strip in backdrops.items():
        _label(sheet, f"{number:02X}", 2, number * 36 + 10)
        _paste(sheet, strip, 28, number * 36 + 2)
    save("backdrops.png", sheet, 2)

    # One tileset with what can be walked on (green) and what covers the party (red), as a check.
    for name, number in (("tiles_world0", WORLD), ("tiles_field", 0x72)):
        look = game.maps[number].look
        tiles, walk, over = game.tiles(look), game.walkable(look), game.over(look)
        sheet = _sheet(8 * 18 * 2 + 2, 16 * 18 + 2)
        for tile in range(128):
            y, x = divmod(tile, 16)
            _paste(sheet, tiles[tile], x * 18 + 1, y * 18 + 1)
            marked = tiles[tile].copy()
            marked[..., :3] = marked[..., :3] // 2 + (np.array([0, 110, 0]) if walk[tile] else np.array([0, 0, 0]))
            marked[over[tile]] = (255, 0, 0, 255)
            _paste(sheet, marked.astype(np.uint8), x * 18 + 1, (y + 8) * 18 + 1)
        save(f"{name}.png", sheet, 3)
    return written


if __name__ == "__main__":
    import sys
    if "--preview" in sys.argv:
        files = preview()
        print(f"{len(files)} pictures in {files[0].parent}")
    else:
        game = Game()
        print(f"{sum(1 for n in game.maps if n < WORLD)} field maps, {len(game.maps) - sum(1 for n in game.maps if n < WORLD)} world maps,"
              f" {len(game.enemies())} enemies, {len(game.backdrops())} backdrops")
