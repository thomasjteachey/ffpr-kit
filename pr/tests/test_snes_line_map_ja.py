"""tools/snes_line_map_ja.py: SNES lines paired with PR story keys through their Japanese, on a made-up script whose
characters are numbered codes (as a ROM's font is). No game text, no ROM.

    python -m unittest tests.test_snes_line_map_ja -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import snes_line_map_ja as J  # noqa: E402

PR = {
    "E1_a_01": "むらのひとは　きたのもりへ　いきました。", "E1_a_02": "もりには　ふるいいどが　あります！",
    "E1_a_03": "いどのみずは　とてもつめたい・・・", "E2_a_01": "きたのむらから　ひとがきました！",
    "E2_a_02": "みずを　１６０ギルで　かいますか？", "E2_a_03": "みずを　１０ギルで　かいますか？",
    "N1_a_01": "もりのいどは　とてもふるい・・・", "E3_a_01": "(BARTZ)！　いどへいこう！",
}
SNES = {
    1: "むらのひとは　きたのもりへ　いきました。\nもりには　ふるいいどが　あります！", 2: "いどのみずは　とてもつめたい・・・",
    3: "きたのむらから　ひとがきました！", 4: "もりのいどは　とてもふるい・・・", 5: "みずを　１０ギルで　かいますか？",
    6: "＠！　いどへいこう！",
}


def codes(text):
    return [J.NEWLINE if c == "\n" else f"{ord(c):04x}" for c in text if c != "　"]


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
