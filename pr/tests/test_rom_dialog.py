"""tools/snes_dialog.py, tools/dialog_place.py and tools/rom_dialog.py: any mod's dialogue is found by running the
game's own reader, decoded, turned into the PR's text and given PR keys. Synthetic ROMs and a made-up line map only
(no SNES ROM or game extract needed).

  .venv/Scripts/python -m unittest tests.test_rom_dialog -v
"""
import collections
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import dialog_place as DP  # noqa: E402
import rom_dialog as R  # noqa: E402
import snes_dialog as D  # noqa: E402

VANILLA = bytes.fromhex("a9cd85cbc220a5d00aaabf02e6cc85c9a5d0cf00e6cc90057be220e6cb7be220a9018d680560")
# Return of the Dark Sorcerer 2.13's reader: 3-byte pointers at CC/E600 for dialogue n - 1, bank + $40
ROTDS = bytes.fromhex("c220a5d03a0a1865d03aaabf00e6cc85c97be220bf02e6cc1869408 5cba9018d680560".replace(" ", ""))


def text(s):
    out = bytearray()
    for ch in s:
        if "A" <= ch <= "Z":
            out.append(0x20 + ord(ch) - 65)
        elif "a" <= ch <= "z":
            out.append(0x3A + ord(ch) - 97)
        elif ch == " ":
            out.append(0x7F)
        elif ch == ":":
            out.append(0x61)
        elif ch == "!":
            out.append(0x5E)
        elif ch == '"':
            out.append(0x73)
    return bytes(out)


def rom(reader, size):
    d = bytearray(size)
    d[D.READER:D.READER + len(reader)] = reader
    base = D.dte_base(bytes(d))
    for i in range(128):                       # two-character table: all spaces
        d[base + 2 * i:base + 2 * i + 2] = b"\x7f\x7f"
    return d


class MovedLines(unittest.TestCase):
    def test_a_line_said_a_few_bytes_away_is_no_other_line(self):
        was = {0x1000: 7, 0x1010: 8, 0x5000: 9}
        now = {0xFF0: 7, 0x1000: 8, 0x5000: 10, 0x9000: 9}
        self.assertEqual(R.moved_lines(was, now, {7: 8, 9: 10}), {7})      # (9: said again, but in another scene)


class Reader(unittest.TestCase):
    def test_vanilla_layout(self):
        d = rom(VANILLA, 0x300000)
        d[0x0CE600:0x0CE602] = (2).to_bytes(2, "little")        # dialogues 2+ in bank CE
        for n, (bank, at) in enumerate(((0x0D, 0x0010), (0x0D, 0x0100), (0x0E, 0x0020))):
            d[0x0CE602 + 2 * n:0x0CE604 + 2 * n] = at.to_bytes(2, "little")
        d[0x0E0020:0x0E0030] = text("Hi") + b"\x00"
        self.assertTrue(D.is_vanilla_reader(bytes(d)))
        self.assertEqual(D.locate(bytes(d), 2), 0x0E0020)
        self.assertEqual(D.locate(bytes(d), 1), 0x0D0100)

    def test_rewritten_reader_runs(self):
        d = rom(ROTDS, 0x500000)
        for n in range(1, 4):                                    # entries cross into bank CD as RotDS's do
            at = 0x0CE600 + 3 * (n - 1)
            d[at:at + 3] = bytes([0x00, 0x10 * n, 0x00])          # 40/n000 -> file 0x400000 + n000
            d[0x400000 + 0x1000 * n:0x400000 + 0x1000 * n + 8] = text(f"L{'abc'[n - 1]}") + b"\x00"
        self.assertFalse(D.is_vanilla_reader(bytes(d)))
        self.assertEqual(D.locate(bytes(d), 2), 0x402000)
        caps = D.captions(bytes(d))
        self.assertEqual(caps[3], "Lc")

    def test_unknown_instruction_stops_loudly(self):
        d = rom(bytes([0x22, 0, 0, 0xF0, 0x60]), 0x300000)       # JSL: not modelled
        with self.assertRaises(D.UnknownReader):
            D.locate(bytes(d), 1)

    def test_caption_codes(self):
        d = rom(VANILLA, 0x300000)
        at = 0x0D0000
        d[at:at + 40] = (text("Biggs:") + b"\x7f" + bytes([0x73]) + text("Hi") + b"\x02\x67\x16\x18\x12\x13" +
                         text("No") + b"\x01\x15" + text("Yes") + b"\x00")
        self.assertEqual(D.caption(bytes(d), at), 'Biggs: "Hi<A0>_<D24><EOP>\nNo\n<C>Yes')


