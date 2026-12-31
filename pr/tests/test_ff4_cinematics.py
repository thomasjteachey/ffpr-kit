"""Offline tests for the pictures and vehicles of an FF IV mod's events (tools/ff4_cinematics.py): what each FD command plays in
the remaster, where the vehicles are left, and that a cut of the remaster's scene holds nothing of its story.

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_ff4_cinematics.py" -v

  * Commands: the small helpers
  * VanillaTest: FF II's own events as a mod's (skipped without the ROM and the game's files)
"""
import collections
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
PR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PR, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ff4_state import setUpModule  # noqa: E402,F401
import ff4_cinematics as FC  # noqa: E402
import ff4_events as E  # noqa: E402
import ff4_map_port as MP  # noqa: E402
import ff4_worlds as WD  # noqa: E402
import ff4snes as F4  # noqa: E402

VANILLA = F4.vanilla_rom_path()
OTHERS = {0x39, 0x3C, *E.SONG_SCENES}          # the endings, the reset (the party's part), the song's loudness (ff4_events)


class Commands(unittest.TestCase):
    def test_cabin_exits_follow_the_whale_and_leave_internal_doors(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "entity_default.json"), "w", encoding="utf-8") as f:
                json.dump({"id": 1, "layers": []}, f)
            room = MP.RoomFile("Map_1_2", 7, "map_1", folder)
            for xy in [(2, 12), (12, 12), (7, 21)]:
                room.add(MP.DOOR, xy, {"map_id": 100}, layer="BottomObject")
            scenes = object.__new__(FC.Scenes)
            scripts = {k - E.TRIGGER_BASE: ([([], k)], []) for k in (FC.TAKE_OFF, FC.LANDING)}
            scenes.rom = SimpleNamespace(triggers_scripts=lambda: scripts)
            world = SimpleNamespace(landings=lambda e: [(303, 3, 13)],
                                    backs=lambda m: [((x, 13), (x, 13)) for x in (2, 12)])
            scenes.mp = SimpleNamespace(world=world, place={303: [(7, room.name, 0, -1)]}, room=lambda n: room,
                                        ids={FC.GROUND: 1, FC.MOON: 3},
                                        script=lambda r, n, d, row: r.scripts.setdefault(n, d) and 501)
            scenes.whale_exits()
            self.assertEqual([cell for _, _, _, cell in room.objects(MP.DOOR)], [(7, 21)])
            self.assertEqual({cell: p["script_id"] for _, _, p, cell in room.objects(MP.EVENT)},
                             {(2, 12): 501, (12, 12): 501})
            for _, obj, _, (_, y) in room.objects(MP.EVENT):
                self.assertEqual((obj["gid"], obj["y"]), (2022, (y + 1) * MP.CELL))
            ops = room.scripts["sn_whale_exit"]["Mnemonics"]
            self.assertEqual(ops[1]["operands"]["iValues"][:3], [FC.FLAGS[FC.ON_MOON], 1, 4])
            self.assertEqual([(c["operands"]["iValues"][0], c["operands"]["sValues"][0])
                              for c in ops if c["mnemonic"] == "ChangeMap"], [(1, "sc_ship_0007_1"), (3, "sc_ship_0008_1")])

    def test_puppets(self):
        main, blocks = FC.puppets([(7, [FC.op("Hide")]), (-1001, [FC.op("Hide"), FC.op("Wait", r=(1,))])], "x", wait=False)
        self.assertEqual([(c["mnemonic"], c["operands"]["iValues"][:3]) for c in main],
                         [("SetPuppet", [0, 7, "@x0"]), ("SetPuppet", [1, -1001, "@x1"]), ("ExecPuppet", [1, 0, 0])])       # (first: goes on at once)
        self.assertEqual([(n, [c["mnemonic"] for c in b]) for n, b in blocks], [("x0", ["Nop", "Hide", "Exit"]), ("x1", ["Nop", "Hide", "Wait", "Exit"])])
        self.assertEqual([b[0]["label"] for _n, b in blocks], ["x0", "x1"])
        run = FC.inline(main, blocks, "@vanilla")
        self.assertEqual([c["mnemonic"] for c in run[3:6]], ["Jump", "Nop", "Hide"])

    def test_effect_sounds_use_the_vm_script_local(self):
        scenes = object.__new__(FC.Scenes)
        scenes.sounds = {FC.EXPLODES: 109, FC.BURNS: 122}
        self.assertEqual(scenes.sound(FC.EXPLODES)[0]["operands"]["iValues"][:3], [109, 1, 0])
        for f, sound in ((0x06, 206), (0x07, 117), (0x08, 122)):
            row = scenes.effect_row(f)
            cmds = row["ops"] + [c for _, body in row["blocks"] for c in body]
            plays = [c["operands"]["iValues"][:3] for c in cmds if c["mnemonic"] == "PlaySE"]
            stops = [c["operands"]["iValues"][0] for c in cmds if c["mnemonic"] == "StopSE"]
            self.assertEqual(plays, [[sound, 1, 0]])
            self.assertEqual(stops, [0] if f == 0x07 else [])

    def test_who_is_nobody(self):
        part = FC.Part("sc_x", drop=(1019,))
        here = {41}
        self.assertFalse(FC.Scenes.absent(part, FC.PARTY, here))
        self.assertFalse(FC.Scenes.absent(part, FC.VEHICLE - 3, here))
        self.assertFalse(FC.Scenes.absent(part, 41, here))
        self.assertTrue(FC.Scenes.absent(part, 1019, here))
        self.assertTrue(FC.Scenes.absent(part, -5, here))           # one of the remaster's party
        with self.assertRaises(ValueError):                         # the game's script would wait for it for good
            FC.Scenes.absent(part, 42, here)

    def test_the_view_a_scene_opens_in(self):
        doc = {"Mnemonics": [FC.op("ChangeView", (1, 1)), FC.op("FadeOut"), FC.op("ChangeView", (0, 1)), FC.op("Exit")],
               "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": 4}]}
        self.assertEqual(FC.Scenes.view(FC.Part("sc_x"), doc, 0), 0)                    # (its own commands turn it)
        self.assertEqual(FC.Scenes.view(FC.Part("sc_x"), doc, 1), 1)
        self.assertEqual(FC.Scenes.view(FC.Part("sc_x", after=True), doc, 0), 1)        # (cut after the first part, which did)
        self.assertTrue(FC.Scenes.at_vehicle(FC.op("SetPos", (0, 0, 0, 1, FC.VEHICLE - FC.WHALE))))
        self.assertFalse(FC.Scenes.at_vehicle(FC.op("SetPos", (0, 0, 0, 1, FC.PARTY))))
        self.assertFalse(FC.Scenes.at_vehicle(FC.op("SetPos", (107, 142, 3))))

    def test_what_a_scene_leaves_on(self):
        scenes = FC.Scenes.__new__(FC.Scenes)
        scenes.loops = lambda: {15}
        play = lambda se, loop, channel: FC.op("PlaySE", (se, loop, channel))        # noqa: E731
        self.assertEqual(scenes.left_on([FC.op("Shake", (1, 2, 3, 4)), FC.op("Shake", (0, 2, 3, 4)), play(15, 1, 2), FC.op("StopSE", (2,))], []), [])
        end = scenes.left_on([FC.op("Shake", (1, 2, 3, 4)), play(15, 1, 2), play(99, 1, 3)], [])
        self.assertEqual([(c["mnemonic"], c["operands"]["iValues"][:4]) for c in end], [("Shake", [0, 2, 3, 4]), ("StopSE", [2, 0, 0, 0])])


