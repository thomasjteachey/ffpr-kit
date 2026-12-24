"""The Rages the PR left out (port_effects.add_rages): Siegfried's, Chupon's and Allo Ver's, whom vanilla's Gau never meets on
the Veldt. Skips without the
US ROM in rom/vanilla and the PR's tables in vanilla/.

    .venv/Scripts/python -m unittest tests.test_port_rages -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import ff6snes as S  # noqa: E402
import port_effects  # noqa: E402
import prdata as P  # noqa: E402

HAVE_DATA = os.path.exists(P.VANILLA_ROM) and os.path.exists(os.path.join(P.MASTER, "ability.csv"))


@unittest.skipUnless(HAVE_DATA, "needs the US ROM and the PR's tables")
class AddRages(unittest.TestCase):
    def test_the_three_the_game_has_no_row_for(self):
        rom, tables = S.Rom(P.VANILLA_ROM), {}
        before = P.Table("ability")
        self.assertEqual(sorted(port_effects.add_rages(rom, rom, {}, lambda *_: None)["ability"]), [987])   # Allo Ver, in a chest
        # a mod that also fields Siegfried, Chupon and Pugs (whose Rage no list ever shows)
        S.EXTENDED[id(rom.data)] = {"_image": rom.data, "formation_monsters": {0: [(e, 0, 0, True) for e in (55, 64, 255)]}}
        self.addCleanup(S.EXTENDED.pop, id(rom.data))
        changed = port_effects.add_rages(rom, rom, tables, lambda *_: None)
        self.assertEqual(sorted(changed["ability"]), [855, 864, 987])
        self.assertEqual(sorted(changed["monster"]), [56, 65, 188])
        content = {r["type_value"]: r for r in tables["content"].rows.values() if r["type_id"] == "4"}
        members = {}
        for r in tables["ability_random_group"]:
            members.setdefault(r["group_id"], []).append((int(r["ability_id"]), int(r["invocation_rate"])))
        for m in changed["monster"]:
            ability, monster = tables["ability"].rows[799 + m], tables["monster"].rows[m]
            self.assertEqual((ability["type_id"], ability["data_a"]), (before.rows[800]["type_id"], str(m)))
            self.assertEqual(content[str(799 + m)]["mes_id_name"], monster["mes_id_name"])
            attacks = members[monster["rage_ability_random_group_id"]]
            self.assertEqual((len(attacks), attacks[0][0], sum(rate for _a, rate in attacks)), (2, 1, 100))   # Fight first
        port_effects.port_rages(rom, rom, tables, lambda *_: None, (25, 75))   # a kept Rage takes the odds like the others
        rows = [r for r in tables["ability_random_group"] if r["group_id"] == tables["monster"].rows[56]["rage_ability_random_group_id"]]
        self.assertEqual([r["invocation_rate"] for r in rows], ["25", "75"])
        self.assertFalse(any(port_effects.add_rages(rom, rom, tables, lambda *_: None).values()))


if __name__ == "__main__":
    unittest.main()
