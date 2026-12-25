"""FF VI's battle animations read from a ROM: the sprites of attack and casting animations, and each character's entry.

    from ff6_battle_anim import BattleAnims
    anims = BattleAnims(rom)                      # an unheadered ROM (3, 4 or 6 MB; Japanese or US)
    anims.sprites(0x76, palette=0xC5)             # an attack animation's sprite frames: a list of PIL images
    anims.entries(14)                             # each graphic slot's battle-start motion (a script pointer)

An attack animation (D4/D000 + 6 x id: frame count and 2/3 bpp flag, tile map, first frame, size) is a list of frames
(D4/DF36 pointers, D4/DF3C on the US cartridge, to D1's 16x16 cells), the cells' 8x8 tiles (D2/0000 maps, D3/0000 3 bpp
graphics) and one of the effects' 8-colour palettes (D2/6000). A mod that keeps the battle engine's code has them at its
base cartridge's addresses; `tables=` gives others.
"""

TABLES = {"properties": 0xD4D000, "maps": 0xD20000, "frames": 0xD10000,
          "tiles_3bpp": 0xD30000, "palettes": 0xD26000, "entries": 0xD09844}
FRAME_POINTERS = {0: 0xD4DF36, 1: 0xD4DF3C}      # by the cartridge header's region: Japan, US
REGION = 0xFFD9


def rom_offset(address):
    """A HiROM address's place in the file; the banks below C0 are an extended ROM's second half."""
    if address >= 0xC00000:
        return address & 0x3FFFFF
    return 0x400000 + (address & 0x3FFFFF)


class BattleAnims:
    def __init__(self, rom, tables=None):
        self.rom = rom
        pointers = {"frame_pointers": FRAME_POINTERS.get(rom[REGION], FRAME_POINTERS[0])}
        self.at = {k: rom_offset(v) for k, v in {**TABLES, **pointers, **(tables or {})}.items()}

    def _word(self, offset):
        return self.rom[offset] | self.rom[offset + 1] << 8

    def palette(self, index):
        """An effect palette's 8 colours, (r, g, b)."""
        base = self.at["palettes"] + 16 * index
        return [tuple((self._word(base + 2 * k) >> s & 31) * 255 // 31 for s in (0, 5, 10)) for k in range(8)]

    def _tile(self, number):
        base = self.at["tiles_3bpp"] + (number & 0x3FFF) * 24
        rows = []
        for y in range(8):
            a, b, c = self.rom[base + 2 * y], self.rom[base + 2 * y + 1], self.rom[base + 16 + y]
            rows.append([(a >> s & 1) | (b >> s & 1) << 1 | (c >> s & 1) << 2 for s in range(7, -1, -1)])
        if number & 0x4000:
            rows = [r[::-1] for r in rows]
        return rows[::-1] if number & 0x8000 else rows

    def pixels(self, animation):
        """The frames of a 3 bpp attack animation, each {(x, y): palette index 1-7} in its 256x256 field, with its cells
        where the frame puts them (a later cell covers an earlier one)."""
        entry = self.at["properties"] + 6 * animation
        if self.rom[entry] & 0x80:
            raise ValueError(f"animation ${animation:X} has 2 bpp graphics: only the 3 bpp ones are read")
        tile_map = self.rom[entry + 1] | (self.rom[entry] >> 6 & 1) << 8
        first = self._word(entry + 2)
        cells = [self._word(self.at["maps"] + tile_map * 64 + 2 * k) for k in range(0x140)]
        out, tiles = [], {}
        for f in range(self.rom[entry] & 0x3F):
            start, end = (self._word(self.at["frame_pointers"] + 2 * (first + k)) for k in (0, 1))
            frame = {}
            for o in range(self.at["frames"] + start, self.at["frames"] + end, 2):
                place, cell = self.rom[o], self.rom[o + 1]
                if place == cell == 0xFF:
                    break
                x0, y0 = (cell & 7) * 2, (cell >> 3 & 7) * 2
                for dx in (0, 1):
                    for dy in (0, 1):
                        number = cells[(y0 + dy) * 16 + x0 + dx]
                        tile = tiles.get(number) or tiles.setdefault(number, self._tile(number))
                        for y in range(8):
                            for x in range(8):
                                if tile[y][x]:
                                    cx, cy = dx * 8 + x, dy * 8 + y
                                    frame[(place >> 4) * 16 + (15 - cx if cell & 0x40 else cx),
                                          (place & 15) * 16 + (15 - cy if cell & 0x80 else cy)] = tile[y][x]
            out.append(frame)
        return out

    def sprites(self, animation, palette):
        """The frames of a 3 bpp attack animation, each a 256x256 RGBA image with its cells where the frame puts them."""
        from PIL import Image
        colours = self.palette(palette)
        out = []
        for frame in self.pixels(animation):
            image = Image.new("RGBA", (256, 256))
            for at, index in frame.items():
                image.putpixel(at, colours[index] + (255,))
            out.append(image)
        return out

    def entries(self, slots):
        """The battle-start motion of graphic slots 0..slots-1: the address (in bank D0) of each one's script. Two slots
        with the same address walk in the same way."""
        return [self._word(self.at["entries"] + 2 * i) for i in range(slots)]
