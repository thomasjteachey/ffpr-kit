"""FF6 SNES monster sprites: decode a ROM's monster graphics into palette-index images.

    from snes_sprites import Sprites
    s = Sprites(rom)            # ff6snes.Rom (vanilla or a mod) or the image's bytes
    sp = s.sprite(i)            # monster i (0..383): .w, .h, .px (index rows, 0 = clear), .pal (RGB list)
    s = Sprites(data, TEDITION) # a mod that moved the tables (a Layout: a mod version 3.0.7 / EX 2.0.6, monsters 0-511)
    w, h, rgba, x0, y0 = cropped(sp)   # the opaque box as RGBA, and where it sits in the tile grid

Layout (vanilla US 1.0, the same in a mod): graphics entries D2/7000 (5 bytes: tile pointer
& 0x7FFF in 8-byte units at E9/7000, bit 15 = 3bpp; byte 2 bit 7 = big 16x16 stencil, bits 0-1 +
byte 3 = palette index; byte 4 = stencil index), palettes D2/7820 (16 bytes = 8 colors each, a
4bpp sprite reads two), stencils at the D2 offsets in D2/A820 (8x8 tiles, 8 bytes) and D2/A822
(16x16 tiles, 32 bytes, big-endian words). A mod's remonsterate.py decodes them the same way.
A Layout says where each table is for a mod that moved them (`entries`, `count`, `palettes`, `tiles(i)`: the tile
base for monster i, and the stencil pointers `comp8`/`comp16`); VANILLA (the default) is the above.

Dev-PC only (reads an SNES ROM): what ships is derived data (palettes, a mod's own art), see
port_sprites.py.
"""
import ff6snes as S  # noqa: F401  (Rom)

INFO, PAL, GFX = 0x127000, 0x127820, 0x297000
N = 384


class Layout:
    """Where a ROM keeps its monster graphics and how an entry reads. Entry fields (vanilla's 5 bytes): the tile
    pointer word at +0 (& ptr_mask, in 8-byte units from tiles(i)), the 3bpp flag (bit 7 of byte bpp_at: vanilla's is
    the pointer's bit 15), the big-stencil flag (bit 7 of +2) and palette ((+2 & 3) << 8 | +3), the stencil index at +4.
    comp_bank: the bank the stencils are in (their pointers at comp8 / comp16 are 16-bit)."""

    def __init__(self, name, entries, count, palettes, tiles, comp8=0x12A820, comp16=0x12A822, stride=5,
                 ptr_mask=0x7FFF, bpp_at=1, comp_bank=0x120000, notes=()):
        self.name, self.entries, self.count, self.palettes = name, entries, count, palettes
        self.tiles, self.comp8, self.comp16 = tiles, comp8, comp16
        self.stride, self.ptr_mask, self.bpp_at, self.comp_bank = stride, ptr_mask, bpp_at, comp_bank
        self.notes = list(notes)


VANILLA = Layout("vanilla", INFO, N, PAL, lambda i: GFX)


# The battle code's readers of the monster graphics (C1, US v1.0): a mod that moves or widens the tables rewrites
# these operands and constants in place (for example, a hack with 6-byte entries at EC/D000, a 16-bit
# pointer, the 3bpp flag in byte 5, tiles from $60/0000, stencils in bank E9). file offset -> what it holds.
CODE_ENTRIES = 0x1208C      # LDA $D27000,X (the pointer field), then AND #$7FFF (or a mod's NOPs: 16 bits)
CODE_BPP = 0x12099          # LDA $D27001,X: the 3bpp flag's byte
CODE_DUMMY = 0x12087        # LDX #$0816: entry 0x19E's offset (414 * the entry size)
DUMMY_ENTRY = 0x19E
CODE_TILES = (0x1210E, 0x12114, 0x1211A)    # ADC #$00 / #$70 / #$E9: the tiles' base (E9/7000)
CODE_PALETTES = 0x12349     # LDA $D27820,X
CODE_COMP8, CODE_COMP16 = 0x1217A, 0x121A0  # ADC $D2A820 / $D2A822: the stencil pointer words
CODE_COMP_DATA = 0x12184    # LDA $D20000,X: the stencils' bank


