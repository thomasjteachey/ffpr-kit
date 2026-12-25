"""Rooms in a mod's own colors (tools/snes_room_colors.py), and the cells snes_rooms redraws on the remaster's maps.

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_snes_room_colors.py" -v
"""
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "tools")))
import color_grade as G  # noqa: E402
import numpy as np  # noqa: E402
import prdata as P  # noqa: E402
import snes_maps as SM  # noqa: E402
import snes_room_colors as C  # noqa: E402
import snes_rooms as R  # noqa: E402

HAVE = os.path.isdir(P.VANILLA) and os.path.exists(P.VANILLA_ROM)


def tiles(image, name, first, count=1024):
    return {"name": name, "image": image + ".png", "firstgid": first, "tilecount": count}


def one_layer(name, w, h):
    return {"type": "tilelayer", "name": name, "width": w, "height": h, "data": [9] * (w * h)}


class Every:
    """Every vanilla room's tiles, as far as a Model asks: the void's."""
    void = staticmethod(lambda: {("m", 0)})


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

    def test_a_rooms_colors(self):
        """The remaster's yellow cave for the SNES's purple one, in a mod's green; its lamp, which the mod left alone; the void."""
        yellow, dim, purple, green = (120, 100, 40), (60, 50, 20), (110, 80, 120), (40, 110, 40)
        lamp, void = (250, 220, 120), (30, 22, 8)
        own = np.array([yellow] * 40 + [dim] * 20 + [lamp] * 4 + [void] * 64, float)
        was = np.array([purple] * 60 + [(240, 200, 100)] * 4 + [(0, 0, 16)] * 64, float)
        now = np.array([green] * 60 + [(240, 200, 100)] * 4 + [(8, 8, 8)] * 64, float)
        pairs, before, after = C.fitted([(own, was, now)])
        to = {old: new for old, new, _ in pairs}
        self.assertEqual({old: n for old, _, n in pairs}, {yellow: 40, dim: 20, lamp: 4, void: 64})
        self.assertLess(after, before)
        self.assertGreater(to[yellow][1], max(to[yellow][0], to[yellow][2]) + 30, "green")
        self.assertLess(max(to[dim]), max(to[yellow]) - 30, "what the remaster drew darker stays darker")
        self.assertEqual((to[lamp], to[void]), (lamp, (8, 8, 8)))
        self.assertEqual(C.fitted([(own, was, was)])[0], [], "the game's own look")

    def test_a_rooms_blocks(self):
        class Look:
            def signature(self, a, b):
                return (a, a, b or 0) * 16
        floor, other = (0, ("m", 5), 0, 0), (0, ("m", 9), 0, 0)
        drawn = R.picture
        R.picture = lambda cells, group: np.full((16, 48, 3), 7.0)
        try:
            own, was, now = C.blocks([[floor, other, floor]], "g", 1, 0, [[3, 4]], None, Look(), {floor: (1, 2, 3) * 16})
        finally:
            R.picture = drawn
        self.assertEqual(own.shape, (16, 3), "the first column is outside the map, the second a tile the SNES has none for")
        self.assertEqual((tuple(own[0]), tuple(was[0]), tuple(now[0])), ((7, 7, 7), (1, 2, 3), (4, 4, 0)))

    @unittest.skipUnless(HAVE, "needs pr/vanilla and the vanilla ROM")
    def test_a_vanilla_map_in_another_palette(self):
        us = SM.US
        import ff6snes
        rom = bytearray(ff6snes.rom_bytes(P.VANILLA_ROM))
        van = bytes(rom)
        self.assertEqual(C.recolored(van, us, van, maps=(176, 177)), [])
        self.assertFalse(C.own_look(van, us, 176, van, [177]), "the next room has its look")
        rom[us.props + 33 * 176 + 25] = 47
        mod = bytes(rom)
        self.assertEqual(C.recolored(mod, us, van, maps=(176, 177)), [176])
        self.assertTrue(C.own_look(mod, us, 176, van, [176, 177]))
        rooms = C.vanilla_rooms([176], van)
        self.assertEqual({m: [r.pr for r in found] for m, found in rooms.items()}, {176: ["Map_30670"]},
                         "map 214, its unused copy, doesn't keep it")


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

    def test_a_high_wall_is_drawn_to_its_top(self):
        class Look:
            def signature(self, a, b):
                return ((90, 80, 70) if a else (16, 16, 16)) * 16

            def key(self, a, b):
                return a
        near = R._reached([[1, 1, 1, 1], [1, 1, 1, 0]], 2, 1)
        self.assertEqual(near, {(1, 0), (2, 0), (3, 0), (1, 1), (2, 1), (3, 1)})
        m = R.Model([], Every, None)
        m.look, m.tiers = Look(), ["a tier"]
        m.collision = lambda a, b, prop: 0 if a == 2 else 1
        m.stack = lambda a, b, around, shape=None: ((0, ("m", a), 0, 0), 0)
        room = m.convert([[0]] * 2 + [[1]] * 6 + [[2]])
        self.assertEqual([row[0] for row in room.layers["GroundLayer"]], [("m", 0)] * 2 + [("m", 1)] * 6 + [("m", 2)],
                         "and the void's own tile as far")
        self.assertEqual([row[0] for row in room.collision], [1] * 8 + [0])

    def test_the_wall_behind_a_ledge(self):
        """A ledge's edge came from a room with the sky behind it; here the SNES has a wall there (its BG2)."""
        class Look:
            def signature(self, a, b):
                return ((90, 80, 70) if b else (0, 0, 0)) * 16
        half = bytes([200, 100, 50, 255] * 128 + [0] * 512)              # the ledge: its lower half (an atlas' rows go up)
        sheet = b"".join(half[y * 64:y * 64 + 64] + bytes([90, 80, 70, 255] * 16) for y in range(16))
        m = R.Model([], Every, "group")
        m.look = Look()
        layers = {n: [[0] * 3] for n in R.LAYERS}
        layers["GroundLayer"] = [[("m", 1), ("m", 0), ("m", 0)]]
        with mock.patch.object(R, "group_atlas", lambda group, name: (32, 16, sheet)), \
                mock.patch.object(Every, "void", staticmethod(lambda: set())):
            self.assertEqual(sorted(m._open((0, ("m", 0), 0, 0))), list(range(8)))
            self.assertEqual(m.backed([[1, 2, 3]], [[5, 5, 0]], layers), {(1, 0): ("m", 1)}, "but the sky stays the sky")
        thin = b"".join(bytes([90, 80, 70, 255] * 13 + [0] * 12 + [90, 80, 70, 255] * 16) for _ in range(16))     # 3 clear columns
        with mock.patch.object(R, "group_atlas", lambda group, name: (32, 16, thin)), \
                mock.patch.object(Every, "void", staticmethod(lambda: set())):
            m._opened.clear()
            self.assertEqual(m.backed([[1, 2, 3]], [[5, 5, 0]], layers), {(1, 0): ("m", 1)}, "no black line in a wall")

    def test_the_same_picture_in_the_groups_atlas(self):
        """A tile only another atlas has been seen with is drawn by the group's own atlas where that holds its picture."""
        def tiles(*colors):
            return 16 * len(colors), 16, b"".join(bytes([*c, 255]) * 16 for _ in range(16) for c in colors)
        here, there = tiles((10, 10, 10), (200, 0, 40)), tiles((201, 1, 40), (0, 0, 255))
        m = R.Model([], None, "group")
        m.textures = {"here"}
        carpet, water = (0, ("there", 0), 0, 0), (0, ("there", 1), 0, 0)
        m.shows = lambda a, b, ok=None: ok or m.ok
        m._ruled = lambda a, b, around, shape, vis, ok: (carpet, 1) if ok(carpet) else ((0, ("here", 0), 0, 0), 2)
        with mock.patch.object(R, "group_atlas", lambda group, name: here), \
                mock.patch.object(R, "atlas", lambda name: there), \
                mock.patch.object(R, "_group_entry", lambda name, group: {"name": name}), \
                mock.patch.dict(R._tiles_of, clear=True), mock.patch.dict(R._twins_of, clear=True):
            self.assertEqual((m.twin(("there", 0)), m.twin(("there", 1)), m.twin(0)), (("here", 1), None, 0))
            self.assertFalse(m.twins_ok(water))
            self.assertEqual(m.stack(1, 2, None), ((0, ("here", 1), 0, 0), 1), "better known than BG1 alone")

    def test_a_few_pixels_are_not_like_any_other_few(self):
        """Two tiles that are clear but for a few pixels are no pair for being clear together."""
        def dots(*pixels):
            sheet = bytearray(16 * 16 * 4)
            for i in pixels:
                sheet[i * 4:i * 4 + 4] = bytes((200, 160, 90, 255))
            return 16, 16, bytes(sheet)
        for mine, same in ((dots(0, 1, 2, 3), True), (dots(200, 201, 202, 203), False)):
            m = R.Model([], None, "group")
            m.textures = {"here"}
            with mock.patch.object(R, "group_atlas", lambda group, name: dots(0, 1, 2, 3)), \
                    mock.patch.object(R, "atlas", lambda name: mine), \
                    mock.patch.object(R, "_group_entry", lambda name, group: {"name": name}), \
                    mock.patch.dict(R._tiles_of, clear=True), mock.patch.dict(R._twins_of, clear=True):
                self.assertEqual(m.twin(("there", 0)), ("here", 0) if same else None)

    def test_a_table_on_the_back_layer(self):
        """A cell known by its BG1 tile alone takes what other cells with its BG2 tile have over them."""
        class Look:
            def signature(self, a, b):
                return ((90, 80, 70) if b else (0, 0, 0)) * 16

            def key(self, a, b):
                return a, b
        tier = R.Tiles()
        table = ("m", 9)
        for a, over in ((3, table), (4, table), (5, ("m", 8)), (6, ("m", 0)), (7, ("m", 0)), (8, ("m", 0))):   # 0: the void's black
            tier.add(a, 7, (0,) * 4, 0, (0, ("m", a), 0, over), 0)
        tier.add(1, 0, (0,) * 4, 0, (0, ("m", 1), 0, 0), 0)
        every = R.Tiles()
        every.void = Every.void
        m = R.Model([(("sets", 0), tier)], every, None, look=Look())
        self.assertEqual(m.stack(1, 7, None), ((0, ("m", 1), 0, table), 2))
        self.assertEqual(m.stack(1, 6, None)[0], (0, ("m", 1), 0, 0), "a BG2 tile no room has")

    def test_a_copy_without_the_rooms_beside(self):
        """The remaster splits a map into rooms: cells the mod kept are void on the copy of another room."""
        import mod_maps
        void, floor = ("m", 0), ("m", 1)
        base = [[((0, r, 0, 0), 1) for r in row] for row in ([floor, void, floor, void, void],)]
        b = mod_maps.Builder.__new__(mod_maps.Builder)
        b.R = types.SimpleNamespace(pr_cells=lambda pr: (base, None))
        mdl = types.SimpleNamespace(void=Every.void, drawn=lambda a, b: a != 0)
        pair = types.SimpleNamespace(pr="a", dx=0, dy=0)
        self.assertEqual(b.gaps(mdl, pair, [(0, 0), (2, 0)], [[1, 1, 1, 1, 0]], None), [(1, 0)], "among the changed ones only")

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
