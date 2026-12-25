"""tools/script_machine.py: a remaster script run step by step without the game."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from script_machine import Run, State  # noqa: E402


def op(name, i=(), s=()):
    return {"mnemonic": name, "operands": {"iValues": list(i), "sValues": list(s)}}


class Machine(unittest.TestCase):
    def test_branch_goes_on_after_its_target(self):
        sc = {"Name": "t", "Mnemonics": [op("SetFlag", [5], ["ScenarioFlag1"]),
                                         op("Branch", [5, 1, 3], ["ScenarioFlag1", "＝", "imm"]),
                                         op("Msg", s=["SKIPPED"]), op("Nop"), op("Msg", s=["SHOWN"]), op("Exit")]}
        r = Run(sc, State())
        self.assertEqual([t[3][0] for t in r.did("Msg")], ["SHOWN"])
        self.assertEqual(r.end, ("Exit",))

    def test_an_index_past_255_is_the_next_segments_flag(self):
        st = State()
        st.set("ScenarioFlag1", 297, 1)
        self.assertEqual(st.get("ScenarioFlag2", 41), 1)

    def test_call_returns_and_a_menu_answer_is_read(self):
        sc = {"Name": "t", "Mnemonics": [op("Select", s=["YES", "NO", ""]), op("Call", [3]), op("Exit"), op("Nop"),
                                         op("Branch", [0, 1, 5], ["MessageSelection", "＝", "imm"]), op("Nop"),
                                         op("Return")]}
        st = State()
        r = Run(sc, st, answers=["NO"])
        self.assertEqual((r.offered, st.selection, r.end), ([["YES", "NO"]], 1, ("Exit",)))


if __name__ == "__main__":
    unittest.main()
