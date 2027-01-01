"""Offline tests for an FF IV mod's rooms: the levels one walks on, the ways in and out, the room files the stage writes and
the check that walks them (tools/ff4_rooms.py, ff4_ways.py, ff4_map_port.py, ff4_map_check.py).

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_ff4_rooms.py" -v

  * Levels: a wall between two levels, a bridge crossed over and under, a ledge; in the remaster's two layers with their
    changes one gets exactly to the cells one gets to on the SNES
  * RoomFile: objects put, changed and taken; the layer an object belongs to; ids
  * snes_path: a way that changes levels, none where the levels bar it
  * the worlds: changed land is drawn as the remaster's cell among the likeliest neighbours, land past its edge makes the map
    grow; a tile's new rules find a terrain; the picture list
  * vanilla as a mod changes no room of the game's, and every room it has none for is built (skipped without the ROM and the
    game's files)
"""
import collections
import json
import os
import sys
import tempfile
import types
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PR, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ff4_state import setUpModule  # noqa: E402,F401
import ff4_map_check as FC  # noqa: E402
import ff4_map_menu as MM  # noqa: E402
import ff4_map_port as MP  # noqa: E402
import ff4_rooms as FR  # noqa: E402
import ff4_worlds as WD  # noqa: E402
import ff4snes as F4  # noqa: E402
from prkit import room_walk as RW  # noqa: E402

VANILLA = F4.vanilla_rom_path()


def props(*rows):
    """A 32x32 map's first property bytes from a drawing: '.' wall, a digit the byte."""
    out = [[0] * FR.SIZE for _ in range(FR.SIZE)]
    for y, row in enumerate(rows):
        for x, c in enumerate(row):
            out[y][x] = 0 if c == "." else int(c)
    return out


def room_of(lv):
    """A remaster room of a map's levels, as MapPort.build lays its layers and layer changes."""
    grid = lambda n: {"type": "tilelayer", "name": n + "Collision", "width": 32, "height": 32,  # noqa: E731
                      "data": [0 if (x, y) in lv.collision_cells(n) else 1 for y in range(32) for x in range(32)]}
    number = {"Bottom": 0, "Ground": 1}
    objects = [{"name": n + "Object", "type": "objectgroup", "objects": [
        {"id": i, "x": x * 16, "y": y * 16, "width": 16, "height": 16, "properties": [
            {"name": "object_type", "value": RW.TO_LAYER}, {"name": "layer", "value": number[to]}]}
        for i, ((x, y), to) in enumerate(sorted(lv.switch[n].items()))]} for n in ("Bottom", "Ground")]
    return RW.Room({"layers": [grid("Bottom"), grid("Ground")]}, {"layers": objects})


class LiftedTest(unittest.TestCase):
    """A way through a wall: the picture stays, a whole tile of it lies over the walker's head."""

    def test_lifted(self):
        model = types.SimpleNamespace(_open=lambda stack, _solid: {1} if all(ref in ("half", "crown") for ref in stack) else set())
        for stack, want in ((("wall", 0, 0, 0, 0), ("wall", 0, 0, "wall", 0)), (("floor", 0, "wall", 0, "crown"), ("wall", 0, 0, "wall", "crown")),
                            (("floor", 0, 0, "wall", 0), None), (("wall", 0, "half", 0, "crown"), None), (("half", 0, 0, 0, 0), None)):
            self.assertEqual(FR.RoomModel.lifted(model, stack), want or stack)


class BlackTest(unittest.TestCase):
    """Where the SNES shows black, and a mod's pattern in it."""

    def test_redrawn(self):
        import numpy as np
        rock = np.full((16, 16, 4), 255, np.uint8)
        rock[:8, :, :3] = 16                    # (its upper half is the void)
        pattern, other = rock.copy(), rock.copy()
        pattern[:8, ::2, :3] = 200
        other[8:, :, :3] = 100
        self.assertTrue(FR.redrawn(rock, rock) and FR.redrawn(pattern, rock))
        self.assertFalse(FR.redrawn(other, rock))
        self.assertFalse(FR.redrawn(rock, np.zeros_like(rock)))     # (a clear tile has no darkness to fill)

    def test_dark(self):
        none, rock, shelf = (0, 0), (0, "rock"), (0, "shelf")
        model = lambda **black: types.SimpleNamespace(  # noqa: E731
            LAYERS=none, darkness=None, twin=lambda ref: ref, twins_ok=lambda stack: True, flat=lambda ref: ref == "rock",
            blacks=lambda: collections.Counter({{"none": none, "rock": rock, "shelf": shelf}[k]: n for k, n in black.items()}))
        for black, want in (({"none": 5, "rock": 3}, none), ({"none": 3, "rock": 3, "shelf": 4}, rock), ({"shelf": 9}, none), ({}, none)):
            self.assertEqual(FR.RoomModel.dark(model(**black)), want)


