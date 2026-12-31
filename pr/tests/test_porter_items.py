"""The porter's equipment and natural-magic decoding: weapon Evade/MBlock (port_effects), worn statuses
(port_resist), natural-magic learners behind a JSR or a JSL at C0/A182 (port_spells). Offline, seconds:
synthetic bytes first; the checks against the game's data skip without it (the US ROM in rom/vanilla,
the PR's tables in vanilla/, a mod / a mod test ROMs).

    .venv/Scripts/python -m unittest tests.test_porter_items -v
"""
import glob
import os
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import ff6snes as S  # noqa: E402
import idmap as M  # noqa: E402
import port  # noqa: E402
import port_effects as E  # noqa: E402
import port_resist as R  # noqa: E402
import port_spells as PS  # noqa: E402
import prdata as P  # noqa: E402

PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
# two seeds' ROMs that swap the natural-magic learners, on the development PC
SEED_ROMS = {"gaadl68ix7j4": (2, 5), "xbcuil6p80kr": (11, 1)}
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


@unittest.skipUnless(os.path.exists(P.VANILLA_ROM) and HAVE_TABLES, "no US ROM / PR tables")
class GearParry(unittest.TestCase):
    """The PR's own parry (condition 64) on four weapons: the SNES has no such roll, so no port keeps it, and nothing
    else about the weapons changes (bug: Celes's Falchion canceled a quarter of Locke's Healing Shiv heals)."""

    def test_only_these_weapons_have_it(self):
        self.assertEqual(P.Table("condition")[E.GEAR_PARRY]["condition_type"], "629")
        groups = {r["group_id"] for r in P.Table("condition_group") if r["condition_id"] == str(E.GEAR_PARRY)}
        have = {(t, i) for t in ("weapon", "armor") for i, r in P.Table(t).rows.items() if r["wear_condition_group_id"] in groups}
        self.assertEqual(have, {("weapon", i) for i in (4, 9, 23, 49)})

    def test_the_port_drops_it(self):
        van, tables = S.Rom(P.VANILLA_ROM), {n: P.Table(n) for n in ("weapon", "armor")}
        ep = E.EffectPorter(van, van, tables, lambda m: None)
        ep.port()
        for t in ("weapon", "armor"):
            for i, r in P.Table(t).rows.items():
                want = dict(r, wear_condition_group_id="0") if t == "weapon" and i in (4, 9, 23, 49) else r
                self.assertEqual(tables[t].rows[i], want, (t, i))

    def test_worn_statuses_do_not_bring_it_back(self):
        # a mod's Falchion that also wears Regen (byte 8 bit 1): that status alone
        van, tables = S.Rom(P.VANILLA_ROM), {n: P.Table(n) for n in ("weapon", "armor")}
        rp = R.ResistPorter(van, van, tables, lambda m: None)
        iv = next(it for it in S.items(van) if M.item(it.id) == ("weapon", 23))
        ib = S.Item(iv.id, iv.name, iv.raw[:8] + bytes([2]) + iv.raw[9:])
        self.assertTrue(rp.wear("weapon", 23, iv, ib))
        self.assertEqual(rp.cg.members(int(tables["weapon"][23]["wear_condition_group_id"])), R.worn(ib.raw))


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

    def test_command_for_a_natural_caster(self):
        # Magic (7) goes before Items (3); not twice, not for who has no Magic on the SNES, not over a full list
        rows = {M.character(who): {"id": str(M.character(who)), **{f"command_id{k}": str(c) for k, c in enumerate(cmds, 1)}}
                for who, cmds in {1: [1, 5, 3, 0, 0, 0], 2: [1, 7, 3, 0, 0, 0], 3: [1, 3, 0, 0, 0, 0],
                                  4: [1, 5, 8, 9, 10, 3], 5: [1, 5, 3, 0, 0, 0]}.items()}
        snes = [types.SimpleNamespace(id=who, commands=[0, 5, 2, 1]) for who in (1, 2, 4, 5)]
        snes.append(types.SimpleNamespace(id=3, commands=[0, 255, 255, 1]))
        with mock.patch.object(port.S, "characters", return_value=snes):
            changed = port.natural_commands(None, {"character_status": types.SimpleNamespace(rows=rows)}, {1, 2, 3, 4})
        got = {who: [int(rows[M.character(who)][f"command_id{k}"]) for k in range(1, 7)] for who in range(1, 6)}
        self.assertEqual(got, {1: [1, 5, 7, 3, 0, 0], 2: [1, 7, 3, 0, 0, 0], 3: [1, 3, 0, 0, 0, 0],
                               4: [1, 5, 8, 9, 10, 3], 5: [1, 5, 3, 0, 0, 0]})
        self.assertTrue(changed)

    @unittest.skipUnless(os.path.exists(P.VANILLA_ROM), "no US ROM")
    def test_real_roms(self):
        self.assertEqual(self.learners(S.Rom(P.VANILLA_ROM)), {"terra": 0, "celes": 6})
        for seed, (terra, celes) in SEED_ROMS.items():
            for path in glob.glob(os.path.join(HERE, "..", "build", "snes-test", f"*{seed}.sfc")):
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

    def test_damage_beside_a_status_effect(self):
        # vanilla's Overcast and Evil Toot only set statuses; a mod gave them power and kept the effect (2026-12-27)
        from dataclasses import replace
        from types import SimpleNamespace
        import port_misses
        sp = self.porter({10: {"id": "10"}}, {5: {"id": "5", "group_id": "3"}})
        sp.profile, sp.rom_bits, sp.mod = SimpleNamespace(fixed_spell_heals={}), set(), None
        group = sp.function_group([[10, 82, 0, 0]])
        toot = S.Spell(id=211, name="Evil Toot", targets=0, elements=0, flags1=0, flags2=0, flags3=0, mp=0, power=0, flags4=0,
                       accuracy=0, effect=0x3B, status=(64, 0, 0, 0))
        template = {"battle_function_group_id": str(group), "standard_value": "0", "process_prog": "None"}
        note = replace(toot, power=60)
        got, power = sp.battle_fields(toot, template, note)
        self.assertEqual((PS.fsig(sp.fg, got)[0], power), (list(PS.MAGIC_DAMAGE_FUNC), "60"))

        # an effect whose routine nobody described: no guess, a miss the port's gate reports
        port_misses.REC.reset()
        label, S.spell_label = S.spell_label, lambda rom, i, name=None: name
        PS.effect_rules.clear()
        try:
            odd = replace(toot, power=60, effect=0x5D)
            got, power = sp.battle_fields(toot, template, odd)
            done = dict(template, battle_function_group_id=str(got), standard_value=power)
            sp.powerless(toot, odd, done)
            self.assertTrue(any("power 60 with effect $5D" in what for _, what in port_misses.REC.unknown), port_misses.REC.unknown)

            # not when the row gets a program later (Bedevil), or the plugin its amount (Mindblow)
            port_misses.REC.reset()
            sp.powerless(toot, odd, dict(done, process_prog="DRAGON"))
            PS.SpellPorter.rule(odd, amount={"fixed": 500})
            sp.powerless(toot, odd, done)
            self.assertFalse(port_misses.REC.unknown)
        finally:
            S.spell_label = label
            PS.effect_rules.clear()
            port_misses.REC.reset()

    def test_a_power_the_remaster_changed(self):
        # the dog's attacks: SNES 55 and 66, the remaster's rows 35 (function 78) and 46 (function 3); a mod's 60
        from dataclasses import replace
        from types import SimpleNamespace
        sp = self.porter({10: {"id": "10"}}, {5: {"id": "5", "group_id": "3"}})
        sp.profile = SimpleNamespace(fixed_spell_heals={})
        for theirs, sv, func in ((55, "35", [PS.GROUND_DAMAGE, 1, 0, 0]), (66, "46", [3, 1, 0, 0])):
            group = sp.function_group([func])
            bite = S.Spell(id=252, name="Takedown", targets=0, elements=0, flags1=0, flags2=0, flags3=0, mp=0, power=theirs,
                           flags4=0, accuracy=0, effect=0x25, status=(0, 0, 0, 0))
            template = {"battle_function_group_id": str(group), "standard_value": sv, "process_prog": "None"}
            self.assertEqual(sp.battle_fields(bite, template, bite), (group, sv))      # the mod left it: the remaster's
            got, power = sp.battle_fields(bite, template, replace(bite, power=60))
            self.assertEqual((PS.fsig(sp.fg, got), power), ([list(PS.MAGIC_DAMAGE_FUNC)], "60"))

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

    def cure_row(self, **bytes_):
        """port_item_cures for one item in Gold Needle's slot ($F4, PR item 13): (its row, its functions, the
        conditions it lifts)."""
        sp = self.porter({10: {"id": "10"}}, {5: {"id": "5", "group_id": "3"}})
        row = {"id": "13", "standard_value": "0", "battle_function_group_id": "7", "menu_function_group_id": "7"}
        lifts = S.Item(0xF4, "Cure", item(**{"b0": port.ITEM_BATTLE | port.ITEM_MENU, **bytes_}))
        with mock.patch.object(port.S, "items", return_value={0xF4: lifts}), \
                mock.patch.object(port.P, "Table", return_value=types.SimpleNamespace(rows={})):
            changed = port.port_item_cures(None, {"item": {13: row}}, sp, (0xF4,))
        self.assertEqual(changed, {13})
        self.assertEqual(row["battle_function_group_id"], row["menu_function_group_id"])
        functions = PS.fsig(sp.fg, int(row["battle_function_group_id"]))
        group = next(f[1] for f in functions if f[0] == 12)
        return row, functions, {int(r["condition_id"]) for r in sp.cg if int(r["group_id"]) == group}

    def test_an_item_that_only_lifts_statuses(self):
        row, functions, conditions = self.cure_row(b19=port.ITEM_LIFT, b21=0x04)                  # Poison
        self.assertEqual([f[0] for f in functions], [12])
        self.assertEqual(conditions, {10, 88})                                                    # and its worn twin
        self.assertEqual(row["standard_value"], "0")

    def test_an_item_that_heals_and_lifts_statuses(self):
        heal = port.ITEM_LIFT | port.ITEM_HP
        row, functions, conditions = self.cure_row(b19=heal | port.ITEM_FRACTION, b20=4, b21=0x04, b23=0x04)
        self.assertEqual([list(f)[:3] for f in functions][0], [1, 1, 2])                          # the heal comes first
        self.assertEqual([f[0] for f in functions], [1, 12])
        self.assertEqual(conditions, {10, 88, 25})
        self.assertEqual(row["standard_value"], str(port.STAND_IN_MAX // 4))                      # 4/16 of the stand-in
        self.assertEqual(self.cure_row(b19=heal, b20=50, b21=0x04)[0]["standard_value"], "50")    # a fixed heal: itself
        both = self.cure_row(b19=heal | port.ITEM_MP, b20=50, b21=0x04)[1]
        self.assertEqual([list(f)[:3] for f in both][:2], [[1, 1, 2], [1, 1, 3]])

    def test_an_item_with_other_effects_is_refused(self):
        for bytes_ in ({"b19": port.ITEM_HP, "b20": 4, "b21": 4}, {"b19": port.ITEM_LIFT},
                       {"b19": port.ITEM_LIFT | port.ITEM_FRACTION, "b21": 4},
                       {"b19": port.ITEM_LIFT | 0x02, "b21": 4}, {"b19": port.ITEM_LIFT, "b21": 4, "b27": 1}):
            with self.subTest(bytes_), self.assertRaises(ValueError):
                self.cure_row(**bytes_)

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

    def test_veldt_keeps_every_rage(self):
        """port_veldt.with_every_rage: a Rage whose formations all fall past the limit gets one of them back."""
        import port_veldt as V
        teaches = {0: [10], 1: [10], 2: [11], 3: [12], 4: [12, 13]}
        rages = sorted(teaches)
        self.assertEqual(V.cap_formations(rages, [], 4, rages, [1])[0], [0, 1, 2, 3])     # without 4, the only one with 13
        required = V.with_every_rage(rages, [], rages, [1], teaches.get, limit=4)
        self.assertEqual(required, [1, 4])
        self.assertEqual(V.cap_formations(rages, [], 4, rages, required)[0], [0, 1, 2, 4])
        self.assertEqual(V.with_every_rage(rages, [], rages, [], teaches.get, limit=5), [])


class ItemTables(unittest.TestCase):
    """The effects FF6 keys on ids in its code (port_item_tables)."""

    @staticmethod
    def item(name, kind, row, **raw):
        data = [0] * 30
        for key, value in raw.items():
            data[int(key[1:])] = value
        return types.SimpleNamespace(name=name, raw=data), kind, row

    def test_a_mod_moves_an_effect(self):
        import port_item_tables as T
        # one item of the original game for each effect it looks for
        game = [self.item(f"g{i}", "weapon" if e[0] == "special" else "armor", 100 + i,
                          **({"b27": e[1] << 4} if e[0] == "special" else {f"b{e[1]}": 1 << e[2]}))
                for i, e in enumerate(dict.fromkeys(t[6] for t in T.TABLES if t[6][0] != "any"))]
        mod = [self.item("staff", "weapon", 60, b27=12 << 4), self.item("katana", "weapon", 53, b27=15 << 4, b9=1),
               self.item("ring", "armor", 7, b9=1), self.item("horn", "armor", 8, b12=1 << 7),
               self.item("kunai", "weapon", 39, b12=1 << 4), self.item("dart", "weapon", 109, b12=1 << 0),
               self.item("glove", "armor", 112, b12=1 << 4), self.item("robes", "armor", 9, b11=1 << 5)]
        content = {(k, r): 1000 + r for _, k, r in game + mod}
        out = {(t["member"], t.get("key")): t for t in
               T.tables(game, mod, {"multi_jump": ("bit", 12, 7), "hp_drain_cap": None}, content)}
        names = lambda member, key=None: [i["name"] for i in out[member, key]["mod"]]
        self.assertEqual(["staff"], names("NormalAttackHeal"))
        self.assertEqual(1060, out["NormalAttackHeal", None]["mod"][0]["content_id"])
        self.assertEqual(["ring"], names("PhysicalCorrectionAccessoryIds", 2))    # accessories only: not the katana
        self.assertEqual(["horn"], names("ArmorIdHornOfDragon"))                  # the mod's own bit
        self.assertEqual([], names("bloodSwordId"))
        # a weapon whose own bit lets its holder carry two strikes with both, as the Genji Glove's wearer does; the
        # glove's damage rule stays the accessories' own
        self.assertEqual(["kunai", "glove"], names("IsSecondlyAttack"))
        self.assertEqual(["glove"], names("PhysicalCorrectionAccessoryIds", 1))
        self.assertEqual(["dart"], names("IsDisorderlyShootAttack"))
        self.assertEqual(["dart"], names("ProofOfEveryoneBiographyContentId"))
        self.assertEqual(["kunai", "glove"], names("SettingStrongestEquipContentId"))
        self.assertEqual(["robes"], names("GetMPDiameter.Half"))
        self.assertTrue(all(t["game"] for t in out.values()))
        with self.assertRaises(ValueError):
            T.tables(game, mod, {"no such effect": None}, content)

    def test_no_effect_of_the_item_tables_is_forgotten(self):
        # every place item_tables.py knows is in this list too, but those the mod that uses it has rules of its own for
        import item_tables as I
        import port_item_tables as T
        own = {"better_steal", "better_sketch", "umaro_ring", "umaro_orb"}
        same = {"heavy_gear", "double_exp", "double_gil"}          # no mod of this list has moved them
        here = {(t[1], t[2], t[4]) for t in T.TABLES}
        missing = {effect for effect, (_, places) in I.EFFECTS.items() if any((c, m, k) not in here for c, m, _, k in places)}
        self.assertEqual(own | same, missing)


class ItemIdentity(unittest.TestCase):
    def test_the_baseline_holds_a_mods_slots_past_255(self):
        # a mod's slot 257 on the row of vanilla's item 5: the baseline has a slot 257 to compare it with, vanilla's record
        # in it (the item porters go slot by slot and stop at the shorter list)
        import item_identity as I
        at, size, _ = S.ITEMS
        van = S.Rom.__new__(S.Rom)
        van.data = bytearray(0x300000)
        van.data[at + 5 * size:at + 6 * size] = item(b0=5, b20=7)
        van.data = bytes(van.data)
        base = S.Rom.__new__(S.Rom)
        base.data = I.baseline_image(van, [I.Slot(257, "relic", "armor", 100, template=5, occupant=5)])
        got = S.items(base)
        self.assertEqual((len(got), got[257].type, got[257].power), (258, "relic", 7))

    def test_an_item_no_byte_names_any_more_differs_from_an_emptied_slot(self):
        # a starting hat whose row is slot 267 now, and a mod that starts the character without a hat: not "unchanged"
        import item_identity as I
        at = I.CHAR_INIT[0] + 22 * 6 + 15
        van = S.Rom.__new__(S.Rom)
        data = bytearray(b"\xff" * 0x300000)
        data[at:at + 3] = bytes((3, 106, 106))
        van.data = bytes(data)
        mod = bytearray(b"\xff" * 0x300000)
        mod[at + 2] = 0xFE
        img = I.baseline_image(van, [I.Slot(4, "weapon", "weapon", 5, template=3, occupant=3),
                                     I.Slot(267, "relic", "armor", 21, template=106, occupant=106)], mod)
        self.assertEqual(4, img[at])                       # renumbered
        self.assertNotIn(img[at + 1], (mod[at + 1], 106))  # the slot the mod emptied
        self.assertNotEqual(img[at + 2], mod[at + 2])
        self.assertEqual(0xFF, img[at + 3])


if __name__ == "__main__":
    unittest.main()
