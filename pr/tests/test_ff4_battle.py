"""ff4_battle and ff4_battle_rows: a FF IV mod's battle rules from its ROM. Vanilla stands in for the mod: what is read from
its ROM must be what the Pixel Remaster's own tables say."""
import contextlib
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import ff4_ai  # noqa: E402
import ff4_battle as FB  # noqa: E402
import ff4snes as F4  # noqa: E402
import switch_rows  # noqa: E402
from ff4_battle_rows import BattleRows  # noqa: E402
from prkit import data  # noqa: E402

ROM = F4.vanilla_rom_path()
READY = bool(ROM and os.path.exists(ROM))
try:
    GAME = data.GameData("ff4")
    READY = READY and GAME.extracted
except (KeyError, FileNotFoundError):
    READY = False


@unittest.skipUnless(READY, "needs the original game's ROM and the extracted game")
class Vanilla(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(ROM, "rb") as f:
            cls.rom = f.read()

    def setUp(self):
        import port_ff4
        with contextlib.redirect_stdout(io.StringIO()):
            self.port = port_ff4.Port(self.rom, "test", self.rom, GAME, read_font=False)
        self.rows = BattleRows(self.port)

    def test_commands_of_the_us_game(self):
        sets = self.rows.command_sets()
        self.assertEqual(sets[4], [1, 7, 8, 9, 3])
        self.assertEqual(sets[13], [1, 7, 14, 57, 3])                  # Cover, and Cease Cover behind it
        self.assertEqual(sets[11], [1, 16, 17, 15, 3])
        row = self.port.mm.table("character_status").rows[13]
        self.assertEqual([row[f"command_id{k}"] for k in range(1, 7)], ["1", "7", "14", "57", "3", "0"])

    def test_waits_are_the_remasters(self):
        ability = GAME.table("ability").rows
        for code, row in {0x05: 165, 0x07: 180, 0x0A: 175, 0x0C: 168, 0x11: 173, 0x12: 172}.items():
            self.assertEqual(self.rows.wait(code), int(ability[row]["ability_wait"]), f"command {code:02X}")

    def test_groups_are_found_or_made(self):
        r = self.rows
        self.assertEqual(r.function_group((2,)), 2)
        self.assertEqual(r.function_group((38, 36), (41, 215)), 60)
        new = r.function_group((38, 99))
        self.assertNotIn(new, GAME.table("function_group").rows)
        self.assertEqual(r.function_group((38, 99)), new)
        self.assertEqual(r.conditions(r.condition_group([32])), {32})
        more = r.condition_group([32, 36])
        self.assertEqual(r.conditions(more), {32, 36})
        r.also_off([1], 36)
        self.assertEqual(self.port.mm.table("command").rows[1]["condition_group_id"], str(more))

    def test_draw_takes_the_old_rows_away(self):
        self.rows.draw(1, [(57, 64), (59, 191, 72)])
        t = self.port.mm.table("ability_random_group").rows.values()
        self.assertEqual([(r["ability_id"], r["invocation_rate"], r["condition_group_id"]) for r in t if r["group_id"] == "1"],
                         [("57", "64", "0"), ("59", "191", "72")])
        self.assertGreater(self.rows.draw(None, [(57, 1)]), 16)

    def test_a_spell_of_no_list(self):
        new = self.rows.spell(0x1D, picture=0x23, standard_value=7)
        row, fire, lit = (self.port.mm.table("ability").rows[i] for i in (new, self.port.spell_row(0x1D), self.port.spell_row(0x23)))
        self.assertEqual((row["use_value"], row["ability_group_id"], row["standard_value"]), ("0", "0", "7"))
        self.assertEqual(row["battle_function_group_id"], fire["battle_function_group_id"])
        self.assertEqual(row["battle_effect_asset_id"], lit["battle_effect_asset_id"])
        names = [r["mes_id_name"] for r in self.port.mm.table("content").rows.values() if r["type_value"] == str(new) and r["type_id"] == "4"]
        self.assertEqual(len(names), 1)
        self.assertNotIn(names[0], ("", "None"))

    def test_what_spells_and_items_do(self):
        r, abilities = self.rows, self.port.mm.table("ability").rows
        fire, mist, strike = (self.port.spell_row(slot) for slot in (0x1D, 0x74, 0xA7))
        copy, own = r.spell(0x1D, use_value=0), r.spell(0x1D, standard_value=7)
        self.port.mm.table("ability").set(mist, "invalid_boss", 1)                                 # as the port makes a row of its record
        out = FB.spells(self.port, r, {}, FB.SURE, {copy: {"does": None}}, apart=(0xCF,))
        rules = {int(row): rule for row, rule in out["abilities"].items()}
        self.assertEqual(rules[fire], {"does": "damage", "power": 4, "hit": 100})
        self.assertEqual((rules[own]["power"], rules[copy]), (7, {"does": None}))
        self.assertEqual((rules[mist]["least"], abilities[mist]["invalid_boss"]), (True, "0"))      # lands on a boss too
        self.assertEqual(rules[strike]["does"], "strike")
        self.assertNotIn("42", [self.port.mm.table("function_group").rows[int(abilities[strike]["battle_function_group_id"])][f"function{k}_id"] for k in (1, 2, 3)])
        doom = rules[self.port.spell_row(0x2B)]                    # kills outright, but for the undead, spirits and machines
        self.assertEqual((FB.spared(self.rom), doom["spares"], doom["boss"]), ((0x82, 0x8A), [3, 4, 8], True))
        self.assertNotIn("spares", rules[mist])
        potion, stronger = (str(self.port.idm.item(i)[1]) for i in (0xCE, 0xCF))
        self.assertEqual(out["items"][potion], {"does": "heal", "power": 2, "hit": 100, "hits": 8})
        self.assertNotIn(stronger, out["items"])

    def test_monsters_evade_as_the_game_loads_them(self):
        made = self.rows.spell(0x74)                       # an attack of the monsters': one hit at least, one alone on a boss
        got = FB.evasion(self.port, self.rows.copies)
        for m in self.port.van.monsters():
            row = self.port.monster_row(m.id)
            if row:
                self.assertEqual(got["monsters"][str(row)], [m.defense[0], 0, m.magic_defense[0], 0])
        self.assertEqual(FB.rates_loaded(self.rom), (False, False))             # the original loses the rates, as the remaster's rows do
        at = self.rom.find(bytes.fromhex("AD1C299D2820AD1D299D"))
        self.assertEqual(FB.rates_loaded(self.rom[:at + 10] + b"\x29" + self.rom[at + 11:]), (True, False))
        records = FB.attack_records(self.port.mod.data, self.port.mod.rip)
        self.assertEqual([records[s][5] & 0x7F for s in range(1, 0x40)], [s.props["mpCost"] for s in self.port.mod.spells()[1:0x40]])
        self.assertIn(made, got["sure_spells"])
        self.assertIn(self.port.spell_row(0xA0), got["sure_spells"])
        self.assertNotIn(self.port.spell_row(0x1D), got["sure_spells"])
        self.assertEqual(made in got["boss_once"], bool(records[0x74][2] & 0x80))
        self.assertIn(self.port.spell_row(0x14), got["one_try"])                # Life-2: one hit
        self.assertFalse({self.port.spell_row(s) for s in range(1, FB.WHITE_END)} & set(got["by_wisdom"]))

    def test_armor_against_one_element_opens_to_another(self):
        self.assertEqual(FB.opposites(self.port), [[1, 2], [4, 5]])             # fire and ice, dark and holy
        self.port.mod.data = self.rom.replace(bytes.fromhex("29124A85AAA5A929090A05AA60"), bytes(13))
        with self.assertRaises(ValueError):
            FB.opposites(self.port)

    def test_fists_add_what_the_rom_adds(self):
        self.assertEqual(FB.arms(self.port), {"fists": [11], "fist_bonus": 2})
        self.port.mod.data = self.rom[:0x19C9F] + bytes(9) + self.rom[0x19CA8:]
        with self.assertRaises(ValueError):
            FB.arms(self.port)

    def test_a_battle_where_guards_raise_nothing(self):
        self.assertEqual(FB.unraised(self.port), {str(0x1B7 + 1): [27, 26]})
        self.port.mod.data = self.rom[:0x1D859] + b"\xea" * 12 + self.rom[0x1D865:]
        self.assertEqual(FB.unraised(self.port), {str(0x1B7 + 1): [26]})

    def test_helping_spells_can_fail(self):
        FB.fallible(self.port)
        self.assertEqual([int(self.port.mm.table("ability").rows[self.port.spell_row(s)]["accuracy_rate"]) for s in FB.HELPS], [50, 66, 66, 50, 50, 75, 75, 80])

    def test_a_battle_put_together_anew(self):
        monsters = self.port.van.monsters()
        got = FB.mixed(self.port, {0x1B9: {"monsters": [4, 6], "carries": 3, "strong": (3, 9, 0x10)}})[str(0x1B9 + 1)]
        self.assertEqual(got["scripts"], [monsters[4].props["script"], monsters[6].props["script"]])
        self.assertTrue(all(got["counters"]))
        self.assertEqual([len(c) for c in got["carries"]], [4, 4, 4])
        self.assertEqual(got["strong"][:2], [3, 9])
        self.assertEqual(len(got["strong"][2]), 3)

    def test_the_monster_ai_package_of_a_port(self):
        import ff4_ai
        species = FB.species_of_bits(self.port)
        pkg, changed = ff4_ai.package(self.rom, self.rom, self.port.idm, str, port=self.port, species=species)
        d = pkg["dialect"]
        self.assertEqual(changed, [])
        self.assertEqual(d["abilities"]["29"], self.port.spell_row(0x1D))
        self.assertEqual(len(bytes.fromhex(d["targeting"])), FB.ATTACKS)
        sample = self.port.van.monsters()[0]
        self.assertEqual(tuple(bytes.fromhex(d["stats"][sample.props["defense"]])), sample.defense)
        self.assertEqual({int(k) for k in d["species"]}, set(species))
        bosses = {str(self.port.monster_row(m.id)) for m in self.port.van.monsters() if m.props["boss"]}
        self.assertFalse(bosses & set(d["flees"]))
        # whom a script means by a character's number: Kain is 2, 15 and 20, the paladin 11, Rosa 6 and 16, Edge 18
        who = ff4_ai.members(self.port)
        self.assertEqual([who[n] for n in (1, 11, 2, 15, 20, 6, 16, 18)], [1, 13, 2, 2, 2, 3, 3, 11])

    def test_monsters_that_come_later(self):
        from ff4_battle_forms import forms
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_ff4_rows import whole
        port = whole(self.rom, self.rom)
        port.run(write=False, only=["port_spells", "port_monsters", "port_formations"])
        rows, party = BattleRows(port), port.mm.table("monster_party").rows
        got = forms(port, rows, {"guarded": [0x1B6], "through": {"items": [0xC8]}})
        self.assertEqual((got["guarded"], got["through"]["items"]), ([0x1B7], [port.content_of_item(0xC8)]))
        hiding = 0
        for pid, b in port.battles.items():
            where, counts = got["seats"][str(pid)], got["counts"][str(pid)]
            self.assertEqual(len({s[0] for s in where}), len(b["monsters"]), pid)
            self.assertLessEqual(len(where), sum(counts[:3]))
            for m, (slot, row, kind) in zip(b["monsters"], where):
                self.assertEqual(int(party[pid][f"monster{slot}"]), 0 if m.get("hidden") else row, pid)
                self.assertLessEqual(kind, m["type"])
                if m.get("place"):
                    k, x, y = m["place"]
                    for axis, name, n in (0, "x", x), (1, "y", y):
                        at = port.CELL_FEET[slot][axis] + port.OFFSET_PX[axis] * int(party[pid][f"monster{slot}_{name}_position"])
                        self.assertAlmostEqual(at, port.CELL_FEET[k][axis] + port.OFFSET_PX[axis] * n, delta=0.5)
            hiding += any(m.get("hidden") for m in b["monsters"])
        self.assertGreater(hiding, 40)
        self.assertEqual(got["ghosts"], [0x1A2, 0x1A3])
        # what the monsters' rows are made from: as the running game has them (7E:29A5, 7E:F2A1), battle 00 and one with eggs
        self.assertEqual([(x, got["widths"][str(r)]) for x, (_, r, _) in zip(got["left"]["1"], got["seats"]["1"])], [(3, 4), (8, 4), (10, 4)])
        self.assertTrue(all(len(x) == len(got["seats"][pid]) > 1 for pid, x in got["left"].items()))
        self.assertTrue(all(str(r) in got["widths"] for pid in got["left"] for _, r, _ in got["seats"][pid]))
        egg = port.eggs[59]
        self.assertEqual([m["row"] == egg for m in port.battles[0x12C]["monsters"]], [False, True, True, True])      # one kind, all in their eggs
        calls = port.mm.table("ability").rows[got["call"][0]]
        self.assertEqual((calls["battle_function_group_id"], calls["process_prog"]), (str(rows.function_group((19,))), "None"))

    def test_what_a_monster_is_told_of_the_act_that_struck_it(self):
        self.rows.command_sets()
        got = FB.struck(self.port, self.rows, weapons={9999})
        told = {int(k): tuple(v) for k, v in got["struck"].items()}
        spell = self.port.spell_row
        self.assertEqual(told[spell(0x1E)], (0xC2, 0x01))                 # the second fire spell
        self.assertEqual(told[spell(0x32)][0], 0xC4)                      # a call: Bomb's
        self.assertEqual((told[166][0], told[215][0]), (0xC6, 0xDE))      # Jump, and its landing
        self.assertEqual((told[177][0], told[465][0]), (0xCD, 0xDF))      # Focus, and its blow
        self.assertEqual((told[171][0], told[57][0], told[59][0]), (0xD0, 0xE0, 0xE0))      # Twin, and what the pair casts
        self.assertEqual(told[9999], (0, 0))
        self.assertTrue(all(k > 0 for k in told))
        self.assertIn(1, set(got["struck_items"].values()))               # Red Fang

    def test_the_remasters_scripted_marks_go(self):
        import ff4_battle_forms as FF
        monsters = self.port.mm.table("monster").rows
        before = {i: r["initial_condition"] for i, r in monsters.items()}
        FF.unmark(self.port)
        changed = {int(i) for i, r in monsters.items() if r["initial_condition"] != before[i]}
        self.assertEqual(changed, {182, 197, 200, 201, 203, 206, 207, 217, 226})
        self.assertTrue(all(str(monsters[i if i in monsters else str(i)]["initial_condition"]) == "0" for i in changed))

    def test_battles_that_play_themselves(self):
        from ff4_battle_forms import autos
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_ff4_rows import whole
        port = whole(self.rom, self.rom)
        port.run(write=False, only=["port_spells", "port_monsters", "port_formations"])
        rows = BattleRows(port)
        got = autos(port, rows, {"own": 14, "twin": 0x40, "agility": 70})
        self.assertEqual(sorted(map(int, got)), [236, 239, 241, 244, 246, 254, 436, 437])
        self.assertEqual([a["command"] for a in got["241"]["acts"]], [26, 1])                       # Yang: Kick, Fight
        self.assertEqual([rows.copies[a["ability"]] for a in got["244"]["acts"]], [0x26, 0x1F, 0x25, 0x22, 0x2F])
        cast = rows.table("ability").rows[got["244"]["acts"][0]["ability"]]
        self.assertEqual((cast["ability_wait"], cast["use_value"]), ("0", "0"))                     # at once, for nothing
        self.assertEqual((got["436"]["who"], got["436"]["agility"], len(got["436"]["acts"]), got["436"]["own"][3]["command"],
                          rows.copies[got["436"]["own"][3]["ability"]]), (14, 70, 4, 18, 0x40))
        self.assertEqual(got["437"]["own"][1]["item"], port.content_of_item(0xC8))
        self.assertNotIn("own", got["244"])

    def test_thefts(self):
        self.rows.thefts()
        t, base = self.port.mm.table("monster").rows, GAME.table("monster").rows
        vanilla = [m for m in self.port.van.monsters() if self.port.monster_row(m.id) in base]
        self.assertGreater(len(vanilla), 200)
        for m in vanilla:
            row = t[self.port.monster_row(m.id)]
            self.assertEqual([int(row[f"steal_content_id{k}"]) for k in (1, 2, 3)], [self.port.content_of_item(i) or 0 for i in m.drops[:3]])

    def test_switch_rows_hold_both_sides(self):
        mm = self.port.mm
        e = switch_rows.entry(mm, "test", (5, {"game_constant_int": {110: {"value1": 150}}}, {"MSG_SYSTEM_085": "Fight"}),
                              (6, {"game_constant_int": {112: {"value1": 14999}}}))
        plain = {i: ",".join(mm.table("game_constant_int").rows[i].values()) for i in (110, 112)}
        first, second = e["choices"]
        self.assertEqual((first["when"], second["when"]), (5, 6))
        self.assertEqual(first["rows"]["game_constant_int"], [plain[110].replace("99", "150"), plain[112]])
        self.assertEqual(second["rows"]["game_constant_int"], [plain[110], plain[112].replace("9999", "14999")])
        self.assertEqual(e["else"]["rows"]["game_constant_int"], [plain[110], plain[112]])
        self.assertEqual((first["texts"], second["texts"], e["else"]["texts"]),
                         ({"MSG_SYSTEM_085": "Fight"}, {"MSG_SYSTEM_085": "Attack"}, {"MSG_SYSTEM_085": "Attack"}))
        with self.assertRaises(KeyError):
            switch_rows.entry(mm, "test", (5, {"game_constant_int": {110: {"value": 150}}}))

    def test_settings(self):
        proof = {"13/FE89": "00 00 00 00 00 02"}
        found = FB.settings(self.port, {"proof": proof, "hit_limit": 12345, "swings": [8],
                                        "rewards": {"drops": {"rates": {0: 0, 1: 5, 2: 25, 3: 100}, "weights": [1], "twice": {"held": {3: [119], 1: [22]}}}},
                                        "rows": lambda b: {"acts": {"again": {b.ability(1, "New"): [1]}}, "swings": [9]}})
        b = found["ff4_battle"]
        self.assertEqual((b["hit_limit"], b["swings"]), (12345, [9]))
        self.assertIn("12345", [r["value1"] for r in self.port.mm.table("game_constant_int").rows.values() if r["key_name"] == "MAX_HIT_VALUE"])
        self.assertEqual([len(v) for v in b["rewards"]["drops"]["twice"]["held"].values()], [1, 1])
        self.assertTrue(all(isinstance(k, str) for k in b["acts"]["again"]))
        self.assertEqual(FB.settings(self.port, None), {})
        with self.assertRaises(ValueError):
            FB.settings(self.port, {"proof": {"13/FE89": "01"}})

    def test_monsters_shim(self):
        """A monster's line hangs the game unless ExecMsg shows it, and the jumps must land on their Nops."""
        rows = ff4_ai.shim()["Mnemonics"]
        names = [m["mnemonic"] for m in rows]
        at = names.index("SyncAI")
        self.assertEqual((names[at + 1], rows[at + 1]["operands"]), ("ExecMsg", {"iValues": [2, 0], "rValues": [3]}))
        out = rows[at]["operands"]["iValues"][0]
        self.assertEqual((names[out:], names[rows[names.index("JumpBattleAI")]["operands"]["iValues"][0]]), (["Nop", "Exit"], "Nop"))


if __name__ == "__main__":
    unittest.main()
