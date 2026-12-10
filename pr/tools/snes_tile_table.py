"""The SNES Tiles table: which SNES tile each PR field cell shows. No art is in it.

The plugin (plugin/BattleOptionsPlugin/SnesMaps.cs, SnesTileRom.cs) reads the table and draws
every picture it names from the player's own SNES ROM. snes_tile_retile.py writes it.

snes_tiles.bin, gzip, little-endian:

    "SNESCELL", u8 version (4), u8 game (4, 5, 6)
    u8 count, then per ROM check: u32 offset, u32 length, u32 CRC-32      a ROM is used only if every range matches
    FFIV only, per sheet 0-15 (data/snes_tile_ff4_chars.json):
        u8 bits per pixel
        u16 count, then per run: u16 first character, u16 characters, u32 ROM offset, u8 bits per pixel of the run
        u16 count, then per animated character: u16 character, 4 x (i32 ROM offset, u8 bits per pixel), one per step
            of its cycle (offset -1: blank, -2: as at the first step)
        u8 count, then per flowing pair of characters (water): u16 first character, u32 ROM offset, u8 bits per
            pixel, 8 x u16 row phase. At video frame f, row y of the pair (16 pixels) is the ROM's row turned right
            by ((f + phase) // 32) % 16 pixels; a sheet with such pairs has a 64-step cycle (snes_tile_vram.py)
    u16 count, then per look: u8 n, n x u16 (its name, snes_tile_sources.look_key), u32 CRC-32 of its tiles as drawn,
        u32 CRC-32 of its moving tiles over the rest of their cycle (0: nothing moves; look_steps_crc)
    u16 count, then per PR texture and map ("<texture name>#<PR map id>"):
        u8 length + name, u16 width, u16 height (the texture's, in pixels), u16 width, u16 height (the map's, in cells)
        u16 count, then per picture: u16 slot of the texture it is drawn into, u8 kind, u16 look, u16 BG1 tile,
            u16 BG2 tile (0xFFFF: none), u8 flags, u8 n, n x u16 PR slots
        u8 count, then per layer: u8 length + name, u32 CRC-32 of the layer's PR tile ids (u16 each, every cell),
            u32 count, count x (u16 cell, u16 PR tile id, u16 new tile id)
        u8 flags (1: PR water shows a SNES picture somewhere on the map)
        u16 count, then per PR effect object to hide: i16 x, i16 y (its place in pixels, as the game reports it)

A picture's kind: 0 nothing, 1 the whole SNES picture (BG1 over BG2), 2 the part the SNES draws
under the party, 3 the part it draws over the party, 4 the whole picture cut to an outline: the
pixels where any of the listed PR slots has something (flag 1: and where BG1 drew). An outline with
flag 4 covers characters as the PR's own tile does: it keeps the pixels the PR tile draws over a
character (alpha 240 and up; fainter ones are shade or glass, and the SNES picture under them is
already whole), and where the PR's alpha is not 255 the picture's is 252, the remaster's sign for
"over a character's body, under its head" (docs/snes-tiles.md, Who a tile hides). An outline with
flag 8 keeps only the pixels the SNES draws over its sprites (the high-priority part, kind 3): a
character is hidden where the SNES hides it, not by the parts of the picture the SNES draws under
it (Narshe's south gate: the dark archway). An outline with flag 2 shows the PR tile's own pixel wherever the SNES picture has none. Kinds 1 to 3
with flag 2: where the picture has nothing, the PR's own tiles in the listed slots show (drawn in
that order, the pixels with alpha over 32): the PR covers those pixels and the SNES picture read
here does not (a backdrop the SNES scrolls behind them, which the remaster drew as tiles). A cell is
y * width + x; tile ids are slot + 1 (0: no tile; a redirect from 0 puts a picture where the PR
has none). Offsets are into the ROM without a copier header.

The plugin redirects a layer only if its tile ids give the layer's checksum: a map another mod
has changed keeps its own tiles. A picture whose SNES tiles move (water, torches) is redrawn by
the plugin at each tick of the look's cycle (snes_tile_sources.Source.ticks). While a map's tiles are
replaced the plugin also takes away the PR's own dressing for them: the flame objects listed (the
SNES tile has its own flame) and, with flag 1, the highlights the PR's water shader adds.
"""

import gzip
import struct
import zlib

import numpy as np

from snes_tile_atlases import native_tile

MAGIC = b"SNESCELL"
VERSION = 4
PLAIN_WATER = 1
FILL = 2            # a picture's flag: the listed PR slots show where the SNES picture has nothing
COVER = 4           # an outline picture's flag: it covers characters as the PR's tile in the listed slot does
HIGH = 8            # an outline picture's flag: only the pixels the SNES draws over its sprites (kind "high")
COVERS = 240       # the least PR alpha that counts as drawn over a character (below: shade, glass)
SOFT = 252          # the PR's alpha for "over a character's body, under its head"
NAME = "snes_tiles.bin"
KINDS = ("blank", "full", "low", "high", "outline")
BLANK = np.zeros((16, 16, 4), np.uint8)


