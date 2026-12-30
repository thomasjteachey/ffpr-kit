"""Offline tests for an FF IV mod's people: one object for every SNES NPC, dressed as its look byte says, and none of the
remaster's own (tools/ff4_people.py, ff4_sprites.py, SnesPort.dress_person).

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_ff4_people.py" -v
"""
import collections
import json
import os
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PR, "tools"))
import ff4_people as FP  # noqa: E402
import ff4_sprites as FS  # noqa: E402
import ff4snes as F4  # noqa: E402
import snes_event_common as C  # noqa: E402
import snes_port  # noqa: E402

VANILLA = F4.vanilla_rom_path()


def values(o):
    return {p["name"]: p["value"] for p in o["properties"]}


class WhatStays(unittest.TestCase):
    def test_room_and_story(self):
        self.assertTrue(FP.stays({"object_type": FP.CHEST}, ""))
        self.assertTrue(FP.stays({"object_type": FP.DOOR}, ""))
        self.assertTrue(FP.stays({"object_type": FP.EFFECT}, "ef_ff4_m_001"))      # a torch
        self.assertFalse(FP.stays({"object_type": FP.EFFECT}, "ef_ff4_e_001"))     # a scene's light
        for kind in (2, FP.SPOT, FP.PERSON, 10, FP.AREA, 17, 21):
            self.assertFalse(FP.stays({"object_type": kind}, ""), kind)

    def test_a_visit_is_kept(self):
        def m(name, i=(), s=()):
            return {"mnemonic": name, "operands": {"iValues": [*i], "rValues": [], "sValues": [*s]}}
        script = {"Mnemonics": [m("Nop"), m("SetFlag", [170], [FP.VISITED]), m("SetFlag", [3], ["ScenarioFlag1"]), m("SetEntities", s=["ev_e_1"]), m("Exit")]}
        marks = FP.visits(script)
        self.assertEqual([x["operands"]["iValues"] for x in marks], [[170]])
        out = FP.load_script({"Mnemonics": [m("Nop"), m("Exit")]}, marks)
        self.assertEqual([x["mnemonic"] for x in out["Mnemonics"]], ["Nop", "SetFlag", "Exit"])
        self.assertEqual(out["Segments"][0]["Count"], 3)
        self.assertEqual(FP.visits(None), [])


class OneUse(unittest.TestCase):
    """A figure that is a thing in a story layer and somebody of the mod's: the game loads it once, as the first of the two."""
    def port(self, folder, scripts=None):
        class Room:
            name, group, cleared, source = "Map_1_2", "map_1", True, folder
        Room.folder, Room.scripts = "Map_1", scripts or {}
        table = types.SimpleNamespace(rows={7: {"asset_name": "mo_a"}, 8: {"asset_name": "mo_b"}})
        port = types.SimpleNamespace(files={"Map_1_2": Room}, wrote=[], doc={"map": [{"name": "Map_1_2", "entity": [{"name": "ev_e_1"}, {"name": "ev_e_2"}]}]})
        port.mm = types.SimpleNamespace(table=lambda _n: table, asset=lambda group, path, doc: port.wrote.append((group, path)))
        port.package = lambda room: port.doc
        return port

    def test_the_layer_goes(self):
        def layer(kind, look):
            o = {"properties": [{"name": "object_type", "type": "int", "value": kind}, {"name": "asset_id", "type": "int", "value": look}]}
            return {"layers": [{"type": "objectgroup", "name": "BottomObject", "objects": [o]}]}
        with tempfile.TemporaryDirectory() as d:
            for name, doc in (("ev_e_1", layer(FP.SPOT, 7)), ("ev_e_2", layer(FP.PERSON, 7))):
                with open(os.path.join(d, name + ".json"), "w", encoding="utf-8") as f:
                    json.dump(doc, f)
            port = self.port(d)
            self.assertEqual(FP.one_use(port, {8}), [])
            self.assertEqual(port.wrote, [])
            self.assertEqual(FP.one_use(port, {7, 8}), [("Map_1_2", "ev_e_1")])
            self.assertEqual([e["name"] for e in port.doc["map"][0]["entity"]], ["ev_e_2"])
            self.assertEqual(len(port.wrote), 1)
            scene = {"Mnemonics": [{"operands": {"sValues": ["ev_e_1"]}}]}
            with self.assertRaises(ValueError):
                FP.one_use(self.port(d, {"sn_x": scene}), {7})


