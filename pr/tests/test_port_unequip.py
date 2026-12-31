"""The gear of whoever leaves goes back to the bag (tools/port_unequip.py), without the game's files."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import port_unequip as U  # noqa: E402
import pr_script as S  # noqa: E402


def script(*ops):
    return {"Segments": [], "Mnemonics": [S.op(name, i=i, s=s) for name, i, s in ((*o, *((), ())[len(o) - 1:]) for o in ops)]}


def play(sc):
    out, n, ms = [], 0, sc["Mnemonics"]
    while ms[n]["mnemonic"] != "Exit":
        m = ms[n]
        if m["mnemonic"] == "Jump":
            n = m["operands"]["iValues"][0]                      # (a Jump [t] goes on at t + 1)
        elif m["mnemonic"] != "Nop":
            out.append(next((x for x in m["operands"]["sValues"] if x), m["mnemonic"]))
        n += 1
    return out


class Insert(unittest.TestCase):
    def test_the_gear_comes_off_once_the_lines_are_said(self):
        sc = script(("Msg", (), ("A",)), ("Msg", (), ("B",)), ("Wait", (1,)), ("Exit",))
        self.assertTrue(U.insert(sc, "A", [1, 6]))
        self.assertEqual(play(sc), ["A", "B", "KIT:unequip 2", "KIT:unequip 7", "Wait"])

    def test_the_games_own_call_for_everybody(self):
        sc = script(("Msg", (), ("A",)), ("Wait", (1,)), ("Exit",))
        U.insert(sc, "A", U.ALL)
        self.assertEqual(play(sc), ["A", U.ALL, "Wait"])

    def test_a_scene_of_the_mods_own_stays(self):
        sc = script(("Msg", (), ("Z",)), ("Exit",))
        self.assertFalse(U.insert(sc, "A", [1]))
        self.assertEqual(play(sc), ["Z"])


if __name__ == "__main__":
    unittest.main()
