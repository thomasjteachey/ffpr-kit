"""ff4_attack_looks: a FF IV mod's attacks take the PR's effects by their animation, in their colors; summons are drawn by
the ROM's own code."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import attack_looks  # noqa: E402
import ff4_attack_looks as A  # noqa: E402
import ff4snes as F4  # noqa: E402

ROM = F4.vanilla_rom_path()
LIT, FIRE, VENOM, SIGHT = 35, 29, 28, 23
SHIVA, ODIN, ASURA = 82, 88, 90


@unittest.skipUnless(ROM and os.path.exists(ROM), "needs the original game's ROM")
class Vanilla(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(ROM, "rb") as f:
            cls.rom = f.read()
        cls.van = A.Attacks(cls.rom)
        cls.assets = {a: 100 + a for a in cls.van.seen()}
        cls.table = {100 + a: {"asset_name": f"effect_{a}", "se_asset_id": str(1000 + cls.van.record(a).sound), "se_asset_id_1": "0"}
                     for a in cls.van.seen()}

    def edited(self, attack, record=None, sound=None):
        rom = bytearray(self.rom)
        at = self.van.rom.offset(self.van.at["attack"]) + 4 * (attack - 1)
        if record:
            rom[at:at + 4] = bytes(record)
        if sound is not None:
            rom[self.van.rom.offset(self.van.at["sound"]) + attack - 1] = sound
        return bytes(rom)

    def raw(self, attack):
        return self.van.bytes("attack", attack - 1, 4)

    def looks(self, rom, sounds=None, **options):
        mod = A.Attacks(rom, **options)
        return attack_looks.Looks(mod, self.van, self.assets, self.table, dict(self.assets), sounds)

    def test_the_original_game_keeps_its_effects(self):
        looks = self.looks(self.rom)
        self.assertEqual({a: e for a, e in looks.effects.items() if e != self.assets[a]}, {})
        self.assertEqual((looks.rows, looks.notes), ({}, []))

    def test_a_twin_in_other_colors_and_with_another_sound(self):
        palette = self.raw(LIT)[0] + 1
        rom = self.edited(FIRE, [palette, *self.raw(LIT)[1:]], sound=77)
        looks = self.looks(rom, sounds={77: ["1234"]})
        row = looks.effects[FIRE]
        self.assertEqual((row, looks.rows[row]["asset_name"], looks.rows[row]["se_asset_id"]),
                         (attack_looks.EFFECT_ROWS, f"effect_{LIT}", "1234"))
        self.assertEqual(looks.looks[row]["layers"]["*"]["ramp"][0], "#000000")

    def test_pieces_no_vanilla_attack_has_together_ask_the_mod(self):
        rom = self.edited(FIRE, [self.raw(FIRE)[0], self.raw(LIT)[1], self.raw(FIRE)[2], self.raw(LIT)[3]])
        self.assertIn("none of the original game's", self.looks(rom).notes[0])
        likes = self.looks(rom, likes={FIRE: f"effect_{VENOM}"}, layers={FIRE: {"*": 0}})
        self.assertEqual(likes.rows[likes.effects[FIRE]]["asset_name"], f"effect_{VENOM}")

    def test_the_games_summons(self):
        self.assertIsNone(self.van.creature(SIGHT))
        shiva, odin, asura = map(self.van.creature, (SHIVA, ODIN, ASURA))
        self.assertEqual((shiva.w, shiva.h, len(shiva.frames)), (48, 48, 2))
        self.assertEqual((odin.w, odin.h, len(odin.frames)), (64, 80, 3))       # the sword up, down
        self.assertEqual((asura.w, asura.h, len(asura.frames)), (64, 80, 3))    # her three faces
        side, px = A.squared(odin)
        self.assertEqual((side, len(px)), (80, 80 * 80 * 4))

    def test_a_layer_takes_the_mods_creature(self):
        mod = A.Attacks(self.rom, layers={ODIN: {"odin*": {"creature": ["a", "b"]}, "*": 0},
                                          SHIVA: {"body": {"creature": "particle"}}})
        layers, pictures, notes = A.with_creatures(mod, self.van)
        self.assertEqual(layers[ODIN], {"odin*": {"frames": {"A": "creature_88_0.png", "B": "creature_88_1.png",
                                                            "*": "creature_88_0.png"}}, "*": 0})
        self.assertEqual(layers[SHIVA], {"body": {"image": "creature_82.png", "pixels": 48}})
        self.assertEqual((len(pictures), notes), (4, []))
        with self.assertRaises(A.LookError):
            A.with_creatures(A.Attacks(self.rom, layers={SIGHT: {"x": {"creature": []}}}), self.van)


if __name__ == "__main__":
    unittest.main()
