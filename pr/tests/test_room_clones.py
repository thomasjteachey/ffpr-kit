"""room_clones.Cloner: copies of the game's rooms on new map ids and rooms with moved doors, from a mod's SNES tables.

The mod here is made up: map 403 copies map 75 (South Figaro) with two doors, one of map 334's doors leads into the
copy, another is gone. Needs the PR extract (pr/vanilla) and the vanilla ROM.

    .venv/Scripts/python -m unittest tests.test_room_clones -v
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import prdata as P  # noqa: E402

HAVE = os.path.isdir(P.VANILLA) and os.path.exists(P.VANILLA_ROM)
NEW, SOURCE, HALL = 403, 75, 334


@unittest.skipUnless(HAVE, "needs pr/vanilla and the vanilla ROM")
class Clones(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ff6snes as S
        import room_clones as RC
        import snes_maps as SM
        cls.RC, cls.SM = RC, SM
        van = S.rom_bytes(P.VANILLA_ROM)
        cls.mod = bytearray(van)
        real_exits, real_chests = SM.exits, SM.chests
        hall, town = RC.shorts(van, HALL), RC.shorts(van, SOURCE)
        cls.a, cls.b = town[3], town[4]              # two of the town's doors
        cls.into, cls.gone = hall[0], hall[1]
        lead = lambda e, m, x, y: dict(e, dest=m, dest_x=x, dest_y=y)   # noqa: E731
        ax, ay = cls.a["tiles"][0]
        cls.new_hall = [lead(cls.into, NEW, ax, ay)] + hall[2:]
        cls.new_room = [lead(cls.a, *cls.landing(hall, cls.into)), lead(cls.b, NEW, ax, ay)]
        chests = real_chests(van, SOURCE)
        cls.kept, cls.moved = chests[0], dict(chests[1], bit=300, type="gil", contents=5)
        cls.box = dict(chests[2], bit=301, type="monster", contents=77)

        def exits(rom, m, *a):
            if rom is not cls.mod:
                return real_exits(rom, m, *a)
            return {HALL: cls.new_hall, NEW: cls.new_room}.get(m) or ([] if m == NEW else real_exits(van, m, *a))

        def snes_chests(rom, m, *a):
            return [cls.kept, cls.moved, cls.box] if rom is cls.mod and m == NEW else real_chests(rom, m, *a)
        cls.tmp, cls.read = tempfile.TemporaryDirectory(), set()
        real_open, base = open, os.path.normcase(os.path.abspath(P.VANILLA)) + os.sep

        def opened(path, *a, **kw):
            name = os.path.normcase(os.path.abspath(path)) if isinstance(path, str) else ""
            if name.startswith(base):
                cls.read.add(name[len(base):].replace(os.sep, "/"))
            return real_open(path, *a, **kw)
        with mock.patch.object(SM, "exits", exits), mock.patch.object(SM, "chests", snes_chests), \
                mock.patch("builtins.open", opened):
            cls.c = RC.Cloner(van, cls.mod, {NEW: SOURCE}, rewired={HALL: None}, log=lambda *a: None,
                              map_row=lambda c: {"area_id": 42})
            cls.files = cls.c.write(cls.tmp.name, {cls.c.rooms[0].map_id: 4001})

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def landing(hall, e):
        """A spot vanilla lands on beside hall's entrance e."""
        import ff6snes as S
        import room_doors as D
        import snes_maps as SM
        van = S.rom_bytes(P.VANILLA_ROM)
        lands = D.landings({m: SM.exits(van, m) for m in range(D.MAPS)})[HALL]
        x, y, _ = min(lands, key=lambda p: abs(p[0] - e["tiles"][0][0]) + abs(p[1] - e["tiles"][0][1]))
        return HALL, x, y

    def load(self, name, fname="entity_default.json"):
        path = next(f for f in self.files if f.endswith(f"/{name}/{fname}"))
        with open(os.path.join(self.tmp.name, path), encoding="utf-8") as f:
            return json.load(f)

    def objects(self, name, kind):
        from prkit import room_walk as W
        return [W.props(o) for lay in W.object_layers(self.load(name)) for o in lay["objects"]
                if W.props(o).get("object_type") == kind]

    def test_one_new_room_with_the_mods_doors_and_nobody_in_it(self):
        room, = self.c.rooms
        self.assertEqual(([], (75, "Map_20070", "Map_20070_101", 644)),
                         (self.c.problems, (room.source, room.pr, room.name, room.map_id)))
        doors = self.objects(room.name, 3)
        self.assertEqual({(self.c.ids["Map_30870"], room.targets[self.a["index"]][1]),
                          (644, room.targets[self.b["index"]][1])}, {(p["map_id"], p["point_id"]) for p in doors})
        for kind in (2, 5, 6, 9, 17):          # events, scripted things, people, save points, shops
            self.assertEqual([], self.objects(room.name, kind))

    def test_every_door_arrives_at_a_point_that_is_there(self):
        room, = self.c.rooms
        self.assertIn(room.targets[self.b["index"]][1], {p["object_id"] for p in self.objects(room.name, 0)})
        self.assertIn(room.targets[self.a["index"]][1], {p["object_id"] for p in self.objects("Map_30870", 0)})

    def test_the_changed_doors_of_the_hall_and_no_other(self):
        import snes_maps as SM
        from prkit import room_walk as W
        with open(os.path.join(os.path.dirname(SM.pr_tilemaps()["Map_30870"]), "entity_default.json"), encoding="utf-8") as f:
            before = {o["id"]: W.props(o) for lay in W.object_layers(json.load(f)) for o in lay["objects"]}
        after = {o["id"]: W.props(o) for lay in W.object_layers(self.load("Map_30870")) for o in lay["objects"]}
        doors = lambda d: {i: (p["map_id"], p["point_id"]) for i, p in d.items() if p.get("object_type") == 3}   # noqa: E731
        a, b = doors(before), doors(after)
        self.assertEqual(1, len(set(a) - set(b)))
        self.assertEqual([644], [b[i][0] for i in b if a[i] != b[i]])

    def test_chests_kept_moved_and_boxed(self):
        room, = self.c.rooms
        chests = {p["flag_id"]: p for p in self.objects(room.name, 7)}
        self.assertEqual({300: (1, 500), 301: (1, 0)}, {f: (chests[f]["content_id"], chests[f]["content_num"]) for f in (300, 301)})
        self.assertEqual({644: {301: 77}}, self.c.boxes)
        kept, = set(chests) - {300, 301}
        with open(os.path.join(os.path.dirname(self.SM.pr_tilemaps()["Map_20070"]), "entity_default.json"), encoding="utf-8") as f:
            self.assertIn(f'"value":{kept}', f.read().replace(" ", ""))

    def test_reads_only_the_files_a_players_generator_has(self):
        have = {f.lower() for f in self.RC.game_files(rewired=[HALL])}
        rooms = {f for f in self.read if "/res/map/" in f}
        self.assertTrue(any(f.endswith("/collision.json") for f in rooms))
        self.assertEqual(set(), rooms - have)

    def test_its_rows(self):
        row, = self.c.map_rows
        self.assertEqual(("644", "Map_20070_101", "42", "4001"), tuple(row[c] for c in ("id", "map_name", "area_id", "monster_set_id")))
        self.assertEqual("sc_map_20070_101", self.c.script_rows[0]["script_name"])

    def test_the_porter_is_told_whose_room_it_is(self):
        self.assertEqual({NEW: {"source": SOURCE, "pr": [(644, "Map_20070")]}}, self.c.own_rooms())


