"""A mod that re-rolls FF6's items: the effects the PR keys on an item's id (tools/item_tables), slots that became
another kind of item and Tools that cast (item_identity "changed"), and the monsters' special-attack bytes
(port_specials with "specials" in profiles.rom_battle_bits). Offline, on the US ROM with bytes changed.

    .venv/Scripts/python -m unittest tests.test_porter_changed_items -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import ff6snes as S  # noqa: E402
import idmap as M  # noqa: E402
import prdata as P  # noqa: E402

HAVE_TABLES = os.path.exists(os.path.join(P.MASTER, "weapon.csv"))


@unittest.skipUnless(HAVE_TABLES and os.path.exists(P.VANILLA_ROM), "needs the PR's tables and the US ROM")
class ItemTables(unittest.TestCase):
    """item_tables: the effects the PR decides by an item's id, from the SNES item bits."""

    # what the PR's code holds (decompiled: the constants, the static lists and the ids inlined in its methods)
    GAME = {"half_encounters": {322}, "no_encounters": {321}, "dash": {329}, "step_heal": {328}, "initiative": {325},
            "no_back_attack": {324}, "jump_again": {316}, "better_steal": {298}, "better_sketch": {219},
            "better_control": {223}, "half_mp": {304}, "one_mp": {305}, "more_damage": {295, 300}, "more_magic": {294, 300},
            "four_shots": {310}, "two_hands": {307}, "two_weapons": {308}, "heavy_gear": {317}, "optimize": {307, 308, 317},
            "double_exp": {327}, "double_gil": {239}, "undead": {320}, "umaro_ring": {297}, "umaro_orb": {296},
            "mp_critical": {106, 117, 120, 121, 153}, "healing_hit": {145}, "breaks": {117}}

    @classmethod
    def setUpClass(cls):
        import item_tables
        cls.T, cls.van = item_tables, S.Rom(P.VANILLA_ROM)

    def rom(self, **changes):
        """The vanilla ROM with item bytes changed: slot_byte="b": value (i198_5=0x80)."""
        rom = S.Rom(P.VANILLA_ROM)
        rom.data = bytearray(rom.data)
        for key, value in changes.items():
            slot, byte = map(int, key[1:].split("_"))
            rom.data[self.at(slot) + byte] = value
        return rom

    def at(self, slot):
        raw = bytes(S.items(self.van)[slot].raw)
        base = 0x185000 + slot * 30
        self.assertEqual(bytes(self.van.data[base:base + 30]), raw)
        return base

    def test_the_bits_pick_the_games_own_ids(self):
        got = {}
        for t in self.T.tables(self.van, self.van, every=True):
            got.setdefault(t["effect"], set()).update(e["content_id"] for e in t["game"])
        self.assertEqual(got, self.GAME)

    def test_a_use_the_mod_took_away(self):
        """An item's battle and menu use (byte 0, 0x20 and 0x40): the PR's row loses the one a mod's lacks, and no other."""
        import port
        item = lambda slot: M.item(slot)[1]                                        # noqa: E731
        tent, potion = 0xF7, 0xE8
        tables = {t: P.Table(t) for t in ("weapon", "armor", "item")}
        rom = self.rom(**{f"i{tent}_0": 0x06, f"i{potion}_0": 0x26})
        port.port_items(self.van, rom, tables, None)                               # (leaves the use alone)
        port.port_item_use(self.van, rom, tables)
        game = P.Table("item")
        uses = lambda t, slot: [t[item(slot)][f"{k}_function_group_id"] for k in ("battle", "menu")]     # noqa: E731
        self.assertEqual((uses(game, tent), uses(tables["item"], tent)), (["0", "11"], ["0", "0"]))
        self.assertEqual((uses(game, potion), uses(tables["item"], potion)), (["1", "1"], ["1", "0"]))
        ranges = lambda slot: [tables["item"][item(slot)][k] for k in ("renge_id", "battle_renge_id", "menu_renge_id")]     # noqa: E731
        self.assertEqual((ranges(tent), ranges(potion)[2]), (["0", "0", "0"], "0"))
        changed = {k for k in game.rows if any(game.rows[k][c] != tables["item"].rows[k][c] for c in ("battle_function_group_id",
                                                                                                    "menu_function_group_id"))}
        self.assertEqual({int(k) for k in changed}, {int(item(tent)), int(item(potion))})

    def test_an_unchanged_mod_has_no_tables(self):
        self.assertEqual(self.T.tables(self.van, self.van), [])

    def test_a_moved_effect(self):
        # the Moogle Charm (222) loses its bit, the Dirk (0) and the Earrings (198) get it
        dirk, charm, orb = (S.items(self.van)[i].raw for i in (0, 222, 197))
        rom = self.rom(i0_5=dirk[5] | 2, i222_5=charm[5] & ~2, i197_5=orb[5] | 2)
        (t,) = self.T.tables(self.van, rom)
        self.assertEqual((t["effect"], t["member"], t["kind"]), ("no_encounters", "NonEncountItemId", "id"))
        self.assertEqual([(e["item_id"], e["content_id"]) for e in t["mod"]], [(0, 94), (100, 296)])   # the list can't name a weapon

    def test_two_tables_for_one_effect_and_a_key(self):
        glove = S.items(self.van)[209].raw
        rom = self.rom(i209_12=glove[12] & ~0x10)
        ts = self.T.tables(self.van, rom)
        self.assertEqual(sorted((t["member"], t.get("key")) for t in ts),
                         [("IsSecondlyAttack", None), ("PhysicalCorrectionAccessoryIds", 1), ("SettingStrongestEquipContentId", None)])
        self.assertEqual([len(t["mod"]) for t in ts if t["effect"] == "two_weapons"], [0, 0])

    def test_effects_the_remaster_has_nowhere(self):
        beads, dirk = M.content_id(*M.item(212)), S.items(self.van)[0].raw
        self.assertEqual((self.T.wearers(self.van, "random_evade"), self.T.wearers(self.van, "low_hp_reflect")), ([beads], []))
        rom = self.rom(i0_12=dirk[12] | 4, i0_13=dirk[13] | 4, i212_12=0)
        self.assertEqual((self.T.wearers(rom, "random_evade"), self.T.wearers(rom, "low_hp_reflect")), ([94], [94]))

    def test_criticals_for_more_mp(self):
        # weapon special 15: among the MP criticals, and the plugin takes the difference
        rom = self.rom(i0_27=0xF0)
        self.assertEqual(self.T.wearers(rom, "dear_criticals"), [94])
        (t,) = self.T.tables(self.van, rom)
        self.assertEqual((t["effect"], 94 in [e["content_id"] for e in t["mod"]]), ("mp_critical", True))

    def test_only_the_weapon_the_code_names_breaks(self):
        # weapon special 14 on the Dirk too: its criticals spend MP, but C2/3F0E asks for Ogre Nix ($17) before it breaks one
        self.assertEqual(bytes(self.van.data[0x23F0B:0x23F12]), bytes.fromhex("BD862B C917 D010"))
        (t,) = self.T.tables(self.van, self.rom(i0_27=0xE0))
        self.assertEqual((t["effect"], 94 in [e["content_id"] for e in t["mod"]]), ("mp_critical", True))
        # Ogre Nix without the special never does
        ts = self.T.tables(self.van, self.rom(i23_27=0))
        self.assertEqual([[e["content_id"] for e in t["mod"]] for t in ts if t["effect"] == "breaks"], [[]])
        # a mod whose code breaks any weapon with it
        ts = self.T.tables(self.van, self.rom(i0_27=0xE0), rules={"breaks": ("special", 14)})
        self.assertEqual([[e["content_id"] for e in t["mod"]] for t in ts if t["effect"] == "breaks"], [[94, 117]])

    def test_a_rule_of_the_mods_own(self):
        # step healing read from another bit: 12.7 in place of 5.7
        ring = S.items(self.van)[185].raw
        ts = self.T.tables(self.van, self.rom(i185_12=ring[12] | 0x80), rules={"step_heal": ("bit", 12, 7)})
        self.assertEqual([(t["type"].split(".")[-1], [e["content_id"] for e in t["mod"]]) for t in ts],
                         [("SpcialFlagData", [M.content_id(*M.item(185))]), ("Tamanosuzu", [M.content_id(*M.item(185))])])
        with self.assertRaises(ValueError):
            self.T.tables(self.van, self.van, rules={"no such effect": ("bit", 1, 1)})


