"""SNES monster scripts read for what their monster is (tools/snes_ai.py); no ROM needed."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))

import snes_ai as A  # noqa: E402


class Directs(unittest.TestCase):
    def directs(self, script, formation=0x201):
        return A.directs(*A.parse(bytes.fromhex(script), 0), formation)

    def test_a_monster_that_only_runs_battle_events(self):
        self.assertTrue(self.directs("f713fb0200ffff"))
        self.assertFalse(self.directs("ffff"))                       # it stands there: a fight
        self.assertFalse(self.directs("85f711fb0200ffff"))           # it casts first
        self.assertFalse(self.directs("f713ff" "f0eeeeeeff"))        # it answers

    def test_a_part_of_the_script_for_one_formation(self):
        script = "fc1b0102f713fb0200fefc1b0202f714fb0200feffff"
        self.assertEqual([f for f in range(0x200, 0x205) if self.directs(script, f)], [0x201, 0x202])


if __name__ == "__main__":
    unittest.main()