def rom_checks(game, rom):
    """Ranges of the ROM the tile reader depends on, with their checksums."""
    if game < 4:        # FF I-III: the art file has every pixel, nothing is read from a ROM
        return []
    from snes_tile_atlases_45 import lorom
    ranges = {4: ((lorom(0x149E00), 0x4000), (lorom(0x14DE00), 0x1080)),
              5: ((0x1C2D84, 160), (0x3BB00, 44 * 256), (0xF0000, 56)),
              6: ((0x1FBA00, 0x100), (0x1FDA00, 0x100), (0x2DC480, 0x1000), (0x91D5, 0x61A))}[game]
    return [(at, size, zlib.crc32(bytes(rom[at:at + size]))) for at, size in ranges]


def draw(spec, atlas, source):
    """One picture's pixels: spec is (kind, (look, BG1 tile, BG2 tile or None), PR slots, flags)."""
    kind, target, slots, flags = spec
    if kind == "blank":
        return BLANK
    low, high, mine = source.parts(*target)
    full = np.where(high[..., 3:] > 0, high, low)
    if kind != "outline":
        picture = low if kind == "low" else high if kind == "high" else full
        if flags & FILL:
            under = BLANK
            for slot in slots:
                tile = native_tile(atlas, slot)
                if tile.shape == (16, 16, 4):
                    under = np.where(tile[..., 3:] > 32, tile, under)
            picture = np.where(picture[..., 3:] > 0, picture, under)
        return picture
    outline = np.zeros((16, 16), bool)
    hard = np.zeros((16, 16), bool)
    under = BLANK
    for slot in slots:
        tile = native_tile(atlas, slot)
        if tile.shape == (16, 16, 4):
            shape = tile[..., 3] >= (COVERS if flags & COVER else 33)
            outline |= shape
            hard |= tile[..., 3] == 255
            under = np.where(shape[..., None], tile, under)
    over = (high if flags & HIGH else full).copy()
    over[~(outline & mine if flags & 1 else outline)] = 0
    if flags & FILL:
        over = np.where((outline & (full[..., 3] == 0))[..., None], under, over)
    if flags & COVER:
        over[(over[..., 3] > 0) & ~hard, 3] = SOFT
    return over


def write(path, game, rom, source, atlases):
    """atlases: {key: (width, height, {slot: spec}, {layer: [(cell, old id, new id)]}, (cells wide, cells high),
    {layer: checksum of its PR tile ids}, flags (PLAIN_WATER), [(x, y) of each PR effect object to hide])}."""
    looks = {}
    for _, _, pictures, *_ in atlases.values():
        for kind, target, _, _ in pictures.values():
            if target is not None:
                looks.setdefault(target[0], len(looks))
    with gzip.GzipFile(filename=path, mode="wb", mtime=0) as out:
        out.write(MAGIC + struct.pack("<BB", VERSION, game))
        checks = rom_checks(game, rom)
        out.write(struct.pack("<B", len(checks)) + b"".join(struct.pack("<III", *check) for check in checks))
        if game == 4:
            for sheet in range(16):
                row = source.ff4_chars[str(sheet)]
                out.write(struct.pack("<BH", row["bpp"], len(row["runs"])))
                out.write(b"".join(struct.pack("<HHIB", *run) for run in row["runs"]))
                out.write(struct.pack("<H", len(row["steps"])))
                for number, steps in sorted(row["steps"].items(), key=lambda item: int(item[0])):
                    out.write(struct.pack("<H", int(number)) + b"".join(struct.pack("<iB", *step) for step in steps))
                flows = row.get("flow", [])
                out.write(struct.pack("<B", len(flows)))
                for number, at, bits, phases in flows:
                    out.write(struct.pack("<HIB8H", number, at, bits, *phases))
        out.write(struct.pack("<H", len(looks)))
        for look in looks:
            key = source.look_key(look)
            out.write(struct.pack(f"<B{len(key)}HII", len(key), *key, source.look_crc(look), source.look_steps_crc(look)))
        out.write(struct.pack("<H", len(atlases)))
        for name, (width, height, pictures, redirects, cells, checksums, dress, effects) in sorted(atlases.items()):
            key = name.encode("utf-8")
            out.write(struct.pack("<B", len(key)) + key + struct.pack("<HHHHH", width, height, *cells, len(pictures)))
            for slot, (kind, target, slots, flags) in sorted(pictures.items()):
                look, upper, lower = target if target is not None else (None, 0, None)
                out.write(struct.pack("<HBHHHBB", slot, KINDS.index(kind), looks.get(look, 0), upper,
                                      0xFFFF if lower is None else lower, flags, len(slots)))
                out.write(struct.pack(f"<{len(slots)}H", *slots))
            layers = {layer: rows for layer, rows in redirects.items() if rows}
            out.write(struct.pack("<B", len(layers)))
            for layer, rows in sorted(layers.items()):
                label = layer.encode("ascii")
                out.write(struct.pack("<B", len(label)) + label + struct.pack("<II", checksums[layer], len(rows)))
                out.write(np.asarray(rows, dtype="<u2").tobytes())
            out.write(struct.pack("<BH", dress, len(effects)) + b"".join(struct.pack("<hh", *place) for place in effects))