@unittest.skipUnless(os.path.exists(P.VANILLA_ROM) and HAVE_TABLES, "no US ROM / PR tables")
class ChangedSlots(unittest.TestCase):
    """item_identity's "changed" mode: a slot whose item its own row can't hold gets a new row, the rest stay."""

    CARD, DIRK = 231, 0

    @classmethod
    def setUpClass(cls):
        import item_identity
        cls.I, cls.van = item_identity, S.Rom(P.VANILLA_ROM)

    def tearDown(self):
        M.ITEM_OVERRIDES.clear()
        for t in ("weapon", "armor", "item", "content"):
            P.ADDED_ROWS.pop(t, None)

    def rom(self, *changes):
        rom = S.Rom(P.VANILLA_ROM)
        rom.data = bytearray(rom.data)
        for table, slot, byte, value in changes:
            rom.data[table[0] + table[1] * slot + byte] = value
        return rom

    def prepare(self, rom, **settings):
        import types
        tables, messages = {}, {}
        prof = types.SimpleNamespace(item_identity="changed", **settings)
        base, changed, slots = self.I.prepare(prof, self.van, rom, tables, messages, lambda *a: None)
        return base, changed, slots, tables, messages

    def test_an_unchanged_list_keeps_every_row(self):
        base, changed, slots, tables, messages = self.prepare(self.rom())
        self.assertIs(base, self.van)
        self.assertEqual((changed, slots, tables, messages, M.ITEM_OVERRIDES), ({}, [], {}, {}, {}))

    def test_other_changes_keep_every_row(self):
        # a weapon's power, a Tool usable in battle
        rom = self.rom((S.ITEMS, self.DIRK, 20, 99), (S.ITEMS, 163, 0, 0x20))
        self.assertEqual(self.prepare(rom)[2], [])

    def test_a_consumable_made_a_weapon(self):
        rom = self.rom((S.ITEMS, self.CARD, 0, 0x11), (S.ITEMS, self.CARD, 20, 150))
        first_new, last_content = max(P.Table("weapon").rows) + 1, max(P.Table("content").rows)
        base, changed, slots, tables, messages = self.prepare(rom, weapon_animation=lambda r, slot: r.data[0x2CE408:0x2CE410])
        (own,) = [s for s in slots if s.how != "pr"]
        self.assertEqual((own.slot, own.table, own.pr_id, own.how), (self.CARD, "weapon", first_new, "new row"))
        self.assertEqual(self.van.data[0x2CE408 + 8 * own.template], self.van.data[0x2CE408])   # a weapon drawn as the Dirk
        self.assertEqual(M.item(self.CARD), ("weapon", first_new))
        cid = M.item_content(self.CARD)
        self.assertGreater(cid, last_content)
        self.assertEqual(tables["content"][cid]["type_value"], str(first_new))
        self.assertIn(cid, changed["content"])
        self.assertIn(tables["content"][cid]["mes_id_name"], messages)
        # every vanilla shop, chest and drop of a Rename Card reads as another item, so the porters write them all
        self.assertNotIn(self.CARD, bytes(base.data[self.I.SHOPS:self.I.SHOPS + 9 * self.I.SHOP_COUNT])[1::9])
        self.assertEqual(M.item(self.DIRK), M.default_item(self.DIRK))

    def test_the_slots_are_the_games_own(self):
        armor = P.Table("armor")
        for it in S.items(self.van):
            row = M.default_item(it.id)
            if it.type in self.I.PARTS and row and row[0] == "armor":
                self.assertEqual(armor[row[1]]["parts_group_id"], self.I.PARTS[it.type], (it.id, it.type))

    def test_a_weapon_made_a_hat_or_armor_goes_on_the_head_or_the_body(self):
        for kind, slot in ((4, "4"), (2, "3")):
            _, _, slots, tables, _ = self.prepare(self.rom((S.ITEMS, self.DIRK, 0, kind)))
            (own,) = [s for s in slots if s.how != "pr"]
            self.assertEqual((own.table, own.how), ("armor", "new row"))
            self.assertEqual(tables["armor"][own.pr_id]["parts_group_id"], slot)
            self.tearDown()

    def test_a_usable_twin(self):
        armor, content = P.Table("armor"), P.Table("content")
        rows, crossbow = len(armor.rows), M.item_content(170)
        cid = self.I.usable_twin(armor, content, crossbow, 77, 100)
        row = armor[int(content[cid]["type_value"])]
        self.assertEqual((row["trigger_ability_id"], row["destroy_rate"], row["equip_job_group_id"], row["defense"]),
                         ("77", "100", "0", "0"))
        self.assertEqual([content[cid][k] for k in ("mes_id_name", "mes_id_description", "type_id")],
                         [content[crossbow]["mes_id_name"], content[crossbow]["mes_id_description"], "3"])
        self.assertEqual((len(armor.rows), M.item_content(170)), (rows + 1, crossbow))   # the item keeps its own row


