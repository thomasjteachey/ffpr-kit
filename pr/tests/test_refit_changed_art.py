"""port_encounters.EncounterPorter.refit_changed_art: a monster the mod draws with another shape stands on its
SNES feet in its parties. A mod's Purple-D (vanilla's Storm Dragon, a 64x48 flier, on the top row) is drawn as
the 64x95 Blue Dragon; its party kept the Storm Dragon's place and hung off the top of the screen (Deck,
2026-12-19). The mod fights it in another formation and left the party's own one empty: the formation with
the same line-up places it. A monster with no formation placing it keeps the PR's place. Offline, seconds.

    .venv/Scripts/python -m unittest tests.test_refit_changed_art -v
"""
import os
import sys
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


if __name__ == "__main__":
    unittest.main()