class Lines(unittest.TestCase):
    def test_compose_keeps_pr_tags(self):
        pr = "First page.<WAIT20><AUTO_P>\\nSecond.<WAIT40><AUTO_P>"
        self.assertEqual(R.compose(pr, ["A", "B"]), "A<WAIT20><AUTO_P>\\nB<WAIT40><AUTO_P>")
        self.assertEqual(R.compose("<CT>x", ["a\nb"]), "<CT>a\\n<CT>b")
        self.assertEqual(R.compose("", ["a", "b"]), "a<P>\\nb")

    def test_unquote(self):
        self.assertEqual(R.unquote('"So, have you heard?"'), "So, have you heard?")
        self.assertEqual(R.unquote('"It starts here'), "It starts here")
        self.assertEqual(R.unquote('"Hurrah!" "Long live!"'), '"Hurrah!" "Long live!"')
        self.assertEqual(R.unquote('the term "magic" here'), 'the term "magic" here')

    def test_same_scene(self):
        self.assertTrue(R.same_scene("Biggs: There's the city.", "Biggs: The town lies ahead."))
        self.assertFalse(R.same_scene("Gi Nattak: Congratulations, hero.", "MOOGLE: Use us to save <A0>!"))


class Convert(unittest.TestCase):
    def test_a_turn_as_pr_text(self):
        self.assertEqual(DP.speaker_name("<A2>: Hm."), "(KAIEN)")
        self.assertEqual(DP.speaker_name("Old Man: Hm."), "Old Man")
        self.assertEqual(DP.speaker_name("Hm."), "")
        self.assertEqual(DP.convert("<A2>: Hm_\n   <A0>,<D>[wait]!<D24>"), 'Hm... (TINA), "wait"!')
        self.assertIsNone(DP.convert("Got [Potion]!"))
        self.assertEqual(DP.convert("a b " * 10, "lines", 20).count("\n"), 1)
        self.assertEqual(DP.turns("<A$01>: One<EOP>two\n<A3>: three"), ["<A1>: One", "two", "<A3>: three"])
        self.assertEqual(DP.choices("Go?<C>Yes<C>No"), ["Yes", "No"])


