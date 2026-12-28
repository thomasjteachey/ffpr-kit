"""FF IV's field sprites (SNES): their pictures and palettes, as field/npc.asm draws them (kit; for ff4_people.py).

    s = Sprites(rom bytes)
    s.frame(0x11, DOWN)             # 17 rows of 16 palette indexes (0: clear)
    s.colors("n", 4)                # palette 4 of the NPCs' (0-based behind the party's), [(r, g, b)] * 8

A sprite below 2E is a figure with a row of NPCSpriteTbl for each facing and step (up, right, down, left: rows 0-7) and,
for the party's, the poses 4-7 (rows 8-15); one from 2E on is a thing with two or four pictures (rows 16-19).
"""
import functools

UP, RIGHT, DOWN, LEFT = 0, 2, 4, 6          # the first of a facing's two rows
THING = 16
FIGURES, WIDE, PAIRS = 0x2E, 0x30, 0x46     # below: figures; four pictures; two; one
GFX, PALETTES = 0x0D8000, 0x068000          # MapSpriteGfx (1B:8000), MapSpritePal (0D:8000)
NPC_PALETTES = 13                           # the first palette of MapSpritePal that LoadNPCPal reads
PARTY = 0x0E                                # sprites below: a character, whose palette goes with it (PlayerPalTbl)
PARTY_PALETTES = (0, 0, 1, 2, 2, 2, 0, 1, 1, 3, 0, 1, 0, 0)
ROWS = bytes.fromhex("0001042c0009062c0801052c0809072c")       # NPCSpriteTbl's first row


def rgb(w):
    return (w & 31) << 3, (w >> 5 & 31) << 3, (w >> 10 & 31) << 3


def address(sprite):
    """Where a sprite's tiles start in the ROM (LoadSpriteGfx)."""
    if sprite < 0x11:
        return GFX + sprite * 0x300
    if sprite < WIDE:
        return GFX + 0x3300 + (sprite - 0x11) * 0x180
    if sprite < PAIRS:
        return GFX + 0x6180 + (sprite - WIDE) * 0xC0
    return GFX + 0x7200 + (sprite - PAIRS) * 0x60


def pictures(sprite):
    """How many pictures a thing has."""
    return 4 if sprite < WIDE else 2 if sprite < PAIRS else 1


class Sprites:
    """own: {sprite: file offset} of sprites a mod's code reads from somewhere else."""

    def __init__(self, data, own=None):
        self.data, self.own = bytes(data), own or {}
        self.rows = self.data.find(ROWS)

    def at(self, sprite):
        return self.own.get(sprite, address(sprite))

    def tile(self, at):
        d, out = self.data, []
        for y in range(8):
            a, b, c = d[at + 2 * y], d[at + 2 * y + 1], d[at + 16 + y]
            out.append([a >> s & 1 | (b >> s & 1) << 1 | (c >> s & 1) << 2 for s in range(7, -1, -1)])
        return out

    @functools.lru_cache(maxsize=None)
    def frame(self, sprite, row):
        """The 16x17 picture of a row of NPCSpriteTbl (some lie a pixel lower than others), rows of palette indexes."""
        out = [[0] * 16 for _ in range(17)]
        table = self.data[self.rows + 16 * row:self.rows + 16 * row + 16]
        for k in range(4):
            x, y, number, flags = table[4 * k:4 * k + 4]
            for j, line in enumerate(self.tile(self.at(sprite) + 24 * number)):
                for i, v in enumerate(reversed(line) if flags & 0x40 else line):
                    if v:
                        out[y + j][x + i] = v
        return out

    def front(self, sprite):
        return self.frame(sprite, DOWN if sprite < FIGURES else THING)

    def picture(self, sprite, row, palette):
        """(16, 16, RGBA) of a row in a palette (kind, number)."""
        colors = [(*c, 255) for c in self.colors(*palette)]
        return 16, 16, b"".join(bytes(colors[v]) if v else bytes(4) for line in self.frame(sprite, row)[1:] for v in line)

    def colors(self, kind, k):
        at = PALETTES + 16 * (k + (NPC_PALETTES if kind == "n" else 0))
        return [rgb(self.data[at + 2 * i] | self.data[at + 2 * i + 1] << 8) for i in range(8)]


def palette(sprite, look, props):
    """(kind, number) of the palette an NPC is drawn in: its look byte, its map's properties (LoadNPCPal: two pairs)."""
    if sprite < PARTY:
        return "p", PARTY_PALETTES[sprite]
    k = look >> 2 & 3
    return "n", (props[6] & 15 if k < 2 else props[6] >> 4) * 2 + (k & 1)
