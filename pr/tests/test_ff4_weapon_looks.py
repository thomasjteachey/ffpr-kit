"""ff4_weapon_looks: a FF IV mod's weapons as the remaster's sprites in its colors and pixels, their hits and throws."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import ff4_idmap  # noqa: E402
import ff4_weapon_looks as W  # noqa: E402
import ff4snes as F4  # noqa: E402
import weapon_drawings as D  # noqa: E402
from prkit import data, games  # noqa: E402

ROM = F4.vanilla_rom_path()
FF4 = games.get("ff4")
READY = ROM and os.path.exists(ROM) and FF4.installed and data.GameData("ff4").extracted
ICE_CLAW, SHADOW, LEGEND, FIRE_SWORD, DWARF_AXE, MOON, HARP = 2, 22, 25, 28, 57, 67, 68


@unittest.skipUnless(READY, "needs the original game's ROM and the installed game")
class Vanilla(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(ROM, "rb") as f:
            cls.rom = f.read()
        gd = data.GameData("ff4")
        rows = gd.table("weapon").rows
        cls.slots = {i: r for i, r in W.items(ff4_idmap.load()).items() if r in rows}
        cls.van = W.Weapons(cls.rom)
        cls.art = W.Art(cls.van, {i: rows[r] for i, r in cls.slots.items()}, gd.table("battle_equipment_asset").rows,
                        gd.table("battle_effect_asset").rows, D.Sprites(FF4.install, "ff4"))
        with open(gd.asset_path("misc", "Assets/GameAssets/Serial/Data/Misc/serial_misc_assets.json"), encoding="utf-8") as f:
            back = {r: i for i, r in cls.slots.items()}
            cls.art.throws = {back[t["weapon_id"]]: t["battle_effect_asset_id"] for t in json.load(f)[W.THROWS]}

    def looks(self, *slots, likes=None, **edits):
        """The looks with some records changed: slot -> (palette, picture, hit, routine)."""
        rom = bytearray(self.rom)
        for name, value in edits.items():
            at = self.van.rom.offset(self.van.at["record"]) + 4 * int(name[1:])
            rom[at:at + 4] = bytes(value)
        return W.Looks(W.Weapons(bytes(rom)), self.art, {s: self.slots[s] for s in slots or self.slots}, likes)

    def test_the_original_needs_nothing(self):
        looks = self.looks()
        self.assertEqual((looks.weapons, looks.drawings, looks.notes), ({}, {}, []))
        for slot, row in self.slots.items():     # another asset only where the remaster gave one picture and palette two
            self.assertEqual(self.van.record(slot)[:2], self.van.record(looks.like[row])[:2])
            self.assertLess(looks.hits[row], W.EFFECT_ROWS)
        thrown = self.looks(*self.art.throws)
        self.assertEqual(thrown.effects, {})
        self.assertEqual(set(thrown.discs), {self.slots[s] for s in self.art.throws})

    def test_every_sprite_a_weapon_shows_is_one_of_its_pictures(self):
        lost = [i for i in self.art.weapons if "Default_00" not in self.art.pictures(i) and self.art.weapons[i].routine != W.ARROW]
        self.assertEqual(lost, [])

    def test_another_palette_is_the_same_sprite_in_other_colors(self):
        row, green = self.slots[LEGEND], 0x1B
        r = self.van.record(LEGEND)
        looks = self.looks(LEGEND, **{f"_{LEGEND}": (0x2C, *r[1:])})
        look = looks.weapons[row]
        self.assertNotIn("drawing", look)
        self.assertIn("colors", look)
        wanted = {W._turned(*at): self.van.palette(0x2C)[i] for at, i in self.van.drawing(r.picture).items()}
        shown = D.shown(self.art.sprites.group(look["asset"])["Default_00"], "Default_00", look, looks.drawings)
        dx = min(x for x, _ in shown) - min(x for x, _ in wanted)
        self.assertEqual({(x - dx, y): c[:3] for (x, y), c in shown.items()}, wanted)
        self.assertNotEqual(green, 0x2C)

    def test_another_picture_is_drawn_over_the_likest_weapon(self):
        r = self.van.record(LEGEND)
        looks = self.looks(LEGEND, **{f"_{LEGEND}": (r.palette, 0x09, r.hit, r.routine)})     # a sword that is a hammer
        look = looks.weapons[self.slots[LEGEND]]
        shown = D.shown(self.art.sprites.group(look["asset"])["Default_00"], "Default_00", look, looks.drawings)
        self.assertEqual(len(shown), len(self.van.drawing(0x09)))
        self.assertTrue(all(len(row) <= 16 for d in looks.drawings.values() for s in d.values() for row in s["rows"]))

    def test_the_hit_takes_the_nearest_color_or_one_of_its_own(self):
        r = self.van.record(LEGEND)
        family = {i for i in self.art.effects if "hitslashsp" in self.art.effects[i]["asset_name"]}
        looks = self.looks(LEGEND, **{f"_{LEGEND}": (0x22, *r[1:])})
        self.assertEqual(self.art.effects[looks.hits[self.slots[LEGEND]]]["asset_name"], "ef_ff4_hitslashspblue")
        looks = self.looks(LEGEND, **{f"_{LEGEND}": (0x1B, *r[1:])})
        hit = looks.hits[self.slots[LEGEND]]
        self.assertGreaterEqual(hit, W.EFFECT_ROWS)
        self.assertIn("ramp", looks.effects[hit]["layers"]["*"])
        self.assertIn(looks.rows[hit]["asset_name"], {self.art.effects[i]["asset_name"] for i in family})

    def test_an_elements_hit_keeps_its_picture(self):
        r = self.van.record(FIRE_SWORD)
        looks = self.looks(FIRE_SWORD, **{f"_{FIRE_SWORD}": (0x1B, *r[1:])})
        self.assertEqual(self.art.effects[looks.hits[self.slots[FIRE_SWORD]]]["asset_name"], "ef_ff0_hitfireslash")

    def test_a_weapon_that_flies_shows_its_own_pictures(self):
        looks = self.looks(MOON, **{f"_{MOON}": (0x2C, *self.van.record(MOON)[1:])})
        hit = looks.hits[self.slots[MOON]]
        self.assertEqual(looks.effects[hit], {"layers": {W.FLYING: {"weapon": self.slots[MOON]}}})
        self.assertEqual(looks.rows[hit]["asset_name"], "ef_ff4_throwring")

    def test_the_disc_is_the_palettes(self):
        looks = self.looks(LEGEND)
        self.assertEqual(looks.discs[self.slots[LEGEND]], self.art.throws[LEGEND])
        looks = self.looks(HARP, **{f"_{HARP}": (0x17, *self.van.record(HARP)[1:])})
        self.assertGreaterEqual(looks.discs[self.slots[HARP]], W.EFFECT_ROWS)

    def test_a_profile_can_name_the_likest(self):
        looks = self.looks(ICE_CLAW, likes={ICE_CLAW: DWARF_AXE})
        self.assertEqual(looks.assets[self.slots[ICE_CLAW]], self.art.asset(DWARF_AXE))

    def test_moved_code_is_refused(self):
        rom = bytearray(self.rom)
        rom[self.van.rom.offset(W.SITES["hits"][0])] = 0xEA
        with self.assertRaises(W.PictureError):
            W.Weapons(bytes(rom))


if __name__ == "__main__":
    unittest.main()