class RedrawnTest(unittest.TestCase):
    """What counts as another drawing: how a tile looks, not what one does on it."""

    def side(self, tiles, props):
        source = types.SimpleNamespace(tile=lambda _k, _layer, n: tiles.get(n, tiles[0]))
        maps = types.SimpleNamespace(tile_props=lambda _ts: [props.get(n, (0, 0)) for n in range(128)])
        return types.SimpleNamespace(source=source, plain=source, maps=maps)

    def setUp(self):
        clear = np.zeros((16, 16, 4), np.uint8)
        full = lambda v: np.full((16, 16, 4), (v, v, v, 255), np.uint8)  # noqa: E731
        dim = full(0)
        dim[:4, :, :3] = 40                     # (a black tile with a dim pattern: near black, and yet another drawing)
        self.van = {0: (full(0), clear), 1: (full(100), clear), 2: (full(150), clear), 3: (full(120), clear)}
        self.mod = {**self.van, 0: (dim, clear), 3: (full(200), clear)}

    def test_a_tile_with_only_other_properties_keeps_its_name(self):
        van, mod = self.side(self.van, {1: (1, 0)}), self.side(self.mod, {1: (1, 2), 0: (0, 2)})
        mod.van, mod.learned = van, types.SimpleNamespace(palette=lambda _ts, _pal: 0)
        names = FR.Rooms.names.__wrapped__(mod, 0)
        self.assertEqual((names[1], names[2]), (1, 2))
        self.assertEqual((names[0], names[3]), (0 + FR.NEW, 3 + FR.NEW))

    def test_cells_that_look_different(self):
        def rooms(tiles, cells):
            bg = [[2] * FR.SIZE for _ in range(FR.SIZE)]
            for (x, y), n in cells.items():
                bg[y][x] = n
            look = FR.Look(lambda n: tiles[n])
            return types.SimpleNamespace(look=lambda _m: look, cells=lambda _m: (bg, None, None))
        over = (self.mod[2][1], self.mod[2][0])     # (the same picture, but over the walkers)
        mod = {**self.van, FR.NEW: self.mod[0], 4: self.mod[2], 5: over}      # (as `names` calls them)
        port = types.SimpleNamespace(learned=types.SimpleNamespace(van=rooms(self.van, {(9, 9): 0})),
                                     rooms=rooms(mod, {(9, 9): FR.NEW, (3, 3): 1, (5, 5): 4, (7, 7): 5}))
        self.assertEqual(MP.MapPort._redrawn(port, 0), {(9, 9), (3, 3), (7, 7)})


class LevelsTest(unittest.TestCase):
    def same_walk(self, lv):
        room, number = room_of(lv), {"Bottom": 0, "Ground": 1}
        for at in (c for c in lv.states if not lv.p[c[1]][c[0]] & 4):       # (nobody is put on a bridge)
            mine = {(x, y) for _n, x, y in room.reach([(number[lv.grid(at)], *at)])}
            self.assertEqual(mine, FC.snes_walk(lv, at), at)

    def test_one_level_is_all_ground(self):
        lv = FR.Levels(props("111", "1.1", "111"))
        self.assertFalse(lv.two)
        self.assertEqual(lv.open["Bottom"], set())
        self.same_walk(lv)

    def test_levels_bar_a_step(self):
        # upper cells beside lower ones: no step between them but over the stairs (3)
        lv = FR.Levels(props("1112", "1..2", "1132"))
        self.assertTrue(lv.two)
        self.assertEqual(FC.snes_path(lv, [(2, 0)], (3, 0)), [(2, 0), (1, 0), (0, 0), (0, 1), (0, 2), (1, 2), (2, 2), (3, 2), (3, 1), (3, 0)])
        self.same_walk(lv)

    def test_stairs_open_on_entry_without_opening_the_whole_ledge(self):
        lv = FR.Levels(props("1112", "1..2", "1132"))
        room = room_of(lv)
        self.assertTrue(room.steps)
        for (layer, x, y), targets in room.steps.items():
            self.assertTrue(room.free(layer, x, y))
            for target in targets:
                self.assertTrue(room.free(target, x, y))
        self.assertFalse(room.free(1, 3, 0))
        self.assertFalse(room.free(0, 2, 0))
        self.assertNotIn((3, 2), lv.open["Ground"])
        self.assertEqual(lv.grid((3, 2)), "Bottom")

    def test_a_bridge_keeps_the_level(self):
        # the bridge (7) is crossed from side to side on the upper level and walked under on the lower
        lv = FR.Levels(props(".2.", "171", ".2."))
        self.assertEqual(FC.snes_walk(lv, (0, 1)), {(0, 1), (1, 1), (2, 1)})
        self.assertEqual(FC.snes_walk(lv, (1, 0)), {(1, 0), (1, 1), (1, 2)})
        self.assertEqual(FC.snes_path(lv, [(0, 1)], (1, 2)), [])
        self.same_walk(lv)


