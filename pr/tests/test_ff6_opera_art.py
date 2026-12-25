"""The opera's sheets with a mod's frames and thing (pr/tools/ff6_opera_art.py), on a made-up sheet; on the real ones
when the game is here. Runs as python -m unittest."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import ff6_opera_art as O  # noqa: E402

RED, PINK, BLUE = b"\xff\0\0\xff", bytes([233, 75, 144, 255]), b"\0\0\xff\xff"


def flat(color, w=O.FRAME, h=O.FRAME):
    return color * (w * h)


def at(picture, x, y):
    w, _, px = picture[:3]
    return px[(y * w + x) * 4:][:4]


class Sheets(unittest.TestCase):
    def test_acts(self):
        self.assertEqual(O.act("Dwalk_02"), ("front2", False))
        self.assertEqual(O.act("Dwalk_03"), ("front1", False))         # a still one with her eyes closed
        self.assertEqual(O.act("WalkR_00"), ("side0", True))
        self.assertEqual(O.act("Rsingeyeclose_01"), ("sing1", True))
        self.assertEqual(O.act("WalkL_01_w"), ("side1", False))
        self.assertEqual(O.act("Fall_00"), ("lying", False))
        self.assertIsNone(O.act("shadow"))

    def test_redrawn(self):
        sheet = (64, 32, flat(BLUE, 64), {"Default_00": [0, 0, 32, 32], "shadow": [32, 0, 32, 32]})
        asked = []
        new = O.redrawn(sheet, lambda a, m: asked.append((a, m)) or flat(RED))
        self.assertEqual(asked, [("front0", False)])
        self.assertEqual((at(new, 5, 5), at(new, 40, 5)), (RED, BLUE))
        self.assertEqual(at(O.redrawn(sheet, lambda a, m: flat(RED), white=True), 5, 5), b"\xff" * 4)

    def test_prop(self):
        flowers = bytearray(16 * 16 * 4)
        icon = bytearray(18 * 16 * 4)
        for y in range(4, 14):
            for x in range(2, 12):
                flowers[(y * 16 + x) * 4:(y * 16 + x) * 4 + 4] = PINK
                icon[((y + 1) * 18 + x) * 4:((y + 1) * 18 + x) * 4 + 4] = PINK
        icon[(2 * 18 + 16) * 4:(2 * 18 + 16) * 4 + 4] = BLUE                       # the arrow
        pictures = {O.BOUQUET: (16, 16, bytes(flowers)), O.FLASH: (16, 16, bytes(flowers)), O.THROW: (18, 16, bytes(icon))}
        got = O.prop(pictures, (4, 4, flat(RED, 4, 4)))
        self.assertEqual((at(got[O.BOUQUET], 8, 8), at(got[O.BOUQUET], 2, 4)), (RED, b"\0" * 4))
        self.assertEqual(at(got[O.FLASH], 8, 8), b"\xff" * 4)
        self.assertEqual((at(got[O.THROW], 8, 9), at(got[O.THROW], 16, 2), at(got[O.THROW], 2, 5)), (RED, BLUE, b"\0" * 4))

    def test_fitted(self):
        self.assertEqual(O.fitted((32, 32, flat(RED)), 16, 16), (16, 16, flat(RED, 16, 16)))


class GameSheets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import pr_art
        try:
            cls.art = pr_art.GameArt()
            there = cls.art.bundle(O.GROUP)
        except (OSError, SystemExit, TypeError) as e:
            raise unittest.SkipTest(f"no game here ({e})")
        if not there:
            raise unittest.SkipTest("no opera bundle here")
        cls.sheets = O.sheets(cls.art, [t for ts in O.SHEETS.values() for t in ts] + [O.BOUQUET, O.FLASH, O.THROW])

    def test_every_frame_is_known(self):
        for role, textures in O.SHEETS.items():
            for t in textures:
                frames = self.sheets[t][3]
                self.assertTrue(frames, t)
                self.assertEqual([n for n in frames if not O.act(n)], ["shadow"] if t == "chr_doraqu_opera01" else [], t)

    def test_the_bouquet_is_found(self):
        got = O.prop(self.sheets, (10, 12, flat(BLUE, 10, 12)))
        for name, (w, h, px) in got.items():
            self.assertEqual((w, h), self.sheets[name][:2], name)
            self.assertFalse([1 for i in range(0, len(px), 4) if px[i + 3] and px[i] > 200 and px[i + 1] < 130], name)
        # the arrow is still in the button's picture
        arrow = sum(1 for a, b in zip(got[O.THROW][2][::4], self.sheets[O.THROW][2][::4]) if a == b and a)
        self.assertGreater(arrow, 20)
        maria = O.held(self.sheets["chr_maria_opera01"], None, (10, 12, flat(BLUE, 10, 12)))
        for name in O.HOLDS:
            x, y, w, h = self.sheets["chr_maria_opera01"][3][name]
            blue = sum(at(maria, x + i, y + j) == BLUE for i in range(w) for j in range(h))
            self.assertEqual(blue, 120, name)


if __name__ == "__main__":
    unittest.main()