class Palettes(unittest.TestCase):
    def test_a_character_s_own(self):
        self.assertEqual(FS.palette(3, 0x0C, bytes(13)), ("p", 2))

    def test_two_pairs_of_the_map(self):
        props = bytes([0, 0, 0, 0, 0, 0, 0x53, 0, 0, 0, 0, 0, 0])
        self.assertEqual([FS.palette(0x15, k << 2, props) for k in range(4)], [("n", 6), ("n", 7), ("n", 10), ("n", 11)])


class Dressed(unittest.TestCase):
    """dress_person's objects."""

    def dress(self, **row):
        r = {"entity": 9001, "look": 12, "talks": True, "facing": 1, "x": 3, "y": 4, **row}
        layer, grounds = {"objects": []}, {}
        o = C.npc_object(r["x"], r["y"], r["entity"], r["look"], 4, 0, "x")
        snes_port.SnesPort.dress_person(snes_port.SnesPort, o, r, layer, grounds, {"grounds": [[2, 3, [0b111, 0b101]]]})
        return values(o), layer["objects"]

    def test_who_stands(self):
        v, _ = self.dress()
        self.assertEqual((v["direction"], v["move_type"], v["idling"], v["eye_contact"], v["turn_around"], v["action_id"]), (2, 0, False, False, False, 2))

    def test_who_turns_and_steps(self):
        v, _ = self.dress(turns=True, steps=True, talks=False, facing=3)
        self.assertEqual((v["direction"], v["move_type"], v["idling"], v["eye_contact"], v["turn_around"], v["action_id"]), (8, 1, True, True, True, 0))

    def test_who_wanders(self):
        v, others = self.dress(ground=0, speed=0)
        self.assertEqual(v["move_type"], 2)
        area, = others
        self.assertEqual((area["x"], area["y"], area["width"], area["height"]), (32, 48, 48, 32))
        self.assertEqual(values(area), {"entity_id": 0, "object_id": v["link_object_id"], "object_type": FP.AREA})

    def test_what_nobody_sees(self):
        v, _ = self.dress(body="spot", look=0)
        self.assertEqual((v["object_type"], v["collision"], v["asset_id"], v["action_id"]), (FP.SPOT, True, 0, 2))
        v, _ = self.dress(body="effect", look=268, talks=False)
        self.assertEqual((v["object_type"], v["collision"], v["asset_id"]), (FP.EFFECT, False, 268))


