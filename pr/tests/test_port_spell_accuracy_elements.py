"""The porter's FF VI hit rate and element byte for values no vanilla spell uses (port_spells.snes_accuracy,
SpellPorter.elements_for / add_element_groups): a mod's hit rates 101 and 255 and its two-element spells kept their
templates' accuracy and elements (Sleep rolled MBlock at 111, Ice+Wind Blizzard was Ice, Poison+Wind Blight was
Holy; 2026-12-18). Offline, seconds; the checks against vanilla's learned tables skip without the US ROM in
rom/vanilla and the PR's tables in vanilla/.

    .venv/Scripts/python -m unittest tests.test_port_spell_accuracy_elements -v
"""
import os
import sys
import unittest
from collections import defaultdict
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import learn  # noqa: E402
import port_spells as PS  # noqa: E402
import prdata as P  # noqa: E402

PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
VANILLA_ROM = os.path.join(PROJECT, "rom", "vanilla", "Final Fantasy III (USA).sfc")
HAVE_DATA = os.path.exists(VANILLA_ROM) and os.path.exists(os.path.join(P.MASTER, "ability.csv"))

# vanilla's learned tables, in part
ACCURACY = {0: "100", 5: "100", 62: "62", 100: "100", 111: "111", 150: "150", 222: "222"}
ELEMENT_ID = {0: "0", 1: "1", 2: "2", 4: "3", 8: "6", 16: "8", 32: "7", 64: "4", 128: "5", 17: "0", 130: "0"}
ELEMENT_GROUP = {0: "0", 1: "0", 2: "0", 4: "0", 8: "0", 16: "0", 32: "0", 64: "0", 128: "0", 17: "1", 130: "5"}


class Accuracy(unittest.TestCase):
    def test_known_rate_keeps_the_table(self):
        self.assertEqual(PS.snes_accuracy(ACCURACY, 111), "111")
        self.assertEqual(PS.snes_accuracy(ACCURACY, 0), "100")

    def test_unseen_rate_passes_through(self):
        self.assertEqual(PS.snes_accuracy(ACCURACY, 255), "255")    # a mod's sure hits (Sleep, Stop, the Blitzes)
        self.assertEqual(PS.snes_accuracy(ACCURACY, 101), "101")    # a mod's Fire, Aero, the beams

    def test_table_that_does_not_copy_keeps_none(self):
        self.assertIsNone(PS.snes_accuracy({100: "3", 150: "4"}, 255))
        self.assertIsNone(PS.snes_accuracy(ACCURACY, 300))


