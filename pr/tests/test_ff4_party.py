import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import ff4_party  # noqa: E402


def rom():
    import ff4snes
    import snes_rip as R
    path = ff4snes.vanilla_rom_path()
    if not (path and os.path.exists(path) and os.path.exists(R.default_rip_path("ff4"))):
        return None
    with open(path, "rb") as f:
        return ff4snes.Game(f.read())


GAME = rom()


@unittest.skipUnless(GAME, "needs the FF IV ROM and the disassembly's asset list")
class Party(unittest.TestCase):
    """Who the numbers of E7 and E8 are, on the game's own ROM; a character here is their record's number."""

    @classmethod
    def setUpClass(cls):
        slots = range(len(GAME.characters()))
        cls.jobs = {c["props"]["class"]: f"J{c['props']['class']}" for c in GAME.characters()}
        cls.jobs.setdefault(0x0B, "J11")
        cls.make = staticmethod(lambda rules=None: ff4_party.Members(GAME, {s: s for s in slots}, cls.jobs, {s: [s, 0] for s in slots}, rules))
        cls.party = cls.make()

    def test_one_person_under_several_numbers(self):
        who = self.party.characters()
        self.assertEqual(len({who[n] for n in (2, 15, 20)}), 1)          # Kain
        self.assertEqual(len({who[n] for n in (4, 10, 12)}), 1)          # Tellah
        self.assertEqual(len({who[n] for n in (3, 17)}), 1)              # Rydia
        self.assertNotEqual(who[1], who[11])                             # the dark knight is one more character of the remaster's

    def test_who_comes_back_as_they_left(self):
        modes = {n: m.mode for n, m in self.party.members.items()}
        self.assertEqual([modes[n] for n in (1, 2, 3)], ["fresh"] * 3)
        self.assertEqual([modes[n] for n in (10, 15, 17, 20)], ["kept"] * 4)
        self.assertRegex(self.party.join(20), r"^KIT:join \d+ J\d+ kept$")

    def test_cecil_changes_places_with_himself(self):
        self.assertTrue(self.party.join(11).startswith(f"KIT:form {self.party.characters()[11]} fresh"))
        self.assertEqual(self.party.leave(1), "")
        self.assertEqual(self.party.turn(), f"KIT:form {self.party.forms[0]} {self.party.forms[1]} kept")
        self.assertIsNone(self.party.join(25))

    def test_who_fights_alone(self):
        who, fights = self.party.characters(), self.party.fights()
        self.assertEqual(len(fights), 13)
        self.assertEqual([fights[b] for b in (0xF7, 0xF1, 0xF6)],
                         [f"KIT:fighters without {who[3]}", f"KIT:fighters only {who[1]}", f"KIT:fighters only {who[11]}"])
        self.assertEqual(fights[0x1B3], f"KIT:fighters new {who[21]}:{self.party.members[21].job}: {who[19]}:{self.party.members[19].job}:{who[19]},0")
        self.assertEqual(fights[0x1B3], fights[0x1B4])

    def test_who_walks_for_them(self):
        walkers = self.party.walkers()
        self.assertEqual(walkers[1], self.party.forms)
        self.assertEqual(walkers[11], self.party.forms[::-1])
        self.assertEqual(walkers[15], walkers[2])

    def test_a_mods_rules(self):
        party = self.make({"keeps": {5: "geared"}, "bag": {5: 0x48}, "grown": 0x27})
        self.assertRegex(party.join(5), r" geared \d+,0$")
        self.assertRegex(party.leave(5), r" bag 48$")
        self.assertIn("/27:J11 kept", party.join(17))
        with self.assertRaises(ValueError):
            self.make({"proof": {"00/E69A": "ff ff"}})


if __name__ == "__main__":
    unittest.main()