class SpecialBytes(unittest.TestCase):
    """port_specials with "specials" in profiles.rom_battle_bits: the mod re-rolls the special attacks (record byte 31)."""

    def setUp(self):
        import port_specials
        self.P = port_specials
        self.addCleanup(self.switch, False, False)
        self.switch(True, True)

    def switch(self, on, ai):
        self.P.ROM_BITS, self.P.SNES_AI = frozenset({"specials"} if on else ()), ai
        self.P._PLANS.clear()

    def test_statuses_vanilla_monsters_never_set(self):
        hit = self.P.DAMAGE
        for byte, funcs, system in ((0x4A, {(9, 19, 0, 0)}, "5"),       # Image, not a monster's Image immunity (Vanish)
                                    (0x19, {(9, 32, 0, 0)} | hit, "3"),  # Frozen
                                    (0x5A, {(9, 31, 0, 0)}, "5"),       # Life 3
                                    (0x10, hit, "3"), (0x50, set(), "5"),   # Dance: the hit without it
                                    (0x32, {(12, 2002, 0, 0)} | hit, "3"), (0x72, {(12, 2002, 0, 0)}, "5")):   # Reflect off
            self.assertEqual(self.P.build(byte), (funcs, system, 0, 1.0), hex(byte))
        self.assertEqual(self.P.build(0x8B), ({(9, 6, 0, 0)} | hit, "3", 1, 1.0))   # as before: Silence, unblockable

    def test_a_mod_with_bytes_of_its_own(self):
        self.switch(False, True)
        self.assertIsNone(self.P.build(0x32))
        self.assertIsNone(self.P.build(0x1A))
        self.assertIsNone(self.P.build(0x09))

    @unittest.skipUnless(HAVE_TABLES and os.path.exists(P.VANILLA_ROM), "needs the US ROM and the PR's tables")
    def test_monsters_the_remaster_gives_no_special(self):
        van, mod = S.Rom(P.VANILLA_ROM), S.Rom(P.VANILLA_ROM)
        data = bytearray(mod.data)
        inviz, statue, plain = 3, 339, 0
        self.assertNotIn(inviz, self.P.pr_specials())
        self.assertNotIn(statue, self.P.pr_specials())
        data[0x0F0000 + 32 * statue + 31] = 0x23        # x3
        data[0x0F0000 + 32 * plain + 31] = 0x5A         # Life 3 on whoever it hits
        mod.data = bytes(data)
        tables = {}
        self.P.port(van, mod, tables, {}, lambda *a: None)
        owner = self.P.plan(van, mod)[0]
        ab, groups = tables["ability"], tables["function_group"]

        def funcs(e):
            return set(self.P.FunctionGroups.funcs(groups[int(ab[owner[e]]["battle_function_group_id"])]))
        self.assertEqual(funcs(inviz), {(9, 33, 0, 0)})   # kept its byte: the mod's own AI script still asks for it
        self.assertEqual(funcs(statue), self.P.DAMAGE)
        self.assertEqual((ab[owner[statue]]["process_prog"], ab[owner[statue]]["data_a"]), ("multiply", "300"))
        self.assertEqual(funcs(plain), {(9, 31, 0, 0)})


