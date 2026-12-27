"""The kit's SNES event tools: the decoder (tools/snes_events.py) and the SNES -> PR translator
(tools/event_translate.py), on the US and Japanese ROMs. (A mod's own commands, text and events are
tested in its own repository.)

  * decoding: every event script reachable from every map's entrance, event tiles and NPCs decodes
    with no unknown command in the US ROM and the Japanese ROM; known scenes decode to the commands
    they are; world-map tiles run the world map's own vehicle-script commands;
  * translation, on vanilla scenes the PR also has (event_translate.VALIDATION, short to long): the
    translated script shows the PR scene's dialogue (mostly, in its order), gives the same items,
    starts the same battles, goes to the same maps and sets the same story flags where the learned
    ties know them; every script is well formed (event_translate.check).

Needs the US and JP ROMs (skipped without them); the translation tests need
build/dialog/dialog_map.json (tools/dialog_map.py) and data/snes_event_maps.json (event_translate learn).

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_snes_events.py" -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PR, "tools"))
import prdata as P  # noqa: E402
import snes_events as E  # noqa: E402

HAVE_US = os.path.exists(E.US_ROM)
HAVE_JP = os.path.exists(E.JP_ROM)
HAVE_DIALOG = os.path.exists(os.path.join(P.ROOT, "build", "dialog", "dialog_map.json"))

_progs = {}


def prog(name):
    if name not in _progs:
        _progs[name] = E.Program(E.load(name)).walk_all()
    return _progs[name]


class EventPorting(unittest.TestCase):
    @staticmethod
    def program(scripts):
        from types import SimpleNamespace

        data = bytearray(0x100)
        for address, raw in scripts.items():
            commands = bytes.fromhex(raw)
            data[address:address + len(commands)] = commands
        rom = SimpleNamespace(ev=lambda off, size: data[off:off + size],
                              byte=lambda off: data[off], dialect=E.US_DIALECT,
                              tables=E.Tables(code_end=len(data)), dialog_choices=None)
        program = E.Program(rom)
        program.walk([(address, "tile", 20, None) for address in scripts])
        return program

    def test_inventory_keeps_each_destination_and_all_callers(self):
        from unittest.mock import patch
        import event_port as EP

        vanilla = self.program({0x10: "B2 30 00 00 FE", 0x30: "D0 41 FE"})
        mod = self.program({0x10: "B2 30 00 00 FE", 0x20: "B2 50 00 00 FE",
                            0x30: "D0 42 FE", 0x50: "D0 43 FE"})
        for program, name, entries in ((vanilla, "vanilla", (0x10, 0x10, 0x10)),
                                       (mod, "patched", (0x10, 0x10, 0x20))):
            program.rom.data = name.encode()
            program.rom.name = name
            program.entries = [(entry, "entrance", room, None) for room, entry in enumerate(entries, 20)]
            program.walk_all = lambda program=program: program
        with patch.object(E, "Program", side_effect=[vanilla, mod]), patch.object(EP, "layout_problems", return_value=[]):
            report = EP.inventory(vanilla.rom, mod.rom)
        self.assertEqual([row["map"] for row in report["triggers"]], [20, 21, 22])
        self.assertEqual([row["source_entry"] for row in report["triggers"]],
                         [E.fmt(0x10), E.fmt(0x10), E.fmt(0x20)])
        self.assertEqual([len(row["entries"]) for row in report["changes"]], [2, 1])

    def test_inventory_stops_before_decoding_misaligned_map_tables(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import event_port as EP

        tables = E.Tables(maps=1, entrance=0, tile_ptrs=10, tile_data=25, npc_ptrs=16, npc_data=25)
        data = bytes(16) + bytes((0, 0, 9, 0, 19, 0)) + bytes(32)
        rom = SimpleNamespace(name="sample", data=data, tables=tables)
        with patch.object(E, "Program", side_effect=AssertionError("invalid layout reached the decoder")):
            report = EP.inventory(rom, rom)
        self.assertIn("1 map spans misaligned for 9-byte records", report["layout_problems"][0])

    def test_compile_and_stage_battle_continuation(self):
        import json
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        import event_port as EP
        import event_translate as T
        import pr_script as S
        from prkit.data import GameData
        from prkit.magicite import MagiciteMod

        program = self.program({0x10: "B2 30 00 00 FE", 0x30: "4D 00 FF FE"})

        class Scene(T.Translator):
            def battle_party(self, pack, which=0):
                return pack, 100

        def translator():
            return Scene(program.rom, "sc_example", snes_map=20, pr_map="Map_20000_1", prog=program)

        rooms = {"Map_20000_1": ("map_20000", "Map_20000")}
        package = Path("map_20000/Assets/GameAssets/Serial/Res/Map/Map_20000/package.json")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vanilla, out = root / "vanilla", root / "out"
            (vanilla / package).parent.mkdir(parents=True)
            original = {"map": [{"name": "Map_20000_1", "script": []}]}
            (vanilla / package).write_text(json.dumps(original), encoding="utf-8")
            mod = MagiciteMod(out, GameData("ff6", vanilla=vanilla))
            draft = EP.compile_scene(translator(), 0x10, kind="tile", object_type=2,
                                     preamble=[T.op("SysCall", s=["SNES:not_code"])])
            with self.assertRaisesRegex(ValueError, "SNES:not_code"):
                EP.stage_scripts(mod, [draft], rooms)
            self.assertEqual(mod.assets, {})
            draft = EP.compile_scene(translator(), 0x10, kind="tile", object_type=2)
            EP.stage_scripts(mod, [draft], rooms)
            mod.write()
            with patch.object(S.P, "VANILLA", vanilla):
                self.assertEqual(S.continuation_problems(out), [])
                (out / package).write_text(json.dumps(original), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "sc_example_after_battle_1 is missing from Map_20000_1"):
                    S.require_continuations(out)

    def test_action_button_conditions(self):
        import event_translate as T

        program = self.program({0x10: "C0 B4 01 30 00 00 FE", 0x20: "C1 B4 81 01 80 30 00 00 FE",
                                0x30: "FE"})
        t = T.Translator(program.rom, "sc_trigger", prog=program)
        t.flag = lambda bit: ("ScenarioFlag1", bit)
        clear = program.code[(0x10, "field")]
        either = program.code[(0x20, "field")]
        self.assertEqual(t.cond(clear)[0]["operands"]["sValues"][0], "SNES:case_test")
        for kind, object_type, action in (("npc", 6, True), ("tile", 5, True), ("tile", 10, True),
                                           ("tile", 2, False), ("tile", 30, False), ("entrance", None, False)):
            with self.subTest(kind=kind, object_type=object_type):
                t.pressed_a = T.trigger_uses_action(kind, object_type)
                self.assertIs(t.pressed_a, action)
                self.assertEqual([o["mnemonic"] for o in t.cond(clear)], [] if action else ["Jump"])
                self.assertEqual([o["mnemonic"] for o in t.cond(either)], ["Jump" if action else "Branch"])

    def test_roster_bits_ask_the_roster(self):
        """2E0 + c / 2F0 + c (character c recruited / available): no PR flag stands for them (a write joins or drops
        the character), so a test reads the roster: BranchByCharacter, scope 1."""
        import event_translate as T

        program = self.program({0x10: "C0 F1 02 30 00 00 FE", 0x20: "C1 F0 82 01 80 30 00 00 FE",
                                0x40: "C9 F0 82 FD 82 30 00 00 FE", 0x30: "FE"})
        t = T.Translator(program.rom, "sc_trigger", prog=program)
        t.flag = lambda bit: ("ScenarioFlag1", bit)

        def ops(off):
            return [(o["mnemonic"], o["operands"]["iValues"][:3]) for o in t.cond(program.code[(off, "field")])
                    if o["mnemonic"] != "Nop"]
        self.assertEqual(ops(0x10), [("BranchByCharacter", [2, 1, 1])])       # Locke isn't here: it jumps
        any_of = ops(0x20)
        self.assertEqual(any_of[0], ("BranchByCharacter", [1, 0, 1]))         # Terra is here, or flag 1
        self.assertEqual(any_of[1][0], "Branch")
        self.assertEqual(ops(0x40), [("BranchByCharacter", [1, 1, 1]), ("BranchByCharacter", [14, 1, 1]),
                                     ("Jump", ops(0x40)[2][1])])              # both here: a missing one skips it
        t.own_bits = frozenset([0x2F1])                                       # a mod's own use of the bit: its flag
        self.assertEqual(ops(0x10)[0][0], "Branch")

    def test_shared_battles_keep_return_paths(self):
        import event_translate as T

        program = self.program({0x10: "B2 30 00 00 FE", 0x20: "B2 30 00 00 FE",
                                0x30: "B2 50 00 00 D0 41 FE", 0x50: "4D 00 FF FE",
                                0x70: "B2 50 00 00 B2 90 00 00 D0 42 FE", 0x90: "FE"})

        class Scene(T.Translator):
            def battle_party(self, pack, which=0):
                return pack, 100

            def flag(self, bit):
                return "ScenarioFlag1", bit

        registry = T.BattleContinuations("sc_example_after_battle")

        def compile_entry(entry):
            t = Scene(program.rom, f"sc_example_{entry:X}", snes_map=20, prog=program, pr_map="Map_Example")
            t.battle_continuations = registry
            t.fallbacks[0x90] = t.assemble("sc_native", [T.lab("Main"), T.op("SetFlag", i=[0x44], s=["ScenarioFlag1"]),
                                                       T.op("Exit")], [])
            sc = t.translate(entry)
            self.assertEqual(T.check(sc), [])
            fight = next(op for op in sc["Mnemonics"] if op["mnemonic"] == "Encount")
            return fight["operands"]["sValues"][0], t.after

        first, scripts = compile_entry(0x10)
        self.assertEqual(compile_entry(0x20), (first, []))
        different, more = compile_entry(0x70)
        self.assertNotEqual(first, different)
        self.assertEqual(len(registry.scripts), 2)
        self.assertEqual([name for name, _, _ in scripts + more], [first, different])
        for flags, (name, script, room) in zip(([0x41], [0x42, 0x44]), scripts + more):
            self.assertTrue(name.startswith("sc_example_after_battle_"))
            self.assertEqual(room, "Map_Example")
            self.assertEqual(T.check(script), [])
            self.assertEqual([op["operands"]["iValues"][0]
                              for op in script["Mnemonics"] if op["mnemonic"] == "SetFlag"], flags)

    def test_ways_that_meet_again_share_their_scripts(self):
        """Six tests in a row, each with a battle on either way (an ending with a scene per character): twelve scripts,
        not one per way through (126), under the names they had before."""
        import event_translate as T

        tests = 6
        rows = {}
        for k in range(tests):
            at = 0x10 + 0x20 * k
            go = f"C0 27 01 {at + 0x20:02X} 00 00 FE"
            rows[at] = f"C0 {k + 1:02X} 00 {at + 0x10:02X} 00 00 4D 00 FF {go}"
            rows[at + 0x10] = f"4D 01 FF {go}"
        program = self.program({**rows, 0x10 + 0x20 * tests: "FE"})

        class Scene(T.Translator):
            def battle_party(self, pack, which=0):
                return pack, 100 + pack

            def flag(self, bit):
                return "ScenarioFlag1", bit

        t = Scene(program.rom, "sc", snes_map=20, prog=program, pr_map="Map_Example")
        main = t.translate(0x10)
        made = {name: sc for name, sc, _ in t.after}
        self.assertEqual(len(t.after), len(made))
        self.assertEqual(len(made), 2 * tests)
        self.assertEqual(t.nth() - 1, 2 ** (tests + 1) - 2)
        self.assertLessEqual({"sc_b1", "sc_b1_b1"}, set(made))
        for sc in (main, *made.values()):
            self.assertEqual(T.check(sc), [])
            for o in sc["Mnemonics"]:
                if o["mnemonic"] == "Encount":
                    self.assertIn(o["operands"]["sValues"][0], made)

    def scene(self, raw, at=0x10, data=(), **flags):
        """The Main ops of a made-up event as [(mnemonic, iValues, sValues)], jump targets as the labels they are, with
        its translator. Every bit is the PR's ScenarioFlag1 of its own number unless `untied`."""
        import event_translate as T

        program = self.program({at: raw, **dict(data)})

        class Scene(T.Translator):
            def flag(self, bit):
                return "ScenarioFlag1", bit

        t = Scene(program.rom, "sc_example", snes_map=20, prog=program)
        for k, v in flags.items():
            setattr(t, k, v)
        ops = t.body(at, "field", False)
        return [(o["label"],) if o["mnemonic"] == "Nop" else (o["mnemonic"], o["operands"]["iValues"], o["operands"]["sValues"])
                for o in ops], t

    @staticmethod
    def plain(ops):
        """Ops without the operand lists' unused zeros and without labels nobody checks."""
        out = []
        for o in ops:
            if len(o) == 3:
                iv, sv = list(o[1]), [x for x in o[2] if x]
                while iv and iv[-1] == 0:
                    iv.pop()
                out.append((o[0], iv, sv))
        return out

    def test_a_condition_jumps_on_any_term_or_on_all(self):
        # C0-C7 leave for the target at the first term that holds (US C0/B2C8), C8-CF give up at the first that doesn't
        # (C0/B32D); the world map's B0-B7 / B8-BF the same (EE/7107)
        for op, want in ((0xC0, True), (0xC7, True), (0xC8, False), (0xCF, False), (0xB1, True), (0xB9, False)):
            self.assertEqual(E.matches_any(op), want, hex(op))
        ops, _ = self.scene("C1 41 80 42 00 40 00 00 FE", data={0x40: "FE"})        # 041 set or 042 clear
        self.assertEqual(self.plain(ops)[:3], [("Branch", [0x41, 1, "@L_000040"], ["ScenarioFlag1", "＝", "imm"]),
                                                ("Branch", [0x42, 0, "@L_000040"], ["ScenarioFlag1", "＝", "imm"]),
                                                ("Exit", [], [])])
        ops, _ = self.scene("C9 41 80 42 00 40 00 00 FE", data={0x40: "FE"})        # both
        self.assertEqual(self.plain(ops)[:4], [("Branch", [0x41, 0, "@skip_000010"], ["ScenarioFlag1", "＝", "imm"]),
                                                ("Branch", [0x42, 1, "@skip_000010"], ["ScenarioFlag1", "＝", "imm"]),
                                                ("Jump", ["@L_000040"], []), ("Exit", [], [])])

    def test_bits_nothing_changes_are_decided(self):
        # 022 is set by an event, 021 by none: a test of 021 goes the way a clear bit does, one of 022 asks its flag
        import event_translate as T
        from unittest.mock import patch

        class Scene(T.Translator):
            alloc_flags = {}

            def flag(self, bit):
                return self.alloc_flags.setdefault(bit, ("ScenarioFlag4", len(self.alloc_flags)))

        program = self.program({0x10: "C0 21 80 40 00 00 C0 22 80 40 00 00 C0 21 00 40 00 00 D0 23 FE", 0x40: "FE",
                                0x50: "D0 22 FE"})
        program.rom.data = bytes(0x10000)
        program.entries = [(0x10, "tile", 20, None)]
        with patch.object(T, "maps", return_value={"flags": {}, "either": {}}):
            t = Scene(program.rom, "sc_example", snes_map=20, prog=program)
            ops = [x[:2] for x in self.plain([(o["mnemonic"], o["operands"]["iValues"], []) for o in t.body(0x10, "field", False)])
                   if x[0] != "Nop"]
            # 021 set: never (no op at all); 022: its flag; 021 clear: always (a jump); 023, which nothing tests: nothing
            self.assertEqual(ops[:2], [("Branch", [0, 1, "@L_000040"]), ("Jump", ["@L_000040"])])
            self.assertEqual(sorted(t.alloc_flags), [0x22])
            script = {"Mnemonics": [T.op("Branch", i=[0, 1, 9], s=["ScenarioFlag4", "＝", "imm"])]}
            gives = {"Mnemonics": [T.op("SetFlag", i=[0], s=["ScenarioFlag4"])]}
            self.assertEqual(T.half_tied(program, t.alloc_flags, {"sc_a": script}), {0x22: (["sc_a"], [0x50])})
            self.assertEqual(T.half_tied(program, t.alloc_flags, {"sc_a": script, "sc_b": gives}), {})
            # an NPC bit starts as the new-game table says: 305 on there, and only ever set
            data = bytearray(0x10000)
            data[E.NPC_INIT_TABLE] = 1 << 5
            program.rom.data = bytes(data)
            self.assertEqual([program.constant_bit(b) for b in (0x305, 0x306, 0x22, 0x1B5)], [True, False, None, None])
            program.entries = []                             # part of the events only: nothing is known of the rest
            self.assertIsNone(t.decided(0x21))

    def test_a_bit_the_pr_spreads_over_two_flags(self):
        import event_translate as T
        from unittest.mock import patch

        two = {"flags": {}, "either": {0x25: [("ScenarioFlag2", 42), ("ScenarioFlag2", 122)]}}
        yes, no = ["ScenarioFlag2", "＝", "imm"], ["ScenarioFlag1", "＝", "imm"]
        with patch.object(T, "maps", return_value=two):
            ops, _ = self.scene("C0 25 80 40 00 00 FE", data={0x40: "FE"})
            self.assertEqual(self.plain(ops)[:2], [("Branch", [42, 1, "@L_000040"], yes), ("Branch", [122, 1, "@L_000040"], yes)])
            ops, _ = self.scene("C0 25 00 40 00 00 FE", data={0x40: "FE"})           # clear: neither is set
            self.assertEqual(self.plain(ops)[:3], [("Branch", [42, 1, "@some_000010_0"], yes),
                                                    ("Branch", [122, 1, "@some_000010_0"], yes), ("Jump", ["@L_000040"], [])])
            ops, _ = self.scene("C9 25 80 41 80 40 00 00 FE", data={0x40: "FE"})     # it and 041: neither set skips
            self.assertEqual(self.plain(ops)[:5], [("Branch", [42, 1, "@some_000010_0"], yes),
                                                    ("Branch", [122, 1, "@some_000010_0"], yes), ("Jump", ["@skip_000010"], []),
                                                    ("Branch", [0x41, 0, "@skip_000010"], no), ("Jump", ["@L_000040"], [])])

    def test_party_size(self):
        # the ROM's own routine counting the party (found by its bytes): a call to it is nothing to run, the case bits
        # after it are the party's size, also for a switch, and where a branch goes on
        import event_translate as T
        from unittest.mock import patch

        call = "B2 60 00 00 "
        with patch.object(T, "count_routines", return_value={0x60}):
            ops, t = self.scene(call + "C0 A0 81 40 00 00 C0 A3 01 40 00 00 FE", data={0x40: "C0 A2 81 50 00 00 FE", 0x50: "FE", 0x60: "DE FE"})
            size = [x for x in self.plain(ops) if x[0] == "BranchByNumOfMember"]
            self.assertEqual(size, [("BranchByNumOfMember", [0, 1, "@L_000040"], ["＝"]), ("BranchByNumOfMember", [0, 4, "@L_000040"], ["≠"]),
                                    ("BranchByNumOfMember", [0, 3, "@L_000050"], ["＝"])])
            self.assertFalse(t.subs)
            self.assertFalse(t.stubs)
        rom = type("Rom", (), {"data": bytes(0x0A0020) + T.COUNT_PATTERN})()
        self.assertEqual(T.count_routines(rom), {0x20})

    def test_party_changes(self):
        # 3F c n, a run at once: party n takes c, 0 takes it out (as does a number past the third party); 3C orders
        # those who are in; a guest slot is whoever 40 made it
        ops, t = self.scene("3F 00 00 3F 01 01 3F 05 07 91 3F 02 02 3C 01 00 FF FF 77 03 40 0E 10 7F 0E 10 3F 0E 01 FE")
        self.assertEqual([x[2] for x in self.plain(ops) if x[0] == "SysCall"],
                         [["KIT:party 1:0 2:1 6:0"], ["KIT:party 3:2"], ["KIT:party_order 2 1"], ["KIT:level_avg 4"],
                          ["KIT:party 17:1"]])
        self.assertFalse(t.stubs)
        # the slot's owner is read from the code before the command, a guest the PR has no character for is left
        ops, t = self.scene("3F 0E 01 FE", data={0x08: "40 0E 0F FE"})
        self.assertEqual(self.plain(ops)[0][2], ["KIT:party 16:1"])
        ops, t = self.scene("40 0E 25 3F 0E 01 FE")
        self.assertEqual({name for _, name in t.stub_at.values()}, {"char_props", "party_char"})
        # a run something jumps into: the second half can run on its own
        ops, t = self.scene("3F 00 00 3F 01 01 C0 41 80 13 00 00 FE")
        self.assertEqual([x[2] for x in self.plain(ops) if x[0] == "SysCall"], [["KIT:party 1:0"], ["KIT:party 2:1"]])

    def test_the_case_word_follows_the_flow(self):
        # DE before a branch and E2 after it: the branch's target still asks who is in the party, not who leads it; a
        # routine that loads the word leaves it to its caller
        ops, _ = self.scene("DE C0 41 80 40 00 00 E2 C0 A1 81 50 00 00 FE", data={0x40: "C0 A2 81 50 00 00 FE", 0x50: "FE"})
        self.assertEqual([(x[0], x[1][0]) for x in self.plain(ops) if x[0].startswith("BranchBy")],
                         [("BranchByLeader", 2), ("BranchByCharacter", 3)])
        ops, _ = self.scene("B2 60 00 00 E2 B2 60 00 00 C0 A1 81 50 00 00 FE", data={0x50: "FE", 0x60: "DE FE"})
        self.assertEqual([(x[0], x[1][0]) for x in self.plain(ops) if x[0].startswith("BranchBy")], [("BranchByCharacter", 2)])

    def test_the_room_of_a_warp(self):
        # one SNES map, drawn by the PR as a room in two towns and again as a scene's own room
        import event_translate as T
        import snes_maps as SM
        from types import SimpleNamespace as NS
        from unittest.mock import patch

        rooms = {"Map_20050_1": 1, "Map_20051": 2, "Map_20060": 3, "Map_20070": 4, "Map_40034": 5}
        names = {v: k for k, v in rooms.items()}
        drawn = [NS(pr="Map_20060", dx=0, dy=0), NS(pr="Map_20050_1", dx=2, dy=1), NS(pr="Map_20070", dx=0, dy=0)]
        walkable = {"Map_20060": {(10, 10)}, "Map_20050_1": {(12, 11)}, "Map_20070": {(10, 10)}}
        points = {"Map_20050_1": [(1, 12, 12)], "Map_20060": [(1, 40, 40), (2, 10, 11)]}
        worlds = {"Map_20050_1": {"balance"}, "Map_20060": {"balance"}, "Map_20070": {"ruin"}, "Map_20051": {"balance"}, "Map_30010": {"ruin"}}

        def arrival(here, learned=None, spots=drawn, at=(10, 10)):
            t = T.Translator(None, "sc_x", snes_map=1)
            t.pr_map = here
            known = {"arrivals": {(20, *at): learned} if learned else {}, "maps": {}}
            with patch.object(T, "map_ids", return_value=(rooms, names)), patch.object(T, "maps", return_value=known), \
                    patch.object(SM, "pr_maps", return_value=spots), patch.object(SM, "pr_walkable", side_effect=walkable.get), \
                    patch.object(SM, "drawn", return_value=False), patch.object(T, "pr_worlds", return_value=worlds), \
                    patch.object(T, "pr_points", side_effect=lambda pr: points.get(pr, [])):
                return t._place(20, *at)
        # the town the event runs in, whatever another town's scene did at that tile
        self.assertEqual(arrival("Map_20051", (3, 2)), (1, "Map_20050_1", 12, 11, None))
        # elsewhere: where the paired scene went, with its point when that is by the tile; else the event's world
        self.assertEqual(arrival("Map_30010", (3, 2)), (3, "Map_20060", 10, 10, 2))
        self.assertEqual(arrival("Map_30010", (3, 1)), (3, "Map_20060", 10, 10, None))
        self.assertEqual(arrival("Map_30010"), (4, "Map_20070", 10, 10, None))
        # a scene's change to a room that doesn't draw the tile is another of its changes; one to a scene's own room
        # is what the PR made of it; and it is all there is when no room draws the tile
        self.assertEqual(arrival("Map_30010", (1, 1), drawn[::2]), (4, "Map_20070", 10, 10, None))
        self.assertEqual(arrival("Map_20051", (5, 3)), (5, "Map_40034", 10, 10, 3))
        self.assertEqual(arrival("Map_20051", (2, 3), []), (2, "Map_20051", 10, 10, 3))

    def test_a_compare_left_in_variables(self):
        # a runtime command's three results (equal, greater, less) in variables: a test asks the one it means
        ops, _ = self.scene("C0 A1 01 40 00 00 BE 02 40 00 00 40 00 20 FE", data={0x40: "FE"},
                            case_kind="cmp", cmp_state=("MapLocalVariable", (5, 6, 7), None))
        var = ["MapLocalVariable", "＝", "imm"]
        self.assertEqual(self.plain(ops)[0], ("Branch", [6, 0, "@L_000040"], var))
        self.assertEqual([x[1][:2] for x in self.plain(ops)[1:3]], [[5, 1], [7, 1]])
        # an event that reads the case word another one left: the mod says which load it counts on
        ops, _ = self.scene("C0 A7 81 40 00 00 FE", data={0x40: "FE"}, case_words={0x10: "case_party"})
        self.assertEqual(self.plain(ops)[0][:2], ("BranchByCharacter", [8, 0, 0, "@L_000040"]))
        import event_bindings as B
        import event_translate as T
        self.assertEqual(B.patched(T.Translator, {"CA/0010": {"case": "case_party"}}).case_words, {0x10: "case_party"})

    def test_where_the_objects_of_a_scene_stand(self):
        import snes_stage as ST

        def at(scripts, **kw):
            return ST.stages(self.program(scripts), 0x10, **kw)
        # NPC 10 placed at (5, 6), two steps right at double speed and a diagonal; then on its knees, sliding on
        s = at({0x10: "10 07 D5 05 06 C3 85 A1 FF 10 03 C7 09 FF 10 02 81 FF FE"})
        self.assertEqual(s[0x19, "field"][0x10], ST.Stage((8, 7), 3, "in", ST.STAND["right"]))
        self.assertEqual(s[0x1E, "field"][0x10], ST.Stage((8, 7), 3, True, 0x09))
        self.assertEqual(s[0x22, "field"][0x10], ST.Stage((9, 7), 3, True, 0x09))
        # where two ways meet, only what they agree on: one of them walks it a tile faster (C3)
        s = at({0x10: "C0 41 80 1B 00 00 10 03 C3 81 FF FE"}, start={0x10: (1, 1)})
        self.assertEqual(s[0x1B, "field"][0x10], ST.Stage(None, None, "in", None))
        # a routine's steps count from wherever its caller has the object, twice as far when called twice (B3 02)
        s = at({0x10: "B2 40 00 00 B3 02 40 00 00 FE", 0x40: "10 02 81 FF FE"}, start={0x10: (1, 1)})
        self.assertEqual([s[k, "field"][0x10].tile for k in (0x14, 0x19)], [(2, 1), (4, 1)])
        self.assertIsNone(s[0x40, "field"][0x10].tile)                       # its own code: at (1, 1) and at (2, 1)
        # the leader's object is one of the characters': a character that walks may be the leader; D7 joins it to it
        s = at({0x10: "01 02 81 FF 02 02 D7 FF FE"}, start={0x31: (3, 3), 1: (7, 7)})
        self.assertEqual((s[0x14, "field"][1].tile, s[0x14, "field"][0x31].tile), ((8, 7), None))
        s = at({0x10: "02 02 D7 FF FE"}, start={0x31: (3, 3)})
        self.assertEqual(s[0x14, "field"][2].tile, (3, 3))
        self.assertEqual([ST.loop_start(E.obj_actions(bytes.fromhex(x)), k) for x, k in
                          (("C3 1D E0 02 1E E0 02 FC 06 FF", 5), ("1D FC 02 FF", 1), ("E0 02 FC 01 FF", 1))], [1, None, None])

    def test_who_a_cure_is_for(self):
        def ops(raw):
            got, t = self.scene(raw + " FE")
            return [(o[0], *o[1][:5], *[x for x in o[2] if x]) for o in got if len(o) > 1 and o[0] not in ("Exit", "Return")], t
        def each(command, value):
            return " ".join(f"{command} {who} {value}" for who in ("31", "32", "33", "34"))
        # the party member by member is the PR's "everybody" once: cured of all but Magitek, HP full, two HP taken
        self.assertEqual([o[:6] for o in ops(" ".join([each("88", "08 40"), each("8B", "7F"), each("8B", "81"), each("8C", "00")]))[0]],
                         [("RemoveCondition", 0, 0, 0, 0, 0), ("RecoveryHP", 9999, 1, 1, 0, 0), ("SubtractionHP", 0, 0, 0, 0, 0),
                          ("RecoveryMP", 1, 1, 1, 1, 0)])
        # one character, who has to have joined: Locke (2) loses Poison and Petrify, and is an imp
        got = [o[:4] for o in ops("88 01 BB FF 89 01 20 00 89 01 00 80")[0]]
        self.assertEqual(got, [("BranchByCharacter", 2, 1, 1), ("RemoveCondition", 10, 2, 0), ("RemoveCondition", 11, 2, 0),
                               ("BranchByCharacter", 2, 1, 1), ("AddCondition", 601, 2, 0)])
        # the second member alone, or HP taken from one character: nothing in the PR's scripts does it
        self.assertEqual([n for _, n in ops("89 32 20 00 8B 01 83")[1].stub_at.values()], ["status_add", "hp_restore"])

    def test_an_event_that_only_answers_the_button(self):
        import event_translate as T

        def answers(raw):
            program = self.program({0x10: raw})
            return T.action_facings(program, 0x10), T.examined_spot(program, 0x10, 5, 6)
        # C1 (any): the button is clear, or bit 1B2 (faces down) is clear -> to the return at 1A; else a gift
        self.assertEqual(answers("C1 B4 01 B2 01 1A 00 00 80 E8 FE"), ((2,), (5, 7)))
        import event_bindings as B

        def placed(raw, doors=()):
            o = B.tile_object(self.program({0x10: raw}), 0x10, 5, 6, 25, 36, 9, 100, "x", doors=doors)
            p = {q["name"]: q["value"] for q in o["properties"]}
            return p["object_type"], o["x"] // 16, o["y"] // 16 - 1, p.get("collision")
        self.assertEqual(placed("C1 B4 01 B2 01 1A 00 00 80 E8 FE"), (5, 25, 37, True))
        # the wall that is also a way out: the scene opens it, and nothing of its own may block the way then
        self.assertEqual(placed("C1 B4 01 B2 01 1A 00 00 80 E8 FE", {(5, 7)}), (5, 25, 37, False))
        self.assertEqual(placed("C0 B4 01 1A 00 00 80 E8 80 E9 FE"), (5, 25, 36, False))
        self.assertEqual(placed("80 E8 FE"), (2, 25, 36, None))
        # it answers from the side the event looks at it, and a thing the PR has near the tile only is the event's if it does too
        o = B.tile_object(self.program({0x10: "C1 B4 01 B2 01 1A 00 00 80 E8 FE"}), 0x10, 5, 6, 25, 36, 9, 100, "x")
        sides = {q["name"]: q["value"] for q in o["properties"]}["accept_action_direction"]
        self.assertEqual(sides, 1)                                                                 # its upper side
        self.assertTrue(B.answers((25, 36), (2,), (25, 37), {"accept_action_direction": 1}))
        self.assertFalse(B.answers((25, 36), (2,), (25, 37), {"accept_action_direction": 4}))      # a stone read from below
        self.assertFalse(B.answers((25, 36), (2,), (26, 36), {}))                                  # beside the party
        self.assertTrue(B.answers((25, 36), (2,), (25, 36), {"accept_action_direction": 0}))       # underfoot
        self.assertEqual(answers("C0 B4 01 1A 00 00 80 E8 80 E9 FE"), ((0, 1, 2, 3), (5, 6)))      # any direction
        self.assertEqual(answers("C1 B4 81 B2 01 1A 00 00 80 E8 FE"), (None, None))       # leaves when the button is pressed
        self.assertEqual(answers("C0 12 00 1A 00 00 80 E8 80 E9 FE"), (None, None))       # no test of the button
        self.assertEqual(answers("FE"), (None, None))

    def test_sounds_that_loop(self):
        import event_translate as T

        def sounds(raw):
            t = self.scene(raw)[1]
            t.blocks, t.sub_blocks = [], {}
            script = T.Translator.translate(t, 0x10)
            return [(o["mnemonic"], *o["operands"]["iValues"][:3]) for o in script["Mnemonics"]
                    if o["mnemonic"] in ("PlaySE", "PlayEnvSe", "StopSE", "StopEnvSe", "Exit")]
        stop = ("StopEnvSe", T.LOOP_SLOT, 0, 0)
        # a rumble starts, the next sound ends it, FF is silence, and nothing loops on after the event
        self.assertEqual(sounds("F4 A5 F4 06 F4 FF FE")[:8],
                         [stop, ("PlayEnvSe", 117, 1, T.LOOP_SLOT), stop, ("PlaySE", 123, 1, 0), ("StopSE", 0, 0, 0), stop, stop,
                          ("Exit", 0, 0, 0)])
        self.assertNotIn(stop, sounds("F4 06 FE"))
        # F6 is a command to the sound program: the song down to a fifth, and up again where the scene leaves off
        t = self.scene("F6 81 14 32 F6 82 00 FF F6 F1 00 00 F6 84 10 7F FE")[1]
        t.blocks, t.sub_blocks = [], {}
        got = [(o["mnemonic"], *o["operands"]["rValues"][:2]) for o in T.Translator.translate(t, 0x10)["Mnemonics"]
               if o["mnemonic"] in ("SetVolume", "StopBGM", "Exit")]
        self.assertEqual(got[:4], [("SetVolume", .7, .2), ("StopBGM", 0, 0), ("SetVolume", 0, 1), ("Exit", 0, 0)])
        self.assertEqual([name for _, name in t.stub_at.values()], ["song_ctrl"])      # the song's tempo

    def ops(self, raw, *names):
        import event_translate as T
        t = self.scene(raw)[1]
        t.blocks, t.sub_blocks = [], {}
        script = T.Translator.translate(t, 0x10)["Mnemonics"]
        return [o["operands"] for o in script if o["mnemonic"] in names], [o["mnemonic"] for o in script if o["mnemonic"] in names]

    def test_a_songs_noise_plays_as_the_rooms(self):
        # song 39 is wind: the music stops, the noise plays in the room's slot; the next song ends it, the scene's end doesn't
        got, names = self.ops("F0 39 F0 05 FE", "StopBGM", "PlayEnvSe", "StopEnvSe", "PlayBGM", "Exit")
        self.assertEqual(names[:5], ["StopBGM", "PlayEnvSe", "StopEnvSe", "PlayBGM", "Exit"])
        self.assertEqual((got[1]["iValues"][:3], got[2]["iValues"][:1]), ([949, 1, 0], [0]))
        self.assertEqual(self.ops("F6 10 39 78 FE", "StopBGM", "PlayEnvSe", "StopEnvSe", "Exit")[1][:3], ["StopBGM", "PlayEnvSe", "Exit"])

    def test_where_and_how_loud_the_effects_play(self):
        # F6 83 / 82: a clap of thunder far on the left, then the middle at full volume; F5 has a place of its own
        got, names = self.ops("F6 83 00 1E F6 82 00 64 F4 06 F6 82 00 FF F6 83 00 80 F4 06 F5 06 C0 00 FE", "PlaySE", "SysCall")
        self.assertEqual(names[:5], ["SysCall", "PlaySE", "SysCall", "PlaySE", "PlaySE"])
        self.assertEqual([o["rValues"][2] for o, n in zip(got, names) if n == "PlaySE"], [-.77, 0, .5])
        self.assertEqual([o["sValues"][0] for o, n in zip(got, names) if n == "SysCall"][:2],
                         ["KIT:sound_volume 100 0.0", "KIT:sound_volume 255 0.0"])
        # left low, they are put back where the scene leaves off; at full volume already, nothing is written
        self.assertEqual([o["sValues"][0] for o in self.ops("F6 82 10 A0 FE", "SysCall")[0]][-1], "KIT:sound_volume 255 0")
        self.assertEqual(self.ops("F6 82 00 FF FE", "SysCall")[1], [])

    def test_battle_switches_and_what_has_no_form(self):
        # a switch nothing tests is off in the PR anyway; one it keeps as a battle script's rule is left, with the reason
        import event_translate as T

        def script(raw):
            t = self.scene(raw)[1]
            t.blocks, t.sub_blocks = [], {}
            return T.Translator.translate(t, 0x10)["Mnemonics"], t
        ops, t = script("B9 4B B9 38 B9 44 B7 44 20 00 00 B8 4B 60 0F 10 FE")
        self.assertEqual([name for _, name in t.stub_at.values()],
                         ["battle_bit_clear", "battle_bit_clear", "if_battle_bit_clear", "battle_bit_set", "bg_palette"])
        why = [o["comment"] for o in ops if o["operands"]["sValues"][0].startswith("SNES:b")]
        self.assertTrue(len(why) == 4 and all("PR" in w for w in why), why)
        blur = next(o for o in script("62 0F FE")[0] if o["mnemonic"] == "ScreenEffect")["operands"]
        self.assertEqual((blur["iValues"][:2], blur["rValues"][0]), ([3, 1], .5))

    def test_moves_the_scene_goes_on_beside(self):
        import event_translate as T

        def script(*orders, between=(), before=()):
            """`orders`: (entity, waited) one after another, with the ops of `between` after each."""
            t = T.Translator(None, "sc_x")
            main = list(before)
            for who, waited in orders:
                main += t.puppet_ops([who], [[T.op("Move", i=[1, 1, -1], kind=2)]], waited)
                main += [T.op(m) if isinstance(m, str) else m for m in between]
            segs = T.moves_together([("Main", main + [T.op("Exit")])] + t.blocks)
            names = [o["mnemonic"] for o in segs[0][1] if o["mnemonic"] != "Nop"]
            sets = [o["operands"]["iValues"][:2] for _, b in segs[1:] for o in b if o["mnemonic"] == "SetPuppet"]
            runs = [(o["operands"]["iValues"] + [0])[0] for _, b in segs[1:] for o in b if o["mnemonic"] == "ExecPuppet"]
            return names, sets, runs
        # three people at once: a track each, none waited for until the scene ends
        self.assertEqual(script((3, False), (4, False), (5, False), between=["Msg"]),
                         (["Call", "Msg"] * 3 + ["FinishPuppet", "Exit"], [[0, 3], [1, 4], [2, 5]], [1, 1, 1]))
        # the same person again, or a party slot that may be the character: the first walk ends before the next
        self.assertEqual(script((3, False), (3, False))[0], ["Call", "FinishPuppet", "Call", "FinishPuppet", "Exit"])
        self.assertEqual(script((-1001, False), (-3, True))[0], ["Call", "FinishPuppet", "Call", "Exit"])
        # a waited order waits for everybody; a battle, a map and the like wait for the walks before them
        self.assertEqual(script((3, False), (4, True)), (["Call", "Call", "Exit"], [[0, 3], [1, 4]], [1, 0]))
        self.assertEqual(script((3, False), between=["ChangeMap"])[0], ["Call", "FinishPuppet", "ChangeMap", "Exit"])
        # a scene that waits for all its walks stays as it is
        self.assertEqual(script((3, True), (4, True)), (["Call", "Call", "Exit"], [[0, 3], [0, 4]], [0, 0]))
        # round a loop the same order meets itself
        again = T.op("Branch", i=[1, 0, "@L_0"], s=["ScenarioFlag1", "", "imm"])
        self.assertEqual(script((3, False), between=[again], before=[T.lab("L_0")])[0], ["FinishPuppet", "Call", "Branch", "FinishPuppet", "Exit"])

    def test_a_queue_as_a_puppet(self):
        import event_translate as T
        from unittest.mock import patch

        sprite = {"Default": ["Default_00", "Default_01"], "Dying": ["Dying_00"], "Laugh": ["Laugh_00", "Laugh_01"], "WalkL": ["WalkL_01"],
                  "WalkR": ["WalkR_01"]}

        def body(raw, **tiles):
            with patch.object(T, "pr_animations", return_value=sprite), patch.object(T.Translator, "local", lambda t, x, y: (x + 1, y)):
                ops, t = self.scene(raw, start_tiles=tiles.get("start", {}))
            block = [o for o in t.blocks[-1][1] if o["mnemonic"] not in ("Nop", "SetPuppet", "ExecPuppet", "Return", "Exit")]
            out = []
            for o in block:
                v = o["operands"]
                iv, rv = list(v["iValues"]), [x for x in v["rValues"] if x]
                while iv and iv[-1] == 0:
                    iv.pop()
                out.append((o["mnemonic"], *iv, *rv, *[x for x in v["sValues"] if x]))
            return out, t
        # speeds: as it comes (-1), slow (C1) half, double (C3); a diagonal between known tiles is a glide, else steps
        self.assertEqual(body("01 03 81 C1 82 FF FE")[0][0], ("Move", 1, 1, -1))
        self.assertEqual(body("01 04 D5 02 03 A1 FF FE")[0], [("SetPos", 3, 3), ("Lerp", 4, 4, .267, "WalkR")])
        self.assertEqual(body("01 02 C3 A5 FF FE")[0], [("Move", 1, 1, 2), ("Move", 0, 1, 2), ("Move", 1, 1, 2)])
        # a pose is the sprite's own animation of that one picture, else one the script brings (mirrored, half a laugh);
        # with the walking animation off the object slides on in it
        ops, t = body("01 06 09 C7 81 49 1D 07 FE")
        self.assertEqual(ops, [("CueAnim", "Dying"), ("Move", 1, 1, -1, "Dying"), ("CueAnim", "Dying_00R"), ("CueAnim", "Laugh_01"),
                               ("LookAt", 3)])
        self.assertEqual([(a["name"], a["frames"][0]["sprite_name"], a["frames"][0]["flip"]) for a in t.extra_anims],
                         [("Dying_00R", "Dying_00", True), ("Laugh_01", "Laugh_01", False)])
        # an endless round of poses is one looping animation, each picture as long as the SNES shows it
        ops, t = body("01 09 1D E0 04 1E E0 02 FC 06 FF FE")
        self.assertEqual(ops[-1][:1], ("CueAnim",))
        loop = next(a for a in t.extra_anims if a["play_mode"] == 1)
        self.assertEqual(([f["sprite_name"] for f in loop["frames"]], loop["play_speed"]), (["Laugh_01", "Laugh_01", "Laugh_00"], .4))
        # a jump: over the next tiles, or on the spot (its time comes off the wait that follows)
        self.assertEqual(body("01 03 DC 81 FF FE", start={1: (5, 5)})[0], [("Lerp", 6, 5, .267, 10, "WalkR")])
        self.assertEqual(body("01 04 DD E0 0A FF FE", start={1: (5, 5)})[0], [("Lerp", 5, 5, .517, 40, "Default"), ("Wait", .15)])
        # a spark can only glide: a Lerp with an animation the sprite lacks throws, and its track never ends
        with patch.dict(sprite, clear=True, Default=["Default_00"]):
            self.assertEqual(body("01 04 D5 02 03 A1 FF FE")[0], [("SetPos", 3, 3), ("Lerp", 4, 4, .267)])
        # a bit the queue sets (E1) is set by the scene; a picture the PR's sprite lacks is left out, and said
        with patch.object(T, "pr_animations", return_value=sprite):
            ops, t = self.scene("01 04 E1 41 18 FF FE")
        self.assertEqual(self.plain(ops)[0], ("SetFlag", [0x41], ["ScenarioFlag1"]))
        self.assertEqual(t.report["object", "pose the PR's sprite has no picture of"], 1)

    def test_graft_keeps_targets_with_repeated_labels(self):
        import event_translate as T

        t = T.Translator(None, "sc_grafted")
        targets = ("first", "second")
        source = t.assemble("sc_source", [T.lab("Main")] + [T.op("Call", i=["@" + name]) for name in targets],
                            [(name, [T.lab(name), T.op("Return")]) for name in targets])
        source_indices = [op["operands"]["iValues"][0] for op in source["Mnemonics"] if op["mnemonic"] == "Call"]
        for segment in source["Segments"][1:]:
            segment["Label"] = "repeated"
            source["Mnemonics"][segment["EntryPoint"]]["label"] = "repeated"
        t.graft(source)
        script = t.assemble(t.name, [T.lab("Main"), T.op("Exit")], t.blocks)
        self.assertEqual(T.check(script), [])
        self.assertEqual([op["operands"]["iValues"][0] for op in script["Mnemonics"] if op["mnemonic"] == "Call"],
                         [index + 2 for index in source_indices])


