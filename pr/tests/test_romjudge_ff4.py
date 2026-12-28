"""The ROM judge of FF IV (tools/romjudge/ff4.py): vanilla's own battle code, run, against the numbers its known formulas give;
the port's rules (ff4_spells.py) and rows judged by it. Needs the US ROM, the remaster's tables and the .NET SDK.

    python -m unittest tests.test_romjudge_ff4 -v
"""
import os
import shutil
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import ff4_spells as SP  # noqa: E402
import ff4snes as S  # noqa: E402
from prkit import games  # noqa: E402
from romjudge import attacks_ff4 as A  # noqa: E402
from romjudge.ff4 import ITEM, UNDEAD, Act, Game, Unit  # noqa: E402

CURE, LIFE, FIRE, FATAL, METEO, DRAIN, BOMB, CHOCOBO, MIST = 0x0E, 0x13, 0x1D, 0x2B, 0x2F, 0x2D, 0x4E, 0x51, 0x74
CURE1, CURE2 = 0xCE, 0xCF
SKILLED = dict(wisdom=40, will=40, level=50)
READY = os.path.exists(S.vanilla_rom_path()) and shutil.which("dotnet")
TABLES = READY and os.path.exists(os.path.join(games.get("ff4").vanilla, "master", *A.MASTER, "ability.csv"))


def ally(**more):
    return Unit(actor=2, **{**dict(hp=1000, max_hp=9999, vitality=30), **more})


def foe(**more):
    return Unit(**{**dict(hp=9000, max_hp=60000), **more})


def one(attack, by=None, on=None, *rest, **more):
    return Act(attack, by or Unit(actor=1, **SKILLED), on or foe(), *rest, **more)


KINDS = tuple(1 << k for k in range(8))
ELEMENTS = ((dict(weak=0x01), 2), (dict(weak=0x81), 4), (dict(strong=0x01), .5), (dict(strong=0x41), -1), (dict(strong=0x02), 1))      # of fire
ACTS = {"fire": one(FIRE), "fire against magic defence": one(FIRE, on=foe(mdef=(0, 0, 10))), "fire on three": one(FIRE, None, foe(), 3),
        "fire of a master": one(FIRE, Unit(actor=1, wisdom=99, will=0, level=99)), "meteor": one(METEO),
        "fire of the first": one(FIRE, Unit(actor=1, first=True, **SKILLED)), "fire of the blind": one(FIRE, Unit(actor=1, states=(1,), **SKILLED)),
        "fire on who evades": one(FIRE, on=foe(mdef=(3, 40, 0))),
        **{f"fire on element {k}": one(FIRE, on=foe(**on)) for k, (on, _) in enumerate(ELEMENTS)},
        "cure": one(CURE, on=ally()), "cure on the undead": one(CURE, on=foe(kinds=UNDEAD)), "life": one(LIFE, on=ally(hp=0, states=(7,))),
        "potion": one(CURE1, on=ally(), command=ITEM), "stronger potion": one(CURE2, on=ally(), command=ITEM),
        "a call": one(CHOCOBO - 0x1C), "a monster's call": one(CHOCOBO, Unit(**SKILLED), ally()),             # a caller's list is 1C lower
        "death": one(FATAL), "death on a boss": one(FATAL, on=foe(boss=True)), **{f"death on kind {k:02X}": one(FATAL, on=foe(kinds=k)) for k in KINDS}, "mist on a boss": one(MIST, on=foe(boss=True)),
        "drain": one(DRAIN), "bomb": one(BOMB, Unit(hp=3000, max_hp=9000, **SKILLED), ally()),
        "salve": one(0, None, ally(), A.OTHERS, command=A.SALVE, ram=((A.BAG, bytes([0, CURE1, 9, 0])),))}


