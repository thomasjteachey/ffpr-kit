"""FF IV dialogue for the remaster's window (ff4_text), and what the remaster calls the SNES rooms (ff4_places).

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_ff4_text.py" -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import ff4_text as FT  # noqa: E402
import ff4snes as F4  # noqa: E402
from prkit import data  # noqa: E402

READY = os.path.exists(F4.vanilla_rom_path()) and data.GameData("ff4").extracted
NAMES = {("black", "ice2"): "Blizzara", ("whip", "dragon"): "Dragon's Whisker", ("claw", "dragon"): "Dragon Claw",
         (None, "voidstone"): "Void Stone", ("music", "loki"): "Loki's Harp", ("music", "lokisharp"): "Loki's Harp"}


def texts(**kw):
    words = "alright what did this man do to you great the village gentleman some light".split()
    return FT.Texts({0: "(CECIL)", 5: "(ROZA)"}, NAMES, words, symbols=("black", "whip", "claw", "music", "key"), **kw)


class Compose(unittest.TestCase):
    def check(self, snes, want, **kw):
        got = texts(**kw).compose(snes)
        self.assertEqual(got, want)
        self.assertEqual(FT.faults(got), [])

    def test_lines_the_window_broke_run_on(self):
        self.check("What did this man\\ndo to you?", "What did this man do to you?")

    def test_a_word_cut_at_the_edge(self):
        self.check("Are you al-\\nright?", "Are you alright?")
        self.check("My great-\\ngreat village", "My great-great village")           # two words with a hyphen

    def test_a_blank_behind_a_comma_and_a_stop(self):
        self.check("Moreover,His Majesty.He\\u2026".replace("\\u2026", "\u2026") + "wants it", "Moreover, His Majesty. He...wants it")
        self.check("Mt.Ordeals", "Mt. Ordeals")

    def test_each_speaker_has_a_page(self):
        self.check("\\char00:What?!\\n\\char05:\u2026\\n\\char00:!", "(CECIL): What?!<P>\\n(ROZA): ...<P>\\n(CECIL): !")
        self.check("????:This way!", "???: This way!")

    def test_blank_lines_are_a_new_page(self):
        self.check("Hello.\\n\\line\\line\\lineWho are you?", "Hello.<P>\\nWho are you?")

    def test_pictures_and_short_names(self):
        self.check("\\blackIce2! \\whipDragon and \\clawDragon,", "Blizzara! Dragon's Whisker and Dragon Claw,")
        self.check("The \\musicLoki Harp", "The Loki's Harp")                      # (not "Loki's Harp Harp")
        self.check("3x VoidStone", "3x Void Stone")

    def test_a_newline_is_no_picture(self):
        self.check("Wait\\nkey", "Wait key")                                       # "\\n" + "key"

    def test_a_list_keeps_its_lines(self):
        self.check("Received\u2026\\n1x \\blackVoidStone!\\n1x \\musicLoki!", "Received...\\n1x Void Stone!\\n1x Loki's Harp!")
        self.check("The Lute\\n    - \\musicLoki -\\n   Attained!", "The Lute\\n- Loki's Harp -\\nAttained!")

    def test_songs_and_waits_leave_no_trace(self):
        self.check("Received it!\\song[29]\\wait[28]\\x06", "Received it!")

    def test_a_phrase_over_two_lines(self):
        self.check("In the Sealed\\nCave.", "In the Sealed Cavern.", phrases={"Sealed Cave": "Sealed Cavern"})

    def test_long_pages_are_split_behind_a_sentence(self):
        got = texts().compose("\\n".join(["What did this man do to", "you all these long years?"] * 6))
        pages = got.split(FT.TURN)
        self.assertGreater(len(pages), 1)
        self.assertTrue(all(len(p) <= FT.PAGE and p.endswith("?") for p in pages), pages)

    def test_who_speaks_goes_on_the_name_plate(self):
        def said(t):
            return FT.speeches(t.replace("|", FT.TURN), {"Cecil": "(CECIL)"})
        self.assertEqual(said("(CECIL): Stop!|Now!|Dr. Lugae: No.|(CECIL): ..."),
                         [("(CECIL)", "Stop!" + FT.TURN + "Now!"), ("Dr. Lugae", "No."), ("(CECIL)", "...")])
        self.assertEqual(said("Cecil: Hm.|(ROZA)'s Mom: Hm?|High Monk (YANG) joined!|It is dark."),
                         [("(CECIL)", "Hm."), ("(ROZA)'s Mom", "Hm?"), ("", "High Monk (YANG) joined!" + FT.TURN + "It is dark.")])
        self.assertEqual(said("Cecil: Thanks!|The King\\n- Raiden -\\nReady!")[1][0], "")
        self.assertEqual(said("Cecil: Take it.|Staff of Light - Nirvana - Obtained!")[1][0], "")
        self.assertEqual(said("(PALOM) and (POLOM): Break!"), [("(PALOM) and (POLOM)", "Break!")])
        for nobody in ("I'm studying the three Cs of magic: Cure!", "NOTE: He won't gain levels.", "Hello."):
            self.assertEqual(said(nobody), [("", nobody)])

    def test_faults(self):
        for bad in ("a \\key", "Oh,no", "al-\\nright", "x" * 200, "(?) here", "A\u2026"):
            self.assertTrue(FT.faults(bad), bad)


@unittest.skipUnless(READY, "no vanilla ROM or FF IV PR tables")
class Places(unittest.TestCase):
    def test_vanillas_rooms_are_called_what_the_remaster_calls_them(self):
        import ff4_places
        with open(F4.vanilla_rom_path(), "rb") as f:
            van = F4.Game(f.read())
        p = ff4_places.Places(van, van, data.GameData("ff4"))
        other = [m for m in range(383) if (r := p.rooms_of(m)) and p.of(m) != (
            int(r[0]["area_id"]), None if r[0]["map_title"] == "None" else r[0]["map_title"])]
        self.assertEqual(other, [176])          # "Antlion's Nest", which the room alignment ties to a room of Castle Baron
        self.assertEqual(van.map_titles()[0], "1F")
        self.assertEqual(van.map_titles()[118], "Lung")


if __name__ == "__main__":
    unittest.main()