class RoomFileTest(unittest.TestCase):
    def test_arrivals_use_the_destination_even_when_both_floors_allow_entry(self):
        room = self.room({"Bottom": [0, 0, 0], "Ground": [1, 0, 0]})
        room.entry_only = {"Bottom": {(1, 0)}}
        grids = {name: data for name, _, data in room.standing_layers()}
        self.assertEqual(grids, {"BottomObject": [0, 1, 0], "GroundObject": [1, 0, 0]})
        self.assertTrue(room.is_open("Bottom", (1, 0)))

    def room(self, grids):
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: [os.remove(os.path.join(folder, f)) for f in os.listdir(folder)] and os.rmdir(folder))
        lay = [{"type": "tilelayer", "name": n + "Collision", "width": 3, "height": 1, "data": d} for n, d in grids.items()]
        for part, doc in (("collision", {"layers": lay}), ("entity_default", {"id": 1, "layers": []})):
            with open(os.path.join(folder, part + ".json"), "w", encoding="utf-8") as f:
                json.dump(doc, f)
        return MP.RoomFile("Map_1_2", 7, "map_1", folder)

    def test_objects_come_change_and_go(self):
        room = self.room({"Ground": [0, 0, 1]})
        room.add(MP.POINT, (1, 0), {"object_id": 4})
        door = room.add(MP.DOOR, (0, 0), {"map_id": 3, "point_id": 1})
        self.assertEqual((door["entity_id"], room.next_id((MP.POINT,))), (2, 5))
        (layer, o, p, at), = room.objects(MP.DOOR)
        self.assertEqual((layer, at, o["gid"], p["map_id"]), ("GroundObject", (0, 0), MP.GIDS[MP.DOOR], 3))
        room.set(o, map_id=9)
        self.assertEqual([p["map_id"] for _l, _o, p, _c in room.objects(MP.DOOR)], [9])
        self.assertEqual(MP.props(o)["map_id"], 9)
        room.remove(o)
        self.assertEqual([p["object_type"] for _l, _o, p, _c in room.objects()], [MP.POINT])
        self.assertEqual(room.touched, {"entity_default"})

    def test_an_object_belongs_to_the_layer_walked_on(self):
        room = self.room({"Bottom": [0, 1, 0], "Ground": [1, 0, 0]})
        self.assertEqual([room.object_layer((x, 0)) for x in range(2)], ["BottomObject", "GroundObject"])
        self.assertEqual(room.object_layers((2, 0)), ["BottomObject", "GroundObject"])

    def test_a_changed_cell_is_like_the_nearest_of_its_level(self):
        # the remaster walks the upper level on Bottom here
        room = self.room({"Bottom": [0, 1, 1], "Ground": [1, 0, 1]})
        was, now = FR.Levels(props("12.")), FR.Levels(props("121"))
        self.assertEqual(MP.MapPort.like_near(room, now, was, {(2, 0)}, (2, 0), 0, 0), {"Bottom": True, "Ground": False})


