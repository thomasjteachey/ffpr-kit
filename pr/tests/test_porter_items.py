"""The porter's equipment and natural-magic decoding: weapon Evade/MBlock (port_effects), worn statuses
(port_resist), natural-magic learners behind a JSR or a JSL at C0/A182 (port_spells). Offline, seconds:
synthetic bytes first; the checks against the game's data skip without it (the US ROM in rom/vanilla,
the PR's tables in vanilla/, a mod / a mod test ROMs).

    .venv/Scripts/python -m unittest tests.test_porter_items -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import ff6snes as S  # noqa: E402
import idmap as M  # noqa: E402
import port_effects as E  # noqa: E402
import port_resist as R  # noqa: E402
import port_spells as PS  # noqa: E402
import prdata as P  # noqa: E402

PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
WC_ROMS = {os.path.join(HERE, "..", "build", "snes-test", "gaadl68ix7j4.sfc"): (2, 5),
           os.path.join(HERE, "..", "build", "snes-test", "WC xbcuil6p80kr.sfc"): (11, 1)}
BC_DIR = os.path.join(PROJECT, "build", "beyond-chaos")
HAVE_TABLES = os.path.exists(os.path.join(P.MASTER, "weapon.csv"))


def item(**bytes_):
    """A 30-byte SNES item record, zero but for the given bytes (b8=..., b25=...)."""
    raw = bytearray(30)
    for k, v in bytes_.items():
        raw[int(k[1:])] = v
    return bytes(raw)


class FakeRom:
    def __init__(self, size=0x400000):
        self.data = bytearray(size)

    def put(self, off, hexbytes):
        b = bytes.fromhex(hexbytes)
        self.data[off:off + len(b)] = b


class EvadeMBlock(unittest.TestCase):
    """Weapon byte 26: both nibbles are ff6snes.EVADE_STEPS (bug: Evade was nibble * 10, -10% became +60)."""

    def test_evade_steps(self):
        self.assertEqual([E.evade_step(n) for n in range(16)],
                         [0, 10, 20, 30, 40, 50, -10, -20, -30, -40, -50, 0, 0, 0, 0, 0])
        for n in range(16):   # the same value port.py writes from ff6snes.Item
            self.assertEqual(E.evade_step(n), S.Item(0, "", item(b26=n)).evade)

    def test_mblock_functions(self):
        # +10/20/30/50: the PR's equip abilities (as vanilla's weapons); +40 and the negatives: function 67
        self.assertIsNone(E.weapon_mblock(0))
        self.assertEqual([E.weapon_mblock(n) for n in (1, 2, 3, 5)],
                         [(62, 256, 0, 0), (62, 257, 0, 0), (62, 258, 0, 0), (62, 259, 0, 0)])
        self.assertEqual(E.weapon_mblock(4), (67, 40, 0, 0))
        self.assertEqual([E.weapon_mblock(n) for n in range(6, 11)], [(67, v, 0, 0) for v in (-10, -20, -30, -40, -50)])
        self.assertEqual([E.weapon_mblock(n) for n in range(11, 16)], [None] * 5)

    @unittest.skipUnless(HAVE_TABLES, "no PR tables")
    def test_function_67_is_what_the_mblock_abilities_run(self):
        # vanilla's MBlock +10/20/30/50 abilities (256-259) run function group 103-106 = (67, value, 0, 0)
        ab, fg = P.Table("ability"), P.Table("function_group")
        for nibble in (1, 2, 3, 5):
            f, ability = E.WEAPON_MBLOCK[nibble][0], E.WEAPON_MBLOCK[nibble][1]
            self.assertEqual(f, 62)
            g = fg[int(ab[ability]["menu_function_group_id"])]
            self.assertEqual((int(g["function1_id"]), int(g["function1_value1"]), g["function1_value2"],
                              g["function1_value3"], g["function2_id"]),
                             (E.MBLOCK_FUNC, E.evade_step(nibble), "0", "0", "0"))

    @unittest.skipUnless(os.path.exists(P.VANILLA_ROM) and HAVE_TABLES, "no US ROM / PR tables")
    def test_weapon_target(self):
        van = S.Rom(P.VANILLA_ROM)
        ep = E.EffectPorter(van, van, {}, lambda m: None)
        raw = next(it.raw for it in S.items(van) if it.type == "weapon" and it.raw[26] == 0 and M.item(it.id))
        for b26, evade, func in ((0x66, "-10", (67, -10, 0, 0)), (0x4A, "-50", (67, 40, 0, 0)),
                                 (0x51, "10", (62, 259, 0, 0)), (0xA0, "0", (67, -50, 0, 0))):
            t = ep.weapon_target(raw[:26] + bytes([b26]) + raw[27:], E.VANILLA_SPECIALS)
            self.assertEqual(t["evasion_rate"], evade)
            self.assertIn(func, t["wear_function_group_id"])
        # vanilla's own weapons: the Evade the rules give is the one port.py gives
        for it in S.items(van):
            if it.type == "weapon":
                self.assertEqual(ep.weapon_target(it.raw, E.VANILLA_SPECIALS)["evasion_rate"], str(it.evade))


class WornStatuses(unittest.TestCase):
    """Bytes 8 and 25: statuses equipment puts on its wearer (bug: byte 25 and weapons were never read,
    byte 8's Slow was missing)."""

    def test_byte_8(self):
        self.assertEqual(R.worn(item(b8=0x6A)), {(20, "1"), (21, "1"), (22, "1"), (23, "1")})   # Marvel Shoes
        self.assertEqual(R.worn(item(b8=0x04)), {(25, "1")})                                    # Slow
        self.assertEqual(R.worn(item(b8=0x10)), set())                                          # Stop: counted
        self.assertEqual(R.unported_worn(item(b8=0x14)), [(8, 4)])

    def test_byte_25(self):
        self.assertEqual(R.worn(item(b25=0x79)), {(14, "1"), (6, "1"), (18, "1"), (12, "1"), (16, "1")})
        self.assertEqual(R.worn(item(b25=0x04)), {(19, "1")})
        self.assertEqual(R.unported_worn(item(b25=0x82)), [(25, 1), (25, 7)])
        self.assertEqual(R.worn(item(b8=0x08, b25=0x10)), {(21, "1"), (18, "1")})

    @unittest.skipUnless(os.path.exists(P.VANILLA_ROM) and HAVE_TABLES, "no US ROM / PR tables")
    def test_learned_from_vanilla(self):
        # every vanilla item's worn statuses are in its PR wear group (the Cursed Ring's Condemned is
        # the PR's own Doom 75: R.ResistPorter.wear keeps it with that item)
        cg = P.Table("condition_group")
        groups = {}
        for r in cg:
            groups.setdefault(int(r["group_id"]), set()).add((int(r["condition_id"]), r["type_id"]))
        seen = 0
        for it in S.items(S.Rom(P.VANILLA_ROM)):
            m = M.item(it.id)
            if not m or m[0] == "item" or not (it.raw[8] or it.raw[25]):
                continue
            have = groups.get(int(P.Table(m[0])[m[1]]["wear_condition_group_id"]), set())
            want = R.worn(it.raw)
            if it.name.strip() == "Cursed Ring":
                self.assertEqual((want, have), ({(14, "1")}, {(75, "1")}))
                continue
            self.assertLessEqual(want, have, it.name)
            self.assertEqual(R.unported_worn(it.raw), [], it.name)
            seen += 1
        self.assertEqual(seen, 11)   # Cursed Shield, Force Shield, Thornlet, Mirage Vest, the rings, shoes...


class NaturalLearners(unittest.TestCase):
    """C0/A182: vanilla's compares, a mod's JSR, a JSL (bug: a JSL fell back to vanilla's learners)."""

    learners = staticmethod(PS.LearningPorter.natural_learners)

    def test_vanilla_compares(self):
        rom = FakeRom()
        rom.put(0xA182, "C9 00 F0 10 C9 06 F0 2E")
        self.assertEqual(self.learners(rom), {"terra": 0, "celes": 6})

    def test_jsr(self):
        rom = FakeRom()
        rom.put(0xA182, "20 65 9F EA")
        rom.put(0x9F65, "C9 02 D0 05 48 20 96 A1 68 C9 05 D0 05 48 20 B8 A1 68 60")
        self.assertEqual(self.learners(rom), {"terra": 2, "celes": 5})

    def test_jsl_compares(self):
        # a routine elsewhere calling the learners with JSLs; Celes's left as vanilla's compare after it
        rom = FakeRom()
        rom.put(0xA182, "22 00 10 F1 C9 06 F0 2E 4C DA A1")
        rom.put(0x311000, "C9 04 D0 06 48 22 96 A1 C0 68 6B")
        self.assertEqual(self.learners(rom), {"terra": 4, "celes": 6})

    def table_rom(self, chars=12, celes_branch=False):
        rom = FakeRom()
        rom.put(0xA182, "22 00 0C F0" + (" C9 06 F0 2E" if celes_branch else " EA EA EA EA") + " 4C DA A1")
        # CMP #chars; BCS (to an RTL); ...; JSR $0C40; RTL -- and at $0C40: LDY #$0010, LDA $F00D01,X (level),
        # LDA $F00D00,X (spell)
        rom.put(0x300C00, f"C9 {chars:02X} B0 FB 48 DA 5A C2 20 A9 00 00 E2 20 20 40 0C 7A FA 68 6B")
        rom.put(0x300C40, "A0 10 00 A5 08 BF 01 0D F0 C5 0B B0 08 BF 00 0D F0 A8 E8 E8 88 D0 F0 60")
        rom.data[0x300D00:0x300D00 + 32 * chars] = b"\xFF" * (32 * chars)
        rom.put(0x300D00 + 32 * 3, "05 02 0A 09 05 0C")             # character 3: spells 5 (lv 2), 10 (lv 9)
        return rom

    def test_jsl_table(self):
        log = []
        out = self.learners(self.table_rom(), log.append)
        self.assertEqual(out, {"terra": None, "celes": None, "table": {3: [(5, 2), (10, 9)]}})
        self.assertIn("a table per character", log[0])
        out = self.learners(self.table_rom(celes_branch=True))
        self.assertEqual((out["terra"], out["celes"]), (None, 6))

    def test_jsl_table_must_be_magic(self):
        rom = self.table_rom()
        rom.put(0x300D00, "80 05")                                     # spell 0x80: not natural magic
        log = []
        self.assertEqual(self.learners(rom, log.append), {"terra": 0, "celes": 6})
        self.assertIn("can't read", log[0])

    def test_jsl_unknown(self):
        rom = FakeRom()
        rom.put(0xA182, "22 00 20 F2")
        rom.put(0x322000, "A9 01 8D 00 20 6B")
        log = []
        self.assertEqual(self.learners(rom, log.append), {"terra": 0, "celes": 6})
        self.assertIn("vanilla's learners kept", log[0])

    @unittest.skipUnless(os.path.exists(P.VANILLA_ROM), "no US ROM")
    def test_real_roms(self):
        self.assertEqual(self.learners(S.Rom(P.VANILLA_ROM)), {"terra": 0, "celes": 6})
        for path, (terra, celes) in WC_ROMS.items():
            if os.path.exists(path):
                self.assertEqual(self.learners(S.Rom(path)), {"terra": terra, "celes": celes})
        bc = sorted(os.path.join(BC_DIR, f) for f in os.listdir(BC_DIR) if f.endswith(".sfc")) if os.path.isdir(BC_DIR) else []
        for path in bc:
            d = S.rom_bytes(path)
            if bytes(d[0xA182:0xA186]) != bytes([0x22, 0x00, 0x0C, 0xF0]):
                continue
            out = self.learners(S.Rom(path))
            # the table a mod's natural-magic reader reads (F0/0C6C, 12 x 16 pairs)
            want = {c: PS.natural_pairs(d[0x300C6C + 32 * c:0x300C6C + 32 * c + 32]) for c in range(12)}
            self.assertEqual(out["table"], {c: p for c, p in want.items() if p})


class GroupIds(unittest.TestCase):
    """SpellPorter's new function/condition groups never reuse an id another porter added to the shared table
    since it started (e.g. four armors' wear effects were overwritten by the MP heal's and the Jackpot's)."""

    class Rows:
        def __init__(self, rows):
            self.rows = rows

        def __iter__(self):
            return iter(self.rows.values())

        def __getitem__(self, row_id):
            return self.rows[row_id]

    def porter(self, fg_rows, cg_rows):
        from collections import defaultdict
        sp = PS.SpellPorter.__new__(PS.SpellPorter)          # no ROM: only the allocators' state
        sp.fg, sp.cg = self.Rows(dict(fg_rows)), self.Rows(dict(cg_rows))
        sp.next_fg = max(sp.fg.rows) + 1
        sp.next_group = max(int(r["group_id"]) for r in sp.cg) + 1
        sp.next_cg_row = max(sp.cg.rows) + 1
        sp.fg_cache, sp.changed = {}, defaultdict(set)
        return sp

    def test_function_group_after_another_porters_rows(self):
        sp = self.porter({10: {"id": "10"}}, {5: {"id": "5", "group_id": "3"}})
        self.assertEqual(sp.function_group([[1, 2, 3, 0]]), 11)              # no clash: as before
        sp.fg.rows[12] = {"id": "12", "mine": "port_effects"}                 # another porter's row
        sp.fg.rows[13] = {"id": "13", "mine": "port_effects"}
        gid = sp.function_group([[12, 428, 0, 0]])
        self.assertEqual(gid, 14)
        self.assertEqual(sp.fg.rows[12]["mine"], "port_effects")

    def test_ai_classification_follows_final_functions_within_a_command(self):
        sp = self.porter({10: {"id": "10"}}, {5: {"id": "5", "group_id": "3"}})
        mp = sp.function_group([[1, 1, 3, 0]])
        both = sp.function_group([[1, 1, 2, 0], [1, 1, 3, 0]])
        hit = sp.function_group([[2, 0, 0, 0]])
        spell = sp.function_group([[3, 1, 0, 0], [9, 6, 0, 0]])
        mixed = sp.function_group([[1, 1, 3, 0], [3, 1, 0, 0]])
        rows = {
            i: {"id": str(i), "type_id": "602" if i != 6 else "2", "battle_function_group_id": str(group)}
            for i, group in enumerate((mp, both, hit, spell, mixed, hit, mp), start=1)
        }
        chanting = [{"ability_type_id": "602", "for_ai_type_id": "1"},
                    {"ability_type_id": "2", "for_ai_type_id": "2"}]
        self.assertEqual(PS.battle_ai_types(rows, sp.fg, chanting, range(1, 7)),
                         {1: 4, 2: 4, 4: 2, 6: 1})

    def test_damage_replaces_a_status_only_template(self):
        from dataclasses import replace
        from types import SimpleNamespace
        sp = self.porter({10: {"id": "10"}}, {5: {"id": "5", "group_id": "3"}})
        sp.profile = SimpleNamespace(fixed_spell_heals={})
        status_group = sp.function_group([[9, 11, 0, 0]])
        stone = S.Spell(id=1, name="Stone", targets=0, elements=0, flags1=0, flags2=0,
                        flags3=0, mp=0, power=0, flags4=0, accuracy=0,
                        effect=PS.NO_EFFECT, status=(64, 0, 0, 0))
        template = {"battle_function_group_id": str(status_group), "standard_value": "99"}
        self.assertEqual(sp.battle_fields(stone, template, stone), (status_group, "99"))

        wind = replace(stone, power=40, status=(0, 0, 0, 0))
        group, power = sp.battle_fields(stone, template, wind)
        self.assertEqual(PS.fsig(sp.fg, group), [list(PS.MAGIC_DAMAGE_FUNC)])
        self.assertEqual(power, "40")

        strike = replace(stone, power=50, flags1=1, status=(0, 0, 64, 0))
        group, power = sp.battle_fields(stone, template, strike)
        self.assertEqual(PS.fsig(sp.fg, group), [list(PS.PHYSICAL_DAMAGE_FUNC), [9, 23, 0, 0]])
        self.assertEqual(power, "50")

    def test_condition_group_after_another_porters_rows(self):
        sp = self.porter({10: {"id": "10"}}, {5: {"id": "5", "group_id": "3"}})
        self.assertEqual(sp.new_condition_group([14]), 4)                     # no clash: as before (group 4, row 6)
        sp.cg.rows[7] = {"id": "7", "group_id": "9", "condition_id": "1"}     # another porter's group 9, row 7
        gid = sp.new_condition_group([12, 18])
        self.assertEqual(gid, 10)
        self.assertEqual(sorted(sp.cg.rows), [5, 6, 7, 8, 9])
        self.assertEqual(sp.cg.rows[7]["group_id"], "9")

    def test_zero_mp_ability_keeps_non_mute_casting_restrictions(self):
        import groups as G
        table = self.Rows({
            1: {"id": "1", "group_id": "400", "condition_id": "6", "type_id": "1", "invocation_rate": "0"},
            2: {"id": "2", "group_id": "400", "condition_id": "13", "type_id": "1", "invocation_rate": "15"},
            3: {"id": "3", "group_id": "401", "condition_id": "6", "type_id": "1", "invocation_rate": "0"},
        })
        table.columns = list(table.rows[1])
        groups = G.GroupTable("condition_group", "condition_id", ("type_id", "invocation_rate"), table)

        non_mute = PS.snes_casting_condition_group("400", 0, groups)
        self.assertEqual(groups.members(int(non_mute)), {(13, "1", "15")})
        self.assertEqual(PS.snes_casting_condition_group("400", 0, groups), non_mute)
        self.assertEqual(PS.snes_casting_condition_group("401", 0, groups), "0")
        self.assertEqual(PS.snes_casting_condition_group("400", 1, groups), "400")
        self.assertIn((6, "1", "0"), groups.members(400))
        self.assertEqual(len(groups.new_rows), 1)

    def test_group_table_after_another_writers_rows(self):
        import groups as G
        t = self.Rows({1: {"id": "1", "group_id": "1", "condition_id": "3", "type_id": "1"}})
        t.columns = ["id", "group_id", "condition_id", "type_id"]
        gt = G.GroupTable("condition_group", "condition_id", ["type_id"], t)
        self.assertEqual(gt.find_or_create({(5, "1")}), 2)                     # no clash: as before (row 2)
        t.rows[3] = {"id": "3", "group_id": "7", "condition_id": "9", "type_id": "1"}   # another writer's group 7
        self.assertEqual(gt.find_or_create({(6, "1")}), 8)
        self.assertEqual(sorted(t.rows), [1, 2, 3, 4])
        self.assertEqual(t.rows[3]["group_id"], "7")


class VeldtFlags(unittest.TestCase):
    """port_veldt.cap_formations: a mod's Veldt keeps every flag_index under the PR's 400 open flags (an index past
    them throws in the battle that opens it: a mod's Vargas at 434, 2026-11-21)."""

    def test_under_the_limit_unchanged(self):
        import port_veldt as V
        self.assertEqual(V.cap_formations([5, 600, 7], [5]), ([5, 600, 7], []))
        self.assertEqual(V.FLAG_SLOTS, 400)

    def test_every_formation(self):
        import port_veldt as V
        kept, dropped = V.cap_formations(list(range(512)), list(range(371)))   # a mod's all formations
        self.assertEqual(kept, list(range(400)))
        self.assertEqual(dropped, list(range(400, 512)))

    def test_vanillas_veldt_kept_first(self):
        import port_veldt as V
        kept, dropped = V.cap_formations(list(range(10)), [9, 8], limit=3)
        self.assertEqual(kept, [0, 8, 9])                                     # vanilla's 8, 9, then the lowest ID
        self.assertEqual(dropped, [1, 2, 3, 4, 5, 6, 7])

    def test_rage_formations_first(self):
        import port_veldt as V
        # veldt_rage_first: formations teaching a Rage (a monster below 256) before the rest,
        # vanilla's first among each
        kept, dropped = V.cap_formations(list(range(10)), [9, 1], limit=4, rages=[5, 6, 7, 9])
        self.assertEqual(kept, [5, 6, 7, 9])
        self.assertEqual(dropped, [0, 1, 2, 3, 4, 8])
        kept, _ = V.cap_formations(list(range(10)), [9, 1], limit=5, rages=[5, 6, 7, 9])
        self.assertEqual(kept, [1, 5, 6, 7, 9])                               # then vanilla's 1 among the others

    def test_required_formations_make_the_cut(self):
        import port_veldt as V
        kept, dropped = V.cap_formations(list(range(10)), [1, 9], limit=4, rages=[5, 6, 7, 9], required=[8])
        self.assertEqual(kept, [5, 6, 8, 9])
        self.assertEqual(dropped, [0, 1, 2, 3, 4, 7])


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
        self.P.SNES_BYTES, self.P.SNES_AI = on, ai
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
        data[0x0F0000 + 32 * statue + 31] = 0x23        # x2.5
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
        self.assertEqual((ab[owner[statue]]["process_prog"], ab[owner[statue]]["data_a"]), ("multiply", "250"))
        self.assertEqual(funcs(plain), {(9, 31, 0, 0)})


if __name__ == "__main__":
    unittest.main()