@unittest.skipUnless(HAVE_US and HAVE_JP, "needs the US and JP ROMs")
class Decoder(unittest.TestCase):
    def test_every_vanilla_script_decodes(self):
        for name in ("us", "jp"):
            c = prog(name).coverage()
            self.assertEqual(c["unknown"], {}, name)
            self.assertEqual(c["obj_unknown"], {}, name)
            self.assertGreater(c["instructions"], 44000, name)
            self.assertGreater(c["bytes"], 170000, name)
            # decorations whose NPC record holds no event (mid-script addresses, data)
            self.assertLess(len(c["entries_not_code"]), 80, name)

    def test_command_sizes_from_the_rom(self):
        rom = E.load("us")
        # the ROM's own command table (C0/98C4) agrees with the sizes the decoder uses
        d = rom.data
        handlers = [d[0x98C4 + 2 * i] | d[0x98C4 + 2 * i + 1] << 8 for i in range(203)]
        self.assertEqual(handlers[0xB2 - 0x35], 0xB1A1)    # call
        self.assertEqual(handlers[0xFE - 0x35], 0xB8D7)    # return
        for code, size in ((0x4B, 3), (0x4D, 3), (0x6B, 6), (0xB2, 4), (0xB3, 5), (0xE8, 4), (0x5D, 3), (0x70, 3)):
            self.assertEqual(rom.dialect.ops[code].size, size, hex(code))

    def test_a_known_scene(self):
        # Figaro's hidden wall (tile at map 20 (15, 57)): the scene and its "second time" branch
        p = prog("us")
        names = [p.code[(o, "field")].name for o in (0x2B148, 0x2B14C, 0x2B14E, 0x2B150, 0x2B151, 0x2B153)]
        self.assertEqual(names, ["call", "shake", "sound", "wait_30", "bit_set", "return"])
        self.assertEqual(p.code[(0x2B151, "field")].args["bit"], (0x1F0, True))
        ins = p.code[(0x2B190, "field")]
        self.assertEqual((ins.name, ins.args["dlg"]), ("dialog", 0x1AA))

    def test_world_map_scripts(self):
        # a World of Balance event tile runs the world map's vehicle commands: an if, then a map load
        p = prog("us")
        a = p.code[(0x5EB5, "vehicle")]
        self.assertEqual((a.name, a.args["bits"], a.targets), ("v_if_any", [(0x10B, False)], [("cond", 0x5EB4)]))
        b = p.code[(0x5EBB, "vehicle")]
        self.assertEqual((b.name, b.args["map"], b.next_mode), ("v_map", 0x37, "field"))