@unittest.skipUnless(VANILLA and os.path.exists(VANILLA), "no FF IV ROM")
class TheGamesOwn(unittest.TestCase):
    """The original game's people, by its own ROM."""

    @classmethod
    def setUpClass(cls):
        import ff4_ways as FW
        with open(VANILLA, "rb") as f:
            cls.data = f.read()
        cls.data = cls.data[len(cls.data) % 0x8000:]
        cls.people = FP.People(cls.data, FW.World(cls.data), cls.data)

    def test_every_one_has_a_look(self):
        """Nobody of the game's own needs a repainting but three things and one man of scenes the remaster plays another way."""
        scenes = {(0x44, 10), (0x44, 15), (0x2B, 3), (0x37, 2)}
        for m in self.people.rom.npc_rows():
            for p in self.people.of(m):
                look = self.people.looks.of(p.sprite, p.palette)
                if look is not None and (p.sprite, p.palette[1]) not in scenes:
                    self.assertLess(look[2], FP.FAR, (m, p))

    def test_a_wanderer_s_ground(self):
        """It holds the cell it starts on, and only cells like that one."""
        seen = collections.Counter()
        for m in self.people.rom.npc_rows():
            for p in self.people.of(m):
                if p.wanders and p.x < FP.SIZE and p.y < FP.SIZE:
                    cells, tiles = self.people.ground(m, p.x, p.y), self.people.world.tiles(m)
                    self.assertIn((p.x, p.y), cells)
                    self.assertEqual({tiles[y][x][0] & FP.SAME_TILE for x, y in cells}, {tiles[p.y][p.x][0] & FP.SAME_TILE})
                    x, y, rows = self.people.grounds[self.people.ground_row(cells, 5, 1)]
                    self.assertEqual({(x + i - 5, y + j - 1) for j, bits in enumerate(rows) for i in range(32) if bits >> i & 1}, set(cells))
                    seen["wanders"] += 1
        self.assertGreater(seen["wanders"], 100)

    def test_who_is_with_the_party(self):
        """An NPC that stands for whoever is with the party has an object for each of them, and one for nobody."""
        who = FP.Person(0, 7, 5, 5, 0xF1, ("n", 0), 2, 0, False, True, False)
        self.people.rule = {"first": 0xF0, "members": [(0x10, 1), (0x11, 5)]}
        try:
            self.assertEqual(self.people.bodies(who), [(1, ("p", 0), 0), (5, ("p", 2), 1), (FP.NOBODY, ("n", 0), -1)])
            added, room = C.AddedPeople(0x7000), {"id": 1, "name": "Map_1", "dx": 1, "dy": 0, "entities": {}, "triggers": []}
            self.people.add(3, who, room, added)
            rows = added.document()["1"]
            self.assertEqual([(r["rank"], r["member"], r.get("body")) for r in rows], [(1, 0, None), (1, 1, None), (1, -1, "spot")])
            self.assertEqual({t[6] for t in room["triggers"]}, {r["entity"] for r in rows})
            self.assertEqual(self.people.document()["members"], [0x10, 0x11])
        finally:
            self.people.rule = None

    def test_what_the_room_s_tiles_show(self):
        """A part of a bridge is the room's own tiles, that change with the unseen thing one bumps into."""
        part = FP.Person(3, 9, 5, 5, 0x5C, ("n", 0), 0, 0, False, False, False)
        added, room = C.AddedPeople(0x7000), {"id": 1, "name": "Map_1", "dx": 1, "dy": 0, "entities": {}, "triggers": []}
        self.people.add(3, part, room, added)
        thing, tiles = added.document()["1"]
        self.assertEqual((thing["body"], tiles["body"], tiles["follows"]), ("spot", "tiles", thing["entity"]))
        self.assertEqual((tiles["x"], tiles["y"]), (thing["x"], thing["y"]))
        self.assertEqual([t[6] for t in room["triggers"]], [thing["entity"]])


class TilesThatMove(unittest.TestCase):
    def test_out_of_the_story_layers(self):
        """The tiles only a story layer moves are the room's own from then on, once a cell; its people stay behind."""
        def thing(kind, x, name):
            return {"id": x, "name": name, "x": 16 * x, "y": 32, "width": 16, "height": 16, "properties": [
                {"name": "object_type", "type": "int", "value": kind}, {"name": "entity_id", "type": "int", "value": x},
                {"name": "reverse", "type": "bool", "value": True}, {"name": "all_layers", "type": "bool", "value": True}]}

        class Room:
            new, added = False, []

            def objects(self, *kinds):
                return [(None, None, {}, (3, 2))]            # (one the room has by itself)

            def add(self, kind, at, props, layer=None, name=None):
                self.added.append((kind, at, layer, name, props))
        with tempfile.TemporaryDirectory() as d:
            for n in (1, 2):
                with open(os.path.join(d, f"ev_e_{n:04}.json"), "w", encoding="utf-8") as f:
                    json.dump({"layers": [{"name": "Over", "objects": [thing(FP.REGION, 3, "a"), thing(FP.REGION, 4, "b"), thing(FP.PERSON, 5, "c")]}]}, f)
            room = Room()
            room.source = d
            self.assertEqual(FP.tile_animations(room), 1)
        self.assertEqual(room.added, [(FP.REGION, (4, 2), "Over", "b",
                                      {"object_type": FP.REGION, "reverse": False, "all_layers": True})])


if __name__ == "__main__":
    unittest.main()
