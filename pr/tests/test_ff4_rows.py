"""ff4_rows.WholePort on the vanilla ROM: what it writes from the ROM is what the remaster has, where the remaster kept the numbers.

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_ff4_rows.py" -v

Skipped without the vanilla ROM or the FF IV PR tables.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import ff4_idmap as M4  # noqa: E402
import ff4_rows as R  # noqa: E402
import ff4snes as F4  # noqa: E402
import snes_patch as SP  # noqa: E402
from prkit import data  # noqa: E402

ROM = F4.vanilla_rom_path()
READY = os.path.exists(ROM) and data.GameData("ff4").extracted
MASKS = 0x0F * 0x8000 + 0x2550                  # itemEquipability


def whole(rom, van, monsters=None):
    """The port of `rom` where every id keeps vanilla's PR row and a slot without one gets a plain new row."""
    idm, game = M4.load(), F4.Game(van)
    items = {i.id: R.Is(idm.items[i.id][1]) if idm.items.get(i.id) else R.Like(1, "X")
             for i in game.items() if i.id not in game.layout.nothing and i.id != 255}
    p = R.WholePort(rom, "Vanilla", van, items=items, spells={s: R.Is(r) for s, r in idm.spells.items() if r},
                    monsters=monsters if monsters is not None else {s: R.Like(1, "X") for s in range(224) if idm.monster(s) is None})
    p.log = lambda *a, **k: None
    return p


class EquipmentOrder(unittest.TestCase):
    def test_power_wins_over_the_template_without_mixing_bows_or_arrows(self):
        def weapon(key, attack, category):
            return dict(type_id="1", sort_id=str(key), attack=str(attack), category_type=str(category))

        rows = {1: weapon(703, 112, 1), 2: weapon(792, 7, 1), 3: weapon(801, 112, 6),
                4: weapon(90, 125, 13), 5: weapon(100, 10, 13), 6: weapon(210, 5, 12)}
        self.assertEqual(dict(R.equipment_order(rows, "attack")), {1: 792, 2: 703, 4: 100, 5: 90})

    def test_defense_and_empty_slots(self):
        rows = {1: dict(type_id="1", sort_id="1011", defense="30"),
                2: dict(type_id="1", sort_id="1020", defense="5"),
                3: dict(type_id="2", sort_id="1030", defense="0")}
        self.assertEqual(dict(R.equipment_order(rows, "defense")), {1: 1020, 2: 1011})

    @unittest.skipUnless(data.GameData("ff4").extracted, "no FF IV PR tables")
    def test_vanilla_already_has_this_order(self):
        gd = data.GameData("ff4")
        for table, stat in (("weapon", "attack"), ("armor", "defense")):
            self.assertEqual(list(R.equipment_order(gd.table(table).rows, stat)), [])


