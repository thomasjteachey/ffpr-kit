"""port_encounters.EncounterPorter.refit_changed_art: a monster the mod draws with another shape stands on its
SNES feet in its parties. A mod's Purple-D (vanilla's Storm Dragon, a 64x48 flier, on the top row) is drawn as
the 64x95 Blue Dragon; its party kept the Storm Dragon's place and hung off the top of the screen (Deck,
2026-12-19). The mod fights it in another formation and left the party's own one empty: the formation with
the same line-up places it. A monster with no formation placing it keeps the PR's place. Offline, seconds.

    .venv/Scripts/python -m unittest tests.test_refit_changed_art -v
"""
import os
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import port_encounters as E  # noqa: E402


class Table:
    def __init__(self, rows):
        self.rows = rows


def party(pid, slots):
    row = {"id": str(pid)}
    for k in range(1, 10):
        m, x, y = slots.get(k, (0, 0, 0))
        row.update({f"monster{k}": str(m), f"monster{k}_x_position": str(x), f"monster{k}_y_position": str(y)})
    return row


class RefitChangedArt(unittest.TestCase):
    def setUp(self):
        # PR monster 332 = SNES 331 (the dragon, new picture); 50 = SNES 49 (new picture, no formation); 60 = SNES 59
        # (same picture)
        self.mon = Table({332: {"monster_asset_id": "2331"}, 50: {"monster_asset_id": "2049"},
                          60: {"monster_asset_id": "7"}})
        vmon = Table({332: {"monster_asset_id": "90"}, 50: {"monster_asset_id": "5"}, 60: {"monster_asset_id": "7"}})
        self.mp = Table({368: party(368, {4: (332, 0, -10)}), 500: party(500, {5: (50, 3, 4), 6: (60, 1, 2)})})
        boxes = {331: (0, 1, 64, 96), 49: (0, 0, 64, 96), 59: (0, 0, 32, 32)}
        vboxes = {331: (0, 0, 64, 48), 49: (0, 0, 32, 32), 59: (0, 0, 32, 32)}
        forms = {367: [], 389: [(331, 6, 4)]}
        self.porter = E.EncounterPorter.__new__(E.EncounterPorter)
        self.porter.mp, self.porter.mod, self.porter.log = self.mp, None, lambda *a: None
        self.porter.changed = {"monster_party": set()}
        self.porter._boxes = dict(boxes)
        self.porter._sprites = None
        self.porter._lineups = {(332,): 389}
        self.patches = [mock.patch.object(E, "vanilla_box", vboxes.get),
                        mock.patch.object(E, "formation", lambda rom, f, **k: forms.get(f, [])),
                        mock.patch.object(E.M, "party_formation", lambda: {368: 367}),
                        mock.patch.object(E.M, "monster", lambda e: e + 1),
                        mock.patch.object(E.P, "Table", lambda name: vmon)]
        for p in self.patches:
            p.start()
        E.PARTY_FEET.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_dragon_stands_where_the_mods_formation_puts_it(self):
        out = self.porter.refit_changed_art({"monster": self.mon}, n=400)
        self.assertEqual(out["monster_party"], {368})
        row = self.mp.rows[368]
        feet = E.pr_feet(row, 4)
        # SNES: tile (6, 4), box bottom-centre (32, 96) -> (80, 128)
        self.assertAlmostEqual(feet[0], 80, delta=1)
        self.assertAlmostEqual(feet[1], 128, delta=1)

    def test_no_formation_keeps_the_prs_place_and_same_art_is_untouched(self):
        self.porter.refit_changed_art({"monster": self.mon}, n=400)
        row = self.mp.rows[500]
        self.assertEqual((row["monster5_x_position"], row["monster5_y_position"]), ("3", "4"))
        self.assertEqual((row["monster6_x_position"], row["monster6_y_position"]), ("1", "2"))


class BoxOfASharedPicture(unittest.TestCase):
    """EncounterPorter.box on an image with no monster pictures (a ROM-free generator's input: the graphics entries and
    stencils only, the tiles blank or a pixel each): a monster given another one's picture has that one's box."""

    def setUp(self):
        import ff6snes
        import snes_sprites as SS
        van = bytearray(0x300000)
        van[0x12A820:0x12A824] = bytes((0x24, 0xA8, 0x24, 0xAC))        # the stencils' places
        for k, rows in ((1, b"\xC0\xC0" + bytes(6)), (2, b"\xF0" * 4 + bytes(4))):
            van[0x12A824 + 8 * k:0x12A824 + 8 * k + 8] = rows

        def entry(i, tiles, stencil, palette=0):
            return bytes((tiles & 0xFF, tiles >> 8, 0, palette, stencil))
        for i, e in ((10, entry(10, 0, 1)), (11, entry(11, 16, 2)), (12, entry(12, 16, 2, palette=5))):
            van[SS.INFO + 5 * i:SS.INFO + 5 * i + 5] = e
        mod = bytearray(van)
        mod[SS.INFO + 50:SS.INFO + 55] = entry(10, 16, 2, palette=9)    # 10 drawn as 11, recoloured
        mod[SS.INFO + 60:SS.INFO + 65] = entry(12, 0x1000, 1)           # 12: a picture of the mod's own
        mod[SS.GFX + 8 * 0x1000] = 0x80                                 # (one pixel, top left)
        with mock.patch.object(E.P, "Table", lambda name: []):
            self.porter = E.EncounterPorter(self.rom(ff6snes, van), self.rom(ff6snes, mod), {}, lambda *a: None)
        boxes = {10: (0, 0, 16, 14), 11: (1, 2, 31, 32), 12: (1, 2, 31, 32)}
        self.patch = mock.patch.object(E, "vanilla_box", boxes.get)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    @staticmethod
    def rom(ff6snes, data):
        rom = ff6snes.Rom.__new__(ff6snes.Rom)
        rom.data = bytes(data)
        return rom

    def test_anothers_picture_has_that_monsters_box(self):
        self.assertEqual(self.porter.box(10), (1, 2, 31, 32))
        self.assertEqual(self.porter.box(11), (1, 2, 31, 32))

    def test_a_picture_of_the_mods_own_is_measured(self):
        self.assertEqual(self.porter.box(12), (0, 0, 1, 1))


class GivenBoxes(unittest.TestCase):
    """A profile that draws pictures of its own says by which box they stand: the image isn't asked."""

    def test_the_profiles_box(self):
        import ff6snes as S
        image = types.SimpleNamespace(data=bytes(64))
        S.extend(image.data, monster_boxes={7: (2, 0, 32, 48)})
        porter = E.EncounterPorter.__new__(E.EncounterPorter)
        porter.mod = image
        with mock.patch.object(E, "monster_sprites", side_effect=AssertionError("the image was read")):
            self.assertEqual(porter.feet(7, 4, 5), (8 * 4 + 17, 8 * 5 + 48))
            self.assertIsNone(porter.feet(8, 4, 5))


if __name__ == "__main__":
    unittest.main()