class Elements(unittest.TestCase):
    def porter(self):
        maps = {"attribute_id": learn.FieldMap("elements", "attribute_id", dict(ELEMENT_ID), 1.0, 11),
                "attribute_group_id": learn.FieldMap("elements", "attribute_group_id", dict(ELEMENT_GROUP), 1.0, 11)}
        p = SimpleNamespace(maps=maps, pending_elements={})
        p.convert = lambda fm, value, fallback: PS.SpellPorter.convert(p, fm, value, fallback)
        return p

    def elements(self, p, byte, k=1, tmpl=("2", "0")):
        row = {"attribute_id": tmpl[0], "attribute_group_id": tmpl[1]}
        return PS.SpellPorter.elements_for(p, SimpleNamespace(elements=byte), row, k)

    def test_known_set_keeps_the_tables(self):
        p = self.porter()
        self.assertEqual(self.elements(p, 17), {"attribute_id": "0", "attribute_group_id": "1"})
        self.assertEqual(self.elements(p, 4), {"attribute_id": "3", "attribute_group_id": "0"})
        self.assertEqual(p.pending_elements, {})

    def test_unseen_pair_waits_for_its_group(self):
        p = self.porter()
        out = self.elements(p, 0x12, k=7)                           # Ice + Wind: a mod's Blizzard
        self.assertEqual(out["attribute_id"], "0")
        self.assertEqual(p.pending_elements, {7: frozenset({(2, "0"), (8, "0")})})

    def test_poison_wind_is_not_holy(self):
        p = self.porter()
        self.elements(p, 0x18, k=9)                                 # a mod's Blight, which had Scar Beam's Holy
        self.assertEqual(p.pending_elements[9], frozenset({(6, "0"), (8, "0")}))

    def test_groups_made_after_the_rest(self):
        ag = P.Table.__new__(P.Table)
        ag.columns = ["id", "group_id", "attribute_id", "type_id", "mes_id_name"]
        ag.rows = {1: {"id": "1", "group_id": "1", "attribute_id": "1", "type_id": "0", "mes_id_name": "None"},
                   2: {"id": "2", "group_id": "1", "attribute_id": "8", "type_id": "0", "mes_id_name": "None"},
                   3: {"id": "3", "group_id": "9", "attribute_id": "2", "type_id": "1", "mes_id_name": "None"},
                   4: {"id": "4", "group_id": "9", "attribute_id": "8", "type_id": "1", "mes_id_name": "None"}}
        ab = SimpleNamespace(rows={7: {"attribute_group_id": "0"}, 8: {"attribute_group_id": "0"},
                                   11: {"attribute_id": "0", "attribute_group_id": "0"}})
        logs = []
        p = SimpleNamespace(ag=ag, ab=ab, log=logs.append, element_copies={7: {11}},   # 11: 7's weapon proc copy
                            pending_elements={7: frozenset({(2, "0"), (8, "0")}), 8: frozenset({(1, "0"), (8, "0")})})
        changed = PS.SpellPorter.add_element_groups(p)
        self.assertEqual(ab.rows[8]["attribute_group_id"], "1")    # Fire + Wind: vanilla's own group
        self.assertEqual(ab.rows[7]["attribute_group_id"], "10")   # Ice + Wind: new, past the resistance group 9
        self.assertEqual(ab.rows[11]["attribute_group_id"], "10")  # the copy made before the group follows it
        self.assertEqual(changed["ability"], {7, 8, 11})
        self.assertEqual({ag.rows[r]["type_id"] for r in changed["attribute_group"]}, {"0"})
        self.assertEqual(len(changed["attribute_group"]), 2)


@unittest.skipUnless(HAVE_DATA, "needs the US ROM and the PR's tables")
class VanillaTables(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ff6snes as S
        import idmap as M
        van = S.Rom(VANILLA_ROM)
        vab = P.Table("ability")
        pairs = [(PS.spell_record(s), vab[M.spell(s.id)]) for s in S.spells(van) if M.spell(s.id) in vab.rows]
        cls.maps = learn.learn(pairs, list(pairs[0][0]), ["accuracy_rate", "attribute_id", "attribute_group_id"],
                               min_purity=0.85)

    def test_accuracy_copies_rates(self):
        fm = self.maps["accuracy_rate"]
        self.assertEqual(fm.snes_field, "accuracy")
        self.assertNotIn(255, fm.table)
        self.assertEqual(PS.snes_accuracy(fm.table, 255), "255")

    def test_every_element_bit_has_an_attribute(self):
        fm = self.maps["attribute_id"]
        self.assertEqual(fm.snes_field, "elements")
        self.assertEqual(sorted(PS.element_members(fm.table)), [1, 2, 4, 8, 16, 32, 64, 128])

    def test_vanilla_pair_groups_are_type_0(self):
        groups = defaultdict(set)
        for r in P.Table("attribute_group"):
            groups[r["group_id"]].add((int(r["attribute_id"]), r["type_id"]))
        singles = PS.element_members(self.maps["attribute_id"].table)
        for byte, gid in self.maps["attribute_group_id"].table.items():
            if gid == "0":
                continue
            want = {(singles[1 << i], "0") for i in range(8) if byte >> i & 1}
            if byte == 0x82:   # Flash Rain: Ice + Water on the SNES, the PR's own Bolt + Water
                want = {(3, "0"), (5, "0")}
            self.assertEqual(groups[gid], want, byte)


if __name__ == "__main__":
    unittest.main()
