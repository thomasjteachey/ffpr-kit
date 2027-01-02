"""The mod's numbers in the monster AI scripts a port keeps (ai_kept). Runs without the game's files."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import ai_kept as K  # noqa: E402

END = ("end", ())


def row(name, i=(), r=(), label=""):
    return {"label": label, "mnemonic": name, "type": 1, "comment": "",
            "operands": {"iValues": list(i) + [0] * (8 - len(i)), "rValues": [float(x) for x in r] + [0.0] * (8 - len(r)),
                         "sValues": [""] * 8}}


def doc(*rows):
    return {"Mnemonics": list(rows)}


def attack(mod, a):
    """SNES attack a is ability a + 1000 (its copy a + 2000); 0xEE is the plain attack, 0xFE nothing."""
    return [{0xEE: 1, 0xFE: K.IDLE}[a]] if a in (0xEE, 0xFE) else [a + 1000] if mod else [a + 1000, a + 2000]


def run(d, old, new, old_counter=(), new_counter=()):
    return K.rewrite(d, (old, list(old_counter)), (new, list(new_counter)), attack)


def values(m):
    return [x for x in m["operands"]["iValues"] if x]


class KeptScripts(unittest.TestCase):
    def test_spells_take_the_places_of_the_ones_they_replace(self):
        d = doc(row("Act", [1, 1010], [65, 35]), row("Act", [2013, 1], [35, 65]), row("CounterAct", [K.IDLE, 1010], [65, 35]))
        rows, notes = run(d, [("random", (0xEE, 0xEE, 10)), ("wait", ()), ("random", (13, 0xEE, 0xEE)), END],
                          [("random", (0xEE, 0xEE, 58)), ("wait", ()), ("random", (76, 0xEE, 0xEE)), END],
                          [("random", (0xFE, 0xFE, 10))], [("random", (0xFE, 0xFE, 58))])
        self.assertEqual([[1, 1058], [1076, 1], [K.IDLE, 1058]], [values(m) for m in rows])
        self.assertEqual([], notes)
        self.assertEqual([1, 1010], values(d["Mnemonics"][0]))      # the game's own script is left alone

    def test_the_same_choice_twice_goes_by_its_turn(self):
        d = doc(row("Act", [1, 1010], [65, 35]), row("Act", [1, 1010], [65, 35]))
        rows, _ = run(d, [("random", (0xEE, 0xEE, 10)), ("wait", ()), ("random", (0xEE, 0xEE, 10)), END],
                      [("random", (0xEE, 0xEE, 58)), ("wait", ()), ("random", (0xEE, 0xEE, 61)), END])
        self.assertEqual([[1, 1058], [1, 1061]], [values(m) for m in rows])

    def test_a_choice_the_mod_made_wider(self):
        rows, _ = run(doc(row("Act", [1, 1010], [65, 35])), [("random", (0xEE, 0xEE, 10)), END], [("random", (20, 21, 10)), END])
        self.assertEqual([1020, 1021, 1010], values(rows[0]))
        self.assertEqual(100, sum(rows[0]["operands"]["rValues"]))

    def test_hp_limits_and_timers(self):
        d = doc(row("IsCheckHp", [80 * 128, 9]), row("IsTimerJump", [7], [40]), row("IsCheckHp", [5, 9]))
        rows, _ = run(d, [("if", (6, 0x36, 80)), ("endif", ()), ("if", (11, 40, 0)), END],
                      [("if", (6, 0x36, 26)), ("endif", ()), ("if", (11, 48, 0)), END])
        self.assertEqual([26 * 128, 9], values(rows[0]))
        self.assertEqual(48.0, rows[1]["operands"]["rValues"][0])
        self.assertEqual([5, 9], values(rows[2]))

    def test_a_turn_taken_out_keeps_every_jump(self):
        d = doc(row("Nop"), row("StartTable"), row("Act", [1, 1010], [65, 35]), row("Act", [K.IDLE, 1194], [30, 70]),
                row("EndTable"), row("JumpBattleAI"), row("Nop", label="EndBattle"), row("Exit"))
        first = [("if", (21, 36, 0)), ("attack", (148,)), ("bits", (1, 36, 0)), ("endif", ()), ("random", (0xEE, 0xEE, 10))]
        rows, _ = run(d, first + [("wait", ()), ("target", (0x36,)), ("random", (0xFE, 194, 194)), END], first + [END])
        self.assertEqual(["Nop", "StartTable", "Act", "EndTable", "JumpBattleAI", "Nop", "Nop", "Exit"],
                         [m["mnemonic"] for m in rows])
        self.assertEqual("EndBattle", rows[6]["label"])

    def test_the_only_turn_taken_out_becomes_an_idle_one(self):
        d = doc(row("StartTable"), row("Act", [1194], [100]), row("EndTable"), row("JumpBattleAI"))
        old = [("if", (6, 0x36, 80)), ("endif", ()), ("wait", ()), ("bits", (1, 1, 1)), ("attack", (194,)), END]
        rows, _ = run(d, old, old[:-2] + [END])
        self.assertEqual([K.IDLE], values(rows[1]))

    def test_a_copy_with_another_job_is_left(self):
        # ability 3010 casts the spell and counts the fight's turns: attack() doesn't offer it
        rows, _ = run(doc(row("Act", [3010, 1], [50, 50])), [("random", (10, 0xEE, 0xEE)), END], [("random", (58, 0xEE, 0xEE)), END])
        self.assertEqual([3010, 1], values(rows[0]))

    def test_a_script_of_the_mods_own_is_not_forced_into_the_rows(self):
        d = doc(row("Act", [1, 1010], [65, 35]))
        new = [("if", (9, 1, 1)), ("bits", (1, 2, 3)), ("animate", (1, 1, 1)), ("random", (1, 2, 3)), ("var", (1, 1)), ("wait", ())]
        rows, notes = run(d, [("random", (0xEE, 0xEE, 10)), END], new)
        self.assertEqual(d["Mnemonics"], rows)
        self.assertTrue(any("script of the mod's own" in n for n in notes))


if __name__ == "__main__":
    unittest.main()
