"""FF V reader tests.

  * snes_rip.RipList: the newer asset-list format (rip_list_<lang>.json, src/text/*.json,
    tools/char_table) decodes fixed-size names, pointer-table text and parameter codes from a
    synthetic ROM (skipped without the disassembly checkout in build/ff5-disasm)
  * ff5snes: price encoding, and the RPGe ROM's tables (skipped without build/ff5/ffv_rpge.sfc)
  * ff5_idmap: the saved map's anchors (skipped without data/ff5_idmap.json)
"""
import json
import os
import sys
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import ff5snes as F5  # noqa: E402
import snes_rip as R  # noqa: E402
from prkit import games  # noqa: E402

ROOT = R.default_disasm_root("ff5")
HAVE_DISASM = os.path.exists(os.path.join(ROOT, "tools", "rip_list_en.json"))
HAVE_ROM = os.path.exists(F5.vanilla_rom_path())


class PriceTest(unittest.TestCase):
    def test_price(self):
        self.assertEqual(F5.price(0x0F01), 150)      # 15 x 10
        self.assertEqual(F5.price(0x0F03), 15000)
        self.assertEqual(F5.price(0x0000), 0)
        self.assertEqual(F5.price(0x011F), 0)        # exponent out of the table

    def test_strip_symbol(self):
        self.assertEqual(F5.strip_symbol("{dagger}Knife"), "Knife")
        self.assertEqual(F5.strip_symbol("Potion"), "Potion")


