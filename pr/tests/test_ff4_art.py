"""Offline tests for FF IV's monster pictures (tools/ff4_art.py).

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_ff4_art.py" -v

  * a small ROM whose code points at tables of its own: a 4bpp picture, a 3bpp one, a boss picture with clear runs, an
    enemy character; read where the code says, also from a moved bank
  * what a changed slot becomes: the same, another monster's picture, new colors, new pixels
  * vanilla's ROM against itself changes nothing (skipped without the ROM)
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import ff4_art as A  # noqa: E402
import ff4snes as F4  # noqa: E402

PLACES = {"properties": 0x018000, "boss": 0x019000, "size": 0x01A000, "boss_map": 0x01B000, "palette": 0x01C000,
          "character_palette": 0x01E000}


def lorom(addr):
    return ((addr >> 16) & 0x7F) * 0x8000 + (addr & 0x7FFF)


def rom(pictures, palettes, tiles, bank=0x03, boss=(), boss_map=()):
    """pictures: 4-byte records; palettes: {number: [15-bit colors]}; tiles: {address: bytes}; one size: 2x1 tiles, one 3x2."""
    d = bytearray(0x40000)

    def put(addr, raw):
        d[lorom(addr):lorom(addr) + len(raw)] = raw
    for name, site in A.SITES.items():
        put(site, b"\xBF" + PLACES[name].to_bytes(3, "little"))
    put(A.BANK, bytes([0x69, bank]))
    put(PLACES["properties"], b"".join(bytes(p) for p in pictures))
    put(PLACES["size"], bytes([2, 1, 3, 2]))
    put(PLACES["boss"], b"".join(bytes(b) for b in boss))
    put(PLACES["boss_map"], bytes([2, 0xB0]) + bytes(boss_map))
    for n, colors in palettes.items():
        put(PLACES["palette"] + 16 * n, b"".join(c.to_bytes(2, "little") for c in colors))
    for addr, raw in tiles.items():
        put(addr, raw)
    return bytes(d)


def flat(value, bpp):
    """A tile of one color."""
    rows = [0xFF if value >> k & 1 else 0 for k in range(4)]
    return bytes(rows[:2] * 8) + (bytes(rows[2:] * 8) if bpp == 4 else bytes(rows[2:3] * 8))


COLORS = {0: [0, 0x001F, 0x03E0, 0x7C00] + [0] * 12, 1: [0, 0x7FFF, 0x03E0, 0x7C00] + [0] * 12}
ART = {0x038000: flat(1, 4) + flat(2, 4), 0x039000: flat(3, 3) + flat(5, 3)}


class PictureTest(unittest.TestCase):
    def test_reads_what_the_code_reads(self):
        p = A.Pictures(rom([(0, 0, 0, 0), (0, 1, 0, 0x82), (0x40, 0, 0, 0)], COLORS, ART))
        a, b = p.picture(0), p.picture(1)
        self.assertEqual((a.w, a.h, a.px[:16], a.used()), (16, 8, bytes([1] * 8 + [2] * 8), (1, 2)))
        self.assertEqual(a.rgba()[:4] + a.rgba()[32:36], bytes([255, 0, 0, 255, 0, 255, 0, 255]))
        self.assertEqual((b.px[:16], b.at), (bytes([3] * 8 + [5] * 8), 0x039000))
        self.assertIsNone(p.picture(2))

    def test_a_moved_bank(self):
        moved = {k + 0x020000: v for k, v in ART.items()}
        self.assertEqual(A.Pictures(rom([(0, 0, 0, 0)], COLORS, moved, bank=5)).picture(0).px[:16], bytes([1] * 8 + [2] * 8))

    def test_boss_cells(self):
        p = A.Pictures(rom([(0x80, 0, 0, 0)], COLORS, ART, boss=[(0, 1, 1, 0, 0)], boss_map=(1, 0xFE, 3, 0, 0xFF)))
        pic = p.picture(0)
        self.assertEqual((pic.w, pic.h), (24, 16))
        self.assertEqual([pic.px[y * 24 * 8 + x * 8] for y in (0, 1) for x in (0, 1, 2)], [2, 0, 0, 0, 1, 0])
        self.assertEqual(pic.colors[1], (255, 255, 255))

    def test_not_a_load(self):
        d = bytearray(rom([(0, 0, 0, 0)], COLORS, ART))
        d[lorom(A.SITES["palette"])] = 0xEA
        with self.assertRaises(A.PictureError):
            A.Pictures(bytes(d))


class VerdictTest(unittest.TestCase):
    def test_verdicts(self):
        van = A.Pictures(rom([(0, 0, 0, 0), (0, 0, 0, 0x82), (0, 0, 4, 0), (0, 0, 8, 0), (0, 0, 0, 0)], COLORS, ART))
        mod = A.Pictures(rom([(0, 0, 0, 0), (0, 0, 0, 0), (0, 1, 0, 0), (0, 0, 0, 1), (0x40, 0, 0, 0)], COLORS,
                             {**ART, 0x038800: flat(2, 4) + flat(1, 4)}))
        self.assertEqual({i: v[:2] for i, v in A.verdicts(mod, van, 5).items()},
                         {0: ("same", 0), 1: ("asset", 0), 2: ("recolor", 0), 3: ("new", None)})

    def test_vanilla_changes_nothing(self):
        path = F4.vanilla_rom_path()
        if not os.path.exists(path):
            self.skipTest("no vanilla ROM")
        with open(path, "rb") as f:
            p = A.Pictures(f.read())
        self.assertEqual({v[0] for v in A.verdicts(p, p).values()}, {"same"})


if __name__ == "__main__":
    unittest.main()
