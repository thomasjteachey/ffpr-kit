"""tools/room_levels.py: which level of a room the party reaches a cell on, and a mod's objects put on it."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import room_levels as L  # noqa: E402

ROOM = "map_x/Assets/GameAssets/Serial/Res/Map/Map_1/Map_1_1"
W = 6


def thing(i, kind, x, y, gid=False, **props):
    o = {"id": i, "name": f"o{i}", "x": x * 16, "y": (y + gid) * 16,
         "properties": [{"name": k, "value": v} for k, v in dict(props, object_type=kind).items()]}
    return dict(o, gid=1) if gid else o


def entity(**layers):
    return {"layers": [{"name": "object", "type": "group", "layers": [
        {"id": n, "name": name, "type": "objectgroup", "objects": objects} for n, (name, objects) in enumerate(layers.items())]}]}


def collision(**grids):
    return {"width": W, "layers": [{"name": name, "type": "tilelayer", "width": W,
                                    "data": [int(c == "#") for row in rows for c in row]} for name, rows in grids.items()]}


# The party comes in at (0, 1) on the ground; the switch at (2, 1) leads up to the gallery on the right
GROUND = ("######", "...###", "######")
UPPER = ("######", "##....", "######")
VANILLA = dict(GroundObject=[thing(1, 0, 0, 1), thing(2, 4, 2, 1)], UpperObject=[thing(3, 3, 5, 1)])


class RoomLevels(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.mod, self.vanilla = (os.path.join(self.dir.name, n) for n in ("mod", "vanilla"))

    def write(self, root, name, doc):
        folder = os.path.join(root, *ROOM.split("/"))
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            json.dump(doc, f)

    def place(self, vanilla, grids, **added):
        self.write(self.vanilla, "entity_default.json", entity(**vanilla))
        if grids:
            self.write(self.vanilla, "collision.json", collision(**grids))
        self.write(self.mod, "entity_default.json",
                   entity(**{n: vanilla.get(n, []) + added.get(n, []) for n in {**vanilla, **added}}))
        moved = L.place(self.mod, self.vanilla, log=lambda *a: None)
        with open(os.path.join(self.mod, *ROOM.split("/"), "entity_default.json"), encoding="utf-8") as f:
            where = {o["id"]: layer["name"] for layer, o, _, _ in L._objects(json.load(f))}
        return {m[1]: (m[4], m[5]) for m in moved}, where

    def test_objects_go_to_the_level_the_party_is_on(self):
        moved, where = self.place(VANILLA, dict(GroundCollision=GROUND, UpperCollision=UPPER),
                                  GroundObject=[thing(10, 3, 4, 1), thing(11, 6, 4, 0, gid=True), thing(12, 7, 0, 0, gid=True)],
                                  UpperObject=[thing(13, 2, 1, 1), thing(14, 6, 4, 2, gid=True)])
        self.assertEqual(moved, {10: ("GroundObject", "UpperObject"), 11: ("GroundObject", "UpperObject"),
                                 13: ("UpperObject", "GroundObject")})
        self.assertEqual(where, {1: "GroundObject", 2: "GroundObject", 3: "UpperObject", 10: "UpperObject", 11: "UpperObject",
                                 12: "GroundObject", 13: "GroundObject", 14: "UpperObject"})
        self.assertEqual(L.place(self.mod, self.vanilla, log=lambda *a: None), [])      # a second pass has nothing to do

    def test_the_games_own_and_unreached_objects_stay(self):
        vanilla = dict(VANILLA, GroundObject=VANILLA["GroundObject"] + [thing(4, 6, 4, 0)])
        moved, _ = self.place(vanilla, dict(GroundCollision=GROUND, UpperCollision=("......",) + UPPER[1:]),
                              GroundObject=[thing(10, 6, 0, 5)])
        self.assertEqual(moved, {})

    def test_a_cell_a_script_opens_is_floor(self):
        self.write(self.mod, "sc_open.json", {"Mnemonics": [{"operands": {"sValues": ["KIT:tiles 3,1=a.b:0"]}}]})
        wall = ("######", "##.#..", "######")
        moved, _ = self.place(VANILLA, dict(GroundCollision=GROUND, UpperCollision=wall), GroundObject=[thing(10, 3, 4, 1)])
        self.assertEqual(moved, {10: ("GroundObject", "UpperObject")})

    def test_an_arrival_of_the_mods_own_leads_on(self):
        apart = ("######", "...#..", "######")
        moved, _ = self.place(VANILLA, dict(GroundCollision=apart, UpperCollision=("######",) * 3),
                              UpperObject=[thing(10, 0, 4, 1), thing(11, 3, 5, 1)])
        self.assertEqual(moved, {10: ("UpperObject", "GroundObject"), 11: ("UpperObject", "GroundObject")})

    def test_a_world_map_without_walls_of_its_own(self):
        moved, where = self.place(dict(BottomObject=[thing(1, 0, 0, 1)]), None, GroundObject=[thing(10, 3, 4, 1)])
        self.assertEqual(moved, {10: ("GroundObject", "BottomObject")})
        self.assertEqual(where, {1: "BottomObject", 10: "BottomObject"})


if __name__ == "__main__":
    unittest.main()
