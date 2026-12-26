"""FF VI's battle animations read from a ROM (tools/ff6_battle_anim.py), on a made-up cartridge."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from ff6_battle_anim import BattleAnims, FRAME_POINTERS, REGION, TABLES, rom_offset  # noqa: E402


def cartridge(region):
    rom = bytearray(0x300000)
    rom[REGION] = region

    def put(address, *data):
        rom[rom_offset(address):rom_offset(address) + len(data)] = bytes(data)

    put(TABLES["properties"] + 6 * 5, 1, 2, 7, 0, 1, 1)                 # animation 5: one frame, tile map 2, first frame 7
    put(TABLES["maps"] + 2 * 64, 3, 0, 3, 0x40)                          # its first 16x16 cell: tile 3, and mirrored
    put(FRAME_POINTERS[region] + 2 * 7, 0x10, 0, 0x14, 0)                # frame 7: D1/0010 to D1/0014
    put(TABLES["frames"] + 0x10, 0x12, 0x00, 0x20, 0x40)                 # cell 0 at (16, 32), and at (32, 0) mirrored
    put(TABLES["tiles_3bpp"] + 24 * 3, 0x80)                             # tile 3: its first pixel is colour 1
    put(TABLES["palettes"] + 16 * 4 + 2, 0x1F, 0)                        # palette 4, colour 1: red
    put(TABLES["entries"], 0x00, 0x90, 0x10, 0x90, 0x00, 0x90)
    return bytes(rom)


class BattleAnimations(unittest.TestCase):
    def test_a_frame_places_its_cells_and_mirrors_them(self):
        for region in FRAME_POINTERS:                                    # Japan, US: the frame pointers moved
            with self.subTest(region=region):
                frames = BattleAnims(cartridge(region)).sprites(5, palette=4)
                self.assertEqual(len(frames), 1)
                drawn = {(x, y) for y in range(64) for x in range(64) if frames[0].getpixel((x, y))[3]}
                self.assertEqual(drawn, {(16, 32), (31, 32), (47, 0), (32, 0)})
                self.assertEqual(frames[0].getpixel((16, 32)), (255, 0, 0, 255))

    def test_a_2bpp_animation_is_refused(self):
        rom = bytearray(cartridge(0))
        rom[rom_offset(TABLES["properties"] + 6 * 5)] |= 0x80
        with self.assertRaises(ValueError):
            BattleAnims(bytes(rom)).sprites(5, palette=4)

    def test_entries_name_the_motion_of_each_graphic_slot(self):
        self.assertEqual(BattleAnims(cartridge(1)).entries(3), [0x9000, 0x9010, 0x9000])


if __name__ == "__main__":
    unittest.main()
