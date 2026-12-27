"""The PR's copies of a spell's ability row follow the spell (port_spells.ability_copies / sync_ability_copies).
Flurry's three extra hits (1383-1385) kept vanilla's power 72 while a mod's Flurry (127) got 3, a multiplier there:
~3,500 a hit at Lv 21 (the user's Deck, 2026-12-19). Offline, seconds; the vanilla check skips without the PR's
tables in vanilla/.

    .venv/Scripts/python -m unittest tests.test_port_ability_copies -v
"""
import os
import sys
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import idmap as M  # noqa: E402
import port_spells as PS  # noqa: E402
import prdata as P  # noqa: E402

HAVE_DATA = os.path.exists(os.path.join(P.MASTER, "ability.csv"))
COLS = ["id", "sort_id", "type_id", "system_id", "standard_value", "accuracy_rate", "renge_id", "battle_renge_id",
        "battle_effect_asset_id", "battle_function_group_id", "condition_group_id", "process_prog"]
FLURRY, FANG = M.spell(88), M.spell(85)


def row(rid, **cols):
    r = {"id": str(rid), "sort_id": str(rid), "type_id": "601", "system_id": "3", "standard_value": "72",
         "accuracy_rate": "100", "renge_id": "13", "battle_renge_id": "13", "battle_effect_asset_id": "121",
         "battle_function_group_id": "479", "condition_group_id": "402", "process_prog": "None"}
    r.update({k: str(v) for k, v in cols.items()})
    return r


def table(*rows):
    return SimpleNamespace(columns=COLS, rows={int(r["id"]): dict(r) for r in rows})


class AbilityCopies(unittest.TestCase):
    def vanilla(self):
        return table(row(FLURRY), row(1383, battle_effect_asset_id=1183), row(1384, battle_effect_asset_id=1184),
                     row(1500, renge_id=2, battle_renge_id=2),              # a range variant: still a copy
                     row(1501, process_prog="DRAGON"),                      # another program: not a copy
                     row(1502, standard_value=70),                          # another power: not a copy
                     row(FANG, standard_value=120, battle_function_group_id=476))

    def test_copies_found(self):
        self.assertEqual(PS.ability_copies(self.vanilla()), {1383: FLURRY, 1384: FLURRY, 1500: FLURRY})

    def test_copies_take_the_ported_spell(self):
        van = self.vanilla()
        ab = table(*van.rows.values())
        ab.rows[FLURRY].update(standard_value="3", accuracy_rate="150", renge_id="4", battle_renge_id="4")
        ab.rows[1384]["accuracy_rate"] = "200"      # another stage changed this copy's accuracy: it stays
        logged = []
        ch = PS.sync_ability_copies(ab, logged.append, van)["ability"]
        self.assertEqual(ch, {1383, 1384, 1500})
        self.assertEqual(ab.rows[1383]["standard_value"], "3")
        self.assertEqual(ab.rows[1383]["accuracy_rate"], "150")
        self.assertEqual(ab.rows[1383]["battle_effect_asset_id"], "1183")   # its own look
        self.assertEqual(ab.rows[1384]["accuracy_rate"], "200")
        self.assertEqual(ab.rows[1500]["standard_value"], "3")
        self.assertEqual(ab.rows[1500]["renge_id"], "2")                     # its own range
        self.assertEqual(ab.rows[1501]["standard_value"], "72")
        self.assertIn("3 PR copies", logged[0])

    def test_unported_spell_changes_nothing(self):
        van = self.vanilla()
        ab = table(*van.rows.values())
        self.assertEqual(PS.sync_ability_copies(ab, lambda *_: None, van)["ability"], set())


class Lores(unittest.TestCase):
    LORE = {"type_id": "504", "ability_group_id": "5", "ability_wait": "5"}
    SKILL = {"type_id": "13", "ability_group_id": "0", "ability_wait": "0"}

    def place(self, new, own, slot, slots=PS.VANILLA_LORE_SLOTS):
        new = dict(new)
        PS.lore_row(new, own, slot, slots, "5")
        return new

    def test_a_lore_named_like_a_monsters_skill_stays_one(self):
        self.assertEqual(self.place(self.SKILL, self.LORE, 141), self.LORE)

    def test_a_skill_on_a_lores_look_is_none(self):
        self.assertEqual(self.place(self.LORE, self.SKILL, 180), dict(self.LORE, type_id="13", ability_group_id="0"))

    def test_a_slot_the_mod_took_out_of_the_list(self):
        self.assertEqual(self.place(self.LORE, self.LORE, 155, range(139, 151)),
                         dict(self.LORE, type_id="13", ability_group_id="0"))


@unittest.skipUnless(HAVE_DATA, "needs the PR's tables in vanilla/")
class VanillaCopies(unittest.TestCase):
    def test_bushido_extra_hits(self):
        c = PS.ability_copies()
        self.assertEqual({k: v for k, v in c.items() if v in (M.spell(88), M.spell(91))},
                         {1383: 127, 1384: 127, 1385: 127, 1386: 130, 1387: 130, 1388: 130})

    def test_no_slot_is_a_copy(self):
        slots = {M.spell(s) for s in range(256)}
        self.assertFalse(set(PS.ability_copies()) & slots)


if __name__ == "__main__":
    unittest.main()