@unittest.skipUnless(HAVE_US and HAVE_DIALOG, "needs the US ROM and build/dialog/dialog_map.json")
class Translation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import event_translate as T
        cls.T = T
        cls.results = {a: r for a, *r in T.validate(prog=prog("us"))}

    def test_validation_scenes(self):
        # entry: (min dialogue share, dialogue in the PR's order, items, battles, maps) checked
        expect = {
            "CC/33F4": (1.0, True, None, None, None),
            "CC/0B70": (1.0, None, [213], None, None),
            "CC/0B1E": (1.0, True, [86, 121], None, None),
            "CB/B7F8": (0.8, True, None, [480], None),
            "CB/E767": (0.7, True, None, [450], [186]),
            "CA/9749": (0.85, None, None, None, None),
            "CB/75BF": (0.7, None, None, None, [311, 310, 305]),      # as the PR's own scene goes
        }
        for a, (share, order, items, battles, maps) in expect.items():
            g, res, stubs, done, n = self.results[a]
            self.assertGreaterEqual(res["msgs"]["share"], share, a)
            if order is not None:
                self.assertEqual(res["msgs"]["in_order"], order, a)
            if items is not None:
                self.assertEqual(sorted(res["items"]["ours"]), sorted(items), a)
            if battles is not None:
                self.assertEqual(res["battles"]["ours"], battles, a)
            if maps is not None:
                self.assertEqual(res["maps"]["ours"], maps, a)

    def test_story_flags(self):
        for a, flag in (("CA/7913", ("ScenarioFlag1", 61)), ("CC/0B70", ("ScenarioFlag2", 162)),
                        ("CC/0B1E", ("ScenarioFlag2", 161)), ("CB/B7F8", ("ScenarioFlag1", 117)),
                        ("CA/9749", ("ScenarioFlag1", 149))):
            self.assertIn(flag, [tuple(x) for x in self.results[a][1]["sets"]["ours"]], a)

    def test_scripts_are_well_formed(self):
        T = self.T
        p = prog("us")
        for a in T.VALIDATION:
            off = E.parse_addr(a)
            m = next(e[2] for e in p.entries if e[0] == off)
            sc, t = T.translate(p.rom, off, f"sc_snes_{off:06x}", snes_map=m, prog=p)
            for s in [sc] + [x[1] for x in t.after]:
                self.assertEqual(T.check(s), [], (a, s["Name"]))

    def test_figaro_wall_matches_the_pr(self):
        # the PR's own sc_e_0089: the same two lines in order, the scene's flag (bit 020 =
        # ScenarioFlag1 67, learned), Terra's step down and turn
        T = self.T
        p = prog("us")
        sc, t = T.translate(p.rom, 0x2B133, "sc_x", snes_map=20, prog=p)
        msgs = [m["operands"]["sValues"][0] for m in sc["Mnemonics"] if m["mnemonic"] == "Msg"]
        self.assertEqual(msgs, ["E0089_00_003_a_01", "E0089_00_003_a_02"])
        sets = [(m["operands"]["sValues"][0], m["operands"]["iValues"][0]) for m in sc["Mnemonics"]
                if m["mnemonic"] == "SetFlag"]
        self.assertIn(("ScenarioFlag1", 67), sets)
        moves = [m["operands"]["iValues"][:2] for m in sc["Mnemonics"] if m["mnemonic"] == "Move"]
        self.assertIn([2, 1], moves)

    def test_lost_battle_and_gil(self):
        # after a battle, "lost -> the game-over scene" (CA/5EA9) needs no PR code (Encount's own game
        # over); "not enough gil" (bit 1BE after 85) is RemoveGil's result in MapLocalVariable 0
        T = self.T
        p = prog("us")
        t = T.Translator(p.rom, "sc_x", prog=p)
        self.assertTrue(t.game_over_check(0x5EA9))
        self.assertFalse(t.game_over_check(0x2B148))
        # a scene the player failed (CC/5953: Tzen's timer ran out) calls the game-over scene itself: the PR's own
        # (sc_e_0638_1 goes there the same way), and nothing after it plays
        ops, goes_on = t.instr(p.code[(0x25953, "field")], False, False)
        self.assertEqual([o["operands"]["sValues"][0] for o in ops if o["mnemonic"] == "SysCall"],
                         [f"KIT:timer_reset {k}" for k in range(4)])
        warp = next(o for o in ops if o["mnemonic"] == "ChangeMap")
        self.assertEqual((warp["operands"]["iValues"][:2], warp["operands"]["sValues"][0]), ([584, 1], "sc_e_0258_1"))
        self.assertEqual((ops[-1]["mnemonic"], goes_on), ("Exit", False))
        self.assertIsNone(t.game_over_scene(0x2B148))
        ins = E.Instr.__new__(E.Instr)
        ins.op, ins.off, ins.args = 0xC0, 0, {"bits": [(T.GIL_SHORT, True)], "event": 0x10}
        self.assertEqual([(o["mnemonic"], o["operands"]["iValues"][:3], o["operands"]["sValues"][0]) for o in t.cond(ins)],
                         [("Branch", [0, 0, "@L_000010"], "MapLocalVariable")])

    def test_party_ops(self):
        # 99 with bit 7 of its count (vanilla's 99 81) -> the party menu, whose choice stands; walk-in bits decided
        T = self.T
        p = prog("us")
        t = T.Translator(p.rom, "sc_x", prog=p)
        ins = E.Instr.__new__(E.Instr)
        ins.op, ins.off, ins.name, ins.cls, ins.size = 0x99, 0, "party_menu", "menu", 4
        ins.mode = ins.next_mode = "field"
        ins.flow, ins.targets, ins.raw = "next", [], b"\x99\x81\x00\x00"
        ins.args = {"parties": 0x81, "fixed": 0}
        ops, ok = t.instr(ins, False, None)
        self.assertEqual([(o["mnemonic"], o["operands"]["sValues"][0]) for o in ops],
                         [("SysCall", T.PARTY_MENU.format("１")), ("SysCall", "KIT:party")])
        ins.op, ins.args = 0xC0, {"bits": [(0x1CC, True)], "event": 0x10}          # if 1CC set: never on a walk-in
        self.assertEqual(t.cond(ins), [])
        ins.op = 0xC1                                                                # any of (1CC clear): always
        ins.args = {"bits": [(0x1CC, False), (0x123, True)], "event": 0x10}
        self.assertEqual([o["mnemonic"] for o in t.cond(ins)], ["Jump"])

    def test_graft(self):
        # a PR script grafted into a translation (a mod's event that ends in vanilla's routine): its
        # code comes along with every jump target a label again, and the result is well formed
        import pr_script as S
        T = self.T
        p = prog("us")
        t = T.Translator(p.rom, "sc_x", snes_map=86, prog=p)
        label = t.graft(S.load("sc_npc_20071_23_1"))
        sc = t.assemble("sc_x", [T.lab("Main"), T.op("Jump", i=["@" + label]), T.op("Exit")], t.blocks)
        self.assertEqual(T.check(sc), [])
        msgs = [m["operands"]["sValues"][0] for m in sc["Mnemonics"] if m["mnemonic"] == "Msg"]
        self.assertIn("N004_C00_061_01_01", msgs)
        # callable: its main-level Exits become Returns (a puppet's Exit stays), so a Call comes back
        label = t.graft(S.load("sc_npc_20071_23_1"), callable_=True)
        sc = t.assemble("sc_x", [T.lab("Main"), T.op("Call", i=["@" + label]), T.op("Exit")], t.blocks)
        self.assertEqual(T.check(sc), [])
        start = next(s["EntryPoint"] for s in sc["Segments"] if s["Label"] == label)
        seg = next(s for s in sc["Segments"] if s["Label"] == label)
        ops = sc["Mnemonics"][start:start + seg["Count"]]
        self.assertFalse([m for m in ops if m["mnemonic"] == "Exit" and m.get("type", 1) == 1])
        self.assertTrue([m for m in ops if m["mnemonic"] == "Return"])

    def test_graft_duplicate_labels(self):
        # sc_map_30531_4 (the Cave to the Sealed Gate) names five targets twice (OFF457_OFF458 is a Main branch
        # target and the subroutine its Call reaches): every jump must still reach the instruction vanilla's does,
        # not the first label of that name (map 408 never loaded: a Call of the label just before it, 2026-11-28)
        import pr_script as S
        T = self.T
        p = prog("us")
        t = T.Translator(p.rom, "sc_x", snes_map=384, prog=p)
        van = S.load("sc_map_30531_4")
        label = t.graft(van, callable_=True)
        sc = t.assemble("sc_x", [T.lab("Main"), T.op("Call", i=["@" + label]), T.op("Exit")], t.blocks)
        self.assertEqual(T.check(sc), [])
        base = next(s["EntryPoint"] for s in sc["Segments"] if s["Label"] == label)
        vm, ms = van["Mnemonics"], sc["Mnemonics"]
        self.assertEqual([m["mnemonic"] for m in ms[base:base + len(vm)]],
                         [("Return" if m["mnemonic"] == "Exit" and m.get("type", 1) == 1 else m["mnemonic"]) for m in vm])
        for n, m in enumerate(vm):
            for k in T.JUMP_OPERANDS.get(m["mnemonic"], ()):
                tgt = m["operands"]["iValues"][k]
                if isinstance(tgt, int) and (k > 0 or tgt > 0 or m["mnemonic"] in ("Jump", "Call")):
                    self.assertEqual(ms[base + n]["operands"]["iValues"][k], base + tgt, f"[{n}] {m['mnemonic']}")

    def test_a_room_with_two_rows_is_the_first_s(self):
        """The Floating Continent has two rows in the game's map table (431, and 631 with other monsters and music for its
        last scene), and the game's scenes lead to 431."""
        ids, names = self.T.map_ids()
        self.assertEqual(ids["Map_30600"], 431)
        self.assertEqual({names[431], names[631]}, {"Map_30600"})


if __name__ == "__main__":
    unittest.main()
