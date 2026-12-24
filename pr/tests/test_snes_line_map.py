"""The line map every SNES game shares (tools/snes_line_map.py), its matching through the Japanese (snes_line_map_ja.py,
snes_japanese.py: a made-up script whose characters are numbered codes, as a ROM's font is) and the base translation's
wording (snes_wording.py). No game text, no ROM.

    python -m unittest tests.test_snes_line_map -v
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import snes_japanese  # noqa: E402
import snes_line_map as SL  # noqa: E402
import snes_line_map_ja as J  # noqa: E402
import snes_wording as W  # noqa: E402

PR = {
    "E1_a_01": "むらのひとは　きたのもりへ　いきました。", "E1_a_02": "もりには　ふるいいどが　あります！",
    "E1_a_03": "いどのみずは　とてもつめたい・・・", "E2_a_01": "きたのむらから　ひとがきました！",
    "E2_a_02": "みずを　１６０ギルで　かいますか？", "E2_a_03": "みずを　１０ギルで　かいますか？",
    "N1_a_01": "もりのいどは　とてもふるい・・・", "E3_a_01": "＠！　いどへいこう！",
}
SNES = {
    1: "むらのひとは　きたのもりへ　いきました。\nもりには　ふるいいどが　あります！", 2: "いどのみずは　とてもつめたい・・・",
    3: "きたのむらから　ひとがきました！", 4: "もりのいどは　とてもふるい・・・", 5: "みずを　１０ギルで　かいますか？",
    6: "＠！　いどへいこう！",
}


def codes(text):
    return [J.NEWLINE if c == "\n" else f"{ord(c):04x}" for c in text if c != "　"]


class LineMap(unittest.TestCase):
    def test_a_vanilla_line_without_a_key_is_told_in_our_words(self):
        van = {1: "a", 2: "b"}
        self.assertEqual(SL.rows({1: "a", 2: "b!"}, van, {}, own={1: "ours", 2: "no"}), {1: {"text": "ours"}, 2: {"text": "b!"}})

    def test_place_goes_on_every_run_of_a_lines_text(self):
        got = SL.place({1: "A<P>\\nB"}, {1: "a"}, {1: ["K1", "K2"]}, also={1: [["L1"]]})
        self.assertEqual(got, {"K1": "A", "K2": "B", "L1": "A<P>\\nB"})
        self.assertEqual(SL.place({1: "A"}, {1: "a"}, {1: ["K"]}, also={1: [[f"L{n}"] for n in range(40)]}), {})  # a cry

    def test_reworded_and_moved(self):
        self.assertTrue(SL.reworded("I'll never let anyone near the Walse Tower!", "I'll never let anyone near the Worus Tower!"))
        self.assertTrue(SL.reworded("Lenna: Stop it, please!", "Reina:  Stop it, please!"))
        self.assertFalse(SL.reworded("Steamship Key required.", "The door won't open."))
        self.assertFalse(SL.reworded("Yes", "No"))
        van = {1: "Welcome!", 2: "The king went north to the tower.", 3: "Where is he?"}
        self.assertEqual(SL.moved({1: "Welcome!", 2: van[2], 3: van[2]}, van), {3: 2})
        self.assertEqual(SL.moved({1: van[3]}, van), {})          # too short to be a sign

    def test_the_map_files_two_versions(self):
        doc = {"version": 3, "lines": {"1": [["K1", 0.9], ["K2", 0.9]]}, "also": {"1": [["L"]]}, "own": {"2": "ours"}}
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.json")
            SL.write(doc, p)
            with open(p, encoding="utf-8") as f:
                self.assertEqual(json.load(f), doc)
            self.assertEqual(SL.load(p, max_keys=1), {1: ["K1", "K2"]})            # a run is one line, however long
            self.assertEqual((SL.load_also(p), SL.load_own(p)), ({1: [["L"]]}, {2: "ours"}))
            SL.write({"version": 2, "lines": doc["lines"]}, p)
            self.assertEqual(SL.load(p, max_keys=1), {})
            self.assertEqual((SL.load_also(p), SL.load_own(p)), ({}, {}))

    def test_a_line_that_says_another_line(self):
        van = {1: "a", 2: "b", 3: "c"}
        got = SL.rows({1: "b", 2: "b", 3: "x"}, van, {1: ["K1"], 2: ["K2", "K3"]}, moved={1: 2})
        self.assertEqual(got, {1: {"key": "K2", "keys": ["K2", "K3"]}, 2: {"key": "K2", "keys": ["K2", "K3"]},
                               3: {"text": "x"}})
        self.assertEqual(SL.rows({1: "b"}, van, {}, own={1: "one", 2: "two"}, moved={1: 2}), {1: {"text": "two"}})
        story = {"K2": "Hello.", "K3": "Bye."}
        self.assertEqual([SL.told(i, {2: ["K2", "K3"]}, story, {3: "ours"}) for i in (2, 3, 4)],
                         ["Hello.<P>\\nBye.", "ours", None])


class Wording(unittest.TestCase):
    def test_share(self):
        index = W.build(["The old tower fell long ago, they say.", "Go away!", "Come back later."])
        self.assertEqual(W.share("Pip: The old tower fell<P>\\nlong ago, they say.", index), 1.0)
        self.assertEqual(W.share("Come back later!", index), 1.0)
        self.assertEqual(W.share("Go away!", index), 0.0)               # too short to be anyone's
        self.assertLess(W.share("The old tower fell when the king was a boy and nobody knew why.", index), W.COPIED)
        self.assertEqual(W.copied({"a": "Come back later.", "b": "Come in!"}, index), [("a", 1.0)])

    def test_file(self):
        index = W.build(["The old tower fell long ago."])
        with tempfile.TemporaryDirectory() as d:
            W.write(index, os.path.join(d, "x.bin"))
            self.assertEqual(W.load(os.path.join(d, "x.bin")), index)


class Glyphs(unittest.TestCase):
    """snes_japanese.learn: what a code writes, by the votes of lines set against their text."""

    def test_a_code_for_a_word(self):
        pairs = [(["K", "a", "b", "a"], "クリスタルかをか"), (["K", "b", "a", "b"], "クリスタルをかを"), (["a", "b"], "かを"),
                 (["b", "a"], "をか")]
        got = snes_japanese.learn(pairs)
        self.assertEqual(got, {"K": "クリスタル", "a": "か", "b": "を"})
        self.assertEqual(snes_japanese.decode(["K", "b", "z"], got), "クリスタルを□")
        narrow = snes_japanese.Rules(share=0.55, alike=0, wide=2, grow=0)       # a ROM whose codes write one or two
        self.assertNotEqual(snes_japanese.learn(pairs, rules=narrow).get("K"), "クリスタル")
        self.assertEqual(snes_japanese.learn(pairs, fixed={"a": "カ"})["a"], "カ")


class LineMapJa(unittest.TestCase):
    def test_similarity(self):
        a = J.plain("みずは　つめたい！")
        self.assertEqual(J.similarity(a, J.plain("ミズは　つめたい・・・")), 1.0)      # kana kinds, marks, spaces
        self.assertEqual(J.similarity(J.plain("１６０ギル　てにいれた"), J.plain("１０ギル　てにいれた")), 0.0)
        self.assertLess(J.similarity(a, J.plain("もりへ　いこう")), J.GOOD)

    def test_learn_and_match(self):
        lines = {i: codes(t) for i, t in SNES.items()}
        # a rough map to learn from: line 4's anchor is wrong, 5 and 6 have none
        table = J.learn(lines, PR, {1: ["E1_a_01", "E1_a_02"], 2: ["E1_a_03"], 3: ["E2_a_01"], 4: ["E1_a_03"]})
        told = J.decode(lines[1], table)
        self.assertGreater(J.similarity(J.plain(told), J.plain(SNES[1])), 0.7, told)
        got = J.match({i: J.decode(lines[i], {f"{ord(c):04x}": c for t in SNES.values() for c in t}) for i in lines}, PR)
        self.assertEqual({i: m.keys for i, m in got.items()}, {
            1: ["E1_a_01", "E1_a_02"], 2: ["E1_a_03"], 3: ["E2_a_01"], 4: ["N1_a_01"], 5: ["E2_a_03"], 6: ["E3_a_01"]})

    def test_a_short_line_needs_more_than_a_few_characters(self):
        short = J.Match(["K"], 0.6, length=4)
        self.assertFalse(J.agrees(short, english=0.0))
        self.assertTrue(J.agrees(short, english=0.3))
        self.assertTrue(J.agrees(J.Match(["K"], 0.6, length=20), english=0.0))


if __name__ == "__main__":
    unittest.main()
