"""tools/pr_script_text.py: scripts as text and back, on made-up scripts (no game data is needed), and over every script
of the games extracted here (pr/vanilla, pr/games/<id>/vanilla) and of the folders in PRKIT_SCRIPTS (os.pathsep between
them: a Magicite export, a mod's folder).

    .venv/Scripts/python -m unittest tests.test_pr_script_text -v
"""
import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import pr_script as S  # noqa: E402
import pr_script_text as T  # noqa: E402
from prkit import games  # noqa: E402


def command(name, ints=(), reals=(), texts=(), label="", kind=1, comment=""):
    """A command as the game's files have them: its decimal numbers all decimal."""
    def fill(items, empty):
        return list(items) + [empty] * (8 - len(items))
    return {"label": label, "mnemonic": name,
            "operands": {"iValues": fill(ints, 0), "rValues": fill(reals, 0.0), "sValues": fill(texts, "")},
            "type": kind, "comment": comment}


EVENT = {
    "SystemFlag": {"SkipInitialize": 0, "KeepPlayerPuppet": 1, "KeepBadStatusVisual": 0, "RidingVehicle": 0},
    "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": 6}, {"Label": "puppet_0001", "EntryPoint": 6, "Count": 2}],
    "ScriptLocal": [], "ScriptLocalValue": [],
    "Mnemonics": [
        command("Nop", label="Main"),
        command("Branch", (5, 1, 4), texts=("ScenarioFlag1", "＝", "imm")),
        command("BranchByCharacter", (1, 0, 0, 4)),
        command("Msg", texts=("MSG_NEW",), comment="said once"),
        command("Nop", label="Done"),
        command("Exit"),
        command("Move", (2, 1), (0.5,), kind=2, label="puppet_0001"),
        command("Exit", kind=2),
    ],
    "Animations": [], "Name": "sc_new", "Title": {"main": "", "sub": ""},
}
AI = {
    "Name": "sc_ai_new", "EntryPoint": 0, "Count": 1,
    "Mnemonics": [
        {"label": "", "mnemonic": "Start"},
        {"label": "", "mnemonic": "Act", "operands": {"iValues": [3]}},
        {"label": "", "mnemonic": "Rate", "operands": {"iValues": [1, 0], "rValues": [0, 0]}},
        {"label": "", "mnemonic": "End", "comment": None},
    ],
}


def made_by_the_kit():
    """A script pr_script made: whole numbers among its decimal ones, a block added at the end."""
    data = copy.deepcopy(EVENT)
    S.append(data, "added", [S.op("Wait", r=[1.5]), S.op("Lerp", i=[3, 4], r=[2.0, 0.25]), S.op("Jump", i=["@back"]),
                             S.label("back"), S.op("Exit")])
    return data


def odd():
    """What a line can't hold as it is: each value must still come back."""
    data = copy.deepcopy(EVENT)
    rows = data["Mnemonics"]
    rows[0]["comment"] = 'said "twice" ;; and more'
    rows[1]["unknown"] = "a field of its own"
    rows[2]["operands"]["iValues"][3] = 99
    rows[3]["label"] = "two words"
    rows[4]["operands"]["rValues"][2] = -0.0
    rows[5]["operands"] = {"sValues": ["only"], "iValues": [0, 0, 0]}
    rows[6]["operands"]["iValues"][0] = "->Done"
    rows.append(None)
    data["Segments"][1]["Label"] = "Main"
    return data


def game_folders():
    """Where the games' own scripts are on this PC: every extract of the kit's, and the folders of PRKIT_SCRIPTS."""
    found = [g.vanilla for g in games.all_games() if os.path.isdir(g.vanilla)]
    return found + [f for f in os.environ.get("PRKIT_SCRIPTS", "").split(os.pathsep) if f]


