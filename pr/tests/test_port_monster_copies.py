"""port.sync_monster_copies: the PR's monster copies (ids 500+) take their regular's ported values. A
Coliseum copy keeps its own loot, EXP and gil; a story fight's copy (one an SNES formation's party fights, e.g.
the Fanatics' Tower White-D, copy 611 in party 482) takes the regular's (the user, 2026-12-23: a mod's White-D
listed Longinus as a rare steal, no drop, 0 EXP). Offline; skips without the PR extract (pr/vanilla).

    .venv/Scripts/python -m unittest tests.test_port_monster_copies -v
"""
import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import prdata as P  # noqa: E402


@unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
class MonsterCopies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import port
        cls.port = port
        cls.copies = port.monster_copies()
        cls.story = port.story_copies(cls.copies)

    def test_story_copies(self):
        # White-D (Fanatics' Tower, party 482), Chaser (party 124), Ifrit (party 392): no Coliseum copy
        self.assertEqual(self.story, {551, 552, 611})
        self.assertEqual((self.copies[611], self.copies[551], self.copies[552]), (37, 161, 266))

    def test_story_copy_takes_the_regulars_loot(self):
        van = P.Table("monster")
        mo = copy.deepcopy(van)
        coliseum = next(c for c in sorted(self.copies) if c not in self.story)
        loot = {"exp": "5000", "drop_rate": "100", "drop_content_id1": "127", "drop_content_id1_value": "1",
                "steal_content_id1": "293", "steal_content_id2": "293", "hp": "50002"}
        for regular in (37, self.copies[coliseum]):
            mo.rows[regular].update(loot)
        changed = self.port.sync_monster_copies({"monster": mo}, lambda *_: None)["monster"]
        self.assertIn(611, changed)
        for col, v in loot.items():
            self.assertEqual(mo.rows[611][col], v, col)
        # its own script, Rage and exit stay
        for col in ("script_id", "rage_ability_random_group_id", "disappear_type_id"):
            self.assertEqual(mo.rows[611][col], van.rows[611][col], col)
        # a Coliseum copy takes the stats, never the loot
        self.assertEqual(mo.rows[coliseum]["hp"], "50002")
        for col in ("exp", "drop_rate", "drop_content_id1", "steal_content_id1", "steal_content_id2"):
            self.assertEqual(mo.rows[coliseum][col], van.rows[coliseum][col], col)


if __name__ == "__main__":
    unittest.main()
