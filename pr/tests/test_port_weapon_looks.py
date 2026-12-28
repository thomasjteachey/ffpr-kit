"""port_weapon_looks: a mod's weapon sprites as colors and pixels over the game's, and the hits' colors."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import port_weapon_looks as W   # noqa: E402
import prdata as P   # noqa: E402

RED, BLUE = (200, 0, 0, 255), (0, 0, 200, 255)


def installed():
    from prkit import games
    return os.path.exists(P.VANILLA_ROM) and games.get("ff6").installed


class Pictures(unittest.TestCase):
    def test_a_drawing_lies_in_the_sprite(self):
        drawing = {(30, 40): 2, (31, 40): 3, (31, 41): 2}            # down: (31, 41) is below
        sprite = {(0, 1): RED, (1, 1): BLUE, (1, 0): RED}
        to = W.align(sprite, drawing)
        self.assertEqual([to(at) for at in drawing], [(0, 1), (1, 1), (1, 0)])
        turned = W.align({(1, 1): RED, (0, 1): BLUE, (0, 0): RED}, drawing)
        self.assertEqual(turned((30, 40)), (1, 1))
        self.assertIsNone(W.align({(0, 0): RED, (1, 1): RED}, drawing))

    def test_changed_pixels_come_back(self):
        rows = W.D.drawn({(0, 2): 3, (2, 0): 0}, lambda at: at)
        self.assertEqual(rows, {"x": 0, "y": 0, "rows": ["3..", "...", "..0"]})
        look = {"colors": {"C80000": "00FF00"}, "drawing": "1E", "palette": ["000000"] * 3 + ["0A0B0C"]}
        out = W.shown({(1, 1): RED, (2, 0): BLUE, (0, 0): BLUE}, "Default_00", look, {"1E": {"Default_00": rows}})
        self.assertEqual(out, {(1, 1): (0, 255, 0, 255), (0, 0): BLUE, (0, 2): (10, 11, 12, 255)})

    def test_a_thrust_spear_is_the_drawing_drawn_out(self):
        self.assertEqual(set(W.stretched({(x, 0): RED for x in range(33, 64)})), {(x, 0) for x in range(17, 64)})


    def test_a_rods_picture_makes_a_rod(self):
        row = lambda asset, category: {"battle_equipment_asset_id": asset, "category_type": category}
        game = {12: row("7", "1"), 13: row("7", "3"), 53: row("47", "11")}
        assets = {7: {"motion_type": "2"}, 47: {"motion_type": "8"}, 90: {"motion_type": "2"}}
        now = {1: row("47", "4"), 2: row("7", "11"), 3: row("47", "11"), 4: row("7", "5"), 5: row("90", "11"), 6: row("0", "4")}
        self.assertEqual(W.rod_categories(now, now, assets, game), {1: "11", 2: "1"})


@unittest.skipUnless(installed(), "needs the original ROM and the game")
class Original(unittest.TestCase):
    """The original game's own table gives back the game's own rows: every rule reads the remaster rightly."""

    @classmethod
    def setUpClass(cls):
        cls.rows = {j: j + 2 for j in range(W.VANILLA_WEAPONS)}
        cls.table = P.Table("weapon").rows
        cls.looks = W.Looks(W.vanilla(), cls.rows, W.Art(W.Sprites()),
                            {r: int(cls.table[r]["battle_effect_asset_id"]) for r in cls.rows.values()})

    def test_no_weapon_changes(self):
        self.assertEqual((self.looks.weapons, self.looks.drawings, self.looks.effects, self.looks.notes), ({}, {}, {}, []))
        names = P.Table("battle_equipment_asset").rows
        for row, asset in self.looks.assets.items():
            self.assertEqual(names[asset]["asset_name"], names[int(self.table[row]["battle_equipment_asset_id"])]["asset_name"])

    def test_no_weapon_changes_its_swing(self):
        self.assertEqual(W.rod_categories(self.table, self.table, P.Table("battle_equipment_asset").rows, self.table), {})

    def test_hits_keep_their_colors(self):
        self.assertEqual(self.looks.hits, {row: int(self.table[row]["battle_effect_asset_id"]) for row in self.rows.values()})


if __name__ == "__main__":
    unittest.main()
