"""What an FF VI spell does, read from its SNES record and from the PR's row (tools/snes_spell_effects.py), and the rows
the porter makes for a mod that names its own effect routines (profile.effect_routines). Offline; the checks against
vanilla's data skip without the US ROM in rom/vanilla and the PR's tables in vanilla/.

    .venv/Scripts/python -m unittest tests.test_snes_spell_effects -v
"""
import dataclasses
import os
import re
import sys
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import ff6snes as S  # noqa: E402
import idmap as M  # noqa: E402
import port_spells as PS  # noqa: E402
import prdata as P  # noqa: E402
import snes_spell_effects as E  # noqa: E402

HAVE_DATA = os.path.exists(P.VANILLA_ROM) and os.path.exists(os.path.join(P.MASTER, "ability.csv"))
RULES_CS = os.path.join(HERE, "..", "plugin", "PrKit", "Ff6", "SpellEffectRules.cs")


def spell(sid=0, effect=0xFF, targets=0x43, flags1=0, flags2=0, flags3=0, power=0, accuracy=100, status=(0, 0, 0, 0), elements=0):
    return SimpleNamespace(id=sid, name=f"spell {sid}", effect=effect, targets=targets, flags1=flags1, flags2=flags2, flags3=flags3,
                           power=power, accuracy=accuracy, status=bytes(status), elements=elements)


class RomFacts(unittest.TestCase):
    """The record alone, and with a routine."""

    def test_the_record(self):
        self.assertEqual(E.rom_facts(spell(power=20)), E.Facts(does="damage", by=("power", 20, "magic")))
        self.assertEqual(E.rom_facts(spell(power=20, flags1=1)).by, ("power", 20, "physical"))
        f = E.rom_facts(spell(power=8, flags3=0x80))
        self.assertEqual((f.does, f.by), ("damage", ("share", 8, "current")))
        self.assertEqual(E.rom_facts(spell(power=8, flags3=0x80), of="max").by, ("share", 8, "max"))
        f = E.rom_facts(spell(power=26, flags2=0x80, flags3=0x02))
        self.assertEqual((f.pool, f.drain), ("mp", True))
        self.assertEqual(E.rom_facts(spell(power=5, flags3=0x01)).does, "heal")
        # death and hiding together take the target out of the battle, as X-Zone's routine does
        f = E.rom_facts(spell(status=(0x80, 0, 0, 0x20)))
        self.assertEqual((f.banish, f.add), (True, frozenset()))

    def test_attacks_aimed_anew(self):
        """Each attack of such a routine goes at one random target, or at the whole side by a spell that takes a side."""
        routines = {0x14: {"hits": (3, "again")}}
        self.assertEqual(E.rom_facts(spell(effect=0x14, power=9, targets=0x53), routines).hits, (3, "random"))
        side = spell(effect=0x14, power=9, targets=0x6A)
        self.assertEqual(E.rom_facts(side, routines).hits, (3, "same", ()))
        self.assertEqual(E.rule_for(E.rom_facts(side, routines), 400), {"ability_id": 400, "hits": {"base": 3}})
        self.assertEqual(E.rom_facts(spell(effect=0x2C, power=4, targets=0x6E)).hits, (8, "random"))   # Launcher's own way

    def test_a_mods_routine_takes_the_place_of_vanillas(self):
        s = spell(effect=0x2A, targets=0x6A, power=42)
        self.assertEqual(E.rom_facts(s).by, ("level", 42, True))
        self.assertEqual(E.rom_facts(s, {0x2A: {"by": "level"}}).by, ("level", 42, False))
        self.assertEqual(E.rom_facts(spell(effect=0x14, power=9)).own, 0x14)
        f = E.rom_facts(spell(effect=0x14, power=9), {0x14: {"hits": (3, "random")}})
        self.assertEqual((f.own, f.hits), (None, (3, "random")))

    def test_a_rule_for_what_the_game_has_no_function_for(self):
        def rule(s, routines=None):
            return E.rule_for(E.rom_facts(s, routines), 400)
        self.assertIsNone(rule(spell(power=20)))
        self.assertEqual(rule(spell(effect=0x2C, power=4)), {"ability_id": 400, "hits": {"base": 8, "random": True}})
        self.assertEqual(rule(spell(effect=9, power=4), {9: {"hits": (2, "same", (84, 36))}}),
                         {"ability_id": 400, "hits": {"base": 2, "extra": [84, 36]}})
        self.assertEqual(rule(spell(effect=0x04, power=4)), {"ability_id": 400, "times": {"humans": 2}})
        self.assertEqual(rule(spell(effect=0x2A, power=42), {0x2A: {"by": "level"}}), {"ability_id": 400, "amount": {"level": 42}})
        self.assertIsNone(rule(spell(effect=0x1E, power=E.STEPS_UNIT)))   # the game's own: steps / 32
        self.assertEqual(rule(spell(effect=0x1E, power=48)), {"ability_id": 400, "amount": {"steps": 48}})
        self.assertEqual(rule(spell(power=2, flags2=0x80, flags3=0x80)), {"ability_id": 400, "amount": {"mp": 2, "of": "current"}})
        self.assertEqual(rule(spell(effect=0x1A, power=1, flags2=0x80)), {"ability_id": 400, "amount": {"fixed": 1000}})
        self.assertIsNone(rule(spell(effect=0x1A, power=1)))

    def test_the_plugin_knows_every_word_of_a_rule(self):
        with open(RULES_CS, encoding="utf-8") as f:
            known = set(re.findall(r'case "([a-z_.]+)"', f.read()))
        for want in ("single", "keep", "only", "steal", "status", "hits.base", "hits.random", "hits.extra", "status.draws",
                     "status.chance", "amount.steps", "amount.level", "amount.mp", "amount.of", "amount.fixed", "times.humans", "times.part", "times.own_hp"):
            self.assertIn(want, known)