def read(path):
    """{"game", "checks", "looks": [(key, crc, steps crc)], "atlases": {key: (width, height, {slot: (kind, look
    index, BG1, BG2, PR slots, flags)}, redirects)}, "layouts": {key: ((cells wide, cells high), {layer: checksum})},
    "dressing": {key: (flags, [(x, y) of each PR effect object to hide])}}."""
    with gzip.open(path, "rb") as stream:
        def take(fmt):
            return struct.unpack(fmt, stream.read(struct.calcsize(fmt)))
        if stream.read(8) != MAGIC:
            raise ValueError(f"{path} is not a SNES Tiles table")
        version, game = take("<BB")
        if version != VERSION:
            raise ValueError(f"{path}: table version {version}, not {VERSION}")
        checks = [take("<III") for _ in range(take("<B")[0])]
        chars = None
        if game == 4:
            chars = []
            for _ in range(16):
                bpp, count = take("<BH")
                runs = [take("<HHIB") for _ in range(count)]
                steps = {}
                for _ in range(take("<H")[0]):
                    number, = take("<H")
                    steps[number] = [take("<iB") for _ in range(4)]
                flows = [take("<HIB8H") for _ in range(take("<B")[0])]
                chars.append((bpp, runs, steps, flows))
        looks = []
        for _ in range(take("<H")[0]):
            n, = take("<B")
            looks.append((take(f"<{n}H"), *take("<II")))
        atlases, layouts, dressing = {}, {}, {}
        for _ in range(take("<H")[0]):
            name = stream.read(take("<B")[0]).decode()
            width, height, wide, high, count = take("<HHHHH")
            checksums = {}
            pictures = {}
            for _ in range(count):
                slot, kind, look, upper, lower, flags, n = take("<HBHHHBB")
                pictures[slot] = (KINDS[kind], look, upper, None if lower == 0xFFFF else lower, take(f"<{n}H"), flags)
            redirects = {}
            for _ in range(take("<B")[0]):
                layer = stream.read(take("<B")[0]).decode()
                checksums[layer], n = take("<II")
                redirects[layer] = [tuple(int(v) for v in row) for row in np.frombuffer(stream.read(n * 6), "<u2").reshape(-1, 3)]
            flags, n = take("<BH")
            atlases[name] = (width, height, pictures, redirects)
            layouts[name] = ((wide, high), checksums)
            dressing[name] = (flags, [take("<hh") for _ in range(n)])
    return {"game": game, "checks": checks, "chars": chars, "looks": looks, "atlases": atlases, "layouts": layouts,
            "dressing": dressing}


def is_table(path):
    with gzip.open(path, "rb") as stream:
        return stream.read(8) == MAGIC


def as_pack(path, game, source=None, atlas_of=None):
    """The table as the pictures the plugin should end up drawing, in the shape snes_tile_retile.read_pack
    gives: {key: (width, height, 1, {slot: pixels}, redirects)}. Drawn with the Python ROM readers."""
    from snes_tile_register import pr_fields
    from snes_tile_sources import Source
    table = read(path)
    source = source or Source(game)
    if atlas_of is None:
        _, atlas_of = pr_fields(game)
    by_key = {tuple(source.look_key(look)): look for look in source.looks()}
    pack = {}
    for name, (width, height, pictures, redirects) in table["atlases"].items():
        atlas = atlas_of[int(name.rsplit("#", 1)[1])][1]
        tiles = {}
        for slot, (kind, look, upper, lower, slots, flags) in pictures.items():
            target = None if kind == "blank" else (by_key[tuple(table["looks"][look][0])], upper, lower)
            tiles[slot] = draw((kind, target, slots, flags), atlas, source)
        pack[name] = (width, height, 1, tiles, redirects)
    return pack


def pictures_crc(path, game):
    """(pictures, checksum) of every picture a table asks for, but the ones that take something from the
    PR's own tiles (cut to a PR outline, or filled with PR tiles), in the order plugin/SnesTiles.Tests
    prints the same number for the plugin's reader."""
    from snes_tile_sources import Source
    table = read(path)
    source = Source(game)
    by_key = {tuple(source.look_key(look)): look for look in source.looks()}
    crc = count = 0
    for name in sorted(table["atlases"], key=lambda key: key.encode("utf-8")):
        for slot, (kind, look, upper, lower, slots, flags) in sorted(table["atlases"][name][2].items()):
            if kind == "outline" or flags & FILL:
                continue
            target = None if kind == "blank" else (by_key[tuple(table["looks"][look][0])], upper, lower)
            crc = zlib.crc32(np.ascontiguousarray(draw((kind, target, slots, flags), None, source)).tobytes(), crc)
            count += 1
    return count, crc


if __name__ == "__main__":
    import sys
    count, crc = pictures_crc(sys.argv[2], int(sys.argv[1]))
    print(f"pictures {count} checksum {crc:08x}")
