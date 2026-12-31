"""port_chests.box_look: a box's copy of a party on the box's own background gets its place in the feet file too. The
copy of one of the game's own parties had none (Brave New World's 2256, 2290 and 2409), so Extra Options' SNES battle
backgrounds, which know the game's parties only, left its monsters on the remaster's places. Offline, seconds.

    .venv/Scripts/python -m unittest tests.test_box_party_feet -v
"""
import os
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import port_chests as C  # noqa: E402
import port_encounters as E  # noqa: E402


def party(pid, ground, monster):
    row = {"id": str(pid), C.BG: str(ground)}
    for k in range(1, 10):
        row.update({f"monster{k}": str(monster if k == 4 else 0), f"monster{k}_x_position": "0", f"monster{k}_y_position": "0"})
    return row


class BoxPartyFeet(unittest.TestCase):
    def setUp(self):
        self.mp = types.SimpleNamespace(rows={257: party(257, 30, 134), 516: party(516, 5, 9)})
        self.tables, self.made = {"monster_party": self.mp}, set()
        porter = E.EncounterPorter.__new__(E.EncounterPorter)
        porter.mp, porter.mod, porter._boxes = self.mp, None, {133: (0, 0, 32, 48)}
        self.porter = lambda: porter
        for p in (mock.patch.object(E, "formation", lambda rom, f, **k: [(133, 6, 8)] if f == 256 else []),
                  mock.patch.object(E.M, "monster", lambda e: e + 1), mock.patch.object(E.S, "extended", lambda *a: None),
                  mock.patch.object(C.P, "Table", lambda name: self.mp),
                  mock.patch.object(C, "_vanilla_parties", {257: 0, 516: 0}), mock.patch.dict(E.PARTY_FEET, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def test_a_copy_on_the_boxs_background_has_its_feet(self):
        self.assertEqual(C.box_look(self.tables, 256, 257, 516, self.made, self.porter), 2256)
        self.assertEqual(self.made, {2256})
        self.assertEqual(E.PARTY_FEET, {2256: [[4, 134, 64.0, 112]]})       # tile (6, 8), the box's bottom centre (16, 48)

    def test_no_copy_no_entry(self):
        self.assertEqual(C.box_look(self.tables, 256, 516, 516, self.made, self.porter), 516)
        self.assertEqual((self.made, E.PARTY_FEET), (set(), {}))


if __name__ == "__main__":
    unittest.main()