def layout_from_code(data, count=N):
    """The Layout the ROM's own battle code reads (CODE_*), or VANILLA where a reader isn't where vanilla's is
    (that field keeps vanilla's place; Layout.notes says which). data: the ROM's bytes (not a US-layout image: a
    moved table is read where the code says)."""
    import snes_disasm as D
    rom = D.Rom(data)

    def long_at(site, opcodes):
        if site + 4 > len(data) or data[site] not in opcodes:
            return None
        return rom.offset(data[site + 1] | data[site + 2] << 8 | data[site + 3] << 16)

    notes = []
    entries = long_at(CODE_ENTRIES, {0xBF})
    if entries is None:
        return VANILLA
    stride = 5
    if data[CODE_DUMMY] == 0xA2:
        dummy = data[CODE_DUMMY + 1] | data[CODE_DUMMY + 2] << 8
        if dummy % DUMMY_ENTRY == 0 and 5 <= dummy // DUMMY_ENTRY <= 8:
            stride = dummy // DUMMY_ENTRY
    ptr_mask = 0x7FFF if data[CODE_ENTRIES + 4:CODE_ENTRIES + 7] == bytes([0x29, 0xFF, 0x7F]) else 0xFFFF
    bpp = long_at(CODE_BPP, {0xBF})
    bpp_at = bpp - entries if bpp is not None and 0 <= bpp - entries < stride else 1
    if ptr_mask == 0xFFFF and bpp_at == 1:
        notes.append("16-bit tile pointers but the 3bpp flag still in the pointer: read as vanilla's")
        ptr_mask = 0x7FFF
    tiles = GFX
    if all(data[s] == 0x69 for s in CODE_TILES):
        base = data[CODE_TILES[0] + 1] | data[CODE_TILES[1] + 1] << 8 | data[CODE_TILES[2] + 1] << 16
        t = rom.offset(base)
        if t is not None:
            tiles = t
    else:
        notes.append("tile base code rewritten: vanilla's E9/7000")
    palettes = long_at(CODE_PALETTES, {0xBF})
    comp8, comp16 = long_at(CODE_COMP8, {0x6F}), long_at(CODE_COMP16, {0x6F})
    bank = long_at(CODE_COMP_DATA, {0xBF})
    out = Layout("from code", entries, count, palettes if palettes is not None else PAL, lambda i, t=tiles: t,
                 comp8 if comp8 is not None else VANILLA.comp8, comp16 if comp16 is not None else VANILLA.comp16,
                 stride=stride, ptr_mask=ptr_mask, bpp_at=bpp_at,
                 comp_bank=(bank & ~0xFFFF) if bank is not None else 0x120000, notes=notes)
    out.tile_base = tiles
    return out


def _tedition_tiles(i):
    """A mod's hook (C1/2040 stores the monster id, C0/D978 picks the bank): F0/0000 for 0-416 and
    432-479, F4/0000 for 417-431, F5/0000 for 480-511 (and EX's 512+, read from EX's own ROM by its slot)."""
    return 0x350000 if i >= 0x1E0 else 0x340000 if 0x1A1 <= i < 0x1B0 else 0x300000


# A mod version 3.0.7 / EX 2.0.6: entries CF/1A00 (512, vanilla's format), palettes 41/6200, stencils as vanilla
TEDITION = Layout("tedition", 0x0F1A00, 512, 0x416200, _tedition_tiles)


def snes_rgb(w):
    r, g, b = w & 31, (w >> 5) & 31, (w >> 10) & 31
    return ((r << 3) | (r >> 2), (g << 3) | (g >> 2), (b << 3) | (b >> 2))


class Sprite:
    def __init__(self, idx, px, pal, bpp3, big, palette_index, ptr, stencil_index):
        self.idx = idx
        self.px = px                  # rows of palette indexes, 0 = clear
        self.pal = pal                # 8 or 16 RGB tuples
        self.bpp3 = bpp3
        self.big = big
        self.palette_index = palette_index
        self.ptr = ptr
        self.stencil_index = stencil_index
        self.h = len(px)
        self.w = len(px[0]) if px else 0

    def bbox(self):
        """(x0, y0, x1, y1) of the opaque pixels (exclusive), or None."""
        xs = [x for row in self.px for x, v in enumerate(row) if v]
        ys = [y for y, row in enumerate(self.px) if any(row)]
        if not xs:
            return None
        return min(xs), min(ys), max(xs) + 1, max(ys) + 1

    def rgba(self):
        """Flat RGBA bytes (w*h*4)."""
        out = bytearray()
        for row in self.px:
            for v in row:
                if v:
                    out += bytes(self.pal[v]) + b"\xff"
                else:
                    out += b"\0\0\0\0"
        return bytes(out)


class _Bytes:
    """An image's bytes where an ff6snes.Rom is expected (.data, .b(at, n))."""

    def __init__(self, data):
        self.data = data

    def b(self, a, n):
        return self.data[a:a + n]


