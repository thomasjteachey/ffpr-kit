"""tools/snes_world.py: a mod's world map cells in the remaster's tiles."""
import collections
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import prdata as P  # noqa: E402
import snes_world as W  # noqa: E402

SEA, GRASS, HILL, PASS, CAVE, OWN = range(6)
LOOKS = [(bytes([n] * 4), 0) for n in range(6)]
LOOKS[PASS] = (LOOKS[HILL][0], 0x13)             # drawn as a hill, walked as open ground


class World(unittest.TestCase):
    def setUp(self):
        self.van = bytes([SEA] * 100 + [GRASS] * 50 + [HILL] * 30 + [PASS] * 20).ljust(W.SIZE ** 2, bytes([SEA]))

    def test_a_number_goes_by_its_picture_and_the_nearest_properties(self):
        mod = list(LOOKS)
        mod[CAVE] = (LOOKS[HILL][0], 0x11)
        found = W.twins(bytes([SEA, GRASS, CAVE, OWN]), LOOKS, mod, collections.Counter(self.van))
        self.assertEqual(found, {SEA: SEA, GRASS: GRASS, CAVE: PASS})

    def test_changed_cells_take_the_values_of_their_twin_on_every_layer(self):
        doc = {"layers": [{"data": [10 + n for n in self.van]}, {"layers": [{"data": [n == SEA for n in self.van]}]},
                          {"data": [1, 2, 3]}]}
        mod = bytearray(self.van)
        mod[0], mod[1], mod[2] = GRASS, CAVE, OWN
        known, unknown = W.redraw([doc], self.van, bytes(mod), {SEA: SEA, GRASS: GRASS, CAVE: HILL})
        self.assertEqual((known, unknown), ([0, 1], [2]))
        self.assertEqual(doc["layers"][0]["data"][:4], [10 + GRASS, 10 + HILL, 10 + SEA, 10 + SEA])
        self.assertEqual(doc["layers"][1]["layers"][0]["data"][:4], [False, False, True, True])
        self.assertEqual(doc["layers"][2]["data"], [1, 2, 3])

    @unittest.skipUnless(os.path.exists(P.VANILLA_ROM), "no ROM")
    def test_the_untouched_game_changes_nothing(self):
        with open(P.VANILLA_ROM, "rb") as f:
            rom = f.read()[-0x300000:]
        self.assertEqual(W.port(rom, rom, log=lambda *a: None), {})
        self.assertEqual([len(W.tiles(rom, w)[0]) for w in (0, 1)], [W.SIZE ** 2] * 2)


if __name__ == "__main__":
    unittest.main()
