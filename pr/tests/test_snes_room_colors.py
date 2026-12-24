"""Rooms in a mod's own colors (tools/snes_room_colors.py), and the cells snes_rooms redraws on the remaster's maps.

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_snes_room_colors.py" -v
"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "tools")))
import color_grade as G  # noqa: E402
import prdata as P  # noqa: E402
import snes_maps as SM  # noqa: E402
import snes_room_colors as C  # noqa: E402
import snes_rooms as R  # noqa: E402

HAVE = os.path.isdir(P.VANILLA) and os.path.exists(P.VANILLA_ROM)


def tiles(image, name, first, count=1024):
    return {"name": name, "image": image + ".png", "firstgid": first, "tilecount": count}


def one_layer(name, w, h):
    return {"type": "tilelayer", "name": name, "width": w, "height": h, "data": [9] * (w * h)}


class Colors(unittest.TestCase):
    def test_a_colors_weight(self):
        near = [((100, 80, 60), (60, 80, 100), 50), ((104, 84, 64), (104, 84, 64), 1)]
        out = G.move([(102, 82, 62)], near)[0]
        self.assertGreater(int(out[2]), int(out[0]), "the color the room shows most wins")
        plain = G.move([(102, 82, 62)], [p[:2] for p in near])[0]
        self.assertLess(int(out[0]), int(plain[0]))

    def test_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "room_colors.json")
            pairs = [((100, 80, 60), (60, 80, 100))]
            C.write(path, [(473, "Map_30680", "178", pairs, G.SOFT), (471, "Map_30670", "178", pairs, G.SOFT)])
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
            self.assertEqual(list(doc["rooms"]), ["471", "473"])
            self.assertEqual(doc["rooms"]["471"], {"map": "Map_30670", "grade": "178"})
            self.assertEqual(tuple(G.apply(doc["grades"]["178"], bytes((100, 80, 60, 255)))[3::4]), (255,))
            C.write(path, [])
            self.assertFalse(os.path.exists(path), "a build without such rooms leaves no old file")

    def test_a_converted_rooms_colors(self):
        class Look:                                     # the mod's cells: a blue floor where vanilla's is brown
            def signature(self, a, b):
                return ((60, 80, 130) if a else (0, 0, 0)) * 16
        floor, void = (0, ("m", 5), 0, 0), (0, ("m", 1), 0, 0)
        layers = {n: [[s[i] for s in (void, floor, floor, void)]] for i, n in enumerate(R.LAYERS)}
        room = R.Room(4, 1, layers, [[1, 0, 0, 1]], 0)
        known = {floor: (120, 85, 60) * 16, void: (16, 16, 16) * 16}
        pairs, before, after = C.fitted([(room, 0, 0, [[0, 1, 1, 0]], None)], Look(), known)
        self.assertEqual(sorted(pairs), [((16, 16, 16), (0, 0, 0), 32), ((120, 85, 60), (60, 80, 130), 32)],
                         "the floor's color and the void's place, by how many blocks show them")
        self.assertLess(after, before)
        self.assertEqual(C.fitted([(room, 0, 0, [[0, 1, 1, 0]], None)], Look(), {floor: (60, 80, 130) * 16})[0], [], "already so")

    @unittest.skipUnless(HAVE, "needs pr/vanilla and the vanilla ROM")
    def test_a_vanilla_map_in_another_palette(self):
        us = SM.US
        import ff6snes
        rom = bytearray(ff6snes.rom_bytes(P.VANILLA_ROM))
        van = bytes(rom)
        self.assertEqual(C.recolored(van, us, van, maps=(176, 177)), {})
        rom[us.props + 33 * 176 + 25] = 47
        found = C.recolored(bytes(rom), us, van, maps=(176, 177))
        self.assertEqual(list(found), [176])
        rows = C.vanilla_rooms(found, {"Map_30670": 471}, van)
        self.assertEqual([r[:3] for r in rows], [(471, "Map_30670", "176")], "map 214, its unused copy, doesn't keep it")


class Redrawn(unittest.TestCase):
    def test_an_atlas_is_its_image(self):
        self.assertEqual(R.atlas_of(tiles("map158", "map157", 1)), "map158")
        self.assertEqual(R.atlas_of({"name": "map024"}), "map024")

    def test_an_atlas_of_the_group_joins_the_map(self):
        tm = {"width": 2, "tilesets": [tiles("map105", "map105", 1)], "layers": [one_layer(n, 2, 1) for n in R.LAYERS]}
        coll = {"layers": [one_layer("coll", 2, 1)]}
        R._group_entries["a test's group"] = {"map024": tiles("map024", "map024", 1)}
        try:
            R._put_patch(tm, coll, {(1, 0): ((0, ("map024", 147), ("map999", 3), 0), 0)}, "a test's group")
        finally:
            del R._group_entries["a test's group"]
        self.assertEqual([(t["image"], t["firstgid"]) for t in tm["tilesets"]], [("map105.png", 1), ("map024.png", 1025)])
        self.assertEqual([lay["data"][1] for lay in tm["layers"]], [0, 1025 + 147, 9, 0], "an atlas of no map of the group: kept")
        self.assertEqual(coll["layers"][0]["data"], [9, 0])

    def test_a_gap_in_a_wall_is_that_wall(self):
        wall, floor = ("m", 7), ("m", 2)
        ground = [[wall, 0, wall], [floor, floor, 0]]
        layers = {n: ground if n == "GroundLayer" else [[0] * 3 for _ in range(2)] for n in R.LAYERS}
        out = R.Model([], None, None).filled([(1, 0), (2, 1)], layers, [[1, 1, 1], [0, 0, 0]], None)
        self.assertEqual(out, {(1, 0): (0, wall, 0, 0), (2, 1): (0, floor, 0, 0)})

    def test_a_maps_own_atlas_first(self):
        m = R.Model([], None, None)
        m.textures = {"own", "other"}
        self.assertIsNot(m.within({"own"}), m)
        self.assertIs(m.within({"own"}), m.within(["own"]))
        self.assertTrue(m.ok((0, ("other", 1), 0, 0)) and not m.within({"own"}).ok((0, ("other", 1), 0, 0)))


if __name__ == "__main__":
    unittest.main()
