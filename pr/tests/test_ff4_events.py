"""FF IV's event front end (tools/ff4_events.py): how the ROM's lists are read, checked against the disassembly's rules
on made-up bytes and, with the ROM there, on the original game."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import ff4_events as EV  # noqa: E402


class LayerStepTest(unittest.TestCase):
    def test_scriptless_layer_next_to_story_step(self):
        room = {"name": "street", "dx": 1, "dy": 2,
                "triggers": [["tile", 3, 5, 100, -1, -1, 6]]}
        maps = {"7": {"rooms": [room], "tiles": [[3, 5, 100]]}}
        objs = [("entity_default.json", 4, 3, 7, {"entity_id": 6, "script_id": 0})]
        entries = {"100": {"cases": [[[], 12]]}}
        self.assertEqual(EV.untie_layers(maps, {7}, lambda name: objs), {7: {(3, 5)}})
        self.assertEqual(room["triggers"], [])
        left = EV.FE.unanswered(maps, {7}, entries, {}, lambda entry: set())
        EV.FE.answer(maps, left, lambda m, r: (10, 10), lambda name: objs, None)
        self.assertEqual(room["steps"], [[3, 5, 100]])

    def test_adjacent_save_point_does_not_move_the_start_of_a_scene(self):
        # A scene can walk the party a fixed number of cells towards an NPC.
        # Starting it one cell too far puts both on the same cell.
        room = {"name": "tower", "dx": 7, "dy": 0,
                "triggers": [["tile", 14, 20, 100, -1, -1, 35]]}
        maps = {"7": {"rooms": [room], "tiles": [[14, 20, 100]]}}
        objs = [("default", 9, 21, 19, {"entity_id": 35, "script_id": 0})]
        self.assertEqual(EV.untie_layers(maps, {7}, lambda name: objs), {7: {(14, 20)}})
        self.assertEqual(room["triggers"], [])
        entries = {"100": {"cases": [[[], 12]]}}
        left = EV.FE.unanswered(maps, {7}, entries, {}, lambda entry: set())
        EV.FE.answer(maps, left, lambda m, r: (32, 32), lambda name: objs, None)
        self.assertEqual(room["steps"], [[14, 20, 100]])

    def test_keep_exact_or_scripted_save_points_and_shared_ids(self):
        triggers = [["tile", i, 3, 100, -1, -1, i] for i in (1, 2, 3)]
        objs = [("default", 9, i + 2, 4 if i == 1 else 5, {"entity_id": i, "script_id": int(i == 2)})
                for i in (1, 2, 3)]
        objs.append(("scene", 2, 5, 4, {"entity_id": 3}))
        room = {"name": "room", "dx": 2, "dy": 1, "triggers": triggers.copy()}
        self.assertEqual(EV.untie_layers({"7": {"rooms": [room]}}, {7}, lambda name: objs), {})
        self.assertEqual(room["triggers"], triggers)

    def test_leave_scripts_and_unowned_rooms_alone(self):
        triggers = [["tile", i, 1, 100, -1, -1, i] for i in (1, 2, 3)]
        objs = [("default", 4, 0, 0, {"entity_id": i, "script_id": int(i == 1)}) for i in (1, 2, 3)]
        objs.append(("scene", 2, 0, 0, {"entity_id": 2}))
        rooms = [{"name": name, "triggers": triggers.copy()} for name in ("a", "b")]
        maps = {str(i): {"rooms": [r]} for i, r in enumerate(rooms)}
        self.assertEqual(EV.untie_layers(maps, {0}, lambda name: objs), {0: {(3, 1)}})
        self.assertEqual(rooms[0]["triggers"], triggers[:2])
        self.assertEqual(rooms[1]["triggers"], triggers)


class CaseListTest(unittest.TestCase):
    def test_cases_and_texts(self):
        # switch 5 set, 7 clear -> event 10; else event 11; the NPC's own lines 3, 4
        raw = bytes([0xFE, 5, 7, 0xFF, 0x10, 0xFF, 0x11, 3, 4])
        self.assertEqual(EV.cases(raw, npc=True), ([([(5, True), (7, False)], 0x10), ([], 0x11)], [3, 4]))

    def test_can_fail(self):
        self.assertFalse(EV.can_fail([([(5, True)], 1), ([(5, False)], 2)]))
        self.assertFalse(EV.can_fail([([(5, True)], 1), ([], 2)]))
        self.assertTrue(EV.can_fail([([(5, True)], 1), ([(5, False), (6, True)], 2)]))
        self.assertFalse(EV.can_fail([]))


class WalkTest(unittest.TestCase):
    """The walk goes on where a yes/no line's "no" and a skip go on."""

    def setUp(self):
        self.dl = EV.dialect({0xFC: "skip_if"})

    def ops(self, code):
        return [(p, op) for p, op, _n in EV.walk(bytes(code), 0, self.dl)]

    def test_no_goes_on_past_the_next_end(self):
        # ask line 1; yes: set 9; end; no: set 8; end
        self.assertEqual(self.ops([0xF8, 1, 0xF2, 9, 0xFF, 0xF2, 8, 0xFF, 0xF2, 7, 0xFF]),
                         [(0, 0xF8), (2, 0xF2), (4, 0xFF), (5, 0xF2), (7, 0xFF)])

    def test_the_end_right_after_the_line_is_not_looked_at(self):
        # FindEventTerminator starts at the second byte after the command
        self.assertEqual(EV.no_target(bytes([0xF8, 1, 0xFF, 0xF2, 8, 0xFF]), 0), 6)
        self.assertEqual(EV.no_target(bytes([0xF8, 1, 0xF2, 0xFF, 0xF2]), 0), 4)

    def test_skip_past_an_end(self):
        self.assertEqual(self.ops([0xFC, 5, 1, 0xFF, 0xF2, 8, 0xFF]), [(0, 0xFC), (3, 0xFF), (4, 0xF2), (6, 0xFF)])

    def test_steps_off_the_room(self):
        # event 1 (a warp to room 5's (31, 31), a step down) leaves the party off the room; 2 steps back in; 3 goes on to a world
        warp, down, up, end = [0xFE, 5, 31, 31, 0], [0xC2], [0xC0], [0xFF]
        code, events = [], [0]
        for body in (warp + down, warp + down + up, warp + down + [0xFE, 0xFB, 1, 1, 0]):
            events.append(len(code))
            code += body + end
        rom = type("Rom", (), {"code": bytes(code), "events": events, "dl": self.dl})
        self.assertEqual(EV.steps_off(rom), {1: [5]})

    def test_dialect_rows(self):
        ops = self.dl["ops"]
        self.assertEqual((ops["F8"]["no_after"], ops["F8"]["no_from"]), (0xFF, 1))
        self.assertTrue(ops["FC"]["lost_ends"])
        self.assertEqual(EV.check_dialect(EV.dialect()), [])

    def test_song_fades(self):
        # 70h and 38h a step of 4.5 ms (the sound program's own numbers)
        self.assertEqual((EV.SONG_FADE, EV.SCENE_FADE), (158, 2.63))


