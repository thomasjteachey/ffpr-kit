"""The porter's FF VI targeting byte -> PR range: a mod's targeting byte no vanilla spell uses takes the range of the
nearest byte vanilla does (port_spells.nearest_target_range), not the template's. A mod's RegenX ($2A, the whole party)
had kept vanilla Regen's single target (2026-12-18). Offline, seconds; the check against vanilla's learned table
skips without the US ROM in rom/vanilla and the PR's tables in vanilla/.

    .venv/Scripts/python -m unittest tests.test_port_spell_ranges -v
"""
import os
import sys
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import learn  # noqa: E402
import port_spells as PS  # noqa: E402
import prdata as P  # noqa: E402

PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
VANILLA_ROM = os.path.join(PROJECT, "rom", "vanilla", "Final Fantasy III (USA).sfc")
HAVE_DATA = os.path.exists(VANILLA_ROM) and os.path.exists(os.path.join(P.MASTER, "ability.csv"))

# vanilla's learned battle ranges for the bytes these cases need
TABLE = {0x03: "1", 0x29: "20", 0x2E: "2", 0x41: "7", 0x43: "3", 0x61: "6", 0x6A: "16", 0x6E: "4"}


class NearestTargetRange(unittest.TestCase):
    def test_exact_byte_keeps_its_range(self):
        self.assertEqual(PS.nearest_target_range(TABLE, 0x29), "20")
        self.assertEqual(PS.nearest_target_range(TABLE, 0x6A), "16")

    def test_party_wide_byte_takes_all_allies(self):
        # $2A: allies, one side, the whole side, spread: next to $2E (all allies, 2), not $6A (all enemies)
        self.assertEqual(PS.nearest_target_range(TABLE, 0x2A), "2")

    def test_side_bit_outweighs_the_rest(self):
        # $4A: enemies, all of a side: an enemy range, never an ally one
        self.assertIn(PS.nearest_target_range(TABLE, 0x4A), ("16", "4"))

    def test_empty_table(self):
        self.assertIsNone(PS.nearest_target_range({}, 0x2A))


class RangeFor(unittest.TestCase):
    def porter(self, field="targets"):
        fm = learn.FieldMap(field, "battle_renge_id", dict(TABLE), 1.0, len(TABLE))
        return SimpleNamespace(maps={"battle_renge_id": fm})

    def test_unseen_byte_uses_the_nearest_not_the_template(self):
        spell = SimpleNamespace(targets=0x2A, flags2=0)
        self.assertEqual(PS.SpellPorter.range_for(self.porter(), "battle_renge_id", spell, "1"), "2")

    def test_column_learned_from_another_field_keeps_the_template(self):
        # menu_renge_id is learned from flags2: the targeting byte is no key of that table
        spell = SimpleNamespace(targets=0x2A, flags2=0x2A)
        self.assertEqual(PS.SpellPorter.range_for(self.porter("flags2"), "battle_renge_id", spell, "6"), "6")

    def test_no_map_keeps_the_template(self):
        spell = SimpleNamespace(targets=0x2A, flags2=0)
        self.assertEqual(PS.SpellPorter.range_for(SimpleNamespace(maps={}), "renge_id", spell, "7"), "7")


@unittest.skipUnless(HAVE_DATA, "needs the US ROM and the PR's tables")
class VanillaTable(unittest.TestCase):
    def test_regenx_targeting_is_all_allies(self):
        import ff6snes as S
        import idmap as M
        van = S.Rom(VANILLA_ROM)
        vab = P.Table("ability")
        pairs = [(PS.spell_record(s), vab[M.spell(s.id)]) for s in S.spells(van) if M.spell(s.id) in vab.rows]
        maps = learn.learn(pairs, list(pairs[0][0]), ["renge_id", "battle_renge_id"], min_purity=0.85)
        for col in ("renge_id", "battle_renge_id"):
            self.assertEqual(maps[col].snes_field, "targets")
            self.assertNotIn(0x2A, maps[col].table)              # no vanilla spell targets like RegenX
            self.assertEqual(PS.nearest_target_range(maps[col].table, 0x2A), "2")


if __name__ == "__main__":
    unittest.main()
