"""Offline tests for the kit's SNES map tools (tools/snes_maps.py, snes_rooms.py). The ROM-hack mod's maps are
tested in that mod's own map tests.

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_snes_maps.py" -v

  * the readers: per-map record ranges (offsets that don't rise, as in the ROM-hack mod's map 130), the US
    tables, tile properties, tilesets
  * the map table (data/snes_pr_maps.json): coverage, known pairs, every kept pair walks where the
    SNES walks (snes_maps.walk_agreement)
  * snes_rooms: the rule order of its counts, the "room ends here" cells, an SNES cell's picture
Tests needing the US ROM or the PR extract skip without them.
"""
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ff4_state import setUpModule  # noqa: E402,F401
import prdata as P  # noqa: E402
import snes_maps as SM  # noqa: E402
import snes_rooms as R  # noqa: E402


def us_rom():
    if not P.VANILLA_ROM or not os.path.exists(P.VANILLA_ROM):
        raise unittest.SkipTest("no US ROM")
    with open(P.VANILLA_ROM, "rb") as f:
        return f.read()


class Ranges(unittest.TestCase):
    def test_rising(self):
        t = SM.Tables(maps=4)
        rom = bytes([0, 0, 6, 0, 6, 0, 12, 0, 18, 0])
        self.assertEqual(t.ranges(rom, 0), [(0, 6), (6, 6), (6, 12), (12, 18)])

    def test_out_of_order(self):
        # map 1's records were put after the table (the ROM-hack mod's map 130): it runs to the next offset
        # above it; map 0 ends where map 2 starts
        t = SM.Tables(maps=4)
        offs = [0, 30, 6, 12, 18]
        rom = b"".join(o.to_bytes(2, "little") for o in offs) + bytes(40)
        self.assertEqual(t.ranges(rom, 0), [(0, 6), (30, 30), (6, 12), (12, 18)])

    def test_an_image_after_another(self):
        # one image is freed, and the next one is often made in its place, with its id(): it has its own ranges still
        t = SM.Tables(maps=2)
        for n in range(1, 20):
            rom = bytes([0, 0, n, 0, 2 * n, 0]) + bytes(1 << 20)
            self.assertEqual(t.ranges(rom, 0), [(0, n), (n, 2 * n)])
            del rom


class UsTables(unittest.TestCase):
    def test_counts(self):
        rom = us_rom()
        tot = {k: sum(len(SM.map_data(rom, m)[k]) for m in range(416)) for k in ("npcs", "events", "exits", "chests")}
        self.assertGreater(tot["npcs"], 2000)
        self.assertGreater(tot["chests"], 250)
        self.assertEqual(SM.exits(rom, 0)[0]["tiles"], [(30, 6)])     # WoB: Narshe's cliffs exit
        self.assertEqual(SM.exits(rom, 0)[0]["dest"], 14)

    def test_tile_props(self):
        rom = us_rom()
        props = SM.tile_props(rom, 126)
        self.assertEqual(len(props), 256)
        self.assertTrue(any(p[0] == SM.WALL for p in props))

    def test_tileset(self):
        rom = us_rom()
        form = SM.tileset(rom, 9)
        self.assertEqual(len(form), 256)
        self.assertEqual(SM.tile_likeness(form[150], form[150]), 4)


