"""tools/scene_recast.py: one of the game's scenes with other people and other lines; and battle_text.scene_line."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import battle_text as BT  # noqa: E402
import pr_script as S  # noqa: E402
import scene_recast as R  # noqa: E402
from pr_script import label, op  # noqa: E402

SABIN, SHADOW, EDGAR, BANON = 6, 4, 5, 15


def scene():
    return {"Name": "sc_test", "Segments": [], "Mnemonics": [
        label("Main"), op("BranchByCharacter", i=[SHADOW, 1, 0, 3]), op("Call", i=[6]), op("Msg", s=["LINE_1"]),
        op("Msg", s=["LINE_2"]), op("Exit"),
        label("act", kind=2), op("SetPuppet", i=[0, -SHADOW, 11], kind=2), op("SetPuppet", i=[1, -SABIN, 13], kind=2),
        op("ExecPuppet", kind=2), op("Return", kind=2),
        label("one", kind=2), op("Exit", kind=2), label("two", kind=2), op("CueAnim", s=["Ready"], kind=2), op("Exit", kind=2),
        op("SysCall", s=["メンバー離脱：シャドウ"])]}


def values(script, place, n=3):
    return script["Mnemonics"][place]["operands"]["iValues"][:n]


class Recast(unittest.TestCase):
    def test_people_change_wherever_the_scene_names_them(self):
        sc = scene()
        self.assertEqual(R.people(sc, {SHADOW: EDGAR}), 3)
        self.assertEqual((values(sc, 1, 1), values(sc, 7)), ([EDGAR], [0, -EDGAR, 11]))
        self.assertEqual(sc["Mnemonics"][16]["operands"]["sValues"][0], "メンバー離脱：エドガー")
        self.assertEqual(R.people(sc, {SABIN: BANON}, range(0, 5)), 0)
        self.assertEqual(R.people(sc, {EDGAR: SABIN, SABIN: EDGAR}), 4)              # at once, not one after the other
        self.assertEqual((values(sc, 7)[1], values(sc, 8)[1]), (-SABIN, -EDGAR))

    def test_one_leaves_the_scene_and_the_others_move_up(self):
        sc = scene()
        self.assertEqual(R.without(sc, -SHADOW), 1)
        self.assertEqual(sc["Mnemonics"][7]["mnemonic"], "Nop")
        self.assertEqual(values(sc, 8), [0, -SABIN, 13])
        R.without(sc, -SABIN)
        self.assertEqual(sc["Mnemonics"][9]["mnemonic"], "Nop")                      # nobody is left to wait for

    def test_lines_go_one_for_one_and_the_rest_behind_or_away(self):
        sc = scene()
        R.lines(sc, ["LINE_1", "LINE_2"], ["A"])
        self.assertEqual([m["mnemonic"] for m in sc["Mnemonics"][3:5]], ["Msg", "Nop"])
        sc, n = scene(), len(scene()["Mnemonics"])
        R.lines(sc, ["LINE_1"], ["A", "B"])
        self.assertEqual(sc["Mnemonics"][3]["mnemonic"], "Jump")
        said = [m["operands"]["sValues"][0] for m in sc["Mnemonics"][n:] if m["mnemonic"] == "Msg"]
        self.assertEqual(said[:2], ["A", "B"])
        with self.assertRaises(ValueError):
            R.lines(sc, ["LINE_9"], ["A"])

    def test_a_scene_of_our_own_is_one_piece_with_its_blocks_behind_it(self):
        s = R.Scene("own").act({-1: [R.go(0, 2)], -2: 13}).act({0: [R.look(1)]}, wait=False).do(op("FinishPuppet"))
        ops = s.ops()
        self.assertEqual([o["mnemonic"] for o in ops[:4]], ["Call", "Call", "FinishPuppet", "Exit"])
        self.assertEqual(ops[1]["operands"]["iValues"][1], 1)
        sc = scene()
        at = S.append(sc, "own", ops)
        first = values(sc, at + 1, 1)[0]
        self.assertEqual(sc["Mnemonics"][first]["label"], "own_00")
        self.assertEqual([m["operands"]["iValues"][:2] for m in sc["Mnemonics"][first + 1:first + 3]], [[0, -1], [1, -2]])
        self.assertEqual(values(sc, first + 2)[2], 13)

    def test_a_set_of_puppets_is_put_in_place_of_another(self):
        sc = scene()
        with self.assertRaises(ValueError):
            R.act(sc, 3, {-1: 13}, "other")
        R.act(sc, 2, {-1: 13}, "other")
        self.assertEqual(sc["Mnemonics"][values(sc, 2, 1)[0]]["label"], "other")
        self.assertEqual(R.poses(sc, -SABIN), {"Ready": 1})
        self.assertEqual(R.poses(sc, -SABIN, {"Ready": "Win"}), {"Win": 1})


class FightLines(unittest.TestCase):
    def test_a_fight_scenes_line(self):
        rom = bytearray(BT.SCENE_LINES + 0x300)
        at = 0xD210
        rom[BT.SCENE_LINES + 6:BT.SCENE_LINES + 8] = at.to_bytes(2, "little")
        text = bytes([0x02, 5, 0xC1, 0x01, 0x82, 0x9A, 0xC7, 0xC7, 0x07, 0x9A, 0x07, 0x01, 0x82, 0x01, 0x02, 11, 0x07, 0])
        rom[0x100000 + at:0x100000 + at + len(text)] = text
        self.assertEqual(BT.scene_line(bytes(rom), 3), ("(MASH)", "Ca... a<PRESS>\\nC (GAU)"))


if __name__ == "__main__":
    unittest.main()