# Vanilla's spells whose row the PR gave something else than the SNES record says, each looked at (2026-12-24): by its own
# function (Pearl Wind, Pep Up, Exploder, Sneeze...), or its own choice of numbers and statuses.
PRS_CHOICE = {"Warp", "Raiden", "Mantra", "Spiraler", "SonicBoom", "Tapir", "Wild Bear", "Megahit", "Pearl Wind", "Pep Up",
              "Rippler", "Exploder", "ChokeSmoke", "Cyclonic", "TekBarrier", "Escape", "Mind Blast", "N. Cross", "Seize", "Sneeze",
              "Launcher", "Evil Toot", "Bomblet", "HeartBurn", "Overcast", "Phantasm", "BabaBreath", "Takedown", "Wild Fang"}


@unittest.skipUnless(HAVE_DATA, "needs the US ROM and the PR's tables")
class Vanilla(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spells = S.spells(S.Rom(P.VANILLA_ROM))
        cls.rows = P.Table("ability").rows
        cls.tables = E.Tables(P.Table("function_group"), P.Table("condition_group"))
        cls.cores = E.vanilla_cores(cls.spells, cls.rows, cls.tables)

    def ported(self):
        return [s for s in self.spells if s.id != 255 and M.spell(s.id) in self.rows]

    def test_the_games_rows_do_what_the_rom_says(self):
        other = set()
        for s in self.ported():
            rom = E.rom_facts(s)
            if dataclasses.replace(rom, also=rom.also - {"ground"}) != E.row_facts(self.rows[M.spell(s.id)], self.tables, cores=self.cores):
                other.add(s.name.strip() or str(s.id))
        self.assertEqual(sorted(x for x in other if re.sub(r"\W", "", x) not in {re.sub(r"\W", "", y) for y in PRS_CHOICE}), ["86"])

    def test_vanilla_through_the_porter_keeps_its_rows(self):
        """A mod that names its routines but changed no spell: every row but the PR's own choices stays as it is."""
        porter = E.Porter(self.spells, self.rows, self.tables, SimpleNamespace(effect_routines={}, current_hp_fractions=None))
        changed = set()
        for s in self.ported():
            row = dict(self.rows[M.spell(s.id)])
            if porter.fields(s, s, row) is not None:
                changed.add(re.sub(r"\W", "", s.name.strip() or str(s.id)))
        self.assertLessEqual(changed, {re.sub(r"\W", "", x) for x in PRS_CHOICE} | {"86"})

    def test_every_built_row_reads_back(self):
        """What the porter builds for a kind of spell says that spell, by the reading the audit uses."""
        groups, fg, cg = {}, {}, {}
        tables = E.Tables(fg, cg)
        routines = {9: {"hits": (3, "random")}, 10: {"hits": (2, "same", (84, 36))}, 0x2A: {"by": "level"}, 11: {"anchor": True}}
        porter = E.Porter(self.spells, self.rows, self.tables, SimpleNamespace(effect_routines=routines, current_hp_fractions=None))
        poison, sleep = (4, 0, 0, 0), (4, 0x80, 0, 0)
        kinds = [spell(power=30), spell(power=30, flags1=1), spell(power=30, status=poison), spell(status=sleep), spell(power=8, flags3=0x80),
                 spell(power=10, flags3=1), spell(power=10, flags2=0x80, flags3=1), spell(power=26, flags3=2), spell(power=26, flags2=0x80, flags3=2),
                 spell(power=9, effect=9), spell(power=9, effect=10), spell(power=9, effect=0x2A), spell(power=48, effect=0x1E),
                 spell(power=4, effect=0x2C), spell(status=sleep, effect=0x28, targets=0x6E), spell(status=sleep, effect=0x3B),
                 spell(power=20, effect=0x03), spell(power=20, effect=0x0D), spell(power=20, effect=0x36, flags3=2), spell(power=70, effect=0x22),
                 spell(power=20, effect=0x29, targets=0x6E), spell(power=20, effect=0x01, flags1=1), spell(status=(0, 0, 0, 0), effect=0x49),
                 spell(power=20, effect=0x05), spell(power=1, effect=0x1A, flags2=0x80), spell(power=20, effect=11, status=poison),
                 spell(power=20, effect=0x32, targets=0x6A)]
        for s in kinds:
            f = porter.rom(s)
            funcs, columns = porter.build(f, s, None, None, 5000)
            for x in funcs:
                if isinstance(x[1], tuple):
                    gid = 9000 + len(groups)
                    groups[gid] = x[1]
                    for c in x[1]:
                        cg[len(cg) + 1] = {"group_id": str(gid), "condition_id": str(c)}
                    x[1] = gid
            fid = 9000 + len(fg)
            row = {"id": str(fid)}
            for k in (1, 2, 3):
                x = funcs[k - 1] if k <= len(funcs) else [0, 0, 0, 0]
                row.update({f"function{k}_{c}": str(v) for c, v in zip(("id", "value1", "value2", "value3"), x)})
            fg[fid] = row
            made = dict(columns, id="5000", battle_function_group_id=str(fid))
            have = E.row_facts(made, tables, E.rule_for(f, 5000))
            self.assertEqual(E.describe(f), E.describe(have), s.__dict__)


if __name__ == "__main__":
    unittest.main()