@unittest.skipUnless(HAVE_TABLES and os.path.exists(P.VANILLA_ROM), "needs the PR's tables and the US ROM")
class GuestGear(unittest.TestCase):
    """port.port_characters: the guests a mod changed (SNES 16-27, and the opening's soldiers 32 and 33)."""

    def port(self):
        import port
        van, mod = S.Rom(P.VANILLA_ROM), S.Rom(P.VANILLA_ROM)
        data = bytearray(mod.data)
        base, size, _ = S.CHAR_INIT
        data[base + size * 18 + 15] = 2          # a Moogle's weapon: the Guardian
        data[base + size * 18 + 17] = 0xFF       # and no hat
        data[base + size * 16 + 19] = 222        # a Ghost's relic: the Moogle Charm
        data[base + size * 21 + 17] = 2          # for a hat a weapon,
        data[base + size * 21 + 18] = 222        # for armor a relic,
        data[base + size * 21 + 20] = 232        # and for a relic a Tonic: the slots don't take them
        data[base + size * 21 + 16] = 90         # (a shield in the other hand they do)
        data[base + size * 32] = 77              # Wedge's HP
        mod.data = bytes(data)
        tables = {n: P.Table(n) for n in ("character_status", "growth_curve")}
        port.port_characters(van, mod, tables)
        return port, tables["character_status"]

    def test_the_rows_are_the_same_people(self):
        import port
        rows = P.Table("character_status")
        for c in S.characters(S.Rom(P.VANILLA_ROM))[18:28]:
            weapon = port.M.item_content(c.equip[0]) if c.equip[0] != 0xFF else port.PR_EMPTY_SLOT[1]
            self.assertEqual(rows[M.character(c.id)]["content_id1"], str(weapon), c.id)

    def test_changed_slots(self):
        port, rows = self.port()
        van = P.Table("character_status")
        self.assertEqual(rows[19]["content_id1"], str(M.item_content(2)))
        self.assertEqual(rows[19]["content_id4"], str(port.PR_EMPTY_SLOT[4]))
        self.assertEqual(rows[17]["content_id5"], str(M.item_content(222)))
        self.assertEqual([rows[22][f"content_id{k}"] for k in (2, 3, 4, 6)],
                         [str(c) for c in (M.item_content(90), *(port.PR_EMPTY_SLOT[k] for k in (3, 4, 6)))])
        self.assertEqual(rows[20], van[20])
        self.assertEqual((rows[31]["hp"], rows[31]["strength"], rows[33]), ("77", "40", van[33]))
        self.assertEqual(rows[32], van[32])

    def test_who_starts_higher_starts_with_that_levels_experience(self):
        import port
        van, mod = S.Rom(P.VANILLA_ROM), S.Rom(P.VANILLA_ROM)
        data = bytearray(mod.data)
        data[port.EXP_TABLE:port.EXP_TABLE + 4] = bytes((10, 0, 20, 0))
        mod.data = bytes(data)
        tables = {"character_status": P.Table("character_status")}
        changed = port.port_exp_table(van, mod, tables, lambda _: None)
        self.assertEqual(tables["character_status"][1]["exp"], str(8 * 30))
        self.assertEqual(changed["character_status"], {1})