@unittest.skipUnless(os.path.exists(VANILLA) and os.path.isdir(MP.E.GAME_DIR), "needs FF II's ROM and the game's files")
class VanillaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import port_ff4
        with open(VANILLA, "rb") as f:
            van = f.read()
        cls.out = tempfile.TemporaryDirectory()
        port = port_ff4.Port(van, "VanillaTest", van, out=cls.out.name, combat="snes")
        cls.mp = mp = MP.MapPort(port)
        for m, rows in E.alignment().items():
            mp.place[m] = [tuple(r[:4]) for r in rows][:1 if m >= E.WORLD_MAP else None]
        for rname, make in ((FC.GROUND, WD.ground_script), (FC.UNDER, WD.plain_script), (FC.MOON, WD.plain_script)):
            room = mp.room(rname)
            name = next(x for x in os.listdir(room.source) if x.lower() == f"sc_map_{rname[4:]}.json")
            with open(os.path.join(room.source, name), encoding="utf-8-sig") as f:
                room.scripts[name[:-5]] = make(json.load(f))
        cls.scenes = FC.Scenes(mp)
        cls.scenes.write()
        cls.rows = {}
        cls.scenes.rows(cls.rows, {})

    @classmethod
    def tearDownClass(cls):
        cls.out.cleanup()

    def scripts(self):
        return {name: doc for r in self.mp.files.values() for name, doc in r.scripts.items() if name.startswith(FC.PREFIX) and "Mnemonics" in doc}

    def test_every_picture_has_a_row(self):
        none = {f for _e, _k, pos, f in self.scenes.pictures() if str(pos) not in self.rows}
        self.assertEqual(none - OTHERS, set())
        named = [s["script"] for row in self.rows.values() for r in (row, row.get("else") or {}) for s in r.get("scenes", ())]
        have = set(self.scripts())
        self.assertEqual({n for n in named if "{" not in n} - have, set())
        for riding in (3, 4, 8, 9, 10):
            self.assertIn(f"sn_rise_{riding}", have)
        for y in FC.DWARVES:
            self.assertTrue({f"sn_dwarves_{y}", f"sn_dwarves_{y}_none"} <= have)

    def test_a_cut_holds_no_story(self):
        cuts = {s["script"] for rows in self.scenes.cuts.values() for s in rows}
        self.assertGreater(len(cuts), 40)
        for name, doc in self.scripts().items():
            if name not in cuts:
                continue
            kinds = collections.Counter(c["mnemonic"] for c in doc["Mnemonics"])
            self.assertEqual({k for k in kinds if k in FC.STORY}, set(), name)
            # nobody of the party in it: its figure goes first
            cmds = doc["Mnemonics"]
            hides = [c for c in cmds if c["mnemonic"] == "SetPuppet" and c["operands"]["iValues"][1] == FC.PARTY]
            self.assertTrue(hides, name)

    def test_damcyan_leaves_track_zero_free_for_the_raid(self):
        commands = self.scripts()["sn_e_0015"]["Mnemonics"]
        tracks = [c["operands"]["iValues"] for c in commands if c["mnemonic"] == "SetPuppet"]
        # The port still hides the party. The PR's second puppet sent that hidden figure walking.
        party, = [entry for _, entity, entry, *_ in tracks if entity == FC.PARTY]
        self.assertEqual(commands[party + 1]["mnemonic"], "Hide")
        self.assertEqual([entity for track, entity, *_ in tracks if track == 0 and entity != FC.PARTY],
                         [161, 161, FC.CAMERA, 160])

    def test_a_view_goes_back_to_where_it_began(self):
        # Damcyan's raid ends with the camera on the party, whom the world's arrival point has at the first castle's door
        commands = self.scripts()["sn_e_0015"]["Mnemonics"]
        self.assertTrue(any(c["mnemonic"] == "MoveTo" and FC.PARTY in c["operands"]["iValues"] for c in commands))
        bodies = [c["operands"]["iValues"] for c in commands if c["mnemonic"] == "SetPuppet"]
        starts = {}
        for who in (FC.PARTY, FC.CAMERA):
            run = [next(iter([c for c in commands[v[2]:v[2] + 4] if c["mnemonic"] == "SetPos"]), None) for v in bodies if v[1] == who]
            starts[who] = [c["operands"]["iValues"][:2] for c in run if c][-1:]
        self.assertEqual(starts[FC.PARTY], starts[FC.CAMERA])
        self.assertEqual(starts[FC.PARTY], [[125, 54]])

    def test_a_scene_away_from_the_party_ends_black(self):
        # past its end the view is the player's again, who waits at the map's arrival point
        scripts, seen = self.scripts(), 0
        for row in self.rows.values():
            for r in (row, row.get("else") or {}):
                last = (r.get("scenes") or [{}])[-1]
                if last.get("map") is None or "lands" in last:
                    continue
                seen += 1
                self.assertNotIn("lit", r)
                fades = [c["mnemonic"] for c in scripts[last["script"]]["Mnemonics"] if c["mnemonic"] in ("FadeIn", "FadeOut")]
                self.assertIn("FadeOut", fades, last["script"])
        self.assertGreater(seen, 20)

    def test_every_figure_of_an_effect_has_its_block(self):
        """A row's @names are labels of its own blocks: a script with a loose one is never built, and all its scene is lost."""
        rows = [r for row in self.rows.values() for r in (row, row.get("else") or {}) if r.get("blocks")]
        self.assertGreater(len(rows), 20)
        for r in rows:
            cmds = [*r["ops"], *(c for _n, b in r["blocks"] for c in b)]
            named = {v[1:] for c in cmds for v in c["operands"]["iValues"] if isinstance(v, str)}
            self.assertEqual(named - {c["label"] for c in cmds if c["mnemonic"] == "Nop"}, set())

    def test_segments_and_jumps(self):
        """Every branch goes to a labelled command, every segment ends at an Exit or a jump."""
        for name, doc in self.scripts().items():
            cmds = doc["Mnemonics"]
            for i, c in enumerate(cmds):
                if c["mnemonic"] == "Jump":
                    to = c["operands"]["iValues"][0]
                    self.assertTrue(isinstance(to, int) and 0 <= to < len(cmds), (name, i, to))
                if c["mnemonic"] == "SetPuppet":
                    self.assertIsInstance(c["operands"]["iValues"][2], int, (name, i))
            for seg in doc["Segments"]:
                self.assertLessEqual(seg["EntryPoint"] + seg["Count"], len(cmds), name)
                self.assertGreater(seg["Count"], 0, (name, seg["Label"]))

    def test_the_vehicles_as_the_code_leaves_them(self):
        writes = {f: w for f in range(E.SCENES) if (w := self.scenes.vehicle_writes(f))}
        self.assertEqual([w[1:] for w in writes[0x0D] if w[0] == "ship"], [(1, *FC.SHIP_AT, 0)])
        self.assertEqual([w[:2] for w in writes[FC.WRECK_COMMAND]], [(FC.ENTERPRISE, 1)])
        self.assertEqual(self.scenes.stays(), [])               # (the chocobos go home)
        self.assertIsNone(self.scenes.renaming())

    def test_falcon_with_drill_boards_normally(self):
        vehicles = self.mp.mm.table("transportation")
        original = self.mp.gd.table("transportation").rows
        drill, = [row for first, bit, row in FC.ROWS if first == FC.FALCON and bit == FC.DRILL]
        self.assertEqual(int(vehicles[drill]["start_takeoff"]), 0)
        self.assertEqual(vehicles[drill]["start_landing"], original[drill]["start_landing"])
        for other in (FC.FALCON, 8, FC.ENTERPRISE, 10):
            self.assertEqual(vehicles[other]["start_takeoff"], original[other]["start_takeoff"])

    def test_wreck_leaves_the_underground_arrival_open(self):
        layer = self.mp.room(FC.UNDER).scripts["ev_sn_wreck"]
        obj, = [o for lay in MP.walk(layer["layers"]) for o in lay.get("objects", [])
                if MP.props(o).get("entity_id") == FC.WRECK_FIGURE]
        at = next((x, y) for v, _, x, y, _ in self.scenes.vehicle_writes(FC.WRECK_COMMAND) if v == FC.ENTERPRISE)
        x, y = self.scenes.cell(1, *at)
        u, v = MP.cell_of(obj)
        self.assertEqual(abs(x - u) + abs(y - v), 1)
        foot = next(l for l in WD.tile_layers(self.mp.room(FC.UNDER).doc("transportation", False))
                    if l["name"] == "Transportation01")
        # All four sides are open in the original terrain. On an altered coast,
        # prefer a blocked cell so the only route past the wreck stays open.
        self.assertEqual((u, v), (x, y - 1))
        i = y * foot["width"] + x + 1
        old = foot["data"][i]
        try:
            foot["data"][i] = 1
            self.assertEqual(self.scenes.wreck_cell(), (x + 1, y))
        finally:
            foot["data"][i] = old

    def test_where_the_whale_is(self):
        """The flights begin and end where the whale is, not at the point their map opens on: the vehicles stay for them, and the
        landing opens in the airships' view."""
        scripts = self.scripts()
        for name in ("sn_ship_0003_1", "sn_ship_0004_1"):
            kinds = {c["mnemonic"] for c in scripts[name]["Mnemonics"]}
            self.assertNotIn("SwitchVehicleActive", kinds, name)
            self.assertTrue(any(FC.Scenes.at_vehicle(c) for c in scripts[name]["Mnemonics"]), name)
        self.assertIn("SwitchVehicleActive", {c["mnemonic"] for c in scripts["sn_e_0015"]["Mnemonics"]})
        scenes = [s for row in self.rows.values() for r in (row, row.get("else") or {}) for s in r.get("scenes", ())]
        views = {s["script"]: s.get("view", 0) for s in scenes}
        for name, view in (("sn_whale_there", 1), ("sn_whale_back", 1), ("sn_whale", 1), ("sn_e_0001_6", 1), ("sn_ship_0003_1", 0)):
            self.assertEqual(views[name], view, name)

    def test_first_lunar_flight_places_the_whale_before_boarding(self):
        script = self.mp.room(FC.MOON).scripts["sn_whale_there"]["Mnemonics"]
        kinds = [c["mnemonic"] for c in script]
        place, = [i for i, kind in enumerate(kinds) if kind == "SetVehicle"]
        board = kinds.index("OnTheVehicle")
        self.assertLess(place, board)
        self.assertEqual(script[place]["operands"]["iValues"][:6], [FC.WHALE_MOON, 3, 13, 51, 2, 3])
        self.assertEqual(script[board]["operands"]["iValues"][0], FC.WHALE_MOON)
        # A later flight must leave the saved parking position alone.
        branch = script[kinds.index("Branch")]
        self.assertLess(kinds.index("Branch"), place)
        bit, value, target = branch["operands"]["iValues"][:3]
        self.assertEqual(branch["operands"]["sValues"][:3], ["TreasureFlag4", "＝", "imm"])
        self.assertEqual((bit, value), (142, 1))
        self.assertTrue(place < target <= board)

    def test_the_way_there(self):
        """A warp to a world: the vehicle it names carries the party, or waits where an event has it get off."""
        rides = collections.Counter(r["ride"] for r in self.rows.values() if "ride" in r)
        self.assertTrue(set(rides) <= set(FC.RIDES.values()), rides)
        for pos, row in self.rows.items():
            for r in (row, row.get("else") or {}):
                for s in r.get("scenes", ()):
                    if "map" in s:
                        self.assertIn(s["map"], self.scenes.rooms, pos)
                    if "lands" in s:
                        self.assertTrue(E.is_world(s["lands"]), pos)

    def test_the_passages_at_sea(self):
        self.assertEqual(len(self.scenes.sails), 2)             # (one more where a mod has another)
        for pos, (name, steps) in self.scenes.sails.items():
            self.assertEqual(self.rows[str(pos)]["scenes"][0]["script"], name)
            self.assertTrue(steps and all(self.rows[str(p)].get("skip") for p in steps), name)

    def test_what_the_audit_makes_of_it(self):
        """tools/audit's reading of an event's end (snes_ff4.Facts): the vehicles, the ship, a scene that leaves the party."""
        from audit import left, snes_ff4
        from test_audit_left import Seed
        facts = snes_ff4.Facts(Seed())
        start = {"map": 5, "stands": (1, 1), "riding": 0, "vehicles": {5: (507, 9, 9)}, "party": None, "timer": None, "hidden": False,
                 "people": None, "dark": True, "tint": None, "cell": (1, 1)}
        _pid, _name, dx, dy = self.mp.place[E.WORLD_MAP][0][:4]
        put = ["op", 0, "SetVehicle", [FC.ENTERPRISE, 1, 10 + dx, 20 + dy, 2, 3], [], []]
        st = left.play(start, [put, ["bit", 0, FC.SHIP, 1], ["fade", 0, "in"]], facts)
        self.assertEqual((st["vehicles"], st["dark"]), ({5: (507, 9, 9), 4: (507, 10, 20), 7: (507, *FC.SHIP_AT)}, False))
        st = left.play(start, [["scene", 0, "sn_whale", 507], ["op", 0, "LoseVehicle", [FC.FALCON], [], []]], facts)
        self.assertEqual((st["map"], st["riding"], st["vehicles"], st["stands"]), (507, 6, {}, None))
        st = left.play(start, [["warp", 0, 507, -1, -1, 1, []], ["ride", 0, 9]], facts)       # (9: the Falcon with its drill)
        self.assertEqual((st["riding"], st["vehicles"], st["stands"]), (5, {}, None))
        base = snes_ff4.Base.__new__(snes_ff4.Base)
        with open(VANILLA, "rb") as f:
            base.rom = f.read()
        base.table = snes_ff4._commands(E, base.rom)
        self.assertEqual({f: n for f in range(E.SCENES) if (n := base.scene_fight(f)) is not None}, {4: 0xEC})

    def test_the_package_s_words(self):
        x = self.scenes.extra()
        self.assertEqual(x["flight_entries"], [[507, 3, 0x10002D], [508, 3, 0x10002F]])
        self.assertEqual({int(k) for k in x["vehicle_calls"]}, set(range(2, 12)))
        self.assertEqual({r[0] for r in x["vehicle_rows"]}, {FC.ENTERPRISE, FC.FALCON})
        self.assertEqual({(f, b) for _s, f, b in x["native_flags"]}, {(f, b) for b, f in FC.FLAGS.items()})
        self.assertIn(str(self.mp.ids[FC.GROUND]), x["scene_back"])
        json.dumps(x)


if __name__ == "__main__":
    unittest.main()