class Sprites:
    def __init__(self, rom, layout=VANILLA):
        self.rom = _Bytes(rom) if isinstance(rom, (bytes, bytearray)) else rom
        self.layout = layout
        d = self.rom.data
        cb = getattr(layout, "comp_bank", 0x120000)
        self.comp8 = cb + (d[layout.comp8] | d[layout.comp8 + 1] << 8)
        self.comp16 = cb + (d[layout.comp16] | d[layout.comp16 + 1] << 8)

    def entry(self, i):
        """(pointer word, big stencil, palette index, stencil index); the pointer's bit 15 is the 3bpp flag."""
        L = self.layout
        stride = getattr(L, "stride", 5)
        e = self.rom.b(L.entries + stride * i, stride)
        ptr = e[0] | e[1] << 8
        bpp_at = getattr(L, "bpp_at", 1)
        if bpp_at != 1:      # a wide layout: (16-bit pointer, 3bpp), the flag in a byte of its own
            ptr = (ptr & getattr(L, "ptr_mask", 0xFFFF), bool(e[bpp_at] & 0x80))
        return ptr, bool(e[2] & 0x80), (e[2] & 3) << 8 | e[3], e[4]

    def palette(self, pal_index, bpp3):
        n = 8 if bpp3 else 16
        raw = self.rom.b(self.layout.palettes + 16 * pal_index, 2 * n)
        return [snes_rgb(raw[2 * k] | raw[2 * k + 1] << 8) for k in range(n)]

    def stencil(self, big, k):
        if big:
            raw = self.rom.b(self.comp16 + 32 * k, 32)
            return [raw[2 * y] << 8 | raw[2 * y + 1] for y in range(16)], 16
        raw = self.rom.b(self.comp8 + 8 * k, 8)
        return list(raw), 8

    def picture(self, i):
        """Monster i's picture as (where its tiles are, 3bpp, big stencil, stencil rows, the tiles' bytes): equal for
        two monsters, or in two images, only when they're drawn from the same picture. No palette."""
        ptr, big, _, sk = self.entry(i)
        offset, bpp3 = ptr if isinstance(ptr, tuple) else (ptr & 0x7FFF, bool(ptr & 0x8000))
        rows, _ = self.stencil(big, sk)
        at = self.layout.tiles(i) + offset * 8
        size = (24 if bpp3 else 32) * sum(bin(r).count("1") for r in rows)
        return at, bpp3, big, tuple(rows), bytes(self.rom.b(at, size))

    def sprite(self, i):
        ptr, big, pal_index, sk = self.entry(i)
        if isinstance(ptr, tuple):        # a wide layout's 16-bit pointer and its own 3bpp flag
            offset, bpp3 = ptr
            ptr = offset
        else:
            bpp3 = bool(ptr & 0x8000)
            offset = ptr & 0x7FFF
        tsize = 24 if bpp3 else 32
        base = self.layout.tiles(i) + offset * 8
        rows, width = self.stencil(big, sk)
        blank = [[0] * 8 for _ in range(8)]
        grid, t = [], 0
        for y in range(width):
            line = []
            for x in range(width):
                if rows[y] & (1 << (width - 1 - x)):
                    line.append(self.tile(base + tsize * t, bpp3))
                    t += 1
                else:
                    line.append(blank)
            grid.append(line)
        px = []
        for line in grid:
            for r in range(8):
                px.append([v for tile in line for v in tile[r]])
        return Sprite(i, px, self.palette(pal_index, bpp3), bpp3, big, pal_index, ptr, sk)

    def tile(self, at, bpp3):
        # each byte's 8 bits from a table, the planes summed by weight: the same pixels as bit by bit, several
        # times faster (every port decodes ~25,000 tiles; roadmap item 6)
        raw = self.rom.b(at, 24 if bpp3 else 32)
        out = []
        for r in range(8):
            if bpp3:
                a, b, c = _BITS[raw[2 * r]], _BITS[raw[2 * r + 1]], _BITS[raw[16 + r]]
                out.append([a[x] | b[x] << 1 | c[x] << 2 for x in range(8)])
            else:
                a, b, c, d = _BITS[raw[2 * r]], _BITS[raw[2 * r + 1]], _BITS[raw[16 + 2 * r]], _BITS[raw[17 + 2 * r]]
                out.append([a[x] | b[x] << 1 | c[x] << 2 | d[x] << 3 for x in range(8)])
        return out

    def tile_bitwise(self, at, bpp3):
        """tile() the old way, bit by bit (the offline check compares the two)."""
        raw = self.rom.b(at, 24 if bpp3 else 32)
        out = []
        for r in range(8):
            planes = (raw[2 * r], raw[2 * r + 1], raw[16 + r]) if bpp3 else \
                (raw[2 * r], raw[2 * r + 1], raw[16 + 2 * r], raw[17 + 2 * r])
            out.append([sum(((p >> (7 - x)) & 1) << k for k, p in enumerate(planes)) for x in range(8)])
        return out


_BITS = [tuple((v >> (7 - x)) & 1 for x in range(8)) for v in range(256)]   # a byte's bits, left pixel first


def cropped(sp):
    """A Sprite's opaque box: (w, h, rgba top-down, x0, y0), x0/y0 its place in the tile grid; None if empty."""
    bb = sp.bbox()
    if not bb:
        return None
    x0, y0, x1, y1 = bb
    out = bytearray()
    for y in range(y0, y1):
        for x in range(x0, x1):
            v = sp.px[y][x]
            out += (bytes(sp.pal[v]) + b"\xff") if v else b"\0\0\0\0"
    return x1 - x0, y1 - y0, bytes(out), x0, y0
