"""The plugin AI's formation changes (F2): which parties they bring in, and a story fight whose own script goes on."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import port_ai as PA
import port_encounters as E
import port_monster_ext as X

# formation -> [(monster, cell, shown)]; monster 7's counter changes 40 to 41, or to 42 which no party stands for
FIGHTS = {40: [(7, 0, True)], 41: [(8, 0, True), (9, 1, True)], 42: [(9, 0, True)], 43: [(7, 2, False), (3, 0, True)]}
SCRIPTS = {7: ([("attack", (0xEE,))], [("formation", (0, 41, 0x80)), ("formation", (0, 42, 0))])}


class Routes(unittest.TestCase):
    def setUp(self):
        for p in (patch.object(E, "formation", lambda rom, f, include_hidden=False: [m for m in FIGHTS.get(f, []) if m[2] or include_hidden]),
                  patch.object(E, "first_party_id", lambda f: 2000 + f),
                  patch.object(PA.A, "script", lambda rom, e: SCRIPTS.get(e, ([], [])))):
            p.start()
            self.addCleanup(p.stop)

    def routes(self, on=True, **more):
        # members: [monster, cell, 1 = shown from the start]
        sa = {"formations": {500: 40, 541: 41, 2041: 41, 2141: 41, 542: 42}, "party_slots": {541, 2041, 2141, 542},
              "party_members": {541: [[8, 0, 1]], 2041: [[8, 0, 1], [9, 1, 1]], 2141: [[9, 0, 1], [8, 1, 1]], 542: [[3, 0, 1]]}, **more}
        with patch.object(PA, "profile_setting", lambda name, default=None: on if name == "snes_ai_formation_routes" else default):
            PA.formation_routes(None, sa, [7])
        return sa.get("formation_changes")

    def test_the_party_with_the_formations_monsters(self):
        # from both fights the monster is in (hidden in one); 541 lacks a monster, 542 has another: no route to 42
        self.assertEqual(self.routes(), {40: {41: 2041}, 43: {41: 2041}})
        self.assertIsNone(self.routes(on=False))

    def test_a_mods_own_route_wins(self):
        self.assertEqual(self.routes(formation_changes={40: {41: 30712}}), {40: {41: 30712}, 43: {41: 2041}})

    def test_the_targets(self):
        self.assertEqual(PA.formation_targets(SCRIPTS[7][1]), {41, 42})


class Cells(unittest.TestCase):
    @staticmethod
    def row(*mons):
        r = {f"monster{k}{c}": "0" for k in range(1, 10) for c in ("", "_x_position", "_y_position", "_group")}
        for cell, m in mons:
            r.update({f"monster{cell}": str(m), f"monster{cell}_x_position": str(cell * 10)})
        return r

    def test_a_fight_that_keeps_its_script_keeps_its_places(self):
        fight = self.row((1, 334), (3, 334), (9, 260))
        row = self.row((1, 334), (4, 334), (7, 2424))
        X.in_their_cells(row, fight, {260: 2424})
        self.assertEqual({k: v for k, v in row.items() if v != "0"},
                         {k: ("2424" if v == "260" else v) for k, v in fight.items() if v != "0"})

    def test_another_line_up_stays_as_it_is(self):
        fight, row = self.row((1, 334), (9, 260)), self.row((4, 334), (5, 334), (7, 2424))
        X.in_their_cells(row, fight, {260: 2424})
        self.assertEqual(row, self.row((4, 334), (5, 334), (7, 2424)))


if __name__ == "__main__":
    unittest.main()
