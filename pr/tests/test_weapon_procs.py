"""prkit.weapon_procs: the game-free weapon-proc helpers every porter shares (no game data needed)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from prkit import weapon_procs as WP  # noqa: E402


class Rows:
    def __init__(self, rows, track=False):
        self.rows = {i: dict(r) for i, r in rows.items()}
        if track:
            self.changed = set()


def abilities():
    return Rows({10: {"id": "10", "sort_id": "10", "power": "20", "mp": "5", "type_id": "1"},
                 11: {"id": "11", "sort_id": "11", "power": "40", "mp": "9", "type_id": "1"},
                 50: {"id": "50", "sort_id": "50", "power": "20", "mp": "0", "type_id": "9"}}, track=True)


def contents():
    return Rows({7: {"id": "7", "mes_id_name": "NAME_FIRE", "mes_id_battle": "None", "mes_id_description": "None",
                     "icon_id": "0", "type_id": "4", "type_value": "10"}})


class WeaponProcs(unittest.TestCase):
    def test_vanilla_copies(self):
        entries = [{"weapon_id": 1, "ability_id": 50, "ability_per": 25}, {"weapon_id": 3, "ability_id": 51, "ability_per": 25}]
        copies, rom_only, data_only = WP.vanilla_copies(entries, {1: 10, 2: 11})
        self.assertEqual((copies, rom_only, data_only), ({10: 50}, [2], [3]))

    def test_new_copy_named_and_blank(self):
        ab, ct = abilities(), contents()
        k, cid = WP.new_copy(ab, ct, 11, {"mp": 0, "type_id": "9"}, name_from=7)
        self.assertEqual((k, cid), (51, 8))
        self.assertEqual(ab.rows[k], {"id": "51", "sort_id": "51", "power": "40", "mp": "0", "type_id": "9"})
        self.assertEqual(ct.rows[cid]["mes_id_name"], "NAME_FIRE")
        self.assertEqual((ct.rows[cid]["id"], ct.rows[cid]["type_value"]), ("8", "51"))
        self.assertIn(51, ab.changed)
        k2, cid2 = WP.new_copy(ab, ct, 10, {"mp": 0})
        self.assertEqual((k2, cid2), (52, 9))
        self.assertEqual(ct.rows[cid2]["mes_id_name"], "None")
        self.assertEqual(ct.rows[cid2]["type_value"], "52")

    def test_sync_carries_the_mods_spell_changes_but_not_the_copys_own(self):
        van, ab = abilities(), abilities()
        ab.rows[10].update(power="99", mp="12")
        self.assertEqual(WP.sync_copies(ab, van, {10: 50}, {"mp": 0, "type_id": "9"}), [50])
        self.assertEqual(ab.rows[50], {"id": "50", "sort_id": "50", "power": "99", "mp": "0", "type_id": "9"})
        self.assertEqual(WP.sync_copies(ab, van, {10: 50}, {"mp": 0, "type_id": "9"}), [])

    def test_set_proc_compare_same(self):
        old = [{"weapon_id": 1, "ability_id": 50, "ability_per": 25}, {"weapon_id": 3, "ability_id": 51, "ability_per": 25}]
        new = WP.set_proc(old, 2, 60, 250)
        new = WP.set_proc(new, 3, 52, 0)
        new = [e for e in new if e["weapon_id"] != 1]
        self.assertEqual(new, [{"weapon_id": 2, "ability_id": 60, "ability_per": 100}, {"weapon_id": 3, "ability_id": 52, "ability_per": 1}])
        self.assertEqual(WP.compare(old, new), ([2], [1], [3]))
        self.assertTrue(WP.same(old, list(reversed(old))))
        self.assertFalse(WP.same(old, new))


if __name__ == "__main__":
    unittest.main()