@unittest.skipUnless(HAVE, "needs pr/vanilla and the vanilla ROM")
class WholeDungeon(unittest.TestCase):
    """A dungeon that takes the place of the game: a room under its own number, and one whose number another room took."""

    def plan(self, copies, mod=None, **kw):
        import ff6snes as S
        import room_clones as RC
        van = S.rom_bytes(P.VANILLA_ROM)
        return RC.Cloner(van, mod or van, copies, log=lambda *a: None, **kw)

    def test_a_room_remade_under_its_own_number(self):
        c = self.plan({SOURCE: SOURCE})
        self.assertEqual({(SOURCE, SOURCE, "Map_20070")}, {(r.snes, r.source, r.pr) for r in c.rooms} & {(SOURCE, SOURCE, "Map_20070")})
        self.assertEqual(([], {}), (c.problems, c.freed))
        with tempfile.TemporaryDirectory() as out:
            files = c.write(out, {})
        self.assertFalse([f for f in files if "/Map_20070/entity_default" in f])       # the game's room stays as it is

    def test_a_number_that_was_taken_is_still_copied_from(self):
        """BC's caves put a copy of one room on map 83 and a copy of map 83 on another number: that one is the game's 83."""
        import room_doors as D
        c = self.plan({403: 83, 83: SOURCE}, mod=self.table({403: 83, 83: SOURCE}))
        self.assertEqual({403: 83, 83: SOURCE}, c.copies)
        self.assertLessEqual({r.pr for r in c.of[403]}, {r["pr"] for r in D.index()[83]})
        self.assertLessEqual({r.pr for r in c.of[83]}, {r["pr"] for r in D.index()[SOURCE]})
        self.assertTrue(c.of[403] and c.of[83])
        # and nothing of the story of the place that had the number holds in its new room
        self.assertNotIn(83, c.doors.group)

    def test_one_pr_room_for_two_parts_of_a_map(self):
        """Doors 8 and 9 of map 299 are the same PR room, each at a place of its own: two copies, each with its door."""
        import room_doors as D
        spots = {i: c for i, c in ((e["index"], e["tiles"][0]) for e in D.shorts(self.rom(), 299)) if i in (8, 9)}
        c = self.plan({299: 299}, groups={299: [[spots[8]], [spots[9]]]})
        self.assertEqual([], c.problems)
        for r in c.rooms:
            self.assertLessEqual({str(i) for i in r.exits}, set(r.entry["doors"]))

    def test_map_ids_pass_over_the_games(self):
        ids = {int(r["id"]) for r in P.Table("map")}
        first = max(i for i in ids if i - 1 not in ids) - 1          # the last free id before the game's system maps
        c = self.plan({SOURCE: SOURCE, 299: 299}, first_map=first)
        made = [r.map_id for r in c.rooms]
        self.assertEqual((first, len(made)), (made[0], len(set(made))))
        self.assertFalse(set(made) & ids)

    def test_a_storys_door_is_on_the_floor_one_walks_on(self):
        """Tzen's collapsing house (map 305) is left through a door only its story layer has, on a floor that story's
        layer changes lead to: in a copy, which has neither, the door is on the floor the other doors land on."""
        import room_doors as D
        c = self.plan({403: 305}, mod=self.table({403: 305}))
        room = next(r for r in c.of[403] if r.pr == "Map_20330")
        entry = next(r for r in D.index()[305] if r["pr"] == room.pr)
        story = next(i for i in room.exits if "story" in entry["doors"][str(i)])
        others = [i for i in room.exits if i != story]
        self.assertEqual(([], True), (c.problems, bool(others)))
        floor = c._room(room.pr).reach(c.landing_cells(room.entry, others))
        n, x, y = room.entry["doors"][str(story)]["spot"]
        self.assertTrue(set(c.landing_cells(room.entry, [story])) <= floor, "where one lands coming in")
        self.assertTrue({(n, x + a, y + b) for a, b in ((0, 1), (0, -1), (1, 0), (-1, 0))} & floor, "beside the door")

    @staticmethod
    def rom():
        import ff6snes as S
        return S.rom_bytes(P.VANILLA_ROM)

    def table(self, copies):
        """An image whose maps have the entrances of the maps they are copies of."""
        import snes_maps as SM
        mod, real = bytearray(self.rom()), SM.exits
        patch = mock.patch.object(SM, "exits", lambda rom, m, *a: real(self.rom(), copies.get(m, m) if rom is mod else m, *a))
        patch.start()
        self.addCleanup(patch.stop)
        return mod


if __name__ == "__main__":
    unittest.main()
