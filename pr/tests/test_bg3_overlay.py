"""A mod's new SNES BG3 layers as pictures over PR rooms (tools/snes_bg3_overlay.py, drawn by PrKit's RoomOverlays):
which maps get a picture, the blend fit, and the package the port writes. Offline: no ROM, no emulator.

    .venv/Scripts/python -m unittest tests.test_bg3_overlay -v
"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import snes_bg3_overlay as O  # noqa: E402


def props(bg3_layout, bg3_gfx=0):
    return {"layouts": [1, 2, bg3_layout], "graphic_sets": [0, 0, 0, bg3_gfx], "bg1_size": (64, 64)}


class Bg3Maps(unittest.TestCase):
    def run_maps(self, mod, van):
        def fake(rom, m, *_):
            if m not in rom:
                raise IndexError(m)
            return rom[m]
        with mock.patch.object(O.SM, "properties", side_effect=fake):
            return O.bg3_maps(mod, van, maps=range(5))

    def test_a_new_layer_is_drawn(self):
        # a mod's Cave to the Ancient Castle: layout 245, graphics 81 where vanilla had no BG3
        draw, skipped = self.run_maps({1: props(245, 81), 2: props(0)}, {1: props(0), 2: props(0)})
        self.assertEqual((draw, skipped), ([1], []))

    def test_a_changed_vanilla_layer_is_left_to_the_pr_tiles(self):
        draw, skipped = self.run_maps({1: props(30, 5), 2: props(31, 6)}, {1: props(30, 5), 2: props(40, 6)})
        self.assertEqual((draw, skipped), ([], [2]))

    def test_a_layer_the_mod_removed_is_not_drawn(self):
        draw, skipped = self.run_maps({1: props(0)}, {1: props(30)})
        self.assertEqual((draw, skipped), ([], []))

    def test_missing_slots_are_skipped(self):
        draw, _ = self.run_maps({3: props(9)}, {3: props(0)})
        self.assertEqual(draw, [3])


class Blend(unittest.TestCase):
    def fit(self, screen_of):
        rng = np.random.default_rng(7)
        under = rng.integers(0, 32, (8, 8, 3))
        bg3 = rng.integers(0, 32, (8, 8, 3))
        shown = np.ones((8, 8), bool)
        errs = O.blend_errors(screen_of(under, bg3), under, bg3, shown)
        return min(errs, key=errs.get), errs

    def test_half(self):
        # FF VI's water: screen = (under + BG3) / 2
        best, errs = self.fit(lambda u, b: (u + b) // 2)
        self.assertEqual(best, "half")
        self.assertEqual(errs["half"], 0.0)

    def test_opaque_and_add(self):
        self.assertEqual(self.fit(lambda u, b: b)[0], "opaque")
        self.assertEqual(self.fit(lambda u, b: np.minimum(31, u + b))[0], "add")

    def test_only_shown_pixels_count(self):
        under = np.zeros((2, 2, 3), int)
        bg3 = np.full((2, 2, 3), 20)
        screen = bg3.copy()
        screen[0, 0] = 0   # a pixel BG1 covers: not BG3's
        shown = np.array([[False, True], [True, True]])
        self.assertEqual(O.blend_errors(screen, under, bg3, shown)["opaque"], 0.0)


class SpriteOrder(unittest.TestCase):
    """A mod's pool: the SNES draws BG3 over the party (half blend), so a character in it is under the water"""
    def frames(self, over):
        blank = np.zeros((4, 4, 3), int)
        floor = np.full((4, 4, 3), 6)
        bg3 = np.full((4, 4, 3), 10)
        no_bg3 = floor.copy()
        no_bg3[1:3, 1:3] = (24, 4, 4)   # the party
        under = (floor + bg3) // 2
        screen = (no_bg3 + bg3) // 2 if over else np.where((no_bg3 != floor).any(-1, keepdims=True), no_bg3, under)
        return screen, no_bg3, floor, bg3, blank

    def test_over(self):
        self.assertIs(O.sprite_order(*self.frames(True)), True)

    def test_under(self):
        self.assertIs(O.sprite_order(*self.frames(False)), False)

    def test_no_sprite_on_bg3(self):
        screen, no_bg3, floor, bg3, blank = self.frames(True)
        self.assertIsNone(O.sprite_order(screen, no_bg3, floor, blank, blank))   # BG3 empty here

    def test_covered_cells(self):
        rgba = np.zeros((64, 96, 4), np.uint8)
        rgba[16:48, 16:80, 3] = 128   # cells 1-4 x 1-2
        cells = O.covered_cells(rgba)
        self.assertTrue(cells and all(1 <= x <= 4 and 1 <= y <= 2 for x, y in cells))
        self.assertEqual(O.covered_cells(np.zeros((32, 32, 4), np.uint8)), [])


