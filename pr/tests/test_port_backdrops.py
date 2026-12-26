"""tools/color_grade.py and tools/port_backdrops.py: a mod's battle backgrounds that are the game's drawings in other
colors, and the places that show them.

    .venv/Scripts/python -m unittest tests.test_port_backdrops -v
"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import color_grade as G  # noqa: E402

try:
    import ff6snes as S
    import port_backdrops as B
    import prdata as P
    ROM = os.path.exists(P.VANILLA_ROM)
except (ImportError, OSError):
    ROM = False


class ColorGrade(unittest.TestCase):
    PAIRS = [((200, 40, 40), (40, 40, 200)), ((40, 160, 40), (40, 160, 40))]

    def test_near_colors_follow_the_palette(self):
        import numpy as np
        out = G.move(np.array([[200, 40, 40], [180, 50, 50], [40, 160, 40], [60, 170, 60]]), self.PAIRS).tolist()
        self.assertLessEqual(max(abs(a - b) for a, b in zip(out[0], (40, 40, 200))), 1)    # a palette color: its own change
        self.assertGreater(out[1][2], out[1][0] + 80)                                      # a shade of it: the same way
        self.assertEqual(out[2:], [[40, 160, 40], [60, 170, 60]])                          # the other color's shades stay

    def test_a_repeated_color_takes_the_mean(self):
        import numpy as np
        out = G.move(np.array([[100, 100, 100]]), [((100, 100, 100), (60, 60, 60)), ((100, 100, 100), (140, 140, 140))])[0]
        self.assertTrue(all(95 <= v <= 105 for v in out.tolist()))

    def test_table_keeps_black_and_see_through(self):
        text = G.pack(G.table([((200, 40, 40), (255, 255, 255))]))
        px = bytes([200, 40, 40, 255, 0, 0, 0, 255, 200, 40, 40, 0, 200, 40, 40, 90])
        out = G.apply(text, px)
        self.assertGreater(min(out[:3]), 225)
        self.assertEqual(out[4:12], px[4:12])
        self.assertEqual(out[12:15], out[:3])
        self.assertEqual(out[15], 90)

    def test_no_change_is_no_change(self):
        text = G.pack(G.table([((c, c, c), (c, c, c)) for c in range(0, 256, 32)]))
        px = bytes(v for c in ((13, 200, 77), (255, 255, 255), (1, 2, 3)) for v in (*c, 255))
        self.assertLessEqual(max(abs(a - b) for a, b in zip(G.apply(text, px), px)), 2)


@unittest.skipUnless(ROM, "no vanilla ROM and tables")
class Backdrops(unittest.TestCase):
    """A made-up mod on vanilla's image: two entries past the game's, at a place of its own in the ROM."""
    ENTRIES, PALETTES, WORLD = 0x3F0000, 0x3F0400, 0x3F3000

    def setUp(self):
        import snes_art
        us = S.rom_bytes(P.VANILLA_ROM)
        self.img = bytearray(us.ljust(0x400000, b"\0"))
        self.img[self.ENTRIES:self.ENTRIES + 6 * 56] = us[snes_art.BG_TABLE:snes_art.BG_TABLE + 6 * 56]
        self.img[self.PALETTES:self.PALETTES + 0x60 * 0x40] = us[snes_art.BG_PALS:snes_art.BG_PALS + 0x60 * 0x40]
        self.img[self.WORLD:self.WORLD + 16] = us[B.WORLD_TABLE:B.WORLD_TABLE + 16]
        grass = us[snes_art.BG_TABLE:snes_art.BG_TABLE + 6]
        # 60: entry 0's drawing, red and blue swapped; 61: entry 0 as it is
        self.img[self.ENTRIES + 6 * 60:self.ENTRIES + 6 * 60 + 6] = grass[:5] + bytes([0x50])
        self.img[self.ENTRIES + 6 * 61:self.ENTRIES + 6 * 61 + 6] = grass
        for i, (r, g, b) in enumerate(snes_art.background_palette(us, grass[5] & 0x7F)):
            v = b >> 3 | g >> 3 << 5 | r >> 3 << 10
            self.img[self.PALETTES + 0x60 * 0x50 + 2 * i:self.PALETTES + 0x60 * 0x50 + 2 * i + 2] = v.to_bytes(2, "little")

    def mod(self, **extra):
        data = bytes(self.img)
        S.EXTENDED[id(data)] = {"_image": data, **extra}
        self.addCleanup(S.EXTENDED.pop, id(data), None)

        class Rom:
            pass
        rom = Rom()
        rom.data = data
        return rom

    def tables(self, rom):
        return B.Tables(rom.data, self.ENTRIES, self.PALETTES, 62, self.WORLD)

    def registered(self):
        rom = self.mod()
        S.EXTENDED[id(rom.data)].update(battle_backgrounds=self.tables(rom), battle_backgrounds_file="looks.json")
        return rom

    def test_a_profile_without_tables_changes_nothing(self):
        rom, tables = self.mod(), {}
        self.assertEqual(B.port(None, rom, tables, None, print), {})
        self.assertEqual((tables, B.rows(rom)), ({}, B.pr_rows()))

    def test_entries(self):
        rom = self.registered()
        got = B.looks(rom)
        self.assertEqual((got[60].base, got[60].row), (0, "160"))
        self.assertEqual((got[61].row, got[61].pairs), (B.pr_rows()[0], []))     # the game's row as it stands
        self.assertEqual([b for b in got if b < 56 and got[b].pairs], [])        # the game's own entries: unchanged

    def test_places(self):
        at = B.MAP_PROPS + 33 * 50 + 2
        self.img[at] = self.img[at] & 0x80 | 60
        self.img[self.WORLD + 12] = 60      # the World of Ruin's ground 4
        rom, tables = self.registered(), {}
        with tempfile.TemporaryDirectory() as d:
            ids = B.port(None, rom, tables, d, lambda line: None)
            with open(os.path.join(d, "looks.json"), encoding="utf-8") as f:
                look = json.load(f)["backgrounds"]
        self.assertEqual(ids["battle_background_asset"], {160})
        self.assertEqual(tables["battle_background_asset"].rows[160]["asset_name"], "bg_ff6_01")
        self.assertEqual(look["160"]["asset"], "bg_ff6_01")
        van = S.Rom(P.VANILLA_ROM)
        self.assertEqual(B.map_look(van, rom, 50), "160")
        self.assertIsNone(B.map_look(van, rom, 51))
        for foot in ids["foot_information"]:
            self.assertEqual(tables["foot_information"].rows[foot]["battle_background_asset_id"], "160")
        self.assertTrue(ids["foot_information"])


if __name__ == "__main__":
    unittest.main()