class DoorArrivalTest(unittest.TestCase):
    def test_return_through_occupied_door(self):
        door, landing = (14, 2), (14, 3)
        floor = {door, landing}
        doors = [(None, None, {}, door)]
        points = [(None, None, {"direction": 1 << MP.FW.DOWN}, landing)]
        room = types.SimpleNamespace(grids=lambda: ["Bottom"], objects=lambda kind: doors if kind == MP.DOOR else points,
                                     is_open=lambda layer, at: at in floor)
        arrival = MP.MapPort.npc_door_arrival
        for face in (MP.FW.UP, MP.FW.DOWN):
            self.assertEqual(arrival(room, door, face, {door}), (landing, MP.FW.DOWN))
            self.assertEqual(arrival(room, door, face, set()), (door, face))
            self.assertEqual(arrival(room, door, face, {door, landing}), (door, face))
        floor.remove(landing)
        self.assertEqual(arrival(room, door, MP.FW.DOWN, {door}), (door, MP.FW.DOWN))
        floor.add(landing)
        doors.append((None, None, {}, landing))
        self.assertEqual(arrival(room, door, MP.FW.DOWN, {door}), (door, MP.FW.DOWN))
        doors.clear()
        self.assertEqual(arrival(room, door, MP.FW.DOWN, {door}), (door, MP.FW.DOWN))

    def test_return_behind_shifted_stairs(self):
        floors = {"Ground": {(10, y) for y in range(1, 6)}}
        doors = [(None, None, {"map_id": 98}, (10, 2))]
        points = []
        room = types.SimpleNamespace(grids=lambda: floors, objects=lambda kind: doors if kind == MP.DOOR else points,
                                     is_open=lambda layer, at: at in floors[layer])
        arrival = MP.MapPort.stair_arrival
        self.assertEqual(arrival(room, (10, 1), {98}), (10, 3))
        self.assertEqual(arrival(room, (10, 1), {99}), (10, 1))
        points.append((None, None, {}, (10, 2)))
        self.assertEqual(arrival(room, (10, 1), {99}), (10, 3))
        self.assertEqual(arrival(room, (10, 2), {98}), (10, 2))
        floors["Ground"].add((11, 1))
        self.assertEqual(arrival(room, (10, 1), {98}), (10, 1))
        floors["Ground"].remove((11, 1))
        floors["Bottom"] = {(10, 3), (10, 4)}
        floors["Ground"].remove((10, 4))
        self.assertEqual(arrival(room, (10, 1), {98}), (10, 1))
        floors["Ground"].add((10, 4))
        doors.append((None, None, {"map_id": 99}, (10, 3)))
        self.assertEqual(arrival(room, (10, 1), {98}), (10, 1))

    def test_return_through_south_exit(self):
        # A walkable pocket on the far side has no other way out.
        floor = {(3, y) for y in range(8, 13)}
        room = types.SimpleNamespace(grids=lambda: ["Ground"], is_open=lambda layer, at: at in floor)
        arrival = MP.MapPort.door_arrival
        self.assertEqual(arrival(room, (3, 11), MP.FW.UP), (3, 10))
        self.assertEqual(arrival(room, (3, 11), MP.FW.DOWN), (3, 12))
        floor.add((4, 12))     # the usual side connects to a corridor
        self.assertEqual(arrival(room, (3, 11), MP.FW.UP), (3, 12))
        floor.remove((4, 12))
        floor.remove((3, 10))
        self.assertEqual(arrival(room, (3, 11), MP.FW.UP), (3, 12))