class Place(unittest.TestCase):
    """Two scenes of one made-up story: a mod's captions on the PR lines the line map ties to their numbers."""
    PRE = {"E0001_00_001_a_01": "Good morning, sir.", "E0001_00_001_a_02": "The castle is far away.",
           "E0001_00_001_c_01": "Yes", "E0001_00_001_c_02": "No",
           "E0002_00_001_a_01": "Obtained Ramuh magicite!", "E0003_00_001_a_01": "Something else entirely."}
    PRE["E0002_00_001_a_01"] = "<CT>" + PRE["E0002_00_001_a_01"]
    MAP = {"E0001_00_001_a_01": [1, 0, 0, 1.0, "jp"], "E0001_00_001_a_02": [1, 1, 1, 1.0, "jp"],
           "E0002_00_001_a_01": [2, 0, 0, 1.0, "jp"], "E0003_00_001_a_01": [3, 0, 0, 1.0, "jp"]}
    CAPS = {1: "<A0>: Morning, sir!<EOP><A1>: That castle is so far away_<C>Yep<C>Nope",
            2: "Got the magicite [Bolt God]!", 3: "The auction starts now."}

    def place(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "jp_turns.json"), "w", encoding="utf-8") as f:
                json.dump([[], ["a", "b"], ["c"], ["d"], ["e", "f"]], f)
            with open(os.path.join(d, "story_cha_en.txt"), "w", encoding="utf-8") as f:
                f.write("E0001_00_001_a_01\t(TINA)\nE0001_00_001_a_02\t(ROCK)\n")
            with mock.patch.object(DP.M, "OUT", d), mock.patch.object(DP.P, "MESSAGE", d), \
                    mock.patch.object(DP.M, "load_map", lambda rebuild: json.loads(json.dumps(self.MAP))), \
                    mock.patch.object(DP.M, "pr_lines", lambda lang: dict(self.PRE)):
                return DP.Placement(**kw)

    def test_lines_and_options(self):
        p, st = self.place(), collections.Counter()
        got = p.lines(self.CAPS, st, reused={3})
        self.assertEqual(got, {"E0001_00_001_a_01": ["Morning, sir!"],
                               "E0001_00_001_a_02": ["That castle is so far away..."],
                               "E0002_00_001_a_01": ["Obtained Bolt God magicite!"]})   # 3: another scene's number
        self.assertEqual(p.speakers["E0001_00_001_a_02"], {"locke"})
        self.assertEqual(p.options(self.CAPS, st)[0], {"E0001_00_001_c_01": ["Yep"], "E0001_00_001_c_02": ["Nope"]})

    def test_a_mods_exceptions_are_data(self):
        p = self.place(turn_overrides={"E0001_00_001_a_01": [1]}, dialogues={"E0003_00_001_a_01": 2})
        got = p.lines({**self.CAPS, 2: "Hello."}, collections.Counter())
        self.assertEqual(got["E0001_00_001_a_01"], ["That castle is so far away..."])
        self.assertEqual(got["E0003_00_001_a_01"], ["Hello."])
        caps = {1: "Go?<C>One<C>Two<C>Three"}
        lines, extra = self.place().options(caps, collections.Counter(), {"E0001_00_001_c": ["MOD_c_03"]})
        self.assertEqual((lines["E0001_00_001_c_02"], extra), (["Two"], {"MOD_c_03": ["", "Three"]}))

    def test_a_message_in_the_place_of_another(self):
        p = self.place(dialogues={"E0001_00_001_a_02": 2})
        self.assertEqual(p.stand_ins({(1, 2): 4, (9, 1): 3}), ["E0001_00_001_a_02"])
        got = p.lines({**self.CAPS, 4: "Now the fun begins!"}, collections.Counter(), reused={4})
        self.assertEqual(got["E0001_00_001_a_02"], ["Now the fun begins!"])
        self.assertEqual(self.place().stand_ins({(1, 1): 4}), [])      # the second page of one message

    def test_the_same_answers_in_another_order(self):
        """The mod asks No/Yes where vanilla asks Yes/No: the scene's first branch is still Yes."""
        p = self.place()
        p._van = {1: "Go?<C>Yes<C>No"}
        lines, _ = p.options({1: "Go on?<C>No!<C>Yes!"}, collections.Counter())
        self.assertEqual(lines, {"E0001_00_001_c_01": ["Yes!"], "E0001_00_001_c_02": ["No!"]})
        lines, _ = p.options({1: "Go on?<C>Stay<C>Leave"}, collections.Counter())
        self.assertEqual(lines["E0001_00_001_c_01"], ["Stay"])          # (other answers are the mod's own)

    def test_a_touch_hint_says_what_the_gamepads_does(self):
        both = {"touch": {"E0001_00_001_a_01": "E0001_00_001_a_02"}, "place": {}, "speech": []}
        with mock.patch.object(DP.M, "corrections", lambda: both):
            p = self.place()
            got = p.lines({1: "<A0>: One.<EOP><A1>: Two."}, collections.Counter())
        self.assertEqual(got["E0001_00_001_a_01"], got["E0001_00_001_a_02"])
        self.assertIn("Two.", got["E0001_00_001_a_02"])

    def test_what_no_line_says(self):
        p = self.place()
        p.options(self.CAPS, collections.Counter())
        self.assertEqual(p.silent({1: "Hi there", 7: "<A0>: Nobody<EOP>says this", 8: "Got [Potion]!", 9: "<D>_"}),
                         {7: ": Nobody says this"})

    def test_the_last_word_of_a_speech_is_not_a_caption(self):
        pre = {"S_a_01": "You are a...", "S_a_02": "<CT>BRAT!", "S_a_03": "<CT>Later...", "T_a_01": "<CT>BRAT!"}
        dmap = {"S_a_01": [5, 0, 0, 1.0, "jp"], "S_a_02": [5, 1, 1, 1.0, "jp"], "S_a_03": [5, 2, 2, 1.0, "jp"], "T_a_01": [5, 1, 1, 1.0, "jp"]}
        self.assertEqual(DP.centered_speech(dmap, pre, {k: DP.mode_of(v) for k, v in pre.items()}, set(),
                                            {k: "Kefka" for k in pre if k != "S_a_03"}), ["S_a_02"])


if __name__ == "__main__":
    unittest.main()
