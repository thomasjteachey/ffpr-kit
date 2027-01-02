"""pr_script's larger helpers on small scripts of their own (no game files needed)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import pr_script as S  # noqa: E402


def script(*ops):
    return {"Name": "sc_test", "Mnemonics": [S.label("Main")] + list(ops), "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": len(ops) + 1}]}


FLAG = S.op("Branch", i=[7, 0, "@vanilla"], s=["ScenarioFlag4"])


class Helpers(unittest.TestCase):
    def test_a_boss_falls_where_his_script_ended_the_fight(self):
        sc = script(S.op("Wait"), S.op("BattleForceExit"), S.op("Return"))
        at = S.boss_falls(sc, 2, 5, FLAG)
        ms = sc["Mnemonics"]
        self.assertEqual((ms[2]["mnemonic"], ms[2]["operands"]["iValues"][0]), ("Jump", at))
        names = [m["mnemonic"] for m in ms[at + 1:]]
        self.assertEqual(names, ["Branch", "BattleCondition", "BattleInteractive", "BattlePause", "Exit", "Nop", "BattleForceExit", "Jump"])
        self.assertEqual(ms[at + 1]["operands"]["iValues"][2], at + 6, "without the flag the script ends the fight itself")
        self.assertEqual(ms[at + 2]["operands"]["iValues"][:4], [2, 5, 5, 1])
        with self.assertRaises(AssertionError):
            S.boss_falls(script(S.op("Wait")), 1, 5, FLAG)

    def test_recast_story_gives_the_scene_another_cast(self):
        sc = script(S.op("Call", i=[5]), S.op("Msg", s=["LINE"]), S.op("Exit"), S.op("Nop"), S.label("walk"),
                    S.op("SetPuppet", i=[0, -2, 9]), S.op("ExecPuppet"), S.op("Return"), S.label("walk_0"), S.op("Move", i=[0, 1]), S.op("Exit"))
        count = len(sc["Mnemonics"])
        base = S.recast_story(sc, FLAG, {-2: -1001}, [2])
        ms = sc["Mnemonics"]
        self.assertEqual(ms[base + 1]["operands"]["iValues"][0], base + 5, "the copy calls its own steps")
        self.assertEqual(ms[base + 2]["mnemonic"], "Nop", "a line left out")
        self.assertEqual(ms[base + 6]["operands"]["iValues"][:3], [0, -1001, base + 9])
        self.assertEqual(ms[6]["operands"]["iValues"][1], -2, "the original keeps its people")
        self.assertGreaterEqual(base, count)


if __name__ == "__main__":
    unittest.main()