class Table(unittest.TestCase):
    def setUp(self):
        if not os.path.exists(SM.DATA_FILE):
            raise unittest.SkipTest("no data/snes_pr_maps.json")

    # table() and to_pr's walkable-room choice read the PR's own map list and tilemaps (pr/vanilla, the player's
    # extract): a kit clone without it skips these two
    @unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
    def test_coverage(self):
        self.assertGreaterEqual(len(SM.table()), 315)   # 319 on 2026-11-20 (was 242)

    @unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
    def test_known(self):
        self.assertEqual(SM.to_pr(126, 55, 5), ("Map_30851_2", 55, 8))
        self.assertEqual(SM.pr_maps(0)[0].pr, "Map_10010")

    @unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
    def test_every_map_accounted_for(self):
        """Each SNES map has a PR room or a reason it needs none, never both."""
        unused, paired = SM.unused(), set(SM.table())
        self.assertEqual(set(range(SM.MAPS)) - paired - set(unused), set())
        self.assertEqual(paired & set(unused), set())
        self.assertTrue(all(unused.values()))

    @unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
    def test_scene_rooms(self):
        # the opera's balcony: a PR room of sprites alone; the save cave below the airship's landing: a real room
        self.assertEqual(SM.to_pr(236, 13, 26), ("Map_40004", 16, 3))
        self.assertTrue(SM.pr_maps(236)[0].scene)
        self.assertEqual(SM.to_pr(358, 8, 10), ("Map_30601_1", 9, 13))
        self.assertFalse(SM.pr_maps(358)[0].scene)

    @unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
    def test_no_room_behind_a_door_is_left_out(self):
        """A mod's changes to a room no SNES map is paired with are lost without a word."""
        joined = {"Map_30871_1", "Map_30871_32"}     # (the halls of SNES maps 293 and 339 in one: door_rooms)
        self.assertEqual([r for r in SM.unpaired(us_rom()) if r[1] not in joined], [])

    @unittest.skipUnless(os.path.exists(os.path.join(P.ROOT, "build", "dialog", "dialog_map.json")), "no dialogue map built")
    def test_a_room_only_a_scene_leads_to_is_paired(self):
        """... and where no door leads, the lines tell (the factory's mine cart)."""
        self.assertEqual(SM.unpaired_scenes(us_rom()), [])

    def test_unused_maps(self):
        """No exit of any map leads to an unused map, and the new game doesn't start on one."""
        rom, unused = us_rom(), set(SM.unused())
        leads = {e["dest"] for m in range(SM.MAPS - 1) for e in SM.exits(rom, m)}
        self.assertEqual(leads & unused, set())
        self.assertNotIn(rom[4] | rom[5] << 8, unused)

    def test_world_tags(self):
        """The door pass's rooms and the world tags (snes_maps.build, 2026-11-21): rooms reached by vanilla's
        doors walk where the SNES walks; a World of Ruin scene on a World of Balance room is tagged cross."""
        with open(SM.DATA_FILE, encoding="utf-8") as f:
            doc = json.load(f)["maps"]
        rows = [e for es in doc.values() for e in es]
        if not any("world" in e for e in rows):
            self.skipTest("a table built before the door pass")
        doors = [e for e in rows if e["how"] in ("door", "door-in")]
        self.assertGreater(len(doors), 100)
        self.assertTrue(all(e["walk"][0] >= SM.DOOR_WALK_MIN for e in doors))
        self.assertTrue(any(e["pr"] == "Map_20340" and e["cross"] for e in doc.get("157", [])))

    def test_lookalikes(self):
        """Mobliz's inn and arsenal (0xA0/0xA1) share their layout with Thamasa's rooms: the Thamasa rows are
        lookalikes, the Mobliz exit pairs aren't (lookups keep the map's own pair first)."""
        with open(SM.DATA_FILE, encoding="utf-8") as f:
            doc = json.load(f)["maps"]
        if not any("lookalike" in e for es in doc.values() for e in es):
            self.skipTest("a table built before the lookalike tags")
        for m, own in ((0xA0, "Map_20111_1"), (0xA1, "Map_20111_2")):
            rows = doc[str(m)]
            self.assertEqual((rows[0]["pr"], rows[0]["how"], rows[0]["lookalike"]), (own, "exits", False))
            thamasa = [e for e in rows if e["pr"].startswith(("Map_20461", "Map_20271"))]
            self.assertTrue(thamasa and all(e["lookalike"] for e in thamasa))
        # Figaro Castle's basement: both worlds (SNES_WORLD_OVERRIDES)
        self.assertTrue(all(e["world"] in ("both", None) or not e["cross"] for m in range(0x3D, 0x43)
                            for e in doc.get(str(m), [])))

    def test_a_room_of_another_map(self):
        """Two towns' inns drawn alike: each keeps its own town's rooms, where tiles alone would pair all four."""
        for m, own, others in ((206, {"Map_20151_5", "Map_20431_5"}, {"Map_20191_2", "Map_20331_2"}),
                               (308, {"Map_20191_2", "Map_20331_2"}, {"Map_20151_5", "Map_20431_5"})):
            self.assertLessEqual(own | others, {mt.pr for mt in SM.pr_maps(m)})
            self.assertEqual({r[0] for r in SM.own_rooms(m, [(r, 1) for r in sorted(own | others)])}, own)
            self.assertEqual(SM.own_rooms(m, [(r, 1) for r in sorted(others)]), [(r, 1) for r in sorted(others)])   # nowhere else

    def test_cyans_dream(self):
        """SNES maps 125/126 are Cyan's dream of Doma Castle: their rooms are the PR's dream (Map_3085x), and the castle's
        maps have the castle's in both worlds. The copies are the same to the tiles, the chests and the doors: until
        2026-12-26 the dream had the World of Ruin castle's rooms, by hand (snes_pr_maps_overrides.json) and by the chests."""
        with open(SM.DATA_FILE, encoding="utf-8") as f:
            doc = json.load(f)["maps"]
        rooms = lambda place, n: {f"Map_{place}1_{k}" for k in n}
        inside, side = (1, 2, 3, 4, 5, 7, 8), (6,)
        own = {125: {"Map_30850"}, 126: rooms("3085", inside + side),
               121: {"Map_20100", "Map_20450"}, 285: {"Map_20100", "Map_20450"},
               123: rooms("2010", inside) | rooms("2045", inside), 124: rooms("2010", side) | rooms("2045", side)}
        for m, want in own.items():
            self.assertEqual({e["pr"] for e in doc[str(m)] if not e["lookalike"]}, want, f"SNES map {m}")
            self.assertLessEqual({e["pr"] for e in doc[str(m)] if e["how"] in SM.STRUCTURAL}, want, f"SNES map {m}")
        by_hand = {(m, pr) for m, pr, *_ in SM.overrides()}
        self.assertIn((126, "Map_30851_2"), by_hand)
        self.assertEqual({(m, pr) for m, pr in by_hand if m in own and pr not in own[m]}, set())

    def test_the_dream_is_reached_by_its_events_alone(self):
        """What says which copy is whose: no door of another map leads to 125/126, and the only event that brings the party
        there from outside is the dream's own (after its train, map 319)."""
        import snes_events as E
        rom = us_rom()
        doors = {m for m in range(SM.MAPS - 1) for e in SM.exits(rom, m) if e["dest"] in (125, 126)}
        self.assertEqual(doors, {125, 126})
        prog = E.Program(E.load("us")).walk_all()
        warps = [off for (off, _), ins in prog.code.items() if ins.args.get("map") in (125, 126)]
        self.assertTrue(warps)
        self.assertEqual({m for off in warps for m in prog.maps_of[off]}, {126, 319})

    @unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
    def test_the_door_pass_keeps_twins_apart(self):
        """grow_doors follows doors from any pair: the dream's doors are the castle's, tile for tile, so a pair by tiles
        alone gave each copy the other's rooms."""
        import port_chests as C
        self.assertTrue(C.twins_room(126, "Map_20451_2") and C.twins_room(125, "Map_20450") and C.twins_room(123, "Map_30851_2"))
        self.assertFalse(C.twins_room(126, "Map_30851_2") or C.twins_room(123, "Map_20451_2") or C.twins_room(75, "Map_30851_2"))
        found = SM.grow_doors(us_rom(), {123: {"Map_20451_1": (3, 0)}, 126: {"Map_20451_1": (3, 0), "Map_30851_1": (3, 0)}})
        got = {m: {g["pr"] for g in found if g["snes"] == m} for m in (123, 126)}
        self.assertIn("Map_20451_2", got[123])
        self.assertIn("Map_30851_2", got[126])
        self.assertEqual({pr for m in got for pr in got[m] if C.twins_room(m, pr)}, set())

    def test_world_tag(self):
        self.assertEqual(SM.world_tag({"WoB"}, {"WoR"}), ("both", True))
        self.assertEqual(SM.world_tag({"WoR"}, {"WoR"}), ("WoR", False))
        self.assertEqual(SM.world_tag({"WoB", "WoR"}, {"WoR"}), ("both", False))
        self.assertEqual(SM.world_tag(None, None), (None, False))

    @unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
    def test_links_detail(self):
        d = SM.pr_map_dirs()["Map_20071_4"]
        gotos, points = SM.pr_links(d)
        doors, pts = SM.pr_links(d, detail=True)
        self.assertEqual({(g[0], g[1], g[2], g[3]) for g in gotos} - {(x["x"], x["y"], x["map_id"], x["point_id"]) for x in doors}, set())
        self.assertTrue(all(x["file"].endswith(".json") and x["id"] is not None and x["layer"] for x in doors))
        self.assertEqual({k: (v["x"], v["y"]) for k, v in pts.items()}, points)

    def test_pairs_walk(self):
        with open(SM.DATA_FILE, encoding="utf-8") as f:
            doc = json.load(f)["maps"]
        bad = [(m, e["pr"], e["walk"]) for m, es in doc.items() for e in es
               if e.get("walk") and e["walk"][0] is not None and e["walk"][1] >= 8 and e["how"] != "manual"
               and e["walk"][0] < (0.4 if e["how"] in ("chests", "exits") else 0.8)]
        self.assertEqual(bad, [])


