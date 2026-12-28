"""Offline tests for what an FF IV SNES attack or consumable does in the Pixel Remaster's terms (tools/ff4_effects.py).

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_ff4_effects.py" -v

Vanilla's records are the proof: use() of every spell, attack and item with a PR row must give the functions, element, power
and target that row has. Where the remaster itself differs from the SNES the row is listed here with what it does instead.
Skipped without the vanilla ROM or the FF IV extract.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import ff4_effects as FX  # noqa: E402
import ff4_idmap as M4  # noqa: E402
import ff4snes as F4  # noqa: E402
from prkit import data  # noqa: E402

CALLS = 126                                    # the summon spells: the ROM's record only calls the creature's own attack
# the PR's own functions where they differ from the SNES's routine
FUNCTIONS = {
    23: "Sight has none: the field menu shows the view", 27: "Warp has none: the field event does it",
    117: "Explode also takes the monster out", 126: "Dancing Dagger's (53, 30)", 129: "Magnet stops for Stop's time (30)",
    157: "Tidal Wave is a quarter of the current HP by percent", 159: "Laser Barrage takes a quarter (the SNES a fifth)"}
ITEM_FUNCTIONS = {200: "the Crystal's own function", 202: "the Grimoire's random creature"}
# the PR's new powers for six battle items
ITEM_POWERS = {176, 178, 180, 182, 183, 184}
RENGES = {23: "Sight", 27: "Warp", 65: "Pyro hits all", 107: "Beak", 122: "Maser", 134: "Heal", 156: "Blizzard", 161: "Quake"}


def groups(table, col, *more):
    out = {}
    for r in table:
        out.setdefault(int(r["group_id"]), set()).add(int(r[col]))
    return out


class RulesTest(unittest.TestCase):
    REC = {"castingTime": 0, "target": 5, "power": 10, "boss": False, "hit": 90, "effect": 0, "damage": True, "element": 0,
           "noReflect": False, "mpCost": 5}

    def use(self, es=(), **kw):
        extra = {k: kw.pop(k) for k in ("extra", "item", "slot", "stops", "exceptions") if k in kw}
        return FX.use({**self.REC, **kw}, [{"element": 0, "status": 0}, *es], **extra)

    def test_a_status_mask_names_its_conditions(self):
        self.assertEqual(FX.conditions(0x0041), {10, 11})
        self.assertEqual(FX.conditions(0x0020), {14})
        self.assertEqual(FX.conditions(0x0020, forms=True), {14, 58})
        self.assertEqual(FX.conditions(0x0340), {11})             # stone and gradual stone are one ailment
        self.assertEqual(FX.elements(0x43), {1, 2})

    def test_an_unknown_routine_is_an_error_unless_the_mod_tells_it(self):
        with self.assertRaises(FX.Unknown):
            self.use(effect=16)
        own = FX.Own(((33, 1, 1, 0),), FX.HARM, 0)
        self.assertEqual(self.use(effect=16, power=2, extra={(16, 2): own}).functions, ((33, 1, 1, 0),))
        with self.assertRaises(FX.Unknown):
            self.use(effect=16, power=3, extra={(16, 2): own})

    def test_stop_lengths_share_the_four_stops(self):
        self.assertEqual(FX.stops([46, 8, 16, 8]), {8: 30, 16: 42, 46: 43})
        with self.assertRaises(FX.Unknown):
            FX.stops(range(5))
        self.assertEqual(self.use(effect=17, power=8, stops={8: 30}).functions, ((9, 30, 0, 0),))

    def test_what_monsters_aim_at(self):
        self.assertEqual([self.use(target=t).renge() for t in range(8)], [5, 7, 2, 6, 3, 7, 4, 6])
        self.assertEqual([self.use(target=t).renge(enemy=True) for t in range(8)], [5, 1, 2, 6, 3, 3, 4, 6])


@unittest.skipUnless(os.path.exists(F4.vanilla_rom_path()) and data.GameData("ff4").extracted, "needs the vanilla ROM and extract")
class VanillaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gd = data.GameData("ff4")
        cls.g = F4.Game.load(F4.vanilla_rom_path())
        cls.idm = M4.load()
        cls.es = cls.g.img.read("attackElementStatus")
        cls.exc = cls.g.layout.exceptions()
        cls.conds = groups(cls.gd.table("condition_group"), "condition_id")
        cls.elems = groups(cls.gd.table("attribute_group"), "attribute_id")
        cls.fg = {int(r["id"]): r for r in cls.gd.table("function_group")}

    def functions(self, group):
        r = self.fg.get(group)
        out = []
        for k in (1, 2, 3) if r else ():
            f, a, b, c = (int(r[f"function{k}_{x}"]) for x in ("id", "value1", "value2", "value3"))
            if f:
                out.append((f, frozenset(self.conds.get(a, ())) if f in (10, 12) else a, b, c))
        return tuple(out)

    def told(self, functions):
        """use()'s functions with a condition group it names by id (what Esuna cures) as its conditions."""
        return tuple((f, frozenset(self.conds[a]) if f in (10, 12) and isinstance(a, int) else a, b, c) for f, a, b, c in functions)

    def test_spells_and_attacks(self):
        ability = self.gd.table("ability")
        seen = 0
        for s in self.g.spells()[:192]:
            pid = self.idm.spell(s.id)
            if pid not in ability.rows or s.props["effect"] == CALLS:
                continue
            r = ability[pid]
            u = FX.use(s.props, self.es, slot=s.id, exceptions=self.exc)
            with self.subTest(slot=s.id, name=s.name, row=pid):
                seen += 1
                if s.id not in FUNCTIONS:
                    self.assertEqual(self.told(u.functions), self.functions(int(r["battle_function_group_id"])))
                self.assertEqual(u.power, int(r["standard_value"]))
                if s.id != 161:                              # the PR's Earthquake has no element: the ROM's misses floating
                    self.assertEqual(set(u.elements), self.elems.get(int(r["attribute_group_id"]), set()))
                if s.id not in RENGES:
                    self.assertEqual(u.renge(enemy=r["type_id"] == "13"), int(r["renge_id"]))
        self.assertGreater(seen, 130)

    def test_consumables(self):
        item = self.gd.table("item")
        its = self.g.items()
        for i in self.g.layout.consumables:
            row = self.idm.item(i)
            if not row:
                self.assertTrue(i == 228 or i >= 232 or not its[i].name, i)
                continue
            r = item[row[1]]
            u = FX.use(its[i].use, self.es, item=i, exceptions=self.exc)
            with self.subTest(item=i, name=its[i].name, row=row[1]):
                if i not in ITEM_FUNCTIONS:
                    self.assertEqual(self.told(u.functions), self.functions(int(r["battle_function_group_id"])))
                    self.assertEqual(u.renge(), int(r["renge_id"]))
                if i not in ITEM_POWERS:
                    self.assertEqual(u.power, int(r["standard_value"]))

    def test_every_consumable_of_the_map_is_its_own_row(self):
        rows = [self.idm.item(i) for i in M4.CONSUMABLES]
        self.assertEqual(len(set(rows)), len(rows))
        names = {i: self.gd.messages("system")[self.gd.table("content")[self.idm.item_content(i)]["mes_id_name"]] for i in (200, 206, 231, 249)}
        self.assertEqual([n.split(">")[-1] for n in names.values()], ["Crystal", "Potion", "Goblin", "Pink Tail"])


if __name__ == "__main__":
    unittest.main()