@unittest.skipUnless(READY, "the US ROM and the .NET SDK")
class Formulas(unittest.TestCase):
    """A spell has stat / 4 + 1 hits, each at (its rate + stat / 2) of 99; each does four times its power and up to half as much
    again, less the magic defence; all together is shared among the targets."""
    @classmethod
    def setUpClass(cls):
        game = Game(S.vanilla_rom_path())
        cls.did = dict(zip(ACTS, game.acts(ACTS.values())))
        cls.unlucky = game.acts([ACTS["fire on who evades"]], lucky=False)[0]

    def deals(self, what, *numbers):
        self.assertEqual(self.did[what].numbers, numbers * (1 if len(numbers) == 3 else 3), what)

    def test_a_spell(self):
        self.assertEqual((self.did["fire"].hits, self.did["fire"].evades[1]), ((120, 11), 0))
        self.deals("fire", 176, 220, 264)                         # power 4, eleven hits: 16..24 each
        self.deals("fire against magic defence", 66, 110, 154)
        self.deals("fire on three", 58, 73, 88)
        self.deals("fire of a master", 400, 500, 600)             # 25 hits

    def test_a_spell_deals_9999_at_most(self):
        self.deals("meteor", 8800, 9999, 9999)

    def test_elements(self):
        for k, (_, times) in enumerate(ELEMENTS):
            self.deals(f"fire on element {k}", *(int(n * times) for n in (176, 220, 264)))

    def test_healing(self):
        self.deals("cure", -176, -220, -264)
        self.deals("cure on the undead", 176, 220, 264)
        self.deals("potion", -64, -80, -96)                       # power 2; an item always hits eight times
        self.deals("stronger potion", -320, -400, -480)
        self.deals("life", -150)                                  # five times the vitality, at one try
        self.assertEqual(self.did["life"].hits, (95, 1))

    def test_who_is_first_and_who_is_blind(self):
        self.assertEqual((self.did["fire of the first"].hits, self.did["fire of the blind"].hits), ((150, 11), (60, 11)))

    def test_evasion(self):
        self.assertEqual(self.did["fire on who evades"].evades, (40, 3))
        self.deals("fire on who evades", 128, 160, 192)
        self.assertEqual(self.unlucky.numbers, (None,) * 3)

    def test_a_creature_is_twice_as_strong_for_a_character(self):
        self.deals("a call", 440, 550, 660)
        self.deals("a monster's call", 220, 275, 330)

    def test_death_and_bosses(self):
        self.assertEqual((self.did["death"].target.hp, self.did["death on a boss"].target.hp), (-9000, 0))
        self.deals("mist on a boss", 8, 10, 12)                   # a sure attack: one hit all the same

    def test_whom_nothing_kills_outright(self):
        self.assertEqual({k for k in KINDS if not self.did[f"death on kind {k:02X}"].target.hp}, {0x02, 0x08, 0x80})      # machines, spirits, the undead

    def test_drain_and_own_hp(self):
        self.assertEqual(self.did["drain"].own, tuple(-n for n in self.did["drain"].numbers))
        self.deals("bomb", 3000, 3128, 3255)

    def test_salve_goes_by_the_places(self):
        self.deals("salve", -12, -16, -19)                        # a potion's, among all five


@unittest.skipUnless(READY, "the US ROM and the .NET SDK")
class Rules(unittest.TestCase):
    def test_the_ports_rules_give_the_roms_numbers(self):
        import ff4_spell_vectors as V
        lines, wrong = V.make(S.vanilla_rom_path(), 300, 11)
        self.assertGreater(len(lines), 150)
        self.assertEqual(wrong, [])

    def test_a_rule_from_a_record(self):
        spells = {s.id: s.props for s in S.Game.load(S.vanilla_rom_path()).spells()}
        self.assertEqual(SP.rule(spells[FIRE], FIRE), {"does": "damage", "power": 4, "hit": 100})
        self.assertEqual(SP.rule(spells[LIFE], LIFE), {"does": "life", "power": 0, "hit": 75, "tries": 1, "will": True, "boss": True})
        self.assertEqual(SP.rule(spells[MIST], MIST, sure=True), {"does": "damage", "power": 2, "hit": 100, "least": True, "boss": True, "whole": True})


@unittest.skipUnless(TABLES, "the US ROM, the remaster's tables and the .NET SDK")
class Rows(unittest.TestCase):
    def test_rows_are_judged(self):
        game, cases = A.plain()
        cure, potion = (next(c for _, c in cases if c.key == key) for key in (f"character:{CURE:02X}", f"item:{CURE1:02X}"))
        weak, strange = cure.row._replace(power=cure.row.power // 2), cure.row._replace(functions=((999, 0, 0, 0),))
        got = game.compare([("character", c) for c in (cure, cure._replace(row=weak), cure._replace(row=strange), potion)])
        self.assertEqual([v.what for v in got], ["same", "differs", "unknown", "differs"])      # the remaster's potion heals a set number
        self.assertAlmostEqual(got[1].ratio, .5, places=1)


if __name__ == "__main__":
    unittest.main()
