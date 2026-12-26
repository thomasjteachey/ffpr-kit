"""A mod's own sounds (tools/recorded_sounds.py): the ids and ties its list gives, their rows, and an endless one's round."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import recorded_sounds as R

LIST = {"replace": {"261": "22", "9302": "93"}, "base": 9400, "cues": ["0D", "93"], "loops": ["E1"], "silent": ["E7"]}


class List(unittest.TestCase):
    def test_ids_and_ties(self):
        self.assertEqual(R.sounds(LIST), {261: 0x22, 9302: 0x93, 9413: 0x0D, 9625: 0xE1})     # a cue has one id: 93's is 9302
        self.assertEqual(R.ties(LIST), ({0x22: 261, 0x93: 9302, 0x0D: 9413}, {0xE1: 9625}, {0xE7}))
        self.assertEqual(R.ties({}), ({}, {}, set()))

    def test_rows_for_the_new_ids_only(self):
        vanilla, rows = {R.LOAD_ROW: {"id": str(R.LOAD_ROW), "asset_name": "x.sab"}}, {}
        self.assertEqual(R.add_rows(rows, vanilla, LIST), 2)
        self.assertEqual(rows, {9413: {"id": "9413", "asset_name": "x.sab"}, 9625: {"id": "9625", "asset_name": "x.sab"}})
        with self.assertRaises(ValueError):
            R.add_rows({}, {**vanilla, 9413: {}}, LIST)


class Loop(unittest.TestCase):
    def test_the_round_of_an_endless_sound(self):
        import numpy as np
        rate, period = 8000, 6400                                     # 0.8 s: a tone that swells and falls back
        t = np.arange(rate * 12)
        a = np.sin(t * 2 * np.pi * 440 / rate) * (1000 + 9000 * (t % period) / period)
        pcm = np.stack([a, a], 1).astype("<i2").tobytes()
        got, start = R.loop_points(pcm, rate)
        length = len(got) // 4 - start
        self.assertEqual(start, rate)
        self.assertLessEqual(min(length % period, period - length % period), rate // 100)      # whole rounds
        b = np.frombuffer(got, dtype="<i2").reshape(-1, 2).astype(int)
        self.assertLess(abs(b[-1, 0] - b[start - 1, 0]), 400)          # the end runs into the round's start
        with self.assertRaises(ValueError):
            R.loop_points(pcm[:rate * 4 * 5], rate)


if __name__ == "__main__":
    unittest.main()
