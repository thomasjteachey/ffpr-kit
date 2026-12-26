"""port_attack_looks: a mod's attack takes the game's effect with its animations, in its palette's colors."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import color_grade  # noqa: E402
import prdata as P  # noqa: E402

FIRE, ICE, BOLT, DOOM = 0x00, 0x01, 0x02, 0x0D


class Ramps(unittest.TestCase):
    def test_a_palette_in_order(self):
        row = color_grade.ramp([(255, 255, 128), (128, 64, 0), (128, 64, 0)], 3)
        self.assertEqual(row[0], "#000000")
        self.assertEqual(color_grade.by_ramp(row, (0, 0, 0)), (0, 0, 0))
        self.assertGreater(int(row[2][5:], 16), 127)          # white takes the lightest color, at full strength
        self.assertEqual(color_grade.ramp([(0, 0, 100)], 2)[1], "#0000FF")
        with self.assertRaises(ValueError):
            color_grade.ramp([(0, 0, 0)])


@unittest.skipUnless(P.VANILLA_ROM and os.path.exists(P.VANILLA_ROM), "needs the original game's ROM")
class Attacks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ff6snes
        import port_attack_looks as L
        cls.L, cls.rom = L, bytes(ff6snes.rom_bytes(P.VANILLA_ROM))
        cls.assets = L.original()
        cls.table = P.Table("battle_effect_asset").rows

    def looks(self, rom, **how):
        return self.L.Looks(self.L.Attacks(rom, **how), self.L.Attacks(self.rom), self.assets, self.table, dict(self.assets))

    def changed(self, **bytes_at):
        rom = bytearray(self.rom)
        at = self.L.TABLE[1]
        for name, put in bytes_at.items():
            attack, value = put
            start = at + self.L.SIZE * attack + (6 if name == "palettes" else 0)
            rom[start:start + len(value)] = value
        return bytes(rom)

    def record(self, attack):
        at = self.L.TABLE[1] + self.L.SIZE * attack
        return self.rom[at:at + self.L.SIZE]

    def test_the_original_game_keeps_its_effects(self):
        looks = self.looks(self.rom)
        self.assertEqual({a: e for a, e in looks.effects.items() if e != self.assets[a]}, {})
        self.assertEqual((looks.rows, looks.notes), ({}, []))

    def test_another_attacks_animations_bring_its_effect(self):
        looks = self.looks(self.changed(whole=(ICE, self.record(DOOM))))
        self.assertEqual(looks.effects[ICE], self.assets[DOOM])
        self.assertEqual(looks.rows, {})

    def test_another_palette_is_a_row_of_its_own(self):
        rom = self.changed(palettes=(FIRE, self.record(ICE)[6:7]))
        looks = self.looks(rom)
        row = looks.effects[FIRE]
        self.assertEqual(row, self.L.EFFECT_ROWS)
        self.assertEqual(looks.rows[row]["asset_name"], self.table[self.assets[FIRE]]["asset_name"])
        ramp = looks.looks[row]["layers"]["*"]["ramp"]
        self.assertEqual((ramp[0], len(ramp)), ("#000000", color_grade.RAMP))
        kept = self.looks(rom, layers={FIRE: {}})             # "the remaster's own colors look like it"
        self.assertEqual(kept.effects[FIRE], self.assets[FIRE])

    def test_new_animations_ask_the_profile(self):
        odd = bytes((self.record(BOLT)[0], self.record(BOLT)[1])) + self.record(DOOM)[2:4]
        rom = self.changed(whole=(ICE, odd))
        self.assertNotIn(ICE, self.looks(rom).effects)
        self.assertEqual(len(self.looks(rom).notes), 1)
        likes = self.looks(rom, likes={ICE: BOLT}, layers={ICE: {"ring": None, "*": ["#FF0000"]}})
        look = likes.looks[likes.effects[ICE]]["layers"]
        self.assertEqual((look["ring"], look["*"]["ramp"][-1]), ({}, "#FF0000"))


if __name__ == "__main__":
    unittest.main()
