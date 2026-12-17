"""tools/dialog_lint.py: the dialogue check that a port's placed story lines get. Offline: a made-up scene
modelled on FF VI's Gau's-father house (2026-12-17), where a line shown by two Msg in a row got another
scene's two-page line and soft-locked the next message box."""
import json
import os
import sys
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