class ActorTest(unittest.TestCase):
    """The figures' actions: a byte is a person (or the party, C0 on) and one of sixteen actions."""

    def test_the_dialect_names_them(self):
        d = EV.dialect()
        self.assertEqual(d["actors"], EV.ACTORS)
        self.assertEqual((len(EV.NPC_ACTIONS), len(EV.PARTY_ACTIONS)), (16, 16))
        self.assertEqual([a[0] for a in EV.PARTY_ACTIONS[8:10]], ["hide", "show"])
        poses = {str(a[1]) for a in [*EV.NPC_ACTIONS, *EV.PARTY_ACTIONS] if a[0] == "pose"}
        self.assertEqual(poses, set(EV.ACTORS["poses"]))
        self.assertTrue(d["talk_turns_back"] and d["npc_switches_at_load"])
        self.assertTrue(d["rooms_open_black"])          # a room is seen once its event has set it up


class SceneList(unittest.TestCase):
    def test_a_list_filled_from_the_rom(self):
        # LDX #0 / LDA 00:8010,X / STA $15F0,X / INX / CPX #24 / BNE: list 6 (0x1560 + 6 * 24)
        data = bytes(0x10) + bytes([0x3D, 0x4F, 0x50]) + bytes(21) + bytes(0x100)
        code = bytes.fromhex("a20000 bf108000 9df015 e8 e01800 d0f3".replace(" ", ""))
        self.assertEqual(EV.list_written(data, code), (6, [0x3D, 0x4F, 0x50]))
        self.assertIsNone(EV.list_written(data, code.replace(b"\xf0\x15", b"\x00\x10")))      # another place in RAM


