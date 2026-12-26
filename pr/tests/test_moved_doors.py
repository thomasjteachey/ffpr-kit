"""moved_doors.py: what a door of the game's becomes when a mod sends it elsewhere, and door_check.py, which reads that
back from the files. The mod here is made up: eight doors moved, each of another kind. Needs the PR extract (pr/vanilla) and
the vanilla ROM.

    .venv/Scripts/python -m unittest tests.test_moved_doors -v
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
RUIN, BIT = ("ScenarioFlag2", 41), ("ScenarioFlag4", 64)
INN = (28, 8, 45)                                  # a landing in one room for both worlds
MOVED = {
    (20, (41, 36)): (348, 60, 42),                 # Narshe before the ruin -> a house there is one of for each world
    (32, (41, 36)): (299, 56, 20),                 # the same PR door after it -> a scene waits where one lands
    (61, (2, 37)): INN,                            # the PR has this door in one world's copy of the room only
    (75, (22, 14)): (32, 41, 37),                  # into Narshe as it is after the ruin, whenever
    (81, (4, 17)): (316, 73, 58),                  # a room the PR hasn't got ...
    (316, (73, 59)): INN,                          # ... whose one door goes on to the inn
    (24, (25, 14)): (81, 5, 54),                   # an event on the door's tile leads elsewhere after the ruin
    (363, (10, 13)): INN,                          # a door in a wall, in the layer the room gets once the wall opens
}


class Cases(unittest.TestCase):
    """The decisions of a door, and the script that makes them."""

    def way(self, m, world=None):
        import moved_doors as M
        return M.Way(world, m, 1, None)

    def test_what_is_known_is_not_asked_again(self):
        import moved_doors as M
        a, b, c = (M.Stop((), (self.way(m),)) for m in (1, 2, 3))
        flag, other = ("ScenarioFlag1", 5), ("ScenarioFlag1", 6)
        self.assertEqual([(((*flag, 1),), a), ((), b)], M.simplest([(((*flag, 1),), a), (((*flag, 0),), b), ((), c)]))
        self.assertEqual([((), a)], M.simplest([(((*flag, 1),), a), (((*other, 1),), a), ((), a)]))
        sets = M.Stop(((*flag, 0), (*other, 1)), (self.way(1, "WoB"), self.way(2, "WoR")))
        self.assertEqual([(((*flag, 1),), sets), ((), M.Stop(((*other, 1),), sets.ways))],
                         M.simplest([(((*flag, 1),), sets), ((), sets)]))

    def test_the_other_worlds_way_goes_where_the_world_is_known(self):
        import moved_doors as M
        both = M.Stop((), (self.way(1, "WoB"), self.way(2, "WoR")))
        self.assertEqual([(((*RUIN, 1),), M.Stop((), (self.way(2),))), ((), M.Stop((), (self.way(1),)))],
                         M.simplest([(((*RUIN, 1),), both), ((), both)]))

    def test_the_script_does_what_the_cases_say(self):
        import moved_doors as M
        import room_clones as RC
        a, b, c = ("ScenarioFlag1", 5), ("ScenarioFlag1", 6), ("ScenarioFlag3", 9)
        cases = [(((*a, 1), (*b, 0)), M.Stop(((*c, 1),), (self.way(1),))), (((*b, 1),), M.GONE),
                 ((), M.Stop((), (self.way(2, "WoB"), self.way(3, "WoR"))))]
        script = M.door_script("sc_test", cases)
        for (on_a, on_b, ruin), want in {(1, 0, 0): (1, 1), (1, 1, 0): None, (0, 1, 1): None, (0, 0, 0): (2, 0), (0, 0, 1): (3, 0)}.items():
            story = tuple(sorted({a: on_a, b: on_b, c: 0, RUIN: ruin}.items()))
            got = RC.after_door(script, story)
            self.assertEqual(want, got and (got[0], dict(got[3])[c]), (on_a, on_b, ruin))


@unittest.skipUnless(HAVE, "needs pr/vanilla and the vanilla ROM")
class Doors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import door_check as DC
        import ff6snes as S
        import moved_doors as M
        import room_clones as RC
        import snes_maps as SM
        van, cls.tmp = S.rom_bytes(P.VANILLA_ROM), tempfile.TemporaryDirectory()
        cls.mod, real, real_open = bytearray(van), SM.exits, open
        cls.read, base = set(), os.path.normcase(os.path.abspath(P.VANILLA)) + os.sep

        def exits(rom, m, *a):
            es = real(van, m, *a)
            if rom is cls.mod:
                es = [dict(e, **dict(zip(("dest", "dest_x", "dest_y"), MOVED.get((m, e["tiles"][0]), (e["dest"], e["dest_x"], e["dest_y"])))))
                      if e["kind"] == "short" else e for e in es]
            return es

        def opened(path, *a, **kw):
            name = os.path.normcase(os.path.abspath(path)) if isinstance(path, str) else ""
            if name.startswith(base):
                cls.read.add(name[len(base):].replace(os.sep, "/"))
            return real_open(path, *a, **kw)
        patch = mock.patch.object(SM, "exits", exits)
        patch.start()
        cls.addClassCleanup(patch.stop)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.rewired = {m: None for m, _ in MOVED}
        rules = M.Rules(enters={81: ((*RUIN, 0),)}, versions=BIT, script_id=12000, prefix="sc_test_door")
        with mock.patch("builtins.open", opened):
            cls.c = RC.Cloner(van, cls.mod, {}, rewired=cls.rewired, rules=rules, log=lambda *a: None)
            cls.files = cls.c.write(cls.tmp.name, {})
        cls.check = DC.DoorCheck(cls.c, cls.tmp.name)

    def leads(self, m, spot, **story):
        """{PR room of the entrance: (PR room it leads to, the story after)}"""
        s = next(s for s in self.c.doors.sources() if (s.map, s.spot) == (m, spot))
        now = {RUIN: story.get("ruin", 0)} | {b: int(k == story.get("version")) for k, b in self.c.doors.bits.items()}
        out = {}
        for r in self.c.doors.rooms_with(s):
            for _, d in self.check.doors_of(s, r):
                got = self.check.goes(d[1], now)
                out[r["pr"]] = got and (self.check.names[got[0]], got[2])
        return out

    def test_every_door_leads_where_the_table_says(self):
        self.assertEqual([], self.c.problems)
        self.assertEqual([], self.check.wrong)
        self.assertEqual({k for k in MOVED if k[0] != 316}, self.check.checked)
        self.assertEqual({316}, self.check.passed)
        self.assertEqual([(316, (73, 59), "the PR has no such room")], self.c.doors.left)

    def test_one_door_of_two_versions_of_a_town(self):
        before = self.leads(20, (41, 36), version=20)
        self.assertEqual(["Map_20271_7"], [to for to, _ in before.values()])
        self.assertEqual(["Map_20461_7"], [to for to, _ in self.leads(20, (41, 36), version=20, ruin=1).values()])
        self.assertEqual(["Map_30651_7"], [to for to, _ in self.leads(32, (41, 36), version=32).values()])
        self.assertEqual(["Map_30651_7"], [to for to, _ in self.leads(32, (41, 36), ruin=1).values()])
        self.assertEqual(0, next(iter(before.values()))[1][self.c.doors.bits[20]])         # left, so no longer in it

    def test_a_way_into_a_version_says_which(self):
        for to, story in self.leads(75, (22, 14)).values():
            self.assertEqual(("Map_20010", 1, 0), (to, story[self.c.doors.bits[32]], story[self.c.doors.bits[20]]))

    def test_the_game_is_told_of_every_file(self):
        """Magicite serves only the files its folder's keys name: another one is written for nothing."""
        named, files = set(), {f for f in self.files if "/keys/" not in f and not f.startswith("master/")}
        for f in self.files - files:
            if "/keys/" in f:
                with open(os.path.join(self.tmp.name, *f.split("/")), encoding="utf-8") as k:
                    named |= {f"{f.split('/')[0]}/{v}" for v in json.load(k)["values"]}
        self.assertEqual(set(), {f for f in files if f.rsplit(".", 1)[0] not in named})

    def test_the_world_maps_forget_the_version(self):
        import pr_script as PS
        import script_machine as SMC
        for name in ("sc_map_10010", "sc_map_10020"):
            self.assertIn(PS.rel(name), self.files)
            with open(os.path.join(self.tmp.name, *PS.rel(name).split("/")), encoding="utf-8") as f:
                sc = json.load(f)
            state = SMC.State()
            state.set(*self.c.doors.bits[32], 1)
            SMC.Run(sc, state)
            self.assertEqual(0, state.flag(self.c.doors.bits[32]))

    def test_both_worlds_copies_of_a_room_get_the_door(self):
        self.assertEqual({"Map_20051_2", "Map_20371_2"}, set(self.leads(61, (2, 37))))

    def test_a_hidden_door_changes_in_its_own_layer(self):
        """The room gets no second door on that cell: the game's would win once its layer is in."""
        s = self.source(363, (10, 13))
        (room,) = self.c.doors.rooms_with(s)
        ((file, _), _), = self.check.doors_of(s, room)
        self.assertEqual(("Map_30710", "ev_e_0878_1.json"), (room["pr"], file))
        self.assertEqual(["Map_20011_5"], [to for to, _ in self.leads(363, (10, 13)).values()])
        self.assertFalse([p for p in self.c.added["Map_30710"] if p.get("name") == "GotoMap"])

    def test_the_event_on_a_doors_tile_still_decides(self):
        self.assertEqual({"Map_20010"}, {to for to, _ in self.leads(24, (25, 14), ruin=1).values()})
        for to, story in self.leads(24, (25, 14)).values():
            self.assertEqual(0, story[RUIN])
            self.assertNotEqual("Map_20010", to)

    def test_the_check_notices_a_door_that_leads_elsewhere(self):
        import door_check as DC
        from prkit import room_walk as W
        room = next(r for r in self.c.doors.rooms_with(self.source(81, (4, 17))) if r["pr"].startswith("Map_20071"))
        (_, oid), _ = self.check.doors_of(self.source(81, (4, 17)), room)[0]
        path = os.path.join(self.tmp.name, os.path.relpath(self.c.files[room["pr"]], P.VANILLA), "..", "entity_default.json")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        doc = json.loads(text)
        door = next(o for lay in W.object_layers(doc) for o in lay["objects"] if o["id"] == oid)
        door["properties"] = [{"name": k, "value": v} for k, v in {"object_type": W.GOTO_MAP, "map_id": self.c.ids["Map_20010"],
                                                                  "point_id": 1}.items()]

        def write(what):
            with open(path, "w", encoding="utf-8") as f:
                f.write(what)
        self.addCleanup(write, text)
        write(json.dumps(doc))
        self.assertTrue(any("map 81 (4, 17)" in w for w in DC.DoorCheck(self.c, self.tmp.name).wrong))

    def test_reads_only_the_files_a_players_generator_has(self):
        import room_clones as RC
        rooms = {f for f in self.read if "/res/map/" in f}
        self.assertEqual(set(), rooms - {f.lower() for f in RC.game_files(self.rewired)})

    def source(self, m, spot):
        return next(s for s in self.c.doors.sources() if (s.map, s.spot) == (m, spot))


if __name__ == "__main__":
    unittest.main()
