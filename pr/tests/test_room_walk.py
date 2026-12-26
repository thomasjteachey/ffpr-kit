"""prkit/room_walk.py: walking a room's collision and following doors from room to room, on small made-up rooms.

    .venv/Scripts/python -m unittest tests.test_room_walk -v
"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
from prkit import room_walk as W  # noqa: E402

CHARS = {".": 0, "#": 1, "R": 3, "L": 5}


def tiles(rows, layer="GroundCollision"):
    return {"layers": [{"type": "tilelayer", "name": layer, "width": len(rows[0]), "height": len(rows),
                        "data": [CHARS[c] for r in rows for c in r]}]}


def obj(i, kind, x, y, **p):
    p = dict(p, object_type=kind)
    return {"id": i, "name": "o", "x": 16 * x, "y": 16 * (y + 1), "width": 16, "height": 16, "gid": 1,
            "properties": [{"name": k, "value": v} for k, v in p.items()]}


def entities(*objects):
    return {"layers": [{"type": "objectgroup", "name": "GroundObject", "objects": list(objects)}]}


class Walk(unittest.TestCase):
    def test_a_wall_stops_the_walk_and_an_opened_cell_lets_it_through(self):
        room = W.Room(tiles(["...#..."]), entities())
        self.assertEqual({(1, 0, 0), (1, 1, 0), (1, 2, 0)}, room.reach([(1, 0, 0)]))
        self.assertIn((1, 6, 0), room.reach([(1, 0, 0)], opened=[(3, 0)]))

    def test_the_game_counts_cells_from_the_corner_of_the_part_it_shows(self):
        shown = obj(1, W.MAP_RANGE, 2, 1)
        shown.update(width=48, height=32, y=48)        # cells 2-4 across and 1-2 down
        room = W.Room(tiles(["......"] * 4), entities(shown))
        self.assertEqual((0, 0), room.in_game(2, 1))
        self.assertEqual((2, 1), room.in_game(4, 2))
        self.assertEqual((5, 2), room.in_game(5, 2))   # outside it: the map's own
        self.assertEqual((4, 2), W.Room(tiles(["......"] * 4), entities()).in_game(4, 2))
        beside = {"layers": [{"type": "objectgroup", "name": "MinimapObject", "objects": [shown]}]}
        self.assertEqual((2, 1), W.Room(tiles(["......"] * 4), beside).in_game(4, 2))

    def test_an_object_layer_named_like_a_tile_layer_is_read(self):
        doc = entities(obj(1, W.GOTO_MAP, 2, 0))
        for name, layer in (("GroundLayer", 1), ("UpperOject", 2), ("MinimapObject", None), (None, None)):
            doc["layers"][0]["name"] = name
            self.assertEqual([layer] if layer else [], [n for n, _, _ in W.Room({}, doc).objects], name)

    def test_half_a_cell_blocks_one_way_through_it(self):
        room = W.Room(tiles([".R."]), entities())      # its right half is a wall
        self.assertEqual({(1, 0, 0), (1, 1, 0)}, room.reach([(1, 0, 0)]))

    def test_a_tile_object_stands_on_the_cell_above_its_corner(self):
        self.assertEqual([(3, 2)], W.cells(obj(1, W.GOTO_MAP, 3, 2)))

    def test_a_door_in_a_wall_is_touched_from_beside(self):
        room = W.Room(tiles(["..#"]), entities())
        area = room.reach([(1, 0, 0)])
        self.assertTrue(W.touches(area, 1, obj(1, W.GOTO_MAP, 2, 0)))
        self.assertFalse(W.touches(area, 0, obj(1, W.GOTO_MAP, 2, 0)))


class Rooms(unittest.TestCase):
    def world(self, rooms, links=None, layers=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for m, (rows, objects) in rooms.items():
            os.makedirs(os.path.join(tmp.name, str(m)))
            for name, doc in (("collision", tiles(rows)), ("entity_default", entities(*objects))):
                with open(os.path.join(tmp.name, str(m), name + ".json"), "w", encoding="utf-8") as f:
                    json.dump(doc, f)
        return W.World(lambda m: [os.path.join(tmp.name, str(m))], links, layers)

    def test_doors_are_followed_and_a_door_to_nowhere_is_named(self):
        w = self.world({1: (["..."], [obj(7, W.GOTO_MAP, 2, 0, map_id=2, point_id=5),
                                      obj(8, W.GOTO_MAP, 0, 0, map_id=2, point_id=6)]),
                        2: (["...#."], [obj(1, W.POINT_IN, 1, 0, object_id=5)])})
        reached, broken = w.explore([(1, 1, 1, 0)])
        self.assertEqual({(1, 0, 0), (1, 1, 0), (1, 2, 0)}, reached[2])
        self.assertEqual([(1, 8, (2, 6))], broken)

    def test_an_arrival_inside_a_wall_is_a_door_to_nowhere(self):
        w = self.world({1: (["."], [obj(7, W.GOTO_MAP, 0, 0, map_id=2, point_id=5)]),
                        2: (["#"], [obj(1, W.POINT_IN, 0, 0, object_id=5)])})
        self.assertEqual([(1, 7, (2, 5))], w.explore([(1, 1, 0, 0)])[1])

    def test_a_script_moves_the_party_on_from_its_arrival(self):
        w = self.world({1: (["."], [obj(7, 2, 0, 0, script_id=9)]),
                        2: ([".#."], [obj(1, W.POINT_IN, 0, 0, object_id=5)])},
                       links=lambda p: [(2, 5, [("by", 2, 0)])] if p["script_id"] == 9 else [])
        self.assertEqual({(1, 2, 0)}, w.explore([(1, 1, 0, 0)])[0][2])

    def test_a_door_that_changes_the_story_opens_another(self):
        """Room 1's door leads to 3 once the lever's room 2 was seen; 2's way back is a door in a story layer."""
        def links(p, story):
            return [(2, 5, (), 1)] if p["script_id"] == 8 else [(3, 5, (), story)] if story else []
        w = self.world({1: ([".."], [obj(8, 2, 0, 0, script_id=8), obj(9, 2, 1, 0, script_id=9), obj(1, W.POINT_IN, 0, 0, object_id=5)]),
                        2: (["."], [obj(1, W.POINT_IN, 0, 0, object_id=5)]),
                        3: (["."], [obj(1, W.POINT_IN, 0, 0, object_id=5)])}, links,
                       lambda m: [entities(obj(1, W.GOTO_MAP, 0, 0, map_id=1, point_id=5))] if m == 2 else [])
        reached, broken = w.explore([(1, 1, 0, 0)], story=0)
        self.assertEqual(({(1, 0), (2, 1), (1, 1), (3, 1)}, []), (set(reached), broken))


if __name__ == "__main__":
    unittest.main()