class SecretDoorTest(unittest.TestCase):
    """The shut doors events open, in a room without the remaster's story: every one has a script that takes away what
    shuts it, and the script the event finds is that one."""

    def test_doors(self):
        from unittest import mock
        E = MP.E
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: [os.remove(os.path.join(folder, f)) for f in os.listdir(folder)] and os.rmdir(folder))
        lay = [{"type": "tilelayer", "name": "BottomCollision", "width": 12, "height": 6, "data": [MP.SHUT] * 72}]
        tiles = [0] * 72
        tiles[12 + 1], tiles[12 + 2], tiles[24 + 1] = 57, 58, 60
        sheet = {"name": "walls", "image": "walls.png", "firstgid": 1, "tilecount": 256, "tiles": [{"id": 57, "animation": ["its own"]}]}
        drawn = {"tilesets": [sheet], "layers": [{"type": "tilelayer", "name": "BottomLayer", "width": 12, "height": 6, "data": tiles}]}
        for part, doc in (("collision", {"layers": lay}), ("entity_default", {"id": 1, "layers": []}), ("tilemap", drawn)):
            with open(os.path.join(folder, part + ".json"), "w", encoding="utf-8") as f:
                json.dump(doc, f)
        room = MP.RoomFile("Map_1_2", 7, "map_1", folder)
        stand = {"collision": True, "action_id": 0, "script_id": 0}
        for x in (1, 5, 9):
            room.add(MP.REGION, (x, 1), {"object_type": MP.REGION}, layer="BottomObject", px=(16 * x, 16, 32, 32))
        for at in ((1, 2), (2, 2), (0, 2)):     # a gate two cells wide (what is left of its two objects), and a pillar beside it
            room.add(MP.SPOT, at, {**stand, "entity_id": 0}, layer="BottomObject", name="Stand")
        bg1 = [[0] * MP.SIZE for _ in range(MP.SIZE)]
        bg1[2][4] = bg1[2][8] = E.SECRET_DOOR   # (the third is no door)
        scripts, port = {}, types.SimpleNamespace(rooms=types.SimpleNamespace(cells=lambda m: (bg1, None, None)), stats=collections.Counter(), R=None,
                                                  script=lambda room, name, doc, row: scripts.update({name: doc}))
        # a tile of the door another room of the game swings and this one's file says nothing about; its last one never moves
        elsewhere = {("walls", n): {"id": n, "animation": ["swings"]} for n in (56, 57, 99)}
        with mock.patch.object(MP, "swings", lambda _r, _g: elsewhere):
            MP.MapPort.secret_doors(port, 9, room, -3, -1)
        self.assertEqual({t["id"]: t["animation"] for t in room.docs["tilemap"]["tilesets"][0]["tiles"]}, {56: ["swings"], 57: ["its own"]})
        self.assertIn("tilemap", room.touched)
        self.assertEqual(port.stats["secret doors"], 2)
        by_cell = {at: p for _l, _o, p, at in room.objects(MP.SPOT)}
        self.assertEqual(by_cell[0, 2]["entity_id"], 0)
        gate, added = [by_cell[c]["entity_id"] for c in ((1, 2), (2, 2))], by_cell[5, 2]["entity_id"]
        self.assertEqual(len({*gate, added}), 3)
        grid = room.grids()["Bottom"]["data"]
        self.assertEqual({(i % 12, i // 12) for i, v in enumerate(grid) if v == MP.OPEN}, {(1, 1), (1, 2), (2, 1), (2, 2), (5, 1), (5, 2)})
        regions = {at: p["entity_id"] for _l, _o, p, at in room.objects(MP.REGION)}

        def moved(doc):
            self.assertEqual(doc["SystemFlag"]["KeepPlayerPuppet"], 0)
            code = doc["Mnemonics"]
            self.assertEqual({c["type"] for c in code[doc["Segments"][1]["EntryPoint"]:]}, {2})     # the puppets' own commands
            return [(c["operands"]["iValues"][1], code[c["operands"]["iValues"][2] + 1]["mnemonic"]) for c in code if c["mnemonic"] == "SetPuppet"]
        self.assertEqual(sorted(moved(d) for d in scripts.values()),
                         sorted([[(gate[0], "Hide"), (gate[1], "Hide"), (regions[1, 1], "PlayAnim")], [(added, "Hide"), (regions[5, 1], "PlayAnim")]]))

        theirs = json.loads(json.dumps(scripts[f"sc_s_1_2_door{gate[0]}"]))      # the remaster's own, which hides a switch that is gone
        next(c for c in theirs["Mnemonics"] if c["mnemonic"] == "SetPuppet")["operands"]["iValues"][1] = 77
        for name, doc in {**scripts, "sc_s_1_2": theirs}.items():
            with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(doc, f)
        objects = [("", "", *at, p) for _l, _o, p, at in room.objects()]
        with mock.patch.object(E, "room_dir", lambda _r: folder), mock.patch.object(E, "room_objects", lambda _r: objects):
            self.assertEqual(sorted(E.door_scripts("Map_1_2")), [(1, 1, f"sc_s_1_2_door{gate[0]}", None, 0), (5, 1, f"sc_s_1_2_door{added}", None, 0)])


class CheckTest(unittest.TestCase):
    def test_nobody_walks_through_a_chest_or_past_the_edge(self):
        chest = {"id": 1, "x": 16, "y": 0, "width": 16, "height": 16, "properties": [
            {"name": "object_type", "value": FC.CHEST}, {"name": "collision", "value": True}]}
        door = {"id": 2, "x": 0, "y": 16, "width": 16, "height": 16, "properties": [{"name": "object_type", "value": RW.GOTO_MAP}]}
        room = RW.Room({"layers": [{"type": "tilelayer", "name": "GroundCollision", "width": 3, "height": 2, "data": [0] * 6}]},
                       {"layers": [{"name": "GroundObject", "type": "objectgroup", "objects": [chest, door]}]})
        self.assertEqual(FC.Check.shut(room, 0, 0), {(1, 0)})
        self.assertEqual(FC.Check.shut(room, 0, 1), {(1, 0)})
        self.assertEqual(FC.Check.shut(room, 1, 0), {(1, 0), (0, 1)})       # (the door is past the west edge)
        self.assertNotIn((1, 1, 0), room.reach([(1, 0, 0)], shut={(1, 0)}))


class Table:
    def __init__(self, rows):
        self.rows = rows

    def set(self, i, k, v):
        self.rows[i][k] = v

    def add(self, values, copy_of=None, id=None):
        self.rows[id] = {**(self.rows[copy_of] if copy_of else {}), **values}


class WorldsTest(unittest.TestCase):
    @staticmethod
    def world(van, mod):
        w = WD.World.__new__(WD.World)
        w.n, w.van, w.mod, w.size = 0, np.array(van), np.array(mod), len(van)
        w.ruled, w.changed = set(), int((w.van != w.mod).sum())
        return w

    def test_changed_land_looks_like_its_neighbours_do(self):
        """Tile 1 is drawn as 10 beside water (0) and as 11 inland: new land takes the one that fits."""
        van = [[0] * 8 for _ in range(8)]
        for y in range(2, 5):
            for x in range(1, 4):
                van[y][x] = 1
        looks = np.array([[0 if not t else 11 if (y, x) == (3, 2) else 10 + 10 * (y - 2) + x for x, t in enumerate(row)] for y, row in enumerate(van)])
        mod = [list(row) for row in van]
        for y in range(2, 5):
            for x in range(5, 8):
                mod[y][x] = 1
        w = self.world(van, mod)
        self.assertFalse(w.beyond(8, 8, 0, 0))
        src, drawn, missing = w.sources(looks, 0, 0)
        self.assertEqual((int(drawn.sum()), dict(missing)), (9, {}))
        for y in range(2, 5):
            for x in range(5, 8):
                self.assertEqual(looks[tuple(src[y, x])], looks[y, x - 4], (x, y))
        self.assertEqual(tuple(src[0, 0]), (0, 0))

    def test_land_past_the_maps_edge_makes_it_grow(self):
        van = [[0] * 8 for _ in range(8)]
        van[1][1] = 1
        mod = [list(row) for row in van]
        mod[6][6] = 1
        w = self.world(van, mod)
        looks = np.where(np.array([row[:5] for row in van[:5]]) == 1, 7, 3)
        self.assertTrue(w.beyond(5, 5, 0, 0))
        src, drawn, _missing = w.sources(looks, 0, 0)
        self.assertEqual(src.shape, (8, 8, 2))
        self.assertEqual((looks[tuple(src[6, 6])], looks[tuple(src[7, 0])], int(drawn.sum())), (7, 3, 64 - 25))

    def test_a_tiles_new_rules_find_a_terrain(self):
        columns = lambda *on: {**{f"type{t}": 0 for t in (1, 2, 3)}, **{f"type_{t}": 0 for t in range(4, 33)}, **{c: 1 for c in on}}  # noqa: E731
        tables = {"transportation": Table({1: {"transportation_group_id": 1, "landing_group_id": 0}, 3: {"transportation_group_id": 3, "landing_group_id": 2},
                                           7: {"transportation_group_id": 7, "landing_group_id": 6}}),
                  "transportation_group": Table({1: columns("type_6"), 3: columns("type_6", "type_16", "type_19", "type_11"), 7: columns("type_6", "type_11")}),
                  "landing_group": Table({2: columns("type_6"), 6: columns()}),
                  "foot_information": Table({t: {"type_id": t, "battle_background_asset_id": 8} for t in (6, 11, 16, 19, 28)})}
        class Mod:
            table = staticmethod(tables.get)
        t = WD.Terrains(Mod, print)
        self.assertEqual(t.ruled(19, (0xA0, 0x40), (0xA0, 0x44)), 19)       # (nothing the vehicles go by)
        self.assertEqual(t.ruled(19, (0xA0, 0x40), (0xA4, 0x40)), 11)       # the black chocobo flies over it now
        new = t.ruled(6, (0xB7, 0x54), (0xB7, 0x44))                        # no ship lands there any more
        self.assertEqual(new, WD.SPARE[0])
        self.assertEqual((t.enters(new), t.lands(new), t.lands(6)), (t.enters(6), {3: 0, 7: 0}, {3: 1, 7: 0}))

    def test_the_picture_list(self):
        class Mod:
            table = staticmethod({"gps": Table({1: {"map_id": 1, "asset_name": "world1"}, 6: {"map_id": 800, "asset_name": "world1"},
                                                2: {"map_id": 2, "asset_name": "world2"}})}.get)
        w = WD.Worlds.__new__(WD.Worlds)
        src = np.stack(np.meshgrid(np.arange(2), np.arange(6), indexing="ij"), -1)
        src[0, 1:4] = (1, 2), (1, 3), (1, 4)
        src[1, 3:] = (0, 0)
        w.mm, w.cells = Mod, {"world1": (6, 2, src)}
        with tempfile.TemporaryDirectory() as tmp:
            w.write(tmp)
            with open(os.path.join(tmp, "world_pictures.json"), encoding="utf-8") as f:
                doc = json.load(f)
        self.assertEqual(doc, {"maps": {"1": "world1", "800": "world1"},
                               "pictures": {"world1": {"was": [6, 2], "is": [6, 2], "runs": [[0, 1, 3, 1, 2, 1], [1, 3, 3, 0, 0, 0]]}}})


class SpiresTest(unittest.TestCase):
    def test_spires_are_found_and_put_together(self):
        world = np.zeros((16, 16), int)
        for (x, y), run in {(3, 2): (0x30, 0x40, 0x41, 0x32), (5, 12): (0x30, 0x40, 0x40, 0x40, 0x41, 0x32), (8, 3): (0x30, 0x40)}.items():
            for k, t in enumerate(run):
                world[(y + k) % 16, x] = t
        found = WD.spires(world)
        self.assertEqual([s[:2] for s in found], [(3, 2), (5, 12)])      # (the last one has no foot; the second goes round the edge)
        self.assertEqual(WD.spire_parts(found[0][2]), [(0, 16, 16, 16, 0, 0), (0, 32, 16, 16, 0, 16), (0, 48, 16, 16, 0, 32), (0, 64, 16, 16, 0, 48)])
        self.assertEqual([p[1] for p in WD.spire_parts(found[1][2])], [0, 16, 32, 16, 48, 64])

    @unittest.skipUnless(os.path.isdir(MP.E.GAME_DIR), "needs the game's files")
    def test_the_grounds_load_script(self):
        """Each picture swings by its flag alone; the parts it calls stay where they were."""
        def read(name):
            with open(os.path.join(MP.E.room_dir(name), f"sc_map_{name[4:]}.json"), encoding="utf-8-sig") as f:
                return json.load(f)
        doc, was = WD.ground_script(read("Map_10010")), read("Map_10010")
        cmds, end = doc["Mnemonics"], was["Segments"][0]["Count"]
        self.assertEqual((len(cmds), cmds[end:]), (len(was["Mnemonics"]), was["Mnemonics"][end:]))

        def run(*on):
            at, out = 0, []
            while cmds[at]["mnemonic"] != "Exit":
                o = cmds[at]["operands"]
                if cmds[at]["mnemonic"] == "Branch" and (o["iValues"][0] in on) == bool(o["iValues"][1]):
                    at = o["iValues"][2]
                    continue
                if cmds[at]["mnemonic"] in ("Call", "ChangeGpsData", "SetEntities"):
                    out.append(o["sValues"][0] or o["iValues"][0])
                at += 1
            return out
        call = {s["Label"]: s["EntryPoint"] for s in was["Segments"]}
        self.assertEqual(run(), [1, "ev_e_0015_1"])
        self.assertEqual(run(7), [1, 4, call["stop"], "ev_e_0015_1"])
        self.assertEqual(run(7, 14, 44), [1, 4, call["stop"], "ev_e_0015_2", call["damu_wall"], 5, call["Open"]])
        moon = WD.plain_script(read("Map_10030"))["Mnemonics"]
        self.assertEqual([c["mnemonic"] for c in moon[:3]], ["Nop", "ChangeGpsData", "Exit"])


class MapMenuTest(unittest.TestCase):
    def test_ways_side_by_side_are_one_place(self):
        ways = [((10, 10), 4), ((11, 10), 4), ((10, 14), 4), ((12, 12), 5), ((13, 13), 4)]
        self.assertEqual(MM.clusters(ways), [(4, [(10, 10), (11, 10), (13, 13)]), (4, [(10, 14)]), (5, [(12, 12)])])

    def test_the_known_places_list(self):
        menu = MM.MapMenu.__new__(MM.MapMenu)
        menu.visited = {60: [180], 4: [133]}
        with tempfile.TemporaryDirectory() as tmp:
            menu.write(tmp)
            with open(os.path.join(tmp, "map_menu.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"visited": {"4": [133], "60": [180]}})


class PassagesTest(unittest.TestCase):
    def test_a_passage_is_marked_as_the_remaster_marks_it(self):
        """Learned from one room; a stretch like it is marked, a changed cell by what it is now, a lone look-alike isn't."""
        import ff4_passages as FH
        wall, way = 5, 9

        class Maps:
            def __init__(self, cells):
                self.cells = cells

            def map(self, _m):
                return 3, self.cells, None, b""

            def tile_props(self, _tileset):
                return [(3 if t == way else 0, 0) for t in range(128)]

        def room(*ways):
            return [[way if (x, y) in ways else wall for x in range(32)] for y in range(32)]
        hall = [(x, 10) for x in range(4, 10)]
        old = room(*hall)
        p = FH.Passages.__new__(FH.Passages)
        p.maps, p.van, p.seen = Maps(room(*[(x + 8, 20) for x, _y in hall])), Maps(old), collections.defaultdict(collections.Counter)
        marked = {(x, y) for x in range(4, 10) for y in (9, 10)}
        for y in range(32):
            for x in range(32):
                p.seen[FH.around(3, old, x, y)][(x, y) in marked] += 1
        self.assertEqual(p.cells(0), {(x + 8, y + 10) for x, y in marked})
        self.assertEqual(p.cells(0, kept=marked | {(0, 0)}), {(x + 8, y + 10) for x, y in marked} | {(0, 0)})
        p.maps = Maps(old)
        self.assertEqual(p.cells(0, kept={(1, 1)}), {(1, 1)})
        self.assertEqual(FH.marks(FH.document(12, 11, marked)), marked)


class UnchangedFileTest(unittest.TestCase):
    def test_a_file_left_as_it_was_is_known(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "damage.json"), "w", encoding="utf-8") as f:
                json.dump({"a": [1]}, f)
            room = MP.RoomFile("Map_1_1", 1, "map_1", tmp)
            doc = room.doc("damage")
            self.assertTrue(room.as_was("damage"))
            doc["a"].append(2)
            self.assertFalse(room.as_was("damage"))
            room.docs["tilemap"] = {}
            self.assertFalse(room.as_was("tilemap"))        # (the game has no such file)


@unittest.skipUnless(os.path.exists(VANILLA) and os.path.isdir(MP.E.GAME_DIR), "needs FF II's ROM and the game's files")
class VanillaTest(unittest.TestCase):
    def test_vanilla_as_a_mod_keeps_the_games_rooms(self):
        import port_ff4
        with open(VANILLA, "rb") as f:
            van = f.read()
        with tempfile.TemporaryDirectory() as out:
            p = port_ff4.Port(van, "VanillaTest", van, out=out, combat="snes")
            mp = MP.MapPort(p)
            plan = mp.plan()
            mp.place = collections.defaultdict(list, {m: [tuple(r[:4]) for r in rows] for m, rows in MP.E.alignment().items()})
            was = {t: {i: dict(r) for i, r in p.mm.table(t).rows.items()} for t in ("gps_point", "shop_sign", "treasure_box")}
            menu = MM.MapMenu(mp, lambda line: None)
            menu.run()
            for t in ("gps_point", "shop_sign"):
                self.assertEqual(was[t], p.mm.table(t).rows, t)
            self.assertLessEqual(sum(r != was["treasure_box"][i] for i, r in p.mm.table("treasure_box").rows.items()), 5)
        self.assertEqual((menu.visited[4], menu.visited[60]), ([133], [180]))       # (Baron's and the Giant's, as their rooms' scripts set)
        kept = {m for m, rows in MP.E.alignment().items() if any(MP.E.room_size(r[1])[0] for r in rows)}
        self.assertEqual(collections.Counter(how for m, (how, _r, _c) in plan.items() if m in kept), {"same": len(set(plan) & kept)})
        self.assertEqual({how for m, (how, _r, _c) in plan.items() if m not in kept}, {"build"})
        # map 258's third chest, at the end of a hidden passage the remaster has no cells for: another thing in it calls for the room
        rows, chests = plan[258][1], mp.chests
        self.assertFalse(mp._outside(258, rows, set()))
        mp.chests = lambda m, vanilla=False: [c if vanilla or c[:2] != (25, 5) else (*c[:2], 1, None, *c[4:]) for c in chests(m, vanilla)]
        self.assertTrue(mp._outside(258, rows, set()))


if __name__ == "__main__":
    unittest.main()