class ScriptText(unittest.TestCase):
    def test_every_value_comes_back(self):
        for name, data in (("event", EVENT), ("ai", AI), ("made by the kit", made_by_the_kit()), ("odd", odd())):
            with self.subTest(name):
                self.assertTrue(T.comes_back(data))
                said = T.show(data, said={"MSG_NEW": 'a "line" ; of text'}.get)
                self.assertTrue(T.same(T.compile_text(said), data))

    def test_jumps_are_shown_by_label(self):
        text = T.show(EVENT)
        self.assertIn('    Branch 5 1 ->Done  "ScenarioFlag1" "＝" "imm"\n', text)
        self.assertIn("    BranchByCharacter 1 0 0 ->Done\n", text)
        self.assertIn('    Msg  "MSG_NEW"  ; said once  ;; "a line"\n', T.show(EVENT, said={"MSG_NEW": "a line"}.get))
        self.assertIn("puppet_0001: @Move 2 1  r:0.5\n", text)

    def test_a_new_command_moves_the_jumps(self):
        text = T.show(EVENT).replace("    Msg ", "    Wait  r:1.5\n    Msg ").replace("== Main: 6 commands", "== Main")
        data = T.compile_text(text)
        self.assertEqual(data["Mnemonics"][1]["operands"]["iValues"][2], 5)
        self.assertEqual(data["Mnemonics"][2]["operands"]["iValues"][3], 5)
        self.assertEqual(data["Mnemonics"][3], command("Wait", reals=(1.5,)))
        self.assertEqual(data["Segments"], [{"Label": "Main", "EntryPoint": 0, "Count": 7},
                                            {"Label": "puppet_0001", "EntryPoint": 7, "Count": 2}])
        self.assertEqual(T.stale_counts(data), [])
        kept = T.compile_text(T.show(EVENT).replace("    Msg ", "    Wait  r:1.5\n    Msg "))
        self.assertEqual(len(T.stale_counts(kept)), 1)   # the count as it was written: one command short

    def test_a_script_written_by_hand(self):
        data = T.compile_text('== Main\nMain: Nop\n    Jump ->End\n    Msg  "MSG_NEW"\nEnd: Nop\n    Exit\n', "sc_mine")
        self.assertEqual(list(data), list(T.STANDARD_KEYS))
        self.assertEqual(data["Name"], "sc_mine")
        self.assertEqual(data["Mnemonics"], [command("Nop", label="Main"), command("Jump", (3,)),
                                             command("Msg", texts=("MSG_NEW",)), command("Nop", label="End"), command("Exit")])
        self.assertEqual(data["Segments"], [{"Label": "Main", "EntryPoint": 0, "Count": 5}])

    def test_a_line_that_cant_be_read_is_named(self):
        with self.assertRaises(T.Unreadable) as caught:
            T.compile_text("== Main\n    Jump ->Nowhere\n")
        self.assertEqual(caught.exception.line, 2)
        self.assertIn("Nowhere", str(caught.exception))

    def test_scripts_share_nothing(self):
        # one script's changed part must not be the next one's, nor go unsaid because the default changed with it
        text = "== Main\nMain: Nop\n    Exit\n"
        first = T.compile_text(text, "first")
        first["SystemFlag"]["KeepPlayerPuppet"] = 1
        first["Animations"].append("walk")
        self.assertIn('# SystemFlag: {"SkipInitialize":0,"KeepPlayerPuppet":1,', T.show(first))
        self.assertTrue(T.comes_back(first))
        second = T.compile_text(text, "second")
        self.assertEqual(second["SystemFlag"]["KeepPlayerPuppet"], 0)
        self.assertEqual(second["Animations"], [])

    def test_several_scripts_in_one_text_are_refused(self):
        # (what show writes for a folder: compiled, the scripts would run together as one)
        nameless = {k: v for k, v in EVENT.items() if k != "Name"}
        empty = {**EVENT, "Mnemonics": [], "Segments": []}
        for one, two in ((EVENT, AI), (AI, EVENT), (EVENT, nameless), (empty, EVENT)):
            first = "### one.json\n" + T.show(one) + "\n"
            with self.subTest(one=one.get("Name"), two=two.get("Name")), self.assertRaises(T.Unreadable) as caught:
                T.compile_text(first + "### two.json\n" + T.show(two))
            self.assertIn("one script at a time", str(caught.exception))
            self.assertEqual(caught.exception.line, first.count("\n") + 2)   # the second script's first line

    def test_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as out:
            source, text, made = (os.path.join(tmp, n) for n in ("sc_new.json", "sc_new.txt", os.path.join("made", "sc_new.json")))
            with open(source, "w", encoding="utf-8") as f:
                json.dump(EVENT, f)
            self.assertEqual(T.main(["show", source, "-o", text]), 0)
            self.assertEqual(T.main(["compile", text, "-o", made]), 0)
            self.assertTrue(T.same(T.read_script(made), EVENT))
            self.assertEqual(T.main(["check", tmp]), 0)
            self.assertIn("2 scripts, 2 come back the same", out.getvalue())

    def test_the_games_own_scripts_come_back(self):
        files = [f for folder in game_folders() for f in T.script_files(folder)]
        if not files:
            self.skipTest("no game's data is extracted here (kit.py extract <game>, or PRKIT_SCRIPTS=<folders>)")
        changed = [f for f in files if not T.comes_back(T.read_script(f))]
        print(f"{len(files)} scripts of the games', {len(files) - len(changed)} come back the same", file=sys.stderr)
        self.assertEqual(changed, [])


if __name__ == "__main__":
    unittest.main()