class Animation(unittest.TestCase):
    def test_a_cycle_of_holds(self):
        keys = [2] * 3 + ([0] * 8 + [1] * 8 + [2] * 8) * 2 + [0] * 8 + [1] * 3   # starts mid-hold
        start, period, timeline = O.cycle(keys)
        self.assertEqual((start, period), (3, 24))
        self.assertEqual(timeline, [(0, 8), (1, 8), (2, 8)])
        self.assertEqual(O.moments(start, period, timeline), [(0, 4), (1, 12), (2, 20)])

    def test_a_picture_shown_twice_in_a_cycle(self):
        keys = ([5] * 4 + [6] * 4 + [7] * 4 + [6] * 4) * 4   # ping-pong: 5 6 7 6
        start, period, timeline = O.cycle(keys)
        self.assertEqual(period, 16)
        self.assertEqual([k for k, _ in timeline], [0, 1, 0, 2])   # from the first change: 6 7 6 5
        self.assertEqual(O.moments(start, period, timeline), [(0, 2), (1, 6), (2, 14)])   # each picture once

    def test_still_or_no_cycle(self):
        self.assertIsNone(O.cycle([3] * 40))
        self.assertIsNone(O.cycle(list(range(40))))   # a scroll: always new

    def test_crop_to_cells(self):
        a = np.zeros((64, 64, 4), np.uint8)
        b = np.zeros((64, 64, 4), np.uint8)
        a[20:24, 40:44, 3] = 128   # cell 2, 1
        b[50:52, 18:20, 3] = 128   # cell 1, 3
        (ca, cb), x0, y0 = O.crop([a, b])
        self.assertEqual((x0, y0), (1, 1))
        self.assertEqual(ca.shape, (48, 32, 4))
        self.assertEqual(int(ca[20 - 16:24 - 16, 40 - 16:44 - 16, 3].min()), 128)
        self.assertEqual(int(cb[50 - 16, 18 - 16, 3]), 128)


class Placement(unittest.TestCase):
    def test_ff6_screen_origin(self):
        # the party centred on screen (x 120..135, its cell's left edge at 120) on cell 19 with scroll 192: map x 304
        my, mx = O.map_px(np.array([0]), np.array([120]), (192, 672), O.Ff6, 1024, 1024)
        self.assertEqual((int(mx[0]), int(my[0])), (304, 673))
        my, mx = O.map_px(np.array([0]), np.array([0]), (0, 0), O.Ff6, 1024, 1024)
        self.assertEqual((int(mx[0]), int(my[0])), (1016, 1))   # wraps


class Package(unittest.TestCase):
    def test_entries_per_pr_room(self):
        rgba = np.zeros((32, 32, 4), np.uint8)
        rgba[0:16, 0:20] = (40, 80, 160, 128)   # cell 0, 0 covered whole
        rooms = {401: [("Map_30801_1", 508, 0, 4, 0), ("Map_30801_3", 510, 0, 2, 1)],
                 402: [("Map_30801_4", 511, 0, 0, 0), ("Map_30801_3", 510, 0, 9, 3)]}
        logs = []
        with tempfile.TemporaryDirectory() as out, \
                mock.patch("mod_maps._bytes", return_value=b""), \
                mock.patch("mod_maps.vanilla_tables", return_value=None), \
                mock.patch("mod_maps.locate", return_value=(SimpleNamespace(props=None), None)), \
                mock.patch.object(O, "bg3_maps", return_value=([401, 402], [77])), \
                mock.patch.object(O, "pr_rooms", side_effect=lambda m: rooms[m]), \
                mock.patch.object(O.SM, "properties", return_value={"bg1_size": (2, 2)}), \
                mock.patch.object(O, "capture", side_effect=lambda mod, m, size, log: (
                    ([rgba] if m == 401 else [rgba, rgba[::-1].copy()]), (None if m == 401 else [(0, 8), (1, 8)]),
                    "half", ["fit half 0.16"], 16)), \
                mock.patch.object(O, "covers_sprites", side_effect=lambda rom, m, cell, blend: m == 402) as probe:
            entries = O.port("mod.sfc", out, log=logs.append, vanilla_path="van.sfc")
            with open(os.path.join(out, O.PACKAGE), encoding="utf-8") as f:
                pkg = json.load(f)
            self.assertTrue(os.path.exists(os.path.join(out, "room_overlays", "snes_401.png")))
            self.assertTrue(os.path.exists(os.path.join(out, "room_overlays", "snes_402.png")))
            self.assertTrue(os.path.exists(os.path.join(out, "room_overlays", "snes_402_1.png")))
            self.assertFalse(os.path.exists(os.path.join(out, "room_overlays", "snes_401_1.png")))
        self.assertEqual(pkg["overlays"], entries)
        anim = {e["pr_map"]: (e.get("frames"), e.get("timeline")) for e in entries}
        self.assertEqual(anim[508], (None, None))
        self.assertEqual(anim[511], (["room_overlays/snes_402.png", "room_overlays/snes_402_1.png"], [[0, 8], [1, 8]]))
        got = {e["pr_map"]: (e["snes_map"], e["x"], e["y"], e["blend"], e["png"]) for e in entries}
        # a room two SNES maps claim keeps the one it pairs best with (lower rank)
        self.assertEqual(got, {508: (401, 0, 4, "half", "room_overlays/snes_401.png"),
                               510: (401, 0, 2, "half", "room_overlays/snes_401.png"),
                               511: (402, 0, 0, "half", "room_overlays/snes_402.png")})
        self.assertEqual([e["pr_map"] for e in entries], [508, 510, 511])
        self.assertTrue(any("SNES map 77" in line for line in logs))

    def test_nothing_new_removes_an_old_package(self):
        with tempfile.TemporaryDirectory() as out, \
                mock.patch("mod_maps._bytes", return_value=b""), \
                mock.patch("mod_maps.vanilla_tables", return_value=None), \
                mock.patch("mod_maps.locate", return_value=(SimpleNamespace(props=None), None)), \
                mock.patch.object(O, "bg3_maps", return_value=([], [])):
            old = os.path.join(out, O.PACKAGE)
            with open(old, "w", encoding="utf-8") as f:
                f.write("{}")
            self.assertEqual(O.port("mod.sfc", out, log=lambda s: None, vanilla_path="van.sfc"), [])
            self.assertFalse(os.path.exists(old))


if __name__ == "__main__":
    unittest.main()
