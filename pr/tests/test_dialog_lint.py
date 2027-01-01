"""tools/dialog_lint.py: the dialogue check that a port's placed story lines get. Offline: a made-up scene
modelled on FF VI's Gau's-father house (2026-12-17), where a line shown by two Msg in a row got another
scene's two-page line and soft-locked the next message box."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import dialog_lint as L  # noqa: E402

PRE = {"E0959_00_314_a_04": "Come to think of it...", "E0959_00_314_a_05": "Git! Scram!",
       "E0959_00_314_a_06": "Uwao...ooo...", "E0959_00_314_a_01": "Oh, hello again!"}
CHA = {"E0959_00_314_a_04": "old man", "E0959_00_314_a_05": "old man", "E0959_00_314_a_06": "gau",
       "E0959_00_314_a_01": "old man"}
DMAP = {"E0959_00_314_a_01": [834, 0, 1, 0.88, "jp"], "E0959_00_314_a_04": [833, 0, 1, 0.73, "jp"],
        "E0959_00_314_a_05": [831, 0, 1, 0.88, "jp"], "E0959_00_314_a_06": [2328, 1, 1, 0.4, "order"]}
DOUBLED = {"E0959_00_314_a_06": ["sc_e_0959"]}
NAMED = {"gau", "sabin", "edgar"}


class Check(unittest.TestCase):
    def kinds(self, findings):
        return {(f.kind, f.level, f.key) for f in findings}

    def test_the_gau_lock_is_caught(self):
        lines = {"E0959_00_314_a_06": ["After the world ended...", "When I tried to sleep there..."],
                 "E0959_00_314_a_04": ["He's a big, muscular guy..."]}
        got = L.check(lines, PRE, CHA, DMAP, {"E0959_00_314_a_06": {"edgar"}}, doubled=DOUBLED, named=NAMED)
        self.assertEqual(self.kinds(got), {("pages", "error", "E0959_00_314_a_06"),
                                           ("scene", "warning", "E0959_00_314_a_06"),
                                           ("speaker", "warning", "E0959_00_314_a_06")})
        self.assertEqual(got[0].kind, "pages")      # errors first

    def test_the_fixed_scene_is_clean(self):
        dmap = dict(DMAP, E0959_00_314_a_06=[832, 0, 0, 1.0, "pinned"])
        lines = {"E0959_00_314_a_06": ["..."], "E0959_00_314_a_04": ["He's a big, muscular guy..."]}
        got = L.check(lines, PRE, CHA, dmap, {"E0959_00_314_a_06": {"gau"}}, doubled=DOUBLED, named=NAMED)
        self.assertEqual(got, [])

    def test_fewer_pages_is_a_warning(self):
        pre = dict(PRE, E0959_00_314_a_06="One<P>\\nTwo")
        got = L.check({"E0959_00_314_a_06": ["One"]}, pre, CHA, {}, doubled=DOUBLED)
        self.assertEqual(self.kinds(got), {("pages", "warning", "E0959_00_314_a_06")})

    def test_crowd_speakers_are_not_compared(self):
        got = L.check({"E0959_00_314_a_04": ["x"]}, PRE, CHA, {}, {"E0959_00_314_a_04": {"man"}},
                      doubled={}, named=NAMED)
        self.assertEqual(got, [])

    def test_a_hint_without_its_button(self):
        for text, bad in (("Press \xb1 to switch parties.", True), ("Press  to switch.", True), ("Press to switch.", True),
                          ("Press the L button to switch.", False), ("We must press on!", False), ("Hold the line.", False),
                          ("Hold it...", False), ("Press left to defend.", False)):
            got = [f.kind for f in L.check({"E0959_00_314_a_01": [text]}, PRE, CHA, DMAP, doubled={})]
            self.assertEqual("icon" in got, bad, text)

    def test_reviewed_keys_are_kept_but_not_counted(self):
        lines = {"E0959_00_314_a_06": ["a", "b"]}
        got = L.check(lines, PRE, CHA, {}, doubled=DOUBLED, reviewed={"E0959_00_314_a_06": "checked in game"})
        self.assertEqual(got[0].reviewed, "checked in game")
        self.assertEqual(L.report(got, say=lambda s: None), 0)
        self.assertEqual(L.report(L.check(lines, PRE, CHA, {}, doubled=DOUBLED), say=lambda s: None), 1)

    def test_doubled_keys_reads_event_scripts(self):
        with tempfile.TemporaryDirectory() as root:
            d = os.path.join(root, "map_1", "x")
            os.makedirs(d)
            msg = lambda k, r=0: {"mnemonic": "Msg", "operands": {"sValues": [k], "rValues": [r]}}
            json.dump({"Mnemonics": [msg("A"), msg("A", -1), msg("B"), msg("C"), {"mnemonic": "Exit"}]},
                      open(os.path.join(d, "sc_e_0001.json"), "w"))
            self.assertEqual(L.doubled_keys(root), {"A": ["sc_e_0001"]})


class SharedCorrections(unittest.TestCase):
    def test_load_map_applies_place_and_keep_pr(self):
        import dialog_map as M
        with tempfile.TemporaryDirectory() as d:
            json.dump({"A_01": [5, 0, 1, 0.4, "order"], "B_01": [7, 0, 0, 0.9, "jp"], "C_01": [9, 0, 0, 0.2, "loose"]},
                      open(os.path.join(d, "dialog_map.json"), "w"))
            corr = os.path.join(d, "corr.json")
            json.dump({"place": {"A_01": [6, 1, 1]}, "keep_pr": {"C_01": "why"}, "reviewed_scene": {}}, open(corr, "w"))
            with mock.patch.object(M, "OUT", d), mock.patch.object(M, "CORRECTIONS", corr):
                got = M.load_map()
        self.assertEqual(got, {"A_01": [6, 1, 1, 1.0, "corrected"], "B_01": [7, 0, 0, 0.9, "jp"]})

    def test_the_shipped_corrections_load(self):
        import dialog_map as M
        c = M.corrections()
        self.assertEqual(c["place"]["E0959_00_314_a_06"], [832, 0, 0])
        self.assertIn("E0055_02_343_b_18", c["keep_pr"])
        self.assertFalse(set(c["keep_pr"]) & set(c["place"]))

    def test_a_line_next_to_an_unsaid_turn_is_found(self):
        lines, turns = {"E1_00_001_a_01": "Shall we?", "E1_00_001_a_02": "We must."}, [[], ["shall", "must"], ["other"]]
        first = {"E1_00_001_a_01": [1, 0, 0, 0.9, "jp"]}
        self.assertEqual(L.passed_over({**first, "E1_00_001_a_02": [2, 0, 0, 0.1, "en-seq"]}, turns, lines), [("E1_00_001_a_02", 1, 1)])
        self.assertEqual(L.passed_over(first, turns, lines), [("E1_00_001_a_02", 1, 1)])
        self.assertEqual(L.passed_over({**first, "E1_00_001_a_02": [1, 1, 1, 1.0, "corrected"]}, turns, lines), [])

    def test_the_line_map_passes_no_turn_over(self):
        import dialog_map as M
        path = os.path.join(M.OUT, "jp_turns.json")
        if not os.path.exists(path):
            self.skipTest("no line map built")
        found = L.passed_over(M.load_map(), json.load(open(path, encoding="utf-8")), M.pr_lines("en"))
        # (a name asked for before the SNES dialogue's six pages of names: none of them is it)
        self.assertEqual([k for k, *_ in found], ["E0956_00_600_a_04"])

    def test_no_line_is_guessed_onto_words_of_another_kind(self):
        pre = {"E1_00_001_a_01": "These wounds are awful...", "E1_00_001_a_02": "That was awful of them."}
        dmap = {"E1_00_001_a_01": [1, 0, 0, 0.0, "en-only"], "E1_00_001_a_02": [1, 0, 0, 0.0, "en-only"]}
        self.assertEqual(L.strangers(dmap, pre, {1: "That was_ <D>so awful of them_"}), [("E1_00_001_a_01", 1)])
        import dialog_map as M
        import prdata as P
        import snes_dialog
        if not os.path.exists(os.path.join(M.OUT, "jp_turns.json")) or not os.path.exists(P.VANILLA_ROM):
            self.skipTest("no line map or ROM here")
        with open(P.VANILLA_ROM, "rb") as f:
            rom = f.read()
        original = snes_dialog.captions(rom[len(rom) % 1024:])
        found = [k for k, _ in L.strangers(M.load_map(), M.pr_lines("en"), original)]
        self.assertEqual([k for k in found if k not in L.shared_reviewed()], [])

    def test_an_unsaid_dialogue_names_the_line_most_like_it(self):
        import dialog_map as M
        with tempfile.TemporaryDirectory() as d:
            json.dump([[], ["\u5b9d\u306f\u3069\u3053\u3060"], ["\u4f55"]], open(os.path.join(d, "jp_turns.json"), "w"))
            ja = {"A": "\u5b9d\u306f\u3069\u3053\uff1f", "B": "\u5b9d\u306f\u3069\u3053\u3060"}
            with mock.patch.object(M, "OUT", d), mock.patch.object(M, "pr_lines", lambda lang: ja):
                got = M.closest([1, 2], {"B": [7, 0, 0, 1.0, "jp"]})
        self.assertEqual([(k, v[0]) for k, v in got.items()], [(1, "A")])
        self.assertIn("A is the most like it", L.unsaid({1: "Where's the loot?"}, closest=got)[0].detail)

    def test_what_a_monster_says_is_found_by_its_script(self):
        # (a mod renumbers the messages: the second of monster 3's is number 9 here)
        import battle_text as B
        rom = bytearray(0x110000)
        rom[B.CODE_AT:B.CODE_AT + 4] = bytes([0xBF, 0xE0, 0xDF, 0xCF])
        rom[B.AI + 6:B.AI + 8] = (0x40).to_bytes(2, "little")
        rom[B.AI_BANK + 0x40:B.AI_BANK + 0x4C] = bytes([0xF3, 5, 0, 0xFC, 0xFF, 0xF3, 1, 0xF3, 9, 0, 0xFF, 0xFF])
        rom[0x0FDFE0 + 18:0x0FDFE0 + 20] = (0xF000).to_bytes(2, "little")
        rom[0x0FF000:0x0FF004] = bytes([0xD3, 0x81, 0x9A, 0xD3])          # "Ba" in quotes
        self.assertEqual(B.speech_captions(bytes(rom), [[3, 1], [3, 2]]), {0: "Ba"})

    def test_shared_review_covers_scene_findings_only(self):
        dmap = {"E0959_00_314_a_05": [831, 0, 1, 0.88, "jp"], "E0959_00_314_a_06": [2328, 1, 1, 0.4, "order"]}
        lines = {"E0959_00_314_a_06": ["a", "b"]}
        with mock.patch.object(L, "shared_reviewed", return_value={"E0959_00_314_a_06": "right"}):
            got = L.check(lines, PRE, CHA, dmap, doubled=DOUBLED)
        by = {f.kind: f.reviewed for f in got}
        self.assertEqual(by, {"pages": "", "scene": "right"})


if __name__ == "__main__":
    unittest.main()
