"""FF V's battle records for the kit's SNES rules (tools/ff5_battle.py), against the plain ROM and the remaster's own rows."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import ff5_battle as FB  # noqa: E402
import ff5snes as F5  # noqa: E402

try:
    ROM = F5.vanilla_rom_path()
    GAME = F5.Game(open(ROM, "rb").read()) if ROM and os.path.exists(ROM) else None
except Exception:  # noqa: BLE001
    GAME = None
# what a row's numbers are, by the remaster's name of the attack: (attack type, which of the record's three the row's have)
NUMBERS = {"ELEMENT_DAMAGE": (0x06, "-b-"), "GRAVITON": (0x07, "ab-"), "COMMET": (0x09, "ab-"), "MGC_PHY_ATTACK": (0x0A, "ab-"), "DAMAGE_OPTION": (0x0B, "-bc"),
           "DEATH": (0x17, "a--"), "SET_STATUS_A": (0x12, "a--"), "SET_STATUS_C": (0x14, "a--"), "SET_HP": (0x0F, "a--"), "EARTHQUAKE": (0x2D, "-b-"),
           "HASTE_SLOW": (0x16, "a--"), "HEALING_POTION": (0x24, "ab-"), "ETHER": (0x25, "ab-"), "HEAL_AND_CURE": (0x42, "abc"), "STATIC": (0x28, "abc"),
           "ASPIL": (0x0E, "ab-"), "DRAIN": (0x0D, "ab-"), "MAGIC_HAMMER": (0x53, "ab-"), "TAIL_SCREW": (0x3E, "ab-"), "MARGIN_DAMAGE": (0x54, "a--"),
           "CURE_DEAD": (0x1A, "a-c"), "DESION": (0x18, "ab-")}
WRONG = {301}          # a mix whose power the remaster has as 6, its element's number; 227 on the SNES


@unittest.skipUnless(GAME, "no FF V ROM")
class Records(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from prkit import data
        cls.rows = data.GameData("ff5").table("ability").rows

    def test_the_specials_are_the_remasters_rows(self):
        """Every run of SPECIAL_RUNS lines up: the same attack, the same numbers"""
        seen, odd = 0, {}
        for pid, rec in FB.specials(GAME).items():
            if pid not in self.rows:                                     # (a place the remaster leaves empty)
                continue
            kind, which = NUMBERS.get(self.rows[pid]["process_prog"], (None, ""))
            r = bytes.fromhex(rec)
            if kind is None or r[4] == 0x51 and kind == 0x12:            # (Levels up and down: the row says a state)
                continue
            seen += 1
            row = [int(self.rows[pid]["data_" + c]) for c in "abc"]
            if r[4] & 0x7F != kind or any(w != "-" and r[5 + k] != row[k] for k, w in enumerate(which)):
                odd[pid] = (self.rows[pid]["process_prog"], row, rec)
        self.assertEqual(set(odd), WRONG, odd)
        self.assertGreater(seen, 40)

    def test_commands_that_wait(self):
        c = FB.commands(GAME)
        self.assertEqual((c["8"][4:8], c["13"][4:8]), ("0010", "1080"))      # doubles its blow; in the air, never misses
        self.assertEqual((c["1089"], c["821"], c["607"], c["1090"]), (c["23"], c["8"], c["13"], c["1"]))

    def test_a_job_has_the_skills_it_teaches(self):
        """The contents of FIRST_SKILL on are the ROM's skills: what a job can do by itself is among those the remaster's job teaches"""
        import ff5_idmap
        from prkit import data
        idm, skills = ff5_idmap.load(), FB.skills(GAME)
        teaches = {}
        for r in data.GameData("ff5").table("learning").rows.values():
            teaches.setdefault(int(r["job_id"]), set()).add(r["content_id"])
        for j in GAME.jobs():
            for i, byte in enumerate(j["passives"]):
                got = 0
                for c in teaches.get(idm.job(j["id"]), ()):
                    got |= bytes.fromhex(skills.get(c, "0000"))[i]
                self.assertEqual(byte & ~got, 0, (j["name"], j["passives"]))
        self.assertEqual((skills["333"], skills["339"]), ("0040", "4000"))       # Barehanded, Shirahadori

    def test_copies_read_like_their_spell(self):
        known = {124, 126, 135, 141}
        like = FB.likenesses(self.rows, known)
        self.assertTrue(like and set(like.values()) <= known and not set(like) & known)
        for copy, spell in like.items():
            a, b = self.rows[copy], self.rows[spell]
            self.assertIn(int(a["data_b"]), (int(b["data_b"]), int(b["data_b"]) // 2))
            self.assertEqual([a[c] for c in FB.SAME if c != "data_b"], [b[c] for c in FB.SAME if c != "data_b"])


if __name__ == "__main__":
    unittest.main()
