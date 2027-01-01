"""tools/event_gaps.py: what of a mod's events a port lacks, on made-up texts and code (no ROM or game extract needed).

  .venv/Scripts/python -m unittest tests.test_event_gaps -v
"""
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import event_gaps as G  # noqa: E402


def ins(name, flow="next", size=1, targets=(), **args):
    return types.SimpleNamespace(name=name, flow=flow, size=size, targets=[("x", t) for t in targets], args=args, next_mode="field")


class Words(unittest.TestCase):
    def test_both_sides_spelling_compares_alike(self):
        self.assertEqual(G.bare("<A2>: I believe_ <D>in <A4>!"), G.bare("I believe... in (EDGAR)!"))

    def test_a_changed_message_said_nowhere_is_listed_and_a_notice_is_not(self):
        now = {1: "<A2>: Hello there!", 2: "Same old words", 3: '\n Got "Elixir"', 4: "<A1>: Kept.<EOP>\n<A1>: Lost line!"}
        was = {1: "Hi!", 2: "Same old words", 3: "X", 4: "Y"}
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "text.json"), "w", encoding="utf-8") as f:
                json.dump({"lines": {"K1": ["Hello", "there!"], "K2": "Kept."}}, f)
            with mock.patch("dialog_boxes.heard", lambda rom: {1, 2, 3, 4} if rom == "mod" else {1, 2, 3}), \
                    mock.patch("snes_dialog.captions", lambda rom: now if rom == "mod" else was):
                rows = G.unsaid("mod", "van", d)
        self.assertEqual([(n, new, len(gone)) for n, new, gone in rows], [(4, True, 1)])
        self.assertIn("Lost line", rows[0][2][0])


class Code(unittest.TestCase):
    def test_reach_follows_branches_and_calls(self):
        code = {(0, "field"): ins("if", targets=(10,)), (1, "field"): ins("call", event=20), (2, "field"): ins("end", "end"),
                (10, "field"): ins("dialog", dlg=5), (11, "field"): ins("end", "end"),
                (20, "field"): ins("dialog", dlg=0x8006), (21, "field"): ins("end", "end")}
        self.assertEqual(set(G.reach(code, 0)), {5, 6})

    def test_what_is_asked(self):
        code = {(0, "field"): ins("if", bits=[(0x7D, True), (0x80, False)]), (9, "field"): ins("if_any2", bits=[(0x7D, False)])}
        self.assertEqual(dict(G.asked(code)), {0x7D: [0, 9], 0x80: [0]})


if __name__ == "__main__":
    unittest.main()
