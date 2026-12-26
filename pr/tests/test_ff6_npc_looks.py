"""tools/ff6_npc_looks.py on sheets made up here: no ROM, no game."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import color_grade  # noqa: E402
import ff6_npc_looks as F  # noqa: E402
import snes_charsprites as C  # noqa: E402

GUARD, SOLDIER, FLAME, SKELETON, NOBODY = 54, 59, 112, 71, 99     # figures, an object, a still, one without a known group


def tile(numbers):
    """64 color numbers -> a 4bpp tile."""
    out = bytearray(32)
    for y in range(8):
        for x in range(8):
            n = numbers[8 * y + x]
            for plane, at in enumerate((0, 1, 16, 17)):
                out[2 * y + at] |= (n >> plane & 1) << (7 - x)
    return bytes(out)


def drawing(seed, tiles=181, blank=()):
    r = random.Random(seed)
    return [[0] * 64 if t in blank else [r.randrange(1, 16) for _ in range(64)] for t in range(tiles)]


def sheet(tiles, numbers=range(16)):
    return b"".join(tile([list(numbers)[n] for n in t]) for t in tiles)


def palette(seed):
    r = random.Random(seed)
    return b"".join((r.randrange(1, 0x7FFF)).to_bytes(2, "little") for _ in range(16))


class NpcLooks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rom = bytearray(0x300000)
        cls.drawn = {s: drawing(s, blank=(0,) if s == FLAME else ()) for s in
                     (GUARD, SOLDIER, FLAME, SKELETON, NOBODY)}
        for k, s in enumerate(range(F.SPRITES)):
            at = 0x100000 + 0x1800 * k
            rom[0xD0F2 + 2 * s:0xD0F4 + 2 * s] = (at & 0xFFFF).to_bytes(2, "little")
            rom[0xD23C + 2 * s] = 0xC0 + (at >> 16)
            if s in cls.drawn:
                rom[at:at + 181 * 32] = sheet(cls.drawn[s])
        for p in range(8):
            rom[C.PALETTES + 0x20 * p:C.PALETTES + 0x20 * p + 0x20] = palette(p)
        cls.rom = bytes(rom)

    def looks(self, sheets, palettes, redrawn=()):
        groups = {GUARD: {"guard_c00": 1, "guard_c01": 2}, SOLDIER: {"soldier": 3}, FLAME: {"flame": 6},
                  SKELETON: {"skeleton": 4}}
        return F.Looks(self.rom, lambda g: list(F.WALK) + ["HandUp_00", "NoSuchPose_00"], lambda s: groups[s],
                       sheets.get, palettes.get, redrawn)

    def test_the_games_own(self):
        looks = self.looks({200: sheet(self.drawn[GUARD])}, {5: palette(2)}, redrawn={"soldier"})
        look = looks.walker(200, 5)
        self.assertEqual((look.kind, look.group, look.figure), ("game", "guard_c01", GUARD))

    def test_a_group_the_mod_redraws_for_another(self):
        look = self.looks({200: sheet(self.drawn[SOLDIER])}, {0: palette(3)}, redrawn={"soldier"}).walker(200, 0)
        self.assertEqual((look.kind, look.group, look.like), ("copy", None, "soldier"))

    def test_the_games_drawing_in_other_colors(self):
        turned = [0] + [n % 15 + 1 for n in range(1, 16)]         # the mod's palette holds its colors in another order
        look = self.looks({200: sheet(self.drawn[SOLDIER], turned)}, {0: palette(77)}).walker(200, 0)
        self.assertEqual((look.kind, look.like, look.frames), ("repaint", "soldier", None))
        old, new = C.palette(palette(3)), C.palette(palette(77))
        self.assertEqual(look.pairs, [(tuple(old[i]), tuple(new[turned[i]])) for i in range(1, 16)])
        self.assertEqual(bytes(color_grade.apply(look.grade(), bytes((9, 9, 9, 0)))), bytes((9, 9, 9, 0)))

    def test_the_mods_drawing(self):
        mine = [t if i % 3 else drawing(9)[i] for i, t in enumerate(self.drawn[GUARD])]      # a third drawn anew
        look = self.looks({200: sheet(mine), 201: sheet(drawing(8))}, {0: palette(1)}).walker(200, 0)
        self.assertEqual((look.kind, look.like), ("own", "guard_c00"))
        self.assertIn("HandUp_00", look.frames)
        self.assertNotIn("NoSuchPose_00", look.frames)
        look = self.looks({201: sheet(drawing(8))}, {0: palette(1)}).walker(201, 0)
        self.assertEqual((look.kind, look.like, set(look.frames)), ("own", "mo_ff6_n008_c00", set(F.WALK)))

    def test_no_drawing_of_the_games_is_handed_out(self):
        look = self.looks({200: sheet(self.drawn[NOBODY])}, {0: palette(1)}).walker(200, 0)
        self.assertEqual((look.kind, look.frames), ("none", None))

    def test_objects(self):
        looks = self.looks({200: sheet(self.drawn[FLAME]), 201: bytes(0x1000)}, {0: palette(70)})
        look = looks.object(200, 0, 4)
        self.assertEqual((look.kind, look.like), ("repaint", "flame"))
        nothing = looks.object(201, 0, 1)
        self.assertEqual((nothing.kind, set(nothing.frames), any(nothing.frames["Default_00"])), ("own", {"Default_00"}, False))
        self.assertEqual(len(F.object_frames(sheet(self.drawn[FLAME]), palette(1), 4)["Default_03"]), 16 * 16 * 4)

    def test_stills(self):
        looks = self.looks({200: sheet(self.drawn[SKELETON]), 201: sheet(drawing(8))}, {0: palette(4), 1: palette(70)})
        self.assertEqual([(k.kind, k.like) for k in (looks.still(200, 0), looks.still(200, 1))],
                         [("game", "skeleton"), ("repaint", "skeleton")])
        self.assertEqual(looks.walker(200, 0).kind, "none")
        mine = looks.still(201, 0)
        self.assertEqual((mine.kind, set(mine.frames), len(set(mine.frames.values()))), ("own", set(F.WALK), 1))

    def test_things_keep_the_picture_they_stand_in(self):
        full, empty = bytes([1, 2, 3, 255] * 1024), bytes(4096)
        frames = {n: empty for n in F.WALK}
        frames.update(Default_00=full, WalkB_00=full)
        out = F.things(frames)
        self.assertEqual([n for n in F.WALK if any(out[n])], ["WalkB_00", "WalkB_01", "WalkB_02"])
        self.assertIs(F.things({n: full for n in F.WALK})["Default_00"], full)


if __name__ == "__main__":
    unittest.main()