@unittest.skipUnless(HAVE_TABLES and os.path.exists(P.VANILLA_ROM), "needs the PR's tables and the US ROM")
class MarkedGearAndSureHits(unittest.TestCase):
    """Imp gear by the ROM's own marks, and what can't miss."""

    def test_the_games_own_imp_gear(self):
        rom = S.Rom(P.VANILLA_ROM)
        game = {("weapon", 38), ("armor", 16), ("armor", 46), ("armor", 71)}       # (ParameterProvider's two lists)
        self.assertEqual({M.item(i) for i in S.imp_gear(rom)}, game)

    def test_a_mod_that_marks_none_or_skips_the_check(self):
        rom = S.Rom(P.VANILLA_ROM)
        rom.data = bytearray(rom.data)
        for i in S.imp_gear(rom):
            rom.data[0x185000 + 30 * i + 2] &= 0xBF
        at = rom.data.find(S.IMP_LOAD, 0x20F00, 0x21100)
        self.assertEqual(S.imp_gear(rom), [])
        rom = S.Rom(P.VANILLA_ROM)
        rom.data = bytearray(rom.data)
        rom.data[at - 5:at - 3] = b"\x80\x10"
        self.assertEqual(S.imp_gear(rom), [])

    def test_a_physical_attack_that_always_hits(self):
        import port_flags as F
        spell = S.spells(S.Rom(P.VANILLA_ROM))[93]
        spell.flags1, spell.flags3, spell.accuracy = 0x01, 0, 255
        self.assertTrue(F.wants(spell, "1", "flags3", 0x20))
        self.assertFalse(F.wants(spell, "3", "flags2", 0x08) and not spell.flags2 & 8)
        spell.flags1 = 0                                    # (a magic one: the PR rolls nothing for 255)
        self.assertFalse(F.wants(spell, "1", "flags3", 0x20))
        spell.flags1, spell.accuracy = 1, 100
        self.assertFalse(F.wants(spell, "1", "flags3", 0x20))


if __name__ == "__main__":
    unittest.main()