class Rooms(unittest.TestCase):
    def test_rule_order(self):
        t = R.Tiles()
        wall, floor = ("a", 1), ("a", 2)
        t.add(5, 0, (1, 1, 1, 1), (0, 0), (wall, 0, 0, 0), 1, shape=(0, 0, 0, 0))
        t.add(5, 0, (2, 2, 2, 2), (0, 0), (floor, 0, 0, 0), 0, shape=(1, 1, 1, 1))
        t.add(5, 0, (3, 3, 3, 3), (0, 0), (floor, 0, 0, 0), 0, shape=(1, 1, 1, 1))
        self.assertEqual(t.stack(5, 0, (1, 1, 1, 1))[0][0], wall)            # its neighbourhood first
        self.assertEqual(t.stack(5, 0, (9, 9, 9, 9), shape=(0, 0, 0, 0)), ((wall, 0, 0, 0), 1))  # then walls around
        self.assertEqual(t.stack(5, 0, (9, 9, 9, 9))[0][0], floor)           # then the most common
        self.assertEqual(t.stack(6, 0), (None, 3))
        self.assertEqual(t.collision(5, 0, (0, 0)), 0)
        self.assertEqual(t.stack(5, 0, ok=lambda s: s[0] != floor)[0][0], wall)   # atlases the group lacks skipped

    def test_cut(self):
        # a passable cell the PR blocks, with a passable neighbour outside its room: the room ends there
        props = [(0, 0)] * 256
        props[9] = (SM.WALL, 0xFF)
        bg1 = [[9, 9, 9, 9], [9, 1, 1, 1], [9, 9, 9, 9]]
        walk = {(1, 1)}
        self.assertTrue(R.cut(bg1, props, walk, 2, 1, 0, 0))
        self.assertFalse(R.cut(bg1, props, walk, 0, 0, 0, 0))   # a wall

    def test_a_door_the_mod_cut_into_a_wall(self):
        """It is in the room its way leads to (each PR room draws the whole map), over the mod's floor."""
        import mod_maps
        import types
        bg1 = [[9] * 7, [9, 1, 1, 1, 1, 1, 9], [9] * 7]
        props = [(0, 0)] * 256
        props[9] = (SM.WALL, 0xFF)
        rooms = [types.SimpleNamespace(pr=name, dx=dx, dy=0) for name, dx in (("Map_1", 0), ("Map_2", 10))]
        floors = {"Map_1": {(0, 2)}, "Map_2": {(15, 1)}}
        b = types.SimpleNamespace(shown=lambda m: (bg1, None), tile_props=lambda m: props)
        with mock.patch.object(SM, "pr_maps", lambda m: rooms), mock.patch.object(SM, "pr_walkable", floors.get), \
                mock.patch.object(SM, "to_pr", lambda *a: "as the map is"):
            self.assertEqual(mod_maps.Builder.door_spot(b, 20, 1, 1), "as the map is")      # a room's floor is next to it
            floors["Map_1"] = set()
            self.assertEqual(mod_maps.Builder.door_spot(b, 20, 1, 1), ("Map_2", 11, 1))
            bg1[1][3] = 9                                                                   # no way to that floor
            self.assertEqual(mod_maps.Builder.door_spot(b, 20, 1, 1), "as the map is")

    def test_picture(self):
        rom = us_rom()
        lk = R.Look(rom, 353)
        self.assertEqual(len(lk.cell(150, 0)), 16 * 16 * 3)
        self.assertEqual(lk.key(150, 0), lk.key(150, 0))
        self.assertNotEqual(lk.key(150, 0), lk.key(1, 0))
        self.assertEqual(len(lk.signature(150, 0)), 48)


if __name__ == "__main__":
    unittest.main()
