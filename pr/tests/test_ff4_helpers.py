"""ff4_helpers: attacks that only show something. Vanilla's last fight is told twice, by the SNES monster script and by the Pixel
Remaster's battle script; both must show the same people in the same order."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import ff4_ai  # noqa: E402
import ff4_battle as FB  # noqa: E402
import ff4_helpers as HE  # noqa: E402
import ff4snes as F4  # noqa: E402
from prkit import data  # noqa: E402

ROM = F4.vanilla_rom_path()
READY = bool(ROM and os.path.exists(ROM))
try:
    GAME = data.GameData("ff4")
    READY = READY and GAME.extracted
except (KeyError, FileNotFoundError):
    READY = False
SCRIPT = os.path.join(ff4_ai.E.GAME_DIR, "battle_script", "Assets", "GameAssets", "Serial", "Res", "Battle", "BattleScript", "sc_b_0074_4.json")


def attacks(row):
    """The attacks of one row of acts, in order."""
    out, i = [], 0
    while i < len(row) and row[i] != 0xFF:
        if row[i] < 0xC0:
            out.append(row[i])
        i += 2 if 0xE8 <= row[i] <= 0xF9 else 1
    return out


@unittest.skipUnless(READY, "needs the original game's ROM and the extracted game")
class Helpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(ROM, "rb") as f:
            cls.rom = f.read()
        game = F4.Game(cls.rom)
        cls.data = game.data
        cls.records = FB.attack_records(game.data, game.rip)
        cls.tables = ff4_ai.tables(cls.rom, cls.rom)

    def test_the_same_people_in_the_same_order(self):
        with open(SCRIPT, encoding="utf-8-sig") as f:
            acts = [m["operands"]["iValues"][2] for m in json.load(f)["Mnemonics"] if m["mnemonic"] == "BattleAction"]
        self.assertEqual(acts[::2], acts[1::2], "each is played twice: they come, they go")
        shown = [a for row in self.tables["actions_moon"] for a in attacks(row) if a in HE.ROW or a == HE.GONE]
        self.assertEqual(shown[1::2], [HE.GONE] * 4)
        self.assertEqual([HE.SHOWS[a] for a in shown[::2]], acts[::2])

    def test_no_harmless_attack_is_a_blow(self):
        """The host takes the plain attack for one it has no ability for."""
        used = {a for t in ("actions", "actions_moon") for row in self.tables[t] for a in attacks(row)}
        still = used & HE.harmless(self.records)
        self.assertTrue({0xB3, 0xB4, 0xB5, 0xB6, 0xB7, 0xB8, 0xBB, 0xBF} <= still)
        self.assertEqual(still - set(HE.abilities(self.records, {})), {HE.GONE})

    def test_a_mod_s_own_ability_stays(self):
        self.assertNotIn(0xBB, HE.abilities(self.records, {0xBB: 5}))

    def test_the_last_fight_waits_for_the_helpers(self):
        self.assertEqual(HE.held(self.data), {0x1B7: [0xB7]})
        rom = bytearray(self.data)
        rom[3 * 0x8000 + 0x237B] ^= 1
        self.assertEqual(HE.held(rom), {})

    def test_whom_the_pictures_are_of(self):
        sprites = {a: tuple((v - 0x80) // 8 for v in pair) for a, pair in HE.pictures(self.data).items()}
        self.assertEqual({a: v for a, v in sprites.items() if a != 0xB7}, {0xB5: (7, 8), 0xB4: (4, 3), 0xB6: (6, 10)})

    def test_a_mod_that_asks_who_is_away(self):
        base = 0x0D * 0x8000 + 0x7D1C
        self.assertEqual(self.data[base + 9], 0xA0)
        rom = bytearray(self.data)
        rom[base + 9], rom[base + 8 * 4 + 3] = 0x12, 0x40
        rules = {"away": [(1, 5), (2, 6)], "others": {0x40: 15}}
        self.assertEqual(HE.changed(rom, self.data, rules), {0xB4: {0: ("away", 2)}, 0xB7: {1: ("class", 15)}})
        self.assertEqual(HE.changed(self.data, self.data, None), {})
        with self.assertRaises(ValueError):
            HE.changed(rom, self.data, {"away": rules["away"]})