def rom():
    import ff4snes
    import snes_rip as R
    path = ff4snes.vanilla_rom_path()
    if not (path and os.path.exists(path) and os.path.exists(R.default_rip_path("ff4"))):
        return None
    with open(path, "rb") as f:
        return f.read()


DATA = rom()


@unittest.skipUnless(DATA, "needs the FF IV ROM and the disassembly's asset list")
class OriginalGameTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = EV.Rom(DATA)

    def test_nothing_moved(self):
        self.assertEqual((self.r.moved, self.r.notes), ({}, []))

    def test_people_by_the_rooms_list(self):
        r = self.r
        self.assertEqual(sum(len(rows) for m, rows in r.npcs().items() if m < EV.MAP_COUNT - 1), 1595)
        # room 0ED's properties name the second bank, below room 256
        self.assertIn(0xED, r.second_bank())
        self.assertTrue(all(n >= 256 for _s, n, _x, _y in r.npcs()[0xED]))
        self.assertTrue(all(n < 256 for m, rows in r.npcs().items() if m not in r.second_bank() for _s, n, _x, _y in rows))

    def test_empty_rooms_have_no_rows(self):
        r = self.r
        ptr = r.at["mapTriggers1"][0]
        same = [m for m in range(255) if r.word(EV.lorom(ptr) + 2 * m) == r.word(EV.lorom(ptr) + 2 * m + 2)]
        self.assertTrue(same)
        self.assertTrue(all(r.map_triggers()[m] == [] for m in same))
        # the property that numbers a room's chests agrees with its rows, but for rooms whose chests the game never opens
        off = [m for m in range(EV.MAP_COUNT - 2) if r.chest_rows(m) != sum(t[2] == "chest" for t in r.map_triggers().get(m, []))]
        self.assertLessEqual(len(off), 11)

    def test_a_cell_past_the_moon_s_edge(self):
        row = {"name": "Map_10030", "dx": -6, "dy": 12}
        self.assertEqual(EV.wrapped(EV.WORLD_MAP + 2, 54, 55, row), (54, -9))      # the PR's (48, 3)
        self.assertEqual(EV.wrapped(EV.WORLD_MAP + 2, 20, 30, row), (20, 30))
        self.assertEqual(EV.wrapped(EV.WORLD_MAP + 1, 205, 62, row), (205, 62))    # the underground is 256 cells across

    def test_worlds(self):
        worlds = [r for m, r in sorted(self.r.map_triggers().items()) if m >= EV.WORLD_MAP]
        self.assertEqual([len(w) for w in worlds], [58, 17, 7])
        self.assertIn((119, 62, "event", 0x10, 0, 0), worlds[0])
        # the underground's doors lead to rooms of the second bank
        self.assertTrue(all(t[3] >= 256 for t in worlds[1] if t[2] == "exit" and t[3] < EV.WORLD_MAP))

    def test_new_game_switches(self):
        bits = self.r.init_bits()
        self.assertEqual(len(bits), 96)
        self.assertEqual([i for i in range(256) if bits[i >> 3] >> (i & 7) & 1], [0xE1])
        self.assertGreater(sum(bin(b).count("1") for b in bits[32:]), 300)

    def test_every_event_walks_to_its_end(self):
        r = self.r
        for e in range(1, 256):
            w = EV.walk(r.code, r.events[e], r.dl)
            self.assertEqual(w[-1][1], 0xFF, f"event {e:02X}")

    def test_dialogue(self):
        d = self.r.dialogue()
        self.assertEqual(d, self.r.g.dialogue())


if __name__ == "__main__":
    unittest.main()