@unittest.skipUnless(READY, "no vanilla ROM or FF IV PR tables")
class WholeVanilla(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(ROM, "rb") as f:
            cls.van = SP.unheader(f.read())
        cls.port = p = whole(cls.van, cls.van)
        p.run(write=False, only=["port_spells", "add_items", "port_items", "port_monsters", "port_formations", "port_encounters",
                                 "port_shops", "port_bestiary", "port_levels"])

    def other(self, table, *columns):
        """The PR's own rows of a table the port gave another number in one of these columns."""
        mine, base = self.port.mm.table(table), self.port.gd.table(table).rows
        return sorted(i for i, r in base.items() if any(int(mine[i][c]) != int(r[c]) for c in columns))

    def test_gear_is_the_remasters(self):
        self.assertEqual(self.other("weapon", "attack", "attribute_id", "attribute_group_id", "strength", "agility", "vitality",
                                    "intelligence", "throw_flag", "two_handed_flag", "magnetic_force", "wear_function_group_id"), [])
        self.assertEqual(self.other("armor", "defense", "evasion_rate", "ability_defense", "ability_evasion_rate", "strength", "agility",
                                    "vitality", "parts_group_id", "magnetic_force", "wear_condition_group_id", "resistance_species"), [])

    def test_the_late_levels_pick_from_the_roms_gains(self):
        # the PR has the ROM's eight picks of each character, with 0 where the ROM takes a point away
        mine, base = self.port.mm.table("parameter_set").rows, self.port.gd.table("parameter_set").rows
        self.assertEqual(len(mine), len(base))
        for i, r in base.items():
            self.assertEqual({c: int(v) for c, v in r.items()}, {c: max(0, int(v)) for c, v in mine[i].items()}, i)

    def test_hands_are_the_remasters(self):
        """The hands a character may use and the trait to use both: the ROM's two bits, for all fourteen."""
        rows, known = self.port.gd.table("character_status").rows, {}
        for r in self.port.gd.table("ability_random_group").rows.values():
            known.setdefault(r["group_id"], set()).add(int(r["ability_id"]))
        for slot, c in enumerate(self.port.mod.characters()):
            row, p = rows[self.port.idm.character(slot)], c["props"]
            self.assertEqual(int(row["dominant_arm"]), p["rightHanded"] + 2 * p["leftHanded"], slot)
            self.assertEqual(self.port.TWO_WEAPONS in known.get(row["ability_random_group_id"], ()), int(row["dominant_arm"]) == 3, slot)

    def test_world_battles_are_the_remasters(self):
        sets = [f"monster_set{k}{x}" for k in range(1, 9) for x in ("", "_rate")]
        self.assertLessEqual(len(self.other("monster_set", *sets)), 1)      # (one square is the ROM's own)

    def test_snes_ai_replaces_the_pr_script_hp_floor(self):
        import ff4_ai
        p = whole(self.van, self.van)
        monsters = p.mm.table("monster")
        shared = p.flag_group({1, 18})
        self.assertEqual(int(monsters[163]["monster_flag_group_id"]), shared)
        self.assertEqual(int(monsters[166]["monster_flag_group_id"]), shared)
        script = monsters[166]["script_id"]
        monsters.set(162, "monster_flag_group_id", p.flag_group({18}))
        ff4_ai.assign_scripts(p.mm, [163, 162])
        self.assertEqual(int(monsters[163]["script_id"]), ff4_ai.SHIM_ID)
        self.assertEqual(int(monsters[163]["monster_flag_group_id"]), p.flag_group({1}))
        self.assertEqual(int(monsters[162]["monster_flag_group_id"]), 0)
        self.assertEqual(monsters[166]["script_id"], script)
        self.assertEqual(int(monsters[166]["monster_flag_group_id"]), shared)
        self.assertEqual(p.flag_group({1, 18}), shared)

    def test_monsters_live_where_the_remaster_says(self):
        """The bestiary's points, made from the ROM: for nine monsters in ten the places the PR's own have."""
        import ff4_habitats as HB
        p, homes = self.port, HB.habitats(self.port, range(224))
        name = lambda a: p.places.area_name(a) if a else "the world"  # noqa: E731
        points, pr = p.gd.table("habitat_point").rows, {}
        for g in p.gd.table("habitat_point_group").rows.values():
            pr.setdefault(int(g["group_id"]), set()).update(
                (int(g["asset_group_id"]), name(int(points[i]["area_id"])))
                for i in range(int(g["base_id"]), int(g["base_id"]) + int(g["point_max"])) if i in points)
        book = {int(r["monster_id"]): int(r["habitat_point_group_id"]) for r in reversed(list(p.gd.table("picture_book")))}
        mine = {p.idm.monster(s): {(w, name(q[0])) for w, qs in at.items() for q in qs} for s, at in homes.items()}
        rows = [r for r in mine if r in book]
        same = [r for r in rows if mine[r] == pr.get(book[r], set())]
        self.assertGreater(len(rows), 190)
        self.assertGreater(len(same), 0.9 * len(rows))
        lands = HB.Lands.of(p)
        for at in homes.values():
            for w, qs in at.items():
                self.assertTrue(1 <= len(qs) <= HB.MOST and all(0 < v < lands.wide[w][0] * HB.CELL for _, x, y in qs for v in (x, y)), qs)
        ours = HB.ways_in(HB.EV.Rom(p.mod.data, p.van.data), lambda m: p.map_names(m).get("area_id") if m < len(p.places.mod) else None, lands)
        theirs = {a: (w, *q) for (w, a), q in HB.own_points(p.gd, lands)[0].items()}
        near = [max(abs(b - c) for b, c in zip(ours[a][1:], q[1:])) for a, q in theirs.items() if a in ours and ours[a][0] == q[0]]
        self.assertGreater(sum(d <= 2 * HB.CELL for d in near), 0.8 * len(near))             # (a way in is where the PR's point is)

    def test_an_unchanged_battle_keeps_the_remasters_places(self):
        base, mine, same = self.port.gd.table("monster_party").rows, self.port.mm.table("monster_party"), 0
        for pid, r in base.items():
            if pid in self.port.battles and all(int(mine[pid][f"monster{k}"]) == int(r[f"monster{k}"]) for k in range(1, 10)):
                same += all(int(mine[pid][f"monster{k}{x}"]) == int(r[f"monster{k}{x}"])
                            for k in range(1, 10) if int(r[f"monster{k}"]) for x in ("_x_position", "_y_position"))
        self.assertGreater(same, 370)

    def test_every_book_entry_has_a_line(self):
        books = self.port.mm.table("picture_book").rows
        lines = {int(r["picture_book_id"]) for r in self.port.mm.table("picture_book_group").rows.values()}
        self.assertEqual(set(books) - lines, set())
        eggs = {int(r["monster_id"]) for r in books.values()} & set(self.port.eggs.values())
        self.assertEqual(eggs, set(self.port.eggs.values()))

    def test_all_sixteen_classes_have_an_equip_bit(self):
        rom = bytearray(self.van)
        rom[MASKS + 2:MASKS + 4] = (0x8001).to_bytes(2, "little")
        items = F4.Game(bytes(rom)).items()
        self.assertIn(0x8001, {i.equip_mask for i in items})

    def test_an_untold_monster_stops_the_stage(self):
        p = whole(self.van, self.van, monsters={})
        p.run(write=False, only=["port_spells", "add_items", "port_monsters"])
        self.assertIn("the mod's table doesn't tell", p.report["not_ported"]["port_monsters"])

    def test_encounter_reads(self):
        lay = self.port.van.layout
        self.assertEqual(sum(lay.group_odds()), 256)
        self.assertEqual(lay.battle_songs(), self.port.mod.layout.battle_songs())
        self.assertTrue(all(0 <= r < 256 for r in lay.encounter_rates()["map"]))
        self.assertEqual(self.port.steps_of(0)["subtract_steps"], 0)
        s = self.port.steps_of(10)                      # 10 in 256 a step: 25.6 steps between two battles
        self.assertAlmostEqual((s["required_steps_min"] + s["required_steps_max"]) / 2 / s["subtract_steps"], 25.6, delta=0.1)


if __name__ == "__main__":
    unittest.main()