class DialogueMapTest(unittest.TestCase):
    def test_scripted_guard_in_a_room_variant(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import ff5_line_map as LM
        import snes_line_map as SL

        source = LM.Source.__new__(LM.Source)
        source.game_dir = ""
        source.npc_alignment = {97: [(55, "gate", -34, -38, True)]}
        source.rom = SimpleNamespace(npcs=lambda: {97: [(0, 0, 43, 46), (1, 1, 47, 46)]})
        source.scripts = [((), (), [408, 466, 412]), ((), (), [410])]
        source.room_objects = lambda _: [
            ("entity_default.json", 6, 9, 8, {"entity_id": 17, "script_id": 1}),
            ("entity_default.json", 6, 13, 8, {"entity_id": 18, "script_id": 2}),
        ]
        scripts = {"gate/first.json": ["first", "meteor", "crystal"], "gate/second.json": ["treasure"]}
        words = {408: ["invincible"], 412: ["meteor"], 466: ["crystal"], 410: ["treasure"]}
        doc = {"lines": {"412": [["meteor", 1.0]], "466": [["crystal", 1.0]]}}
        with patch.object(SL, "script_names", return_value={1: "first", 2: "second"}):
            SL.complete_npc_lines(source, doc, scripts, words, {key: [key] for key in ["first", "meteor", "crystal", "treasure"]})
        self.assertEqual(doc["lines"]["408"], [["first", 1.0]])
        self.assertEqual(doc["lines"]["410"], [["treasure", 1.0]])
        self.assertEqual(doc["lines"]["412"], [["meteor", 1.0]])


@unittest.skipUnless(HAVE_DISASM, "needs build/ff5-disasm")
class RipListTest(unittest.TestCase):
    def setUp(self):
        self.rl = R.RipList(ROOT, langs=("en",))

    def test_tokens(self):
        self.assertEqual(R._norm_token("{0}"), "\\0")
        self.assertEqual(R._norm_token("{pad}"), "\\pad")
        self.assertEqual(R._norm_token("{var:b}"), "\\var[")
        self.assertEqual(R._norm_token(["'", "’"]), "'")

    def test_fixed_names(self):
        lo, hi = self.rl.span("item_name")
        rom = bytearray(0x400000)
        enc = {v: k for k, v in self.rl.char_table("text_en").items() if isinstance(v, str) and len(v) == 1}
        name = b"".join(enc[c] for c in "Knife")
        rom[lo + 9 * 2:lo + 9 * 3] = name.ljust(9, b"\xff")
        self.assertEqual(self.rl.texts(bytes(rom), "item_name")[2], "Knife")
        self.assertEqual(len(self.rl.texts(bytes(rom), "item_name")), (hi - lo) // 9)

    def test_data_assets_from_every_list(self):
        self.assertEqual(self.rl.span("monster_prop"), (0x100000, 0x103000))
        self.assertIn("event_script", self.rl.data)


@unittest.skipUnless(HAVE_DISASM and HAVE_ROM, "needs build/ff5-disasm and build/ff5/ffv_rpge.sfc")
class RomTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = F5.Game.load()

    def test_items(self):
        it = self.g.items()
        self.assertEqual((it[2].name, it[2].kind, it[2].price, it[2].props["power"]), ("Knife", "weapon", 150, 7))
        self.assertEqual((it[0x81].name, it[0x81].kind, it[0x81].props["evade"]), ("Leather Shield", "armor", 10))
        self.assertEqual((it[0xE0].name, it[0xE0].price), ("Potion", 40))

    def test_spells_and_monsters(self):
        sp = self.g.spells()
        self.assertEqual((sp[0x12].name, sp[0x12].props["mp_cost"]), ("Cure", 4))
        self.assertEqual(sp[95].name, "Chocobo Kick")
        m = self.g.monsters()[0]
        self.assertEqual((m.name, m.props["level"], m.props["hp"], m.props["gil"]), ("Goblin", 6, 16, 20))

    def test_jobs_and_text(self):
        j = self.g.jobs()
        self.assertEqual((j[0]["name"], j[0]["stats"]), ("Knight", (47, 25, 44, 10)))
        self.assertEqual(len(self.g.texts("dlg")), 2160)


@unittest.skipUnless(os.path.exists(os.path.join(HERE, "..", "data", "ff5_idmap.json")), "needs data/ff5_idmap.json")
class IdMapTest(unittest.TestCase):
    def test_anchors(self):
        import ff5_idmap as M5
        m = M5.load()
        self.assertEqual(m.doc.get("spell_offset"), 90)     # PR ability = SNES spell + 90 for spells 0-86
        self.assertEqual(m.spell(0x12), 108)                # Cure
        self.assertEqual(m.monster(0), 1)                   # Goblin (PR row 1: FF V keeps no blank row)
        self.assertEqual(m.item(0xE0), ("item", 1))         # Potion
        self.assertEqual(m.job(0), 7)                       # Knight
        self.assertEqual(m.job(21), 1)                      # Normal -> Freelancer
        self.assertEqual(m.item(2)[0], "weapon")


@unittest.skipUnless(HAVE_DISASM and HAVE_ROM and os.path.exists(os.path.join(HERE, "..", "data", "ff5_idmap.json")),
                     "needs build/ff5-disasm, build/ff5/ffv_rpge.sfc and data/ff5_idmap.json")
class PortTest(unittest.TestCase):
    """A mod made from the RPGe ROM with known edits; each must land on its PR row in PR units."""

    @classmethod
    def setUpClass(cls):
        import tempfile
        import port_ff5
        from prkit import data
        van = open(F5.vanilla_rom_path(), "rb").read()
        mod = bytearray(van)
        g = F5.Game(van)
        mod[F5.PRICES + 2 * 2:F5.PRICES + 2 * 2 + 2] = bytes([0x01, 30])        # Knife: 300 gil
        mon = g.span("monster_prop")[0]
        mod[mon + 8:mon + 10] = (40).to_bytes(2, "little")                          # Goblin: 40 HP
        atk = g.span("attack_prop")[0]
        mod[atk + 0x12 * 8 + 3] = 9                                                 # Cure: 9 MP
        # Dagger (3) as a mod's spell weapon: knife formula 32, 100% proc of Cure2 (18), long name "Cure2 Knife"
        wep = g.span("weapon_prop")[0]
        mod[wep + 12 * 3:wep + 12 * 4] = bytes.fromhex("F880028816 0C78 0C 32 00 64 18".replace(" ", ""))
        enc = {v: k for k, v in g.rl.char_table("text_en").items() if isinstance(v, str) and len(v) == 1}
        enc[" "] = bytes([0x96])
        lo = g.span("item_name_long")[0]
        mod[lo + 24 * 3:lo + 24 * 4] = b"".join(enc[c] for c in "Cure2 Knife").ljust(24, bytes([0xFF]))
        mod[wep + 12 * 0x46 + 9] = 0x01            # Artemis's Bow (creature bow): magic beasts -> the undead
        mod[wep + 12 * 0x06 + 10] = 0              # Mage Masher: no more Silence proc
        # chests: a plain item chest now holds 500 gil, another one a monster-in-a-box, a box now a plain chest
        props = g.span("treasure_prop")[0]
        plain = [c for c in g.chests() if c.kind == "item" and c.battle is None and c.index != 218]
        boxes = [c for c in g.chests() if c.battle is not None]
        cls.gil, cls.boxed, cls.unboxed = plain[0], plain[40], boxes[0]
        mod[props + 4 * cls.gil.index + 2:props + 4 * cls.gil.index + 4] = bytes([2, 5])
        mod[props + 4 * cls.boxed.index + 2] = 0x80 | (boxes[1].battle & 0x3F)
        mod[props + 4 * cls.unboxed.index + 2] = cls.boxed.raw[2]
        cls.box_battle = boxes[1].battle
        cls.tmp = tempfile.mkdtemp()
        cls.gd = data.GameData("ff5")
        cls.p = port_ff5.Port(bytes(mod), "Ff5Synth", van, gd=cls.gd, out=cls.tmp)
        cls.rep = cls.p.run(write=False)

    def test_free_shop_rewards_keep_their_help(self):
        import port_ff5

        van = self.p.van.data
        port = port_ff5.Port(van, "Ff5Shop", van, gd=self.gd, out=self.tmp)
        shops = list(port.van.shops())
        shops[49] = (7, [7])   # Lix's shop sells Focus
        port.mod.shops = lambda: shops
        port._ability_shops = {"types": [7], "prices": None}

        product_rows = port.mm.table("product").rows
        unchanged_stock = product_rows[92]
        armor = self.gd.table("content").rows[int(unchanged_stock["content_id"])]
        self.assertLess(int(unchanged_stock["coefficient"]), 0)
        port.mm.table("armor").set(int(armor["type_value"]), "buy", 0)

        port.port_shops()

        focus = product_rows[166]
        content = port.mm.table("content").rows[int(focus["content_id"])]
        item = port.mm.table("item").rows[int(content["type_value"])]
        self.assertEqual((item["buy"], focus["coefficient"], unchanged_stock["coefficient"]), ("0", "0", "0"))
        self.assertEqual(port.mm.text("system_en")[content["mes_id_name"]], "!Focus")
        self.assertEqual(content["mes_id_description"], "MSG_SCMD_INF_07")
        self.assertTrue(self.gd.messages("system")[content["mes_id_description"]])

    def test_the_mods_own_spell_prices(self):
        """A mod with a price table for magic shops: spells vanilla never sells get a price, unchanged stock loses the
        PR's own discount, and a mod without one keeps vanilla's."""
        import ff5_mod_code as MC
        import port_ff5
        van, table = self.p.van.data, 0xE80000       # (past the vanilla ROM's end)
        mod = bytearray(van.ljust(0x290000, b"\0"))
        for i, word in ((0x12, 0x0C01), (0x90, 0x0A03)):      # 120 and 10000 gil
            mod[(table & 0x3FFFFF) + 2 * i:(table & 0x3FFFFF) + 2 * i + 2] = word.to_bytes(2, "little")
        port = port_ff5.Port(bytes(mod), "Ff5Prices", van, gd=self.gd, out=self.tmp)
        ability, was = port.mm.table("ability"), MC.spell_prices
        cure, blue = port.ability_of_spell(0x12), port.ability_of_spell(0x90)
        before = ability[cure]["buy"]
        port.port_spell_prices()
        self.assertEqual(ability[cure]["buy"], before)
        try:
            MC.spell_prices = lambda mod, van: table
            port.port_spell_prices()
        finally:
            MC.spell_prices = was
        self.assertEqual((int(ability[cure]["buy"]), int(ability[blue]["buy"])), (120, 10000))

    def test_values_land_on_their_rows(self):
        import ff5_idmap as M5
        m = M5.load()
        kind, wid = m.item(2)
        self.assertEqual(int(self.p.mm.table(kind)[wid]["buy"]), 300)
        self.assertEqual(int(self.p.mm.table("monster")[m.monster(0)]["hp"]), 40)
        self.assertEqual(int(self.p.mm.table("ability")[m.spell(0x12)]["use_value"]), 9)

    def test_only_changed_rows(self):
        self.assertEqual(self.rep["tables"]["monster"], 1)
        self.assertEqual(self.rep["tables"]["ability"], 1)
        self.assertEqual(self.rep["tables"]["armor"], 0)

    def test_legible_weapon(self):
        import ff5_idmap as M5
        import port_ff5 as P
        content = {int(r["id"]): r for r in self.gd.table("content")}
        row = content[self.p.content_of_item(3)]
        msg = self.p.mm.text("system_en")
        name, desc = msg[row["mes_id_name"]], msg[row["mes_id_description"]]
        self.assertTrue(name.startswith("<IC_"), name)                     # the PR's menu icon kept
        self.assertTrue(name.endswith(">Cura Knife"), name)                # RPGe's Cure2 in the PR's name
        self.assertEqual(desc, "A knife that casts Cura on every hit.")
        self.assertEqual(M5.load().spell(0x18), self.p.ability_of_spell(0x18))
        # a ROM-free port knows vanilla's names for the spell by their digests only
        self.assertIn(P.name_mark(P._short_key("Cure2")), P.spell_name_marks(self.p.van.data)[0x18])

    def test_weapon_effects(self):
        import ff5_idmap as M5
        m = M5.load()
        ex = self.p.battle_extra()
        procs = {e["weapon_id"]: e for e in ex["add_ability_weapon"]}
        dagger, masher, lash = m.item(3)[1], m.item(6)[1], m.item(0x4E)[1]
        self.assertEqual((procs[dagger]["ability_id"], procs[dagger]["ability_per"]), (676, 100))   # vanilla's Cura copy
        self.assertNotIn(masher, procs)                                  # its proc removed
        self.assertEqual(procs[lash]["ability_id"], 681)                 # untouched: the PR's own (Firaga)
        bow = m.item(0x46)[1]
        group = int(self.p.mm.table("weapon").rows[bow]["effective_species"])
        members = {int(r["species_id"]) for r in self.p.mm.table("species_group").rows.values() if int(r["group_id"]) == group}
        self.assertEqual(members, {6})                                   # undead
        self.assertIn("battle_extra", self.rep)

    def _entity(self, chest):
        import json
        import pr_chests as PC
        es = self.p.chest_entities[chest.index]
        self.assertTrue(es)
        e = es[0]
        group, path = self.p._group_path(e["file"])
        return e, PC.entity_props(json.loads(self.p.mm.assets[(group, path)][1]), e["obj"])

    def test_chest_contents(self):
        e, p = self._entity(self.gil)
        self.assertEqual((p["content_id"], p["content_num"]), (1, 500))
        self.assertTrue(p["message_key"].endswith("_03_01"), p["message_key"])     # the gil line
        self.assertEqual(self.rep["tables"]["chests"]["new boxes"], 1)

    def test_chest_made_a_box(self):
        import json
        e, p = self._entity(self.boxed)
        rows = {int(k): r["script_name"] for k, r in self.p.mm.table("script").rows.items()}
        name = rows[p["script_id"]]
        group, path = self.p._group_path(e["file"])
        folder = os.path.dirname(path)
        main = json.loads(self.p.mm.assets[(group, f"{folder}/{name}.json")][1])
        after = json.loads(self.p.mm.assets[(group, f"{folder}/{name}_after.json")][1])
        enc = next(m for m in main["Mnemonics"] if m["mnemonic"].startswith("Encount"))
        a, b2 = self.p.box_pair(self.p.mod, self.box_battle)
        self.assertEqual(enc["operands"]["iValues"][:2], [a + 1, 0 if a == b2 else b2 + 1])
        self.assertEqual(enc["operands"]["sValues"][0], name + "_after")
        tb = next(m for m in after["Mnemonics"] if m["mnemonic"] == "TreasureBox")
        self.assertEqual(tb["operands"]["iValues"][0], p["entity_id"])
        self.assertTrue(p["entity_id"])
        pkg = json.loads(self.p.mm.assets[(group, f"{os.path.dirname(folder)}/package.json")][1])
        entry = next(m for m in pkg["map"] if m["name"] == os.path.basename(folder))
        self.assertIn(name, [s["name"] for s in entry["script"]])

    def test_chests_layout_cant_place(self):
        # SNES map 426's three chests are in a room the PR re-laid out (Map_30521_8, flags 226-228), and two of them
        # share their contents with chests elsewhere: the flag order places them
        import os as _os
        rooms = {i: {_os.path.basename(_os.path.dirname(e["file"])) for e in self.p.chest_entities[i]} for i in (216, 217, 218)}
        self.assertEqual(rooms, {i: {"Map_30521_8"} for i in (216, 217, 218)})
        self.assertEqual(self.rep["tables"]["chests"]["matched"], 252)

    def test_box_made_plain(self):
        e, p = self._entity(self.unboxed)
        self.assertEqual(p["script_id"], 0)

    def test_combat_rules(self):
        import json
        self.assertEqual(self.p.combat_rules, "pr")          # FF V ports: the PR's combat by default
        self.p.write_combat()
        with open(os.path.join(self.tmp, "combat.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"rules": "pr", "atb": "snes"})   # and FF V's SNES ATB on (kit OriginalAtb)


class AbilityIndexTest(unittest.TestCase):
    @unittest.skipUnless(HAVE_ROM, "needs the RPGe ROM")
    def test_learned_index_round_trip(self):
        g = F5.Game(open(F5.vanilla_rom_path(), "rb").read())
        ab = [a for j in g.jobs()[:21] for _, a in j["abilities"]]
        self.assertEqual(len(ab), 100)
        self.assertTrue(all(F5.ability_of_index(F5.learned_index(a)) == a for a in ab))
        # the menu's list: Steal $0A, White Lv.1 $38, Cover $7C
        self.assertEqual((F5.learned_index(11), F5.learned_index(50), F5.learned_index(148)), (0x0A, 0x38, 0x7C))


class EventDialectTest(unittest.TestCase):
    """FF V's event dialect: sizes agree with the disassembly's handlers; the shapes the VM gets as data."""

    def test_sizes_match_handlers(self):
        import ff5_events as EV
        if not os.path.exists(EV.DISASM):
            self.skipTest("needs build/ff5-disasm")
        self.assertEqual(EV.check_dialect(), [])

    def test_variable_sizes(self):
        import ff5_events as EV
        dl = EV.dialect()
        self.assertEqual(EV.size_at(bytes([0x85, 0x03]), 0, dl), 2)                     # object 5, action 3
        self.assertEqual(EV.size_at(bytes([0xF3, 1, 2, 0x21]) + bytes(6), 0, dl), 4 + 2 * 3)
        # past an FF a yes/no's "no" skips over: the event goes on
        code = bytes([0xF0, 5, 0, 0xCD, 1, 0, 0xFF, 0xA2, 7, 0xFF])
        self.assertEqual([p for p, _o, _n in EV.walk(code, 0, dl)], [0, 3, 6, 7, 9])

    def test_conditions(self):
        import ff5_events as EV
        cs, notes = EV.cases(bytes([0xFE, 3, 0xFB, 4, 0xFF, 0x10, 0, 0xFF, 0x11, 0, 0, 0]))
        self.assertEqual(cs, [([(3, True), (260, False)], 0x10), ([], 0x11)])
        self.assertEqual(sum(notes.values()), 0)
        # a RAM bit test on the NPC flags is that NPC flag
        cs, _ = EV.cases(bytes([0xF8, 0x55, 0x05, 0x04, 0xFF, 1, 0]))        # $0A55 & 4: NPC flag 10
        self.assertEqual(cs[0][0], [(EV.NPC_BIT + 10, True)])
        # RAM compares the PR host reads: gil (F9 word < 10000), the vehicle ridden, a vehicle's cell; others unmet
        cs, notes = EV.cases(bytes([0xF9, 0x47, 0x84, 0x10, 0x27, 0xFF, 1, 0]))     # $0947 < 10000
        self.assertEqual(cs[0][0], [["gil", "<", [10000]]])
        self.assertEqual(notes["compare"], 1)
        cs, _ = EV.cases(bytes([0xFA, 0xDC, 0x05, 0x01, 0xFF, 1, 0]))              # $0ADC == 1: riding vehicle 1
        self.assertEqual(cs[0][0], [["riding", "==", list(EV.VEHICLE_ROWS[1])]])
        cs, _ = EV.cases(bytes([0xFA, 0xE4, 0x05, 0x79, 0xFF, 1, 0]))              # $0AE4: vehicle 2's y
        self.assertEqual(cs[0][0], [[f"vehicle_y:{EV.VEHICLES[2]}", "==", [0x79]]])
        cs, _ = EV.cases(bytes([0xFA, 0x65, 0x00, 0x5F, 0xFF, 1, 0]))              # $0565: what the second member caught
        self.assertEqual(cs[0][0], [["held_monster:1", "==", [0x5F]]])
        cs, _ = EV.cases(bytes([0xFA, 0xDA, 0x05, 0x08, 0xFF, 1, 0]))              # $0ADA: the party's figure (B1)
        self.assertEqual(cs[0][0], [["word:0", "==", [8]]])
        cs, notes = EV.cases(bytes([0xFA, 0x16, 0x00, 0x5F, 0xFF, 1, 0]))          # $0516: another character byte
        self.assertEqual(cs[0][0], [(EV.UNMET, True)])
        self.assertEqual(notes["ram"], 1)


@unittest.skipUnless(HAVE_ROM, "needs the RPGe ROM")
class EventsTest(unittest.TestCase):
    """The RPGe ROM's events read whole and change nothing; a mod's moved tables and own commands are found."""

    def test_vanilla(self):
        import ff5_events as EV
        van = open(F5.vanilla_rom_path(), "rb").read()
        c, unknown, n = EV.coverage(van, van)
        self.assertEqual(dict(unknown), {})
        self.assertGreater(n, 1900)
        self.assertEqual(EV.package(van, vanilla=van)["owned"], [])          # the self-check



class NativeCutTest(unittest.TestCase):
    """A native-flag row's scene counts as cut when the mod's version of its SNES event only writes bits."""
    STUB = bytes.fromhex("ca0901 cb0601 cb0701 cb0801 cb0101 ca0a01 cb0901 a5fe a22b ff")   # Career Day's Tycoon return

    def steps(self, body):
        import ff5_events as EV
        return [op for _p, op, _n in EV.walk(body, 0, EV.dialect())]

    def test_plays_scene(self):
        import ff5_events as EV
        import snes_event_common as C
        dl = EV.dialect()
        self.assertFalse(C.plays_scene(self.steps(self.STUB), dl))
        self.assertTrue(C.plays_scene(self.steps(bytes.fromhex("c81e82 ff")), dl))      # a line
        self.assertTrue(C.plays_scene(self.steps(bytes.fromhex("a22b 01 ff")), dl))     # the party steps up
        self.assertTrue(C.plays_scene(self.steps(bytes.fromhex("8002 ff")), dl))        # an object moves

    @unittest.skipUnless(HAVE_ROM, "needs the RPGe ROM")
    def test_rows(self):
        """Each row's scene event plays a scene in the original game and sets the row's bit there; a mod that leaves
        bit writes in its place gets the row marked cut."""
        import ff5_events as EV
        van = open(F5.vanilla_rom_path(), "rb").read()
        rom = EV.Rom(van)
        with open(os.path.join(HERE, "..", "data", "snes_native_flags.json"), encoding="utf-8") as f:
            rows = [r for r in json.load(f)["ff5"] if len(r) > 4]
        self.assertTrue(rows)
        for r in rows:
            self.assertFalse(EV.scene_cut(rom, r[4]), r)
            sets = {(b[p + 1] + (256 if op == 0xA4 else 0)) for x in EV.calls(rom, r[4])
                    for b in [EV._body_bytes(rom, rom.events[x])] for p, op, _n in EV.walk(b, 0, rom.dl)
                    if op in (0xA2, 0xA4)}
            self.assertIn(r[2], sets, r)
        self.assertTrue(all(len(r) == 3 for r in EV.native_flags(rom=rom)))
        mod = bytearray(van)
        at = EV.hirom(rom.events[0x65])
        mod[at:at + len(self.STUB)] = self.STUB
        cut = EV.native_flags(rom=EV.Rom(bytes(mod), van))
        self.assertIn([0, 36, 43, 1], cut)
        self.assertTrue(all(len(r) == 3 for r in cut if r[:2] != [0, 36]))


class LineMapTest(unittest.TestCase):
    """FF V's SNES text as PR message text, and the shared line map's rows and placement."""

    def test_pr_text(self):
        import ff5_line_map as LM
        self.assertEqual(LM.pr_text("Galuf:  The ``Wind'' {n}  Shrine!!{page}{char}:  It`s{wait} here."),
                         'Galuf: The "Wind" Shrine!!<P>\\n(BARTZ): It\'s here.')
        self.assertEqual(LM.pr_text("Are\\x96you\\x96new?"), "Are you new?")      # 0x96: a space in assembled text
        self.assertEqual(LM.words("Lenna:  Father{n}  ...!!"), ["father"])       # the speaker isn't a word of the line

    def test_rows_and_place(self):
        import snes_line_map as SL
        van = {1: "a", 2: "b", 3: "c", 4: "d<P>\\ne"}
        mod = {1: "a", 2: "B!", 3: "c", 4: "D<P>\\nE", 5: "new"}
        lmap = {1: ["K1"], 2: ["K2"], 4: ["K4a", "K4b"]}
        self.assertEqual(SL.rows(mod, van, lmap), {1: {"key": "K1"}, 2: {"text": "B!"}, 4: {"text": "D<P>\\nE"},
                                                   5: {"text": "new"}})
        self.assertEqual(SL.place(mod, van, lmap), {"K2": "B!", "K4a": "D", "K4b": "E"})
        self.assertEqual(SL.place(mod, van, lmap, owned_lines={2}), {"K4a": "D", "K4b": "E"})

    def test_every_line_has_text(self):
        """The saved map: each of FF V's 2160 lines is told, by PR keys or in our words, and none in RPGe's."""
        import ff5_line_map as LM
        import snes_wording as W
        keys, own = LM.load(min_score=0, max_keys=99), LM.load_own()
        self.assertEqual(set(range(2160)) - set(keys) - set(own), set())
        self.assertEqual(keys[412], ["N101_C00_055_01_02"])           # Walse's guard ("I'll never let anyone near...")
        index = W.load(W.path("ff5"))
        self.assertEqual({i: t for i, t in own.items() if W.share(t, index) >= W.COPIED}, {})
        with open(os.path.join(HERE, "..", "data", "ff5_line_choices.json"), encoding="utf-8") as f:
            hand = json.load(f)
        self.assertEqual({int(i): t for i, t in hand["text"].items()}, own)
        self.assertEqual({int(i): k for i, k in hand["keys"].items()}, {int(i): keys[int(i)] for i in hand["keys"]})

    @unittest.skipUnless(HAVE_ROM and HAVE_DISASM, "needs the RPGe ROM and the disassembly's tables")
    def test_the_wording_index_is_the_scripts(self):
        import ff5_line_map as LM
        import snes_wording as W
        self.assertEqual(LM.wording(), W.load(W.path("ff5")))

    @unittest.skipUnless(HAVE_ROM and os.path.exists(os.path.join(HERE, "..", "data", "ff5_line_map.json")),
                         "needs the RPGe ROM and data/ff5_line_map.json")
    def test_vanilla(self):
        """RPGe's lines map to PR keys; ported as itself, no line carries text (the self-check)."""
        import ff5_line_map as LM
        import snes_line_map as SL
        van = open(F5.vanilla_rom_path(), "rb").read()
        lm = LM.load()
        self.assertGreater(len(lm), 900)
        t = LM.texts(van)
        self.assertFalse(any("text" in r for r in SL.rows(t, t, lm).values()))
        self.assertEqual(SL.place(t, t, lm), {})


class MapTwinsTest(unittest.TestCase):
    """SNES maps the tile alignment left without a room get their twins' rooms (tools/snes_map_twins.py)."""

    def test_extend(self):
        import snes_map_twins as T
        al = {1: [(10, "Map_1_1", 0, 0, True)], 2: [(20, "Map_2_1", 1, 1, True)], 3: [(30, "Map_3_1", 0, 0, True)]}
        keys = {1: [("full", 5), ("bg1", 5)], 2: [("full", 6), ("bg1", 6)], 3: [("full", 6), ("bg1", 6)],
                4: [("full", 5), ("bg1", 5)],            # 1's twin
                5: [("full", 9), ("bg1", 6)],            # shares 2's and 3's first layout: two places, settled by exits
                6: [("full", 9), ("bg1", 6)],            # the same, with no neighbour: no room
                7: [("full", 8), ("bg1", 8)]}
        got, left = T.extend(al, keys, [(5, 3)])
        self.assertEqual(got[4], [(10, "Map_1_1", 0, 0, False)])
        self.assertEqual(got[5], [(30, "Map_3_1", 0, 0, False)])
        self.assertEqual(left, {6: "twins in 2 places", 7: "no twin"})

    def test_settle(self):
        # maps 5 and 6 share one layout, which the PR drew twice (A and B); the world's exits (10,10) and (20,20) lead to
        # them, and the PR's doors there to A and to B
        import snes_map_twins as T
        rows = [(50, "A", 0, 0, True), (51, "B", 0, 0, True)]
        al = {0: [(1, "World", 0, 0, True)], 5: rows, 6: rows}
        ways = [(0, 10, 10, 5, 3, 3), (0, 20, 20, 6, 3, 3), (5, 3, 4, 0, 10, 11), (6, 3, 4, 0, 20, 21)]
        doors = {"World": {(10, 10): {("A", (3, 3))}, (20, 20): {("B", (3, 3))}},
                 "A": {(3, 4): {("World", (10, 11))}}, "B": {(3, 4): {("World", (20, 21))}}}
        keys = {0: ["world"], 5: ["town"], 6: ["town"]}

        def rooms(al, **more):
            got = T.settle(al, keys, ways, lambda room: doors.get(room, {}), lambda room, x, y: 0 <= x < 64 and 0 <= y < 64,
                           [0], **more)
            return {m: sorted(r[1] for r in got.get(m, ())) for m in (5, 6)}
        self.assertEqual(rooms(al), {5: ["A"], 6: ["B"]})
        # a map no tile was matched for takes the room its door leads to
        self.assertEqual(rooms({0: al[0], 5: rows}), {5: ["A"], 6: ["B"]})
        # a map whose rooms are written by hand keeps them
        self.assertEqual(rooms(al, fixed={6}), {5: ["A"], 6: ["A", "B"]})

    @unittest.skipUnless(HAVE_ROM, "needs the RPGe ROM")
    def test_ff5(self):
        import ff5_events as EV
        self.assertGreater(len(EV.alignment()), len(EV.alignment(twins=False)) + 200)
        self.assertEqual([r[1] for r in EV.alignment()[265]], ["Map_20190"])    # a mod's map 265, a twin


class WaysTest(unittest.TestCase):
    """Where the SNES ways and the PR's doors lead, and where a warp arrives (snes_event_common.FrontEnd)."""

    def front(self, objs, walls=()):
        import snes_event_common as C

        class Game:
            TRIGGER_BASE = 1000
            calls = staticmethod(lambda rom, e: {1: [1, 2], 2: [2], 3: [3]}.get(e, []))
            event_bytes = staticmethod(lambda rom, e: {1: b"\x01", 2: b"\x02\x03", 3: b"\x01"}[e])
            warp_at = staticmethod(lambda code, pos, op, n: {2: (7, 1, 2), 3: (8, 3, 4)}.get(op))
            room_size = staticmethod(lambda name: (20, 20))
            _room_ids = staticmethod(lambda: {"A": 50, "B": 51})
        fe = C.FrontEnd.__new__(C.FrontEnd)
        fe.g = Game
        fe.walk = lambda code, start, dl: [(i, op, 1) for i, op in enumerate(code)]
        fe.room_objects = lambda name: objs.get(name, [])
        fe.points = lambda name: [(p["object_id"], x, y) for _fn, t, x, y, p in objs.get(name, []) if t == 0]
        fe.walls = lambda name: frozenset(walls)
        return fe

    class Rom:
        dl = None
        map_triggers = staticmethod(lambda: {5: [(1, 1, "exit", 6, 9, 9), (2, 2, "event", 0, 0, 0), (3, 3, "event", 1, 0, 0),
                                                 (4, 4, "exit", 5, 0, 0)]})

    def test_ways_and_the_packages_exits(self):
        fe = self.front({})
        self.assertEqual(fe.landings(self.Rom, 1), [(7, 1, 2), (8, 3, 4)])         # the event it calls included
        ways = fe.ways(self.Rom, lambda rom: [([(None, 1)], []), ([(None, 3)], [])])
        self.assertEqual(ways, [(5, 1, 1, 6, 9, 9), (5, 2, 2, 7, 1, 2), (5, 2, 2, 8, 3, 4), (5, 4, 4, 5, 0, 0)])
        got = fe.exits(self.Rom, {"5": {}}, lambda rom: [([(None, 1), (None, 0)], []), ([(None, 3)], [])])
        self.assertEqual(got, {"exits": {"5": [[1, 1, 6], [2, 2, -1, 1000], [4, 4, 5]]}, "lands": {"1": [7, 8]}})
        self.assertEqual(fe.exits(self.Rom, {"5": {}}), {"exits": {"5": [[1, 1, 6], [4, 4, 5]]}})

    def test_doors(self):
        objs = {"A": [("entity_default.json", 3, 4, 5, {"map_id": 51, "point_id": 2}),
                      ("ev_1.json", 3, 6, 6, {"map_id": 99, "point_id": 1})],
                "B": [("entity_default.json", 0, 8, 9, {"object_id": 2})]}
        self.assertEqual(self.front(objs)._doors("A"), {(4, 5): {("B", (8, 9))}})

    def test_landing(self):
        point = lambda i, x, y, way: ("entity_default.json", 0, x, y, {"object_id": i, "direction": way})     # noqa: E731
        fe = self.front({"A": [point(1, 5, 5, 4), point(3, 9, 9, 1)]}, walls={(12, 12), (12, 13)})
        rows, added = [{"id": 50, "name": "A", "dx": 1, "dy": 0}], {}
        land = lambda x, y, way=None, **k: fe.landing(rows, 7, x, y, added, way, **k)                         # noqa: E731
        self.assertEqual(land(4, 5, 2), [50, 1, 7])            # the room's own point on the cell, facing down
        self.assertEqual(added, {(50, "A"): []})
        self.assertEqual(land(4, 5, 0), [50, 4, 7])            # facing up: a point of the port's
        self.assertEqual(land(4, 5, 0), [50, 4, 7])            # the same landing again
        self.assertEqual(land(2, 2), [50, 5, 7])
        self.assertEqual(land(11, 12), [50, 6, 7])             # a closed cell: the open one beside it
        self.assertEqual(added[50, "A"][:2], [(4, 5, 5, 7, 1), (5, 3, 2, 7, None)])
        self.assertNotIn(added[50, "A"][2][1:3], {(12, 12), (12, 13)})
        self.assertIsNone(land(40, 4))                         # no room draws it
        self.assertEqual(land(67, 5, size=(64, 64)), [50, 7, 7])        # a map of its own wraps
        self.assertEqual(added[50, "A"][3][1:3], (4, 5))


class RoomHostsTest(unittest.TestCase):
    """The rooms given to SNES maps the PR has none for: the game's (data/ff5_room_hosts.json) and the mod's own."""

    @unittest.skipUnless(HAVE_ROM, "needs the RPGe ROM")
    def test_ff5(self):
        import ff5_events as EV
        with open(F5.vanilla_rom_path(), "rb") as f:
            rom = EV.Rom(f.read())
        mine = {118: {"room": "Map_20011", "dx": 1, "dy": 1}}
        got = EV.room_hosts(rom, mine)
        self.assertEqual(got[118], mine[118])                                       # the mod's comes first
        self.assertEqual(got[511]["room"], "Map_30061_6")


class RoomPairsTest(unittest.TestCase):
    """data/ff5_room_pairs.json: the pairs of SNES map and PR room checked by what stands in them."""

    def test_file(self):
        import ff5_events as EV
        doc = EV.room_pairs()
        for m, rows in (r for pairs in (doc["pairs"], doc["after"]["pairs"]) for r in pairs.items()):
            by = {}
            for r in rows:
                self.assertIn(len(r), (3, 4), m)
                by.setdefault(r[0], []).append(r)
            for room, parts in by.items():
                self.assertTrue(len(parts) == 1 or all(len(r) == 4 for r in parts), f"{m} {room}: each part says its cells")
        self.assertEqual(EV.part_area(315, "Map_30230", -32, 52), (32, 0, 63, 63))
        self.assertIsNone(EV.part_area(221, "Map_30190", 9, 7))
        # a room across the edge the SNES map wraps at, among the pairs taken after the twins
        self.assertEqual(EV.part_area(463, "Map_30540", 1, -49), (0, 49, 63, 63))

    def test_a_dropped_room_stands_somewhere_else(self):
        # taken from a lookalike map and given to none, a room would run the remaster's own scripts with nobody told
        import ff5_events as EV
        doc = EV.room_pairs()
        docs = (doc, doc["after"]) if EV.twin_rooms()[0] else (doc,)       # "after" speaks of the twins' rooms (the ROM)
        dropped = {r for d in docs for rooms in d["drop"].values() for r in rooms}
        stands = {r[1] for rows in EV.alignment().values() for r in rows}
        self.assertEqual(sorted(dropped - stands), [])
        self.assertEqual([r[1:4] for r in EV.alignment()[199]], [("Map_30170", 0, 0)])     # not its twin's room (378)

    def test_rooms_in_use(self):
        import ff5_events as EV

        class Rom:
            dl, events = None, [0]

            @staticmethod
            def map_triggers():
                return {10: [(5, 5, "event", 0, 0, 0)], 11: [(50, 50, "event", 0, 0, 0)], 12: [(50, 50, "event", 0, 0, 0)]}

            @staticmethod
            def npcs():
                return {}
        shared, alone = (1, "A", 0, 0, True), (2, "B", 0, 0, True)
        with unittest.mock.patch.object(EV, "room_size", lambda name: (20, 20)):
            got = EV.rooms_in_use(Rom, {10: [shared], 11: [shared, alone], 12: []})
        self.assertEqual(got, {10: [shared], 11: [alone], 12: []})     # 11 has nothing in A, 10 has; B is nobody else's


class SpotListsTest(unittest.TestCase):
    """The case lists a mod's own code swaps in at set spots (ff5_mod_code): a trigger's cell, the cell a talk is from."""

    HOOK, LIST, TABLE = 0xC0F000, 0x22A0, 0xCE0000

    def roms(self, site, blocks):
        """(mod, vanilla): a hook at `site` to code that has `blocks` [(map, x, y, start, end)]."""
        van = bytearray(b"\xEA" * 0x200000)
        mod = bytearray(van)
        mod[site & 0x3FFFFF:(site & 0x3FFFFF) + 4] = b"\x5C" + self.HOOK.to_bytes(3, "little")
        code = b""
        for m, x, y, start, end in blocks:
            def word(v):
                return v.to_bytes(2, "little")
            code += (b"\xAD\xD6\x0A\xC9" + word(m) + b"\xD0\x12"             # LDA $0AD6 / CMP #map / BNE
                     + b"\xAD\xD8\x0A\xC9" + word(y << 8 | x) + b"\xD0\x0A"    # LDA $0AD8 / CMP #yx / BNE
                     + b"\xA9" + word(start) + b"\x85\x23\xA9" + word(end) + b"\x85\x26"
                     + b"\x4C\x00\xF8")                                      # JMP
        code += b"\xBF" + self.TABLE.to_bytes(3, "little") + b"\x85\x23\x6B"     # the game's own: LDA table,X
        at = self.HOOK & 0x3FFFFF
        mod[at:at + len(code)] = code
        return bytes(mod), bytes(van)

    def test_each_reads_its_own_hook(self):
        import ff5_mod_code as MC
        want = [{"map": 280, "x": 8, "y": 7, "start": 0x22A0, "end": 0x22A9, "base": self.TABLE}]
        for site, mine, other in ((MC.TRIGGER_CONDS, MC.cond_overrides, MC.npc_overrides),
                                  (MC.NPC_CONDS, MC.npc_overrides, MC.cond_overrides)):
            mod, van = self.roms(site, [(280, 8, 7, 0x22A0, 0x22A9)])
            self.assertEqual(list(mine(mod, van)), want)
            self.assertEqual(list(other(mod, van)), [])
            self.assertEqual(list(mine(van, van)), [])

    def test_the_npc_beside_the_cell_talks_by_it(self):
        import ff5_events as EV
        import ff5_mod_code as MC
        rom = object.__new__(EV.Rom)
        rom.data, rom.vanilla = b"mod", b"vanilla"
        rom.at = {"npcScript": (0, 0, 900)}
        rom._npcs = lambda: {280: [(0, 5, 8, 6), (1, 6, 20, 20)], 281: [(0, 5, 8, 6)]}
        rom.loads_as = lambda: {}
        with unittest.mock.patch.object(MC, "npc_overrides", lambda mod, van: [
                {"map": 280, "x": 8, "y": 7, "start": 0x10, "end": 0x19, "base": self.TABLE}]):
            slots, spans = rom.npc_overrides()
            self.assertEqual(slots, {(280, 0): 900})
            self.assertEqual(spans, [(EV.hirom(self.TABLE) + 0x10, EV.hirom(self.TABLE) + 0x19)])
            self.assertEqual([rom.npc_switch(900), rom.npc_switch(6)], [5, 6])      # its own script's flag shows it
            self.assertEqual(rom.npcs(), {280: [(0, 900, 8, 6), (1, 6, 20, 20)], 281: [(0, 5, 8, 6)]})


class ModCodeTest(unittest.TestCase):
    """What a mod's hooks on the field do, read from their bytes (ff5_mod_code)."""
    HOOK, FREE = 0xC0F000, 0xC0F800

    def roms(self, sites, extra=()):
        """(mod, vanilla): code at each site's hook; extra [(address, bytes)]."""
        van = bytearray(b"\xEA" * 0x240000)
        mod = bytearray(van)
        at = self.HOOK
        for site, code in sites:
            mod[site & 0x3FFFFF:(site & 0x3FFFFF) + 4] = b"\x5C" + at.to_bytes(3, "little")
            mod[at & 0x3FFFFF:(at & 0x3FFFFF) + len(code)] = code
            at += 0x100
        for a, code in extra:
            mod[a & 0x3FFFFF:(a & 0x3FFFFF) + len(code)] = code
        return bytes(mod), bytes(van)

    @staticmethod
    def code(text):
        return bytes.fromhex(text)

    def test_added_triggers(self):
        import ff5_mod_code as MC
        setter = self.FREE.to_bytes(3, "little").hex()
        code = self.code(
            # map 3 (169,164), from the map's own rows on, a flag set by a setter
            "ADD60A C90300 D01C ADD80A C9A9A4 D014 A91260 8523 E220 A902 A22C00 22" + setter + "C220 4C00F9"
            # map 0 (84,79), rows of the mod's own, unless a flag is set
            "ADD60A C90000 D01C ADD80A C9544F D014 AD1A0A 290100 D00C A98812 8526 AA A98C12 8523 4C00F9"
            "BF0024CE 6B")
        mod, van = self.roms([(MC.TRIGGER_SCAN, code)], [(self.FREE, self.code("1D000A9D000A6B"))])
        self.assertEqual(MC.trigger_spots(mod, van), [
            {"map": 3, "x": 169, "y": 164, "from": None, "to": 0x6012, "unless": None, "sets": [[0x0A2C, 2]], "table": 0xCE2400},
            {"map": 0, "x": 84, "y": 79, "from": 0x1288, "to": 0x128C, "unless": [0x0A1A, 1], "sets": [], "table": 0xCE2400}])
        self.assertEqual(MC.trigger_spots(van, van), [])

    def test_a_cell_open_to_another_vehicle(self):
        import ff5_mod_code as MC
        code = self.code("ADDC0A C906 F004 5C2B06C0 ADD80A C9AA D0F5 ADD90A C958 D0EE ADF20A C980 D0E7 ADD60A D0E2 80E0")
        mod, van = self.roms([(MC.STEP_RIDING, code)])
        self.assertEqual(MC.step_riding(mod, van), [{"vehicle": 6, "map": 0, "x": 0xAA, "y": 0x58, "needs": [[0x0AF2, 0x80]]}])

    def test_an_inn_of_the_mods_own(self):
        import ff5_mod_code as MC
        text = self.code("85B1 E220 ADDF0B C9F0 D01C C220 A9B693 85B1 E220 A9E1 8DD519 C220 A97094 85B1 E220 A9E1 8DD519 6B")
        gil = self.code("ADDF0B C9F0 D00E A950 8D370B A9C3 8D380B AD4709 6B AD4709 6B")
        mod, van = self.roms([(MC.INN_TEXT, text), (MC.INN_GIL, gil)])
        self.assertEqual(MC.inn_offers(mod, van), [{"arg": 0xF0, "price": 50000, "ask": 0xE193B6, "paid": 0xE19470, "free": True}])

    def test_a_magic_shops_own_prices(self):
        import ff5_mod_code as MC
        code = self.code("AF02287E C9C0C0 F00E A90000 BF0000F8 8D0A28 5CC6F2C2 A90000 BF0002F8 8D0A28 5CC6F2C2")
        mod, van = self.roms([(MC.SHOP_PRICE, code)])
        self.assertEqual((MC.spell_prices(mod, van), MC._shop_price_tables(MC._rom(mod))), (0xF80000, (0xF80000, 0xF80200)))
        self.assertIsNone(MC.spell_prices(van, van))

    def test_command_shapes(self):
        import ff5_mod_code as MC
        import snes_disasm as D

        def ins(text):
            rom = MC._rom(self.code(text).ljust(0x10000, b"\xEA"))
            return MC._walk(rom, 0xC00000, limit=20, stop_at_return=False)
        self.assertEqual(MC._name_shape(ins("AD9009 CF0009F8 D010 AD9109 CF0109F8 D008 A908 0C200A")),
                         {"ram": 0x0990, "text": 0xF80900, "letters": 2, "bits": [[0x0A20, 8]]})
        self.assertIsNone(MC._name_shape(ins("AD9009 CF0009F8 D010 AD9209 CF0109F8 D008 A908 0C200A")))
        self.assertEqual(MC._vehicle_tests(ins("A00400 B7D6 C96C D010 AF4A0A00 2904 C904 F000 A00400 B7D6 C990 D010 AF4A0A00 2902")),
                         [[0x6C, 0x0A4A, 4], [0x90, 0x0A4A, 2]])


class FieldCommandsTest(unittest.TestCase):
    """The commands the port gives the kit's own: timers, the held monster, gil by the thousand, who can act."""

    def test_timers(self):
        import ff5_events as EV
        events = [0] * 0x600
        events[0x10E] = 4242

        def call(op, b):
            return " ".join(o["operands"]["sValues"][0] or o["mnemonic"]
                            for o in EV.timer_ops(op, bytes(b), events, EV.pr_op, lambda e: e != 279))
        self.assertEqual(call(0xD1, [60, 0x0E, 1]), "FinishTimer KIT:timer_start 0 3606 0 snesev:4242")
        self.assertEqual(call(0xD7, [15, 0x0E, 1]), "FinishTimer KIT:timer_start 0 3606 16 snesev:4242")     # a unit is 4 seconds
        self.assertEqual(call(0x7C, []), "FinishTimer KIT:timer_reset 0")
        # the escape's timer is the remaster's own, with its script of the same scene; not when the mod changed the event
        got = EV.timer_ops(0xD7, bytes([150, 0x20, 5]), events, EV.pr_op)
        self.assertEqual([o["mnemonic"] for o in got], ["SysCall", "SetTimer"])
        self.assertEqual((got[1]["operands"]["rValues"][0], got[1]["operands"]["sValues"][0]), (600, "sc_e_0047_5"))
        self.assertTrue(call(0xD7, [105, 0x17, 1]).startswith("FinishTimer KIT:timer_start"))
        self.assertTrue(call(0xD1, [10, 0x20, 5]).startswith("FinishTimer KIT:timer_start"))
        self.assertIsNone(EV.timer_ops(0xD2, bytes(3), events, EV.pr_op))

    def test_command_ops(self):
        import ff5_events as EV
        self.assertEqual(EV.command_ops(0x7A, b"", EV.pr_op)[0]["operands"]["sValues"][0], "名前入力：バッツ")
        self.assertEqual(EV.command_ops(0xDD, bytes([0x65, 0, 0xFF]), EV.pr_op)[0]["operands"]["sValues"][0], "コルナゴ消費")
        self.assertIsNone(EV.command_ops(0xDD, bytes([0xB4, 4, 0]), EV.pr_op))
        self.assertEqual(EV.command_ops(0xBF, b"\0", EV.pr_op)[-1]["operands"]["sValues"][0], EV.GAME_OVER)
        self.assertIsNone(EV.command_ops(0xBF, b"\2", EV.pr_op))
        # the credits: the remaster's own script takes over, so the event ends with them
        roll = EV.command_ops(0xB6, bytes([EV.CREDITS]), EV.pr_op)
        self.assertTrue(roll["ends"])
        self.assertEqual((roll["ops"][-1]["mnemonic"], roll["ops"][-1]["operands"]["sValues"][0]), ("ChangeMap", EV.CREDITS_SCRIPT))
        self.assertIsNone(EV.command_ops(0xB6, b"\xfb", EV.pr_op))

    def test_every_row_says_what_it_lacks(self):
        """A command with nothing behind it: the port gives it a PR command, or its row has the reason."""
        import ff5_events as EV
        given = {0x7A, 0x7C, 0xD1, 0xD7, 0xDD, 0xAC, 0xB7, 0xC2, 0xC6, 0xD2, 0xD6, 0xDE, 0xDF, 0xEB,
                 0xCC}        # (the original game never uses CC)
        rows = {int(k, 16): r for k, r in EV.dialect()["ops"].items()}
        self.assertEqual([f"{k:02X}" for k, r in rows.items() if r["prim"] in ("unsupported", "tint", "cutscene")
                          and "limit" not in r and k not in given], [])

    def test_the_audit_reads_the_rows(self):
        from types import SimpleNamespace
        import ff5_events as EV
        from audit.events import Events
        code = bytes([0xB0, 0xE4, 0xAF, 0x32, 0xD1, 9, 2, 0, 0xC0, 1, 0x7A, 0xFF, 0xFF])
        ev = Events(SimpleNamespace(dl=EV.dialect(), pkg={"entries": {}}, code=code, events=[0, 0, 12], owned=[]))
        self.assertEqual([ev.arg(c, "gil") for c in ev.cmds(1)[:2]], [100000, 500])
        self.assertEqual(ev.calls(1), {1, 2})                        # (a timer's event starts too)
        fx = ev.effects(1)
        self.assertEqual([n for n, _ in fx.limits], ["circle_mask"])
        self.assertEqual([n for n, _ in fx.unsupported], ["timer", "name_menu"])   # this package gives them nothing
        # BF: pictures, but for the two that change the game (the port gives BF 00 its command)
        ev = Events(SimpleNamespace(dl=EV.dialect(), pkg={"entries": {}}, code=bytes([0xBF, 2, 0xBF, 1, 0xBF, 0, 0xFF]),
                                    events=[0, 0], owned=[]))
        fx = ev.effects(1)
        self.assertEqual((len(fx.limits), len(fx.unsupported)), (1, 2))

    def test_who_can_act_keeps_its_table(self):
        """E7 jumps into a table of 15 calls, each with an end after it: the event's body holds them all."""
        import ff5_events as EV
        body = bytes([0xE7]) + b"".join(bytes([0xCD, k, 0, 0xFF]) for k in range(1, 16)) + bytes(8)
        got = EV.FE.body(body, 0, EV.dialect())
        self.assertEqual(len(got), 1 + 4 * 15)

    def test_step_riding(self):
        import ff5_events as EV
        from types import SimpleNamespace
        got = EV.step_riding(SimpleNamespace(data=b"", vanilla=None))
        self.assertEqual((got["maps"], got["cells"]), ([0, 1, 2], []))
        self.assertIn(0, got["riding"])
        self.assertFalse(set(got["riding"]) & (set(EV.AFLOAT_ROWS) | set(EV.VEHICLE_ROWS[4]) | set(EV.VEHICLE_ROWS[6])))

    def test_gil_group(self):
        import prdata
        row = {"id": "1", "content_id": "77", "group_id": "1", "coefficient": "0", "purchase_limit": "0"}
        products = {1: row, 2: dict(row, id="2", content_id="0", group_id="101", coefficient="10")}
        groups = {1: {"id": "1"}, 120: {"id": "120"}}
        self.assertEqual(prdata.gil_group(products, groups, 10), (101, None))
        self.assertEqual(prdata.gil_group(products, groups, 50000), (121, 3))
        self.assertEqual((products[3]["coefficient"], groups[121]), ("50000", {"id": "121"}))
        self.assertEqual(prdata.gil_group(products, groups, 50000), (121, None))


class ScriptWeightsTest(unittest.TestCase):
    """Which of a room's objects the package cuts (snes_native_scripts.NativeScripts.cut_objects)."""

    def test_cut_objects(self):
        import ff5_events as EV
        names = {1: "sc_gift", 2: "sc_door", 3: "sc_talk", 4: "sc_box"}
        weights = {"sc_gift": "reward", "sc_door": "scene", "sc_box": "reward"}

        class Rom:
            @staticmethod
            def map_triggers():
                return {30: [(7, 7, "exit", 5, 1, 1)]}
        obj = lambda eid, x, y, s, t=2: ("f", t, x, y, {"entity_id": eid, "script_id": s})     # noqa: E731
        objs = [obj(1, 3, 3, 1), obj(2, 4, 4, 1), obj(3, 8, 8, 2), obj(4, 5, 5, 3), obj(5, 6, 6, 4, EV.C.CHEST_TYPE),
                obj(6, -1, 3, 1)]
        with unittest.mock.patch.object(EV.NS, "weights", lambda: weights), \
                unittest.mock.patch.object(EV.NS, "names", lambda: names):
            cut = EV.NS.cut_objects(Rom)
        trig = [["tile", 2, 2, 9, -1, -1, 1]]
        cell = lambda x, y: (x + 1, y + 1)                                                     # noqa: E731
        # tied, no tie, on an exit, a remark, a chest, off the room
        self.assertEqual(cut(30, "R", objs, trig, cell), [2])
        self.assertEqual(cut(0, "World", objs, trig, cell), [])


class RepairedPairsTest(unittest.TestCase):
    def test_a_drop_and_a_pair(self):
        import snes_event_common as C
        al = {10: [(7, "A", 0, 0, True), (8, "B", 1, 1, True)], 11: [(9, "C", 0, 0, True)]}
        got = C.repaired_alignment(al, {"drop": {"10": ["B"], "11": ["C"]}, "pairs": {"12": [["B", 2, -1]]}}, {"B": 8})
        self.assertEqual(got, {10: [(7, "A", 0, 0, True)], 12: [(8, "B", 2, -1, True)]})
        self.assertEqual(len(al[10]), 2)        # (the cached alignment stays as it was)


class OwnedMapsTest(unittest.TestCase):
    """What makes the port own a map the mod left alone, and the room changes the PR's scripts show for an event."""
    NAMES = {1: "sc_team", 2: "sc_wall", 3: "sc_stairs", 4: "sc_talk"}
    WEIGHTS = {"scripts": {"sc_team": "reward"}, "by_flags": ["sc_team"], "shows": {"sc_wall": "", "sc_stairs": "sc_stairs_1"}}

    @staticmethod
    def objs(*rows):
        return lambda name: [("f", 2, x, y, {"entity_id": e, "script_id": s}) for e, x, y, s in rows]

    def patched(self, **more):
        import ff5_events as EV
        stack = [unittest.mock.patch.object(EV.NS, "doc", lambda: self.WEIGHTS),
                 unittest.mock.patch.object(EV.NS, "names", lambda: self.NAMES)]
        # (the game's own part, and the front end's where the shared rules read it there)
        stack += [unittest.mock.patch.object(o, k, v) for k, v in more.items() for o in (EV, EV.FE) if hasattr(o, k)]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        return EV

    def test_a_script_that_goes_by_the_remasters_flags(self):
        EV = self.patched(room_objects=self.objs((1, 5, 5, 1), (2, 6, 6, 4)))
        room = lambda e: {"rooms": [{"name": "R", "triggers": [["tile", 5, 5, 9, -1, -1, e]]}]}      # noqa: E731
        maps = {"30": room(1), "31": room(2), "32": room(1), "2": room(1)}
        self.assertEqual(EV.NS.flag_driven(maps, {32}), {30})      # a harmless script, an owned map, a world map: no

    def test_a_trigger_under_a_landing(self):
        def rom_class(events, triggers):
            class Rom:
                dl = {"ops": {}}
                map_triggers = staticmethod(lambda: triggers)
            Rom.events = events
            return Rom
        # event 1 warps to map 40 (7, 8), event 2 to map 41 (7, 8), event 3 (nobody plays it) to map 42 (7, 8)
        warp = lambda m: bytes([0xE1, m, 0, 7, 8, 0, 0xFF])        # noqa: E731
        bodies = {1: warp(40), 2: warp(41), 3: warp(42)}
        EV = self.patched(_body_bytes=lambda rom, a: bodies.get(a, b"\xff"),
                          walk=lambda b, pos, dl: iter([(0, b[0], 6)] if b[0] == 0xE1 else []))
        rom = rom_class([0, 1, 2, 3, 4], {m: [(7, 8, "event", k, 0, 0)] for m, k in ((40, 0), (41, 1), (42, 0))})
        base = EV.TRIGGER_BASE
        entries = {str(base): {"cases": [[[[342, 1]], 4]]}, str(base + 1): {"cases": [[[[509, 0]], 4]]},
                   "9": {"cases": [[[], 1], [[], 2]]}}
        maps = {"30": {"tiles": [[1, 1, 9]], "npcs": [], "rooms": [{}]}, **{str(m): {"rooms": [{}]} for m in (40, 41, 42)}}
        # 41's trigger is kept quiet after a warp (flag 509)
        self.assertEqual(EV.NS.landed_on(rom, maps, {30}, entries), {40: {(7, 8)}})

    def test_room_changes(self):
        tiles = {5}
        EV = self.patched(room_objects=self.objs((1, 5, 5, 2), (2, 9, 9, 3), (3, 12, 9, 3), (4, 5, 6, 4)),
                          calls=lambda rom, e: {e}, _body_bytes=lambda rom, a: bytes([0xF3 if a in tiles else 0x70]),
                          walk=lambda b, pos, dl: iter([(0, b[0], 1)]))

        class Rom:
            dl = {"ops": {"F3": {"prim": "tiles"}, "70": {"prim": "wait"}}}
            events = list(range(10))
        room = {"name": "R", "dx": 0, "dy": 0, "steps": [[10, 10, 101]], "cut": [2, 3],
                "triggers": [["tile", 5, 5, 100, -1, -1, 1], ["npc", 5, 6, 100, -1, -1, 4]]}
        entries = {"100": {"cases": [[[], 5], [[], 6]]}, "101": {"cases": [[[], 5]]}}
        self.assertEqual(EV.NS.room_changes(Rom, {"30": {"rooms": [room]}}, {30}, entries), 2)
        # the wall's own script; the stairs beside the moved trigger, without their fight; not the ones two cells off
        self.assertEqual(room["shows"], {"1": ["sc_wall", [5]], "2": ["sc_stairs_1", [5]]})
        self.assertEqual(room["triggers"][-1], ["tile", 10, 10, 101, -1, -1, 2, 4])
        self.assertEqual(room["cut"], [3])

    def test_people_the_mod_took_off_a_map_are_gone(self):
        from types import SimpleNamespace
        people = lambda *rows: lambda name: [("f", t, x, y, {"entity_id": e}) for t, e, x, y in rows]      # noqa: E731
        # 1 stood for an NPC the mod removed; 2 for one it kept; 3 stands for the mod's own elsewhere; 4 isn't a person;
        # 5 is on the removed NPC's cell in another layout; 6 stands where the original game has nobody
        EV = self.patched(room_objects=people((6, 1, 8, 5), (6, 2, 9, 9), (6, 3, 7, 7), (2, 4, 8, 5), (6, 5, 8, 5), (6, 6, 1, 1)))
        rom = lambda *cells: SimpleNamespace(npcs=lambda: {30: [(i, 7, x, y) for i, (x, y) in enumerate(cells)]})      # noqa: E731
        room = {"name": "R", "dx": 2, "dy": 0, "entities": {"01": 3}, "triggers": []}
        maps = {"30": {"rooms": [room]}, "31": {"rooms": [{"name": "R", "dx": 2, "dy": 0, "entities": {}, "triggers": []}]}}
        self.assertEqual(EV.NS.left_behind(rom((7, 9), (0, 0)), rom((6, 5), (7, 9), (5, 7), (0, 0)), maps, {30, 31}), 2)
        self.assertEqual(room["gone"], [1, 5])
        self.assertNotIn("gone", maps["31"]["rooms"][0])


class OwnClearsTest(unittest.TestCase):
    """The flags the game clears itself, with no event command (the dialect's step_clears and load_clears)."""

    def test_dialect(self):
        import ff5_events as EV
        d = EV.dialect()
        self.assertEqual((d["step_clears"], d["load_clears"]), ([0x1FC, 0x1FD], [0x1F1, 0x1FD]))
        # a trigger that waits for the party's next step doesn't run under a party a warp put on it
        self.assertTrue(all(EV.quiet_on_arrival([[392, 1], [b, 0]]) for b in d["step_clears"]))
        self.assertFalse(EV.quiet_on_arrival([[392, 1], [0x1F1, 0]]))


class LeftToTheGameTest(unittest.TestCase):
    """ff5_events.left_to_the_game: which of the original game's own triggers the port still answers itself"""

    def test_a_line_that_must_be_heard(self):
        """NPC entries 100 and 101 both say line 7, in map 5; a room of it has an object for 101 only"""
        import ff5_events as EV
        vanilla = {5: [["npc", 1, 1, 100], ["npc", 2, 2, 101], ["npc", 3, 3, 102]], 6: [["tile", 4, 4, 200]]}
        maps = {"5": {"rooms": [{"triggers": []}, {"triggers": [["npc", 2, 2, 101, 0, 0, 15]]}]}}
        entries = {"100": {"npc_list": [7, 8]}, "101": {"npc_list": [7]}, "102": {"npc_list": [9]}, "200": {}}
        rows = {m: {tuple(r) for r in rs} for m, rs in vanilla.items()}
        self.assertEqual(EV.left_to_the_game(vanilla, maps, entries), rows)
        got = EV.left_to_the_game(vanilla, maps, entries, must_hear=[7])
        self.assertEqual(got, {5: rows[5] - {("npc", 1, 1, 100)}, 6: rows[6]})

    def test_a_cell_the_party_lands_on(self):
        import ff5_events as EV
        got = EV.left_to_the_game({6: [["tile", 4, 4, 200], ["npc", 4, 4, 201], ["tile", 5, 4, 202]]}, {}, {}, {6: {(4, 4)}, 7: {(1, 1)}})
        self.assertEqual(got, {6: {("npc", 4, 4, 201), ("tile", 5, 4, 202)}, 7: set()})


class TrackTest(unittest.TestCase):
    """What the Track menu knows of a port's reward slots (tools/ff5_track.py), on a small package of our own."""

    def package(self, events, **more):
        """(package, dialect): events by number, their commands in hex; more: the package's other fields"""
        import base64
        import ff5_events as EV
        code, at = b"", [0] * (max(events) + 1)
        for e, h in sorted(events.items()):
            at[e] = len(code)
            code += bytes.fromhex(h)
        return ({"code": base64.b64encode(code).decode(), "events": at, "entries": {}, "pr_ops": {}, **more},
                EV.dialect({0xDE: "reward"}))

    def marks(self, events, copies=(), spoken_for=(), **more):
        import ff5_track as TR
        pkg, dl = self.package(events, **more)
        facts = TR.Facts(pkg, dl, copies)
        return TR.marks(pkg, dl, facts, spoken_for), facts

    def test_a_bit_only_its_event_writes(self):
        # 1: reward 5, set 0x10, clear NPC bit 0x204 (set at the start), set 0x11; 2: sets 0x11 too
        got, _ = self.marks({1: "DE05A210CB0400A211FF", 2: "A211FF"}, init_bits={"first": 0x200, "hex": "10"})
        self.assertEqual(got, {5: [[0x10, 1], [0x204, 0]]})

    def test_bits_that_say_nothing(self):
        # written back by another event, set from the start, a key item's own, a case command's
        got, _ = self.marks({1: "DE05A210A211A212A213FF", 2: "A310FF"}, spoken_for=[0x12],
                            init_bits={"first": 0x10, "hex": "02"}, entries={"9": {"cases": [], "sets": [[[0x13, 1]]]}})
        self.assertEqual(got, {5: []})

    def test_a_slot_two_events_give(self):
        got, _ = self.marks({1: "DE05A210FF", 2: "DE05A211FF"})
        self.assertEqual(got, {5: [[0x10, 1], [0x11, 1]]})
        got, _ = self.marks({1: "DE05A210FF", 2: "DE05FF"})     # taken in event 2, bit 0x10 would say it isn't
        self.assertEqual(got, {5: []})

    def test_another_checks_reward_handed_out(self):
        events = {1: "DE05A210FF", 2: "A220DE05FF"}
        got, facts = self.marks(events, copies=[2])
        self.assertEqual((got, facts.copies), ({5: [[0x10, 1]]}, [7]))      # where event 2's reward command is
        self.assertEqual(self.marks(events)[1].copies, [])

    def test_where_an_event_is_run_and_in_which_worlds(self):
        """map 10 (a door from World 1) starts event 1, which calls 2; map 11 is behind it and starts 2 itself; map 12 is
        World 3's; no door leads to 13, only event 3's warp from 12"""
        import ff5_track as TR
        from ff5_events import dialect
        row = next(op for op, r in dialect({0xDE: "reward"})["ops"].items() if r["prim"] == "call")
        call = lambda e: row + (e).to_bytes(2, "little").hex().upper()  # noqa: E731
        maps = {str(m): {"npcs": [], "tiles": []} for m in (0, 1, 2, 10, 11, 12, 13)}
        maps["10"]["npcs"] = [[1, 5, 5, 100]]
        maps["11"]["tiles"] = [[5, 5, 200]]
        maps["12"]["rooms"] = [{"triggers": [[0, 1, 1, 300]]}]
        doors = {"0": [[9, 9, 10, 0]], "10": [[1, 1, 11, 0], [2, 2, 0, 0]], "11": [[1, 1, 10, 0]], "2": [[4, 4, 12, 0]]}
        pkg, dl = self.package({1: call(2) + "FF", 2: "DE05FF", 3: "A210FF"}, maps=maps, exits=doors,
                               entries={"100": {"cases": [[[], 1]]}, "200": {"cases": [[[], 2]]}, "300": {"cases": [[[], 3]]}})
        pkg["warps"] = {str(pkg["events"][3]): [77, 1, 13]}
        facts = TR.Facts(pkg, dl)
        self.assertEqual(facts.calls(1), {1, 2})
        self.assertEqual(facts.sites(), {1: [10], 2: [11, 10], 3: [12]})     # the map that starts it itself first
        self.assertEqual({m: w for m, w in facts.worlds().items() if m >= 10}, {10: {1}, 11: {1}, 12: {3}, 13: {3}})

    def test_whose_rule_a_slot_goes_by(self):
        import ff5_track as TR
        boss, free = {"needs": [4], "world": 2}, {"needs": [], "world": 1}
        rules = {"checks": {96: boss, 97: free}, "behind": {3: 97}}
        of_event = {50: {96}, 51: {97}}
        self.assertEqual(TR.rule_of(96, [50], rules, of_event), boss)
        self.assertEqual(TR.rule_of(3, [9], rules, of_event), free)
        self.assertEqual(TR.rule_of(7, [50], rules, of_event), boss)            # given by the same event
        self.assertIsNone(TR.rule_of(7, [50, 60], rules, of_event))             # and by one no rule speaks of
        self.assertIsNone(TR.rule_of(7, [], rules, of_event))
        self.assertIsNone(TR.rule_of(7, [50], {}, {}))


class UnusedGearTest(unittest.TestCase):
    """Gear FF V holds and never gives, handed out by a mod (Port.add_gear): the new PR row's name."""

    class Table:
        def __init__(self, rows):
            self.rows = rows

        def add(self, values, copy_of):
            new = max(self.rows) + 1
            self.rows[new] = {**self.rows[copy_of], **values, "id": new}
            return new

    def names(self, original, mods):
        import port_ff5 as P
        from types import SimpleNamespace as NS
        gear = lambda i, name, power: NS(id=i, name=name, kind="weapon", props={"equip_type": 5, "power": power})  # noqa: E731
        port = P.Port.__new__(P.Port)
        tables = {"weapon": self.Table({70: {"id": 70, "sort_id": 1}}), "content": self.Table({9: {"id": 9, "mes_id_name": "ROD"}})}
        text = {"ROD": "<IC_ROD>Rod"}
        port.mm = NS(table=tables.get, text=lambda _f: text)
        port.idm = NS(item=lambda i: ("weapon", 70) if i == 0x38 else None, item_content=lambda i: 9 if i == 0x38 else None)
        port.report, port.items_given = {}, lambda: {0x38, 0x39}
        port.add_gear([gear(0x38, "Rod", 10), gear(0x39, original, 19)], [gear(0x38, "Rod", 10), gear(0x39, mods, 19)])
        return text.get("MSG_ITEM_NAME_PRKIT_39"), port.report.get("new_gear")

    def test_name(self):
        ours = ("<IC_ROD>Mythril Staff", {"Mythril Staff": 71})
        self.assertEqual(self.names("Mythril Staff", "Mythril Staff"), ours)
        self.assertEqual(self.names("\\x00" * 24, "\\x00" * 24), ours)          # a ROM-free base: the original's text zeroed
        self.assertEqual(self.names("\\x00" * 24, "Healer"), ("<IC_ROD>Healer", {"Healer": 71}))


class EventBattlesTest(unittest.TestCase):
    """The event battle table: 128 groups of two formations (C0/BD5E: 4 * battle, the second word one time in four)."""

    def test_groups_and_packs(self):
        import struct
        import ff5_events as EV
        data = bytearray(EV.hirom(0xD07800) + 512)
        struct.pack_into("<6H", data, EV.hirom(0xD07800), 438, 438, 439, 439, 449, 450)
        groups = EV.battle_groups(data)
        self.assertEqual((len(groups), groups[0], groups[1], groups[2]), (128, (438, 438), (439, 439), (449, 450)))
        # read byte by byte, so that a ROM-free base keeps the table (snes_basedata.Traced sees index reads only)
        class Seen(bytearray):
            read = set()

            def __getitem__(self, i):
                self.read.add(i)
                return super().__getitem__(i)
        EV.battle_groups(Seen(data))
        self.assertEqual(len(Seen.read), 512)
        packs = EV.FE.packs({k: groups[k] for k in (0, 1, 2)}, {439, 440, 450, 451}, EV.RARE_ODDS)
        self.assertEqual(packs, {"0": {"formation": 438, "party": 439}, "1": {"formation": 439, "party": 440},
                                 "2": {"formation": 449, "party": 450, "rare": {"formation": 450, "party": 451, "odds": 64}}})
        # one formation a battle (another game's), a party the PR doesn't have
        self.assertEqual(EV.FE.packs({7: 7, 8: 8}, {8}), {"7": {"formation": 7, "party": 8}})
        self.assertNotIn("rare", EV.FE.packs({2: (449, 450)}, {450}, 64)["2"])
        # a battle whose party the PR put elsewhere (Exdeath's three)
        import ff5_idmap as M5
        party = M5.load().party
        self.assertEqual(EV.FE.packs({58: (495, 495), 0: (438, 495)}, {439, 496, 504}, 64, party),
                         {"58": {"formation": 495, "party": 504},
                          "0": {"formation": 438, "party": 439, "rare": {"formation": 495, "party": 504, "odds": 64}}})


class BattleFormsTest(unittest.TestCase):
    """The members a formation hides until a monster falls (ff5_battle_forms), read from the death script's F2."""

    def game(self):
        """Three monsters in a chain: each death script shows the next slot; the first also turns to F2 on its turn."""
        from types import SimpleNamespace
        nothing = bytes.fromhex("00000000fe80ff")
        ai = [bytes.fromhex("00000000fe fdf28020 80ff 07012b00fe fdbbaaaa fe 0f000000fe fdf7031e fdf28240 eeff"),
              nothing + bytes.fromhex("0f000000fe fdf28220 ff"), nothing + bytes.fromhex("01020304fe80ff")]
        at = [sum(map(len, ai[:k])) for k in range(3)]
        return SimpleNamespace(data=b"".join(ai), monsters=lambda: [SimpleNamespace(ai_offset=x) for x in at])

    def test_chain(self):
        import ff5_battle_forms as BF
        g = self.game()
        self.assertEqual([BF.reveals(g, m) for m in g.monsters()], [0x40, 0x20, 0])
        f = F5.Formation(491, [0, 1, 2] + [None] * 5, {"visible": 0x80})
        self.assertEqual((f.shown, f.hidden), ([0], [1, 2]))
        self.assertEqual(BF.chain(g, f), [[0], [1], [2]])
        self.assertEqual(BF.chain(g, F5.Formation(1, [2, 1] + [None] * 6, {"visible": 0x80})), [[2]])

    def test_script(self):
        import ff5_battle_forms as BF
        import port_ff5
        doc = BF.script("sc_b_forms", [609, 610], port_ff5.script_op)
        rows = doc["Mnemonics"]
        calls = [r["operands"]["sValues"][0] for r in rows if r["mnemonic"] == "SysCall"]
        self.assertEqual(calls, [BF.DOWN, "KIT:next_form 609", BF.DOWN, "KIT:next_form 610"])
        # every loop comes back to its own start, and a fallen form jumps to its swap
        for i, r in enumerate(rows):
            if r["mnemonic"] == "Branch":
                var, _value, to = r["operands"]["iValues"][:3]
                self.assertEqual(rows[to]["mnemonic"], "BattleInteractive" if var else "Nop", i)
        self.assertEqual((doc["Segments"][0]["Count"], rows[-1]["mnemonic"]), (len(rows), "Exit"))


@unittest.skipUnless(HAVE_ROM and (HAVE_DISASM or "ff5" in R._ASSETS) and os.path.isdir(games.get("ff5").vanilla),
                     "needs the RPGe ROM, FF V's asset table and the PR's tables")
class BossPartiesTest(unittest.TestCase):
    """Vanilla's own battles on the PR's rows, and a mod's battles that hide their later forms."""

    @classmethod
    def setUpClass(cls):
        import port_ff5
        from prkit import data
        cls.van = open(F5.vanilla_rom_path(), "rb").read()
        cls.gd = data.GameData("ff5")
        cls.port = staticmethod(lambda mod: port_ff5.Port(bytes(mod), "Ff5Forms", cls.van, gd=cls.gd, out="unwritten"))

    def members(self, p, party):
        row = p.mm.table("monster_party")[party]
        return [(k, int(row[f"monster{k}"])) for k in range(1, 10) if int(row[f"monster{k}"])]

    def test_vanilla_battles_keep_their_fighters(self):
        # the PR's party holds the monsters the SNES battle shows: by HP, so its own copies of a monster count
        p = self.port(self.van)
        hp, rows = p.gd.table("monster").rows, p.gd.table("monster_party").rows
        monsters, wrong = p.van.monsters(), []
        for f in p.van.formations():
            party = p.idm.party(f.id)
            if party in rows:
                want = sorted(monsters[m].props["hp"] for m in f.shown)
                if want != sorted(int(hp[m]["hp"]) for _k, m in self.members(p, party)):
                    wrong.append(f.id)
        # 433: a story scene's Exdeath, whose copy has Galuf's fight's HP; 447: one of its seven has no PR row
        self.assertEqual(wrong, [433, 447])

    def mod(self, formation, monsters, visible, scripts=()):
        """The ROM with one boss battle changed; scripts [(monster, bytes)] go to free space their pointers can name."""
        mod = bytearray(self.van)
        g = F5.Game(self.van)
        at = g.span("battle_prop")[0] + 16 * formation
        mod[at + 3:at + 12] = bytes([visible]) + bytes(m - 256 for m in monsters).ljust(8, b"\xff")
        mod[at + 15] |= 0x20
        for (m, body), free in zip(scripts, (0x10FE00, 0x10FE80, 0x10FF00)):
            mod[free:free + len(body)] = body
            mod[F5.MONSTER_AI_PTRS + 2 * m:F5.MONSTER_AI_PTRS + 2 * m + 2] = (free & 0xFFFF).to_bytes(2, "little")
        return mod

    def test_a_second_last_fight_takes_the_last_fights_party(self):
        # Neo Exdeath's parts hidden behind another Exdeath (monster 333), as the last fight (495) hides them behind 275
        ai = F5.Game(self.van).monsters()[275].ai_offset
        p = self.port(self.mod(477, [334, 335, 333, 363, 364, 365, 366], 0x20, [(333, self.van[ai:ai + 120])]))
        p.port_formations()
        t = p.mm.table("monster_party")
        self.assertEqual(self.members(p, 478), [(6, 357)])
        self.assertEqual(t[478]["script_name"], t[504]["script_name"])
        self.assertEqual(self.members(p, 504), [(6, 299)])
        self.assertEqual(p.mm.table("monster")[357]["monster_flag_group_id"], "5")

    def test_forms_one_after_another(self):
        nothing = bytes.fromhex("00000000fe80ff")
        show = lambda mask: nothing + bytes([0x0F, 0, 0, 0, 0xFE, 0xFD, 0xF2, 0x82, mask, 0xFF])  # noqa: E731
        p = self.port(self.mod(491, [357, 358, 359], 0x80, [(357, show(0x40)), (358, show(0x20)), (359, nothing + nothing)]))
        p.port_formations()
        self.assertEqual(self.members(p, 492), [(6, 381)])
        later = p.report["battle_forms"]["491"]["then"]
        self.assertEqual([self.members(p, x) for x in later], [[(6, 382)], [(6, 383)]])
        script = p.mm.table("script")[int(p.mm.table("monster_party")[492]["script_name"])]["script_name"]
        doc = json.loads(p.mm.assets[("battle_script", f"{p.BATTLE_SCRIPT_DIR}/{script}.json")][1])
        self.assertIn(f"KIT:next_form {later[1]}", json.dumps(doc))
        flags = [p.mm.table("monster")[x]["monster_flag_group_id"] for x in (381, 382, 383)]
        self.assertEqual(flags, ["5", "5", p.gd.table("monster")[383]["monster_flag_group_id"]])


class SongsTest(unittest.TestCase):
    """The bard's songs, which the two games name differently, are the PR's 195-202 in the same order."""

    def test_songs(self):
        import ff5_idmap as M5
        m = M5.load()
        self.assertEqual([m.spell(s) for s in M5.SONGS], list(range(195, 203)))
        self.assertEqual([m.content(("ability", m.spell(s))) for s in M5.SONGS], list(range(461, 469)))


class ObjectPlacementTest(unittest.TestCase):
    """D3 / D8 (an object to a cell, or a step from the party) on the kit host's object_pos, and the scene actors they
    move tied to PR objects by picture (tools/snes_room_actors.py)."""

    def test_rows(self):
        import ff5_events as EV
        ops = EV.dialect()["ops"]
        self.assertEqual(ops["D3"]["prim"], "object_pos")
        self.assertEqual(ops["D8"]["prim"], "object_pos")
        d8 = {a[0]: a[2] for a in ops["D8"]["args"] if len(a) > 2}
        self.assertEqual(d8["x"]["signed"], 4)
        self.assertEqual(d8["rel"]["add"], 1)

    def test_match(self):
        import snes_room_actors as RA
        votes = RA.sprite_votes([(7, 20), (7, 20), (7, 21), (9, 30)])
        self.assertEqual(votes[7][20], 2 / 3)
        objects = [(4, 20, -2, 1, 1), (16, 20, 34, 18, 1), (5, 30, 10, 10, 0), (6, 99, 34, 19, 0)]
        got = RA.match([(3, 7, (34, 19)), (2, 9, (0, 0)), (1, 8, (0, 0))], objects, used={5}, votes=votes)
        self.assertEqual(got, {3: 16})           # nearest free object wearing the picture; 5 is taken, 8 unknown
        objects[0] = (4, 20, -2, 1, 0)           # one in the room's own layout (always on the field) comes first
        self.assertEqual(RA.match([(3, 7, (34, 19))], objects, used=set(), votes=votes), {3: 4})

    def test_characters(self):
        # the main characters' NPC sprites are the PR's character puppets -1..-5 (Bartz, Lenna, Galuf, Faris, Krile)
        import ff5_events as EV
        self.assertEqual(sorted(EV.CHARACTER_SPRITES.values()), [1, 2, 3, 4, 5])
        path = EV.F5.vanilla_rom_path()
        if os.path.exists(path):
            with open(path, "rb") as f:
                rom = EV.Rom(f.read())
            self.assertEqual(rom.npc_sprites()[122][4], 0x4E)   # map 122's Lenna (the in-game ff5-vm-char case)


class HostCommandsTest(unittest.TestCase):
    """Shops (A1 -> the kit's KIT:shop with the PR product group) and vehicles (D2 / C2 -> SetVehicle / LoseVehicle)
    as the package's PR ops."""

    def test_shop(self):
        import ff5_events as EV
        import port_ff5
        self.assertIn("shop", EV.PR_OP_PRIMS)
        op = port_ff5.script_op("SysCall", s=["KIT:shop 5"])
        self.assertEqual(op["operands"]["sValues"][:2], ["KIT:shop 5", ""])
        self.assertEqual(len(op["operands"]["iValues"]), 8)

    def test_vehicles(self):
        import ff5_events as EV
        import port_ff5
        mn = port_ff5.script_op
        self.assertEqual(EV.vehicle_ops(0xC2, bytes([3]), mn), [mn("LoseVehicle", i=[4])])   # hiryuu: Wind Drake
        self.assertEqual(len(EV.vehicle_ops(0xC2, bytes([5]), mn)), len(EV.VEHICLE_ROWS[5]))
        self.assertIsNone(EV.vehicle_ops(0xC2, bytes([9]), mn))
        self.assertEqual(EV.vehicle_ops(0xA1, bytes([1]), mn), None)
        if os.path.exists(EV.F5.vanilla_rom_path()):
            # world 0 is the PR's map 1 (offset 0): the ship, then the airship slot drawn as the ship (graphic 21)
            # (the vehicle's other rows leave the map first: the SNES has one of each)
            got = EV.vehicle_ops(0xD2, bytes([0x00, 0x54, 0x4F, 0xB5]), mn)
            self.assertEqual(got[-1]["operands"]["iValues"][:5], [2, 1, 84, 79, 0])
            self.assertEqual({o["mnemonic"] for o in got[:-1]}, {"LoseVehicle"})
            got = EV.vehicle_ops(0xD2, bytes([0x02, 0x57, 0x69, 0xD5]), mn)
            self.assertEqual(got[-1]["operands"]["iValues"][:5], [17, 19, 87, 105, 0])
            self.assertIsNone(EV.vehicle_ops(0xD2, bytes([0x40, 1, 1, 0xB5]), mn))   # not a world map


    def test_teleport(self):
        """Teleport's return spot: the bit of a map command that says to note it, and the world map's arrival points."""
        import types
        import ff5_events as EV
        import snes_event_common as SEC
        for op in ("E0", "E1", "E3"):
            arg = next(a for a in EV.dialect()["ops"][op]["args"] if a[0] == "parent")
            self.assertEqual(arg[1:], ["b", {"at": 2, "mask": 0x40, "shift": 6}])
        fe = types.SimpleNamespace(g=EV, points=lambda name: [(1, 12, 7), (0, 3, 3)])
        maps = {"0": {"rooms": [{"id": 1, "name": "Map_10010", "dx": 2, "dy": 1}, {"id": 9, "name": "Map_x", "dx": 0, "dy": 0}]},
                "40": {"rooms": [{"id": 2, "name": "Map_20010", "dx": 0, "dy": 0}]}}
        added = {"1": [{"point": 50, "x": 22, "y": 31, "snes_map": 0}, {"point": 51, "x": 5, "y": 5, "snes_map": 40}]}
        self.assertEqual(SEC.FrontEnd.world_arrivals(fe, maps, added), {"0": [[10, 6, 1, 1], [20, 30, 1, 50]]})

    def test_party_and_sound(self):
        """B7 (a character joins or leaves) -> the PR's named party SysCalls; D0 (the sound driver's interrupts) ->
        per-track volume in the event host, and PR StopBGM / StopSE commands."""
        import ff5_events as EV
        import port_ff5
        mn = port_ff5.script_op
        self.assertEqual(EV.party_ops(bytes([0x0B]), mn)[0]["operands"]["sValues"][0], "パーティ加入：ファリス")
        self.assertEqual(EV.party_ops(bytes([0x80]), mn)[0]["operands"]["sValues"][0], "パーティ離脱：バッツ")
        # Krile stands in Galuf's place: she takes it
        self.assertEqual([o["operands"]["sValues"][0] for o in EV.party_ops(bytes([0x0C]), mn)],
                         ["パーティ離脱：ガラフ", "パーティ加入：クルル"])
        self.assertIsNone(EV.party_ops(bytes([0x07]), mn))
        self.assertEqual(EV.dialect()["ops"]["D0"]["prim"], "sound_driver")
        self.assertEqual(EV.spc_ops(bytes([0x81, 0x80]), mn), {"ops": [], "bgm_fade": [0.0, 2.1298]})
        self.assertEqual(EV.spc_ops(bytes([0x80, 0x1F]), mn), {"ops": [], "bgm_fade": [1.0, 0.2662], "se_fade": [1.0, 0.2662]})
        self.assertEqual(EV.spc_ops(bytes([0x82, 0x80]), mn), {"ops": [], "se_fade": [0.0, 2.1298]})
        both, song, se = (EV.spc_ops(bytes([c, 0]), mn) for c in (0xF0, 0xF1, 0xF2))
        self.assertEqual([[o["mnemonic"] for o in x["ops"]] for x in (both, song, se)], [["StopBGM"], ["StopBGM"], []])
        self.assertEqual([x.get("se_fade") for x in (both, song, se)], [[0.0, 0.0], None, [0.0, 0.0]])
        self.assertIsNone(EV.spc_ops(bytes([0x86, 0x10]), mn))
        # the driver's own sounds (D0 1A): a PR SE when the song map has one
        self.assertEqual(EV.spc_ops(bytes([0x1A, 0]), mn, {0x11A: 157})["ops"][0]["operands"]["iValues"][:2], [157, 1])
        self.assertIsNone(EV.spc_ops(bytes([0x50, 0]), mn, {0x11A: 157}))


class SongMapTest(unittest.TestCase):
    """SNES songs and sounds on the PR's own ids (tools/snes_song_map.py, FF V's front end tools/ff5_song_map.py)."""

    def test_vote(self):
        import snes_song_map as SM
        pairs = [([1, 2], [10, 20]), ([1], [10]), ([3], [30, 31])]
        got = SM.vote(pairs)
        self.assertEqual(got[1][0], 10)
        self.assertEqual(got[2][0], 20)
        self.assertNotIn(3, got)                                    # a split vote decides nothing
        self.assertNotIn(2, SM.vote(pairs, min_votes=3))            # nor one scene alone, when more are asked for

    def test_picks(self):
        import snes_song_map as SM
        doc = SM.build([(5, 10)] * 3 + [(6, 11)] * 3, [({"songs": [], "sounds": [2]}, {"songs": [], "sounds": [9]})],
                       {"songs": {5: 12, 6: 11, 7: 0}, "sounds": {}})
        self.assertEqual(doc["songs"], {"5": [12, "picked", 10, 6, 6], "6": [11, "picked"], "7": [0, "picked"]})
        self.assertEqual(doc["sounds"]["2"][0], 9)                  # no pick: the scene's vote

    @unittest.skipUnless(os.path.exists(os.path.join(HERE, "..", "data", "ff5_song_map.json")), "needs data/ff5_song_map.json")
    def test_ff5(self):
        import ff5_song_map as SM
        songs, sounds = SM.load()
        self.assertGreaterEqual(len(songs), 68)
        self.assertEqual(songs[0x04], 9)            # Pirates Ahoy: the PR's track of the same name
        self.assertEqual(songs[0x1A], 30)           # Mambo de Chocobo
        self.assertEqual(songs[0x05], 10)           # Tenderness in the Air: the towns' song (map votes): Town Theme
        self.assertEqual(songs[0x0D], 4)            # Lenna's Theme: the PR's "Reina's Theme" (scene votes)
        self.assertEqual((songs[0x10], songs[0x30]), (24, 28))      # what the scenes play, whatever fans call them
        self.assertEqual(songs[0x11], SM.SILENCE)
        self.assertTrue(all(songs[k] == SM.SILENCE for k in SM.AMBIENCE))       # no music under a place's own sound
        for picked, got in ((SM.SONGS, songs), (SM.SOUNDS, sounds)):
            self.assertEqual({k: got.get(k) for k in picked}, picked)   # the data file is the tool's current output


class NamesTest(unittest.TestCase):
    def test_abbreviations(self):
        import port_ff5 as P
        self.assertTrue(P.abbreviates("StmcAcid", "Stomach Acid"))
        self.assertTrue(P.abbreviates("EShock", "Electric Shock"))
        self.assertTrue(P.abbreviates("Fire1", "Fire"))
        self.assertFalse(P.abbreviates("Fight", "Explosion"))
        self.assertEqual(P.expand_words("Zomb Killer KSword"), "Undead Killer Knight Sword")

    def test_icon_kept(self):
        import snes_port as S
        self.assertEqual(S.with_icon("<IC_NIF>Knife", "Cura Knife"), "<IC_NIF>Cura Knife")
        self.assertEqual(S.with_icon("Potion", "Elixir"), "Elixir")
        self.assertEqual(S.pr_plain("<IC_NIF>Knife"), "Knife")
        self.assertEqual(S.a_an("axe"), "an axe")


class CombatRulesTest(unittest.TestCase):
    def test_choice_checked(self):
        import snes_port
        with self.assertRaises(ValueError):
            snes_port.SnesPort("X", "ff5", combat="gba")


if __name__ == "__main__":
    unittest.main()
