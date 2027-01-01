"""The offline port audit (tools/audit): the gate's baseline, a port read in layers, the lint, the PR script walk, the
column audit and the checks that wrap a mod's own tools, each on a small made-up port (no game files, no ROM).

    python -m unittest tests.test_port_audit -v
"""
import json
import os
import shutil
import sys
import tempfile
import textwrap
import unittest
import zipfile
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "tools")
sys.path.insert(0, TOOLS)
from audit import checks, columns, compare, gate, lint, model, party_ff5, prscript, walker  # noqa: E402
from audit import snes_ff5  # noqa: E402

SERIAL = ("Assets", "GameAssets", "Serial")


def write(root, rel, text):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text if isinstance(text, str) else json.dumps(text))
    return path


def op(name, i=(), s=(), label=None):
    m = {"mnemonic": name, "operands": {"iValues": list(i), "sValues": list(s)}}
    if label:
        m["label"] = label
    return m


def script(root, room, name, ms):
    place = "_".join(room.split("_")[:2])
    return write(root, f"{place.lower()}/Assets/GameAssets/Serial/Res/Map/{place}/{room}/{name}.json", {"Mnemonics": ms})


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="port-audit-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.van = os.path.join(self.tmp, "vanilla")
        self.port = os.path.join(self.tmp, "seed")
        os.makedirs(self.van)
        os.makedirs(self.port)

    def table(self, root, name, rows):
        cols = list(rows[0])
        write(root, f"master/Assets/GameAssets/Serial/Data/Master/{name}.csv",
              ",".join(cols) + "\n" + "".join(",".join(str(r[c]) for c in cols) + "\n" for r in rows))


class Layers(Tmp):
    def test_a_ports_file_wins_over_what_lies_under_it_and_the_games(self):
        static = os.path.join(self.tmp, "static")
        for root, text in ((self.van, "van"), (static, "static"), (os.path.join(self.port, "files"), "seed")):
            write(root, "map_1/x.json", {"from": text})
        write(self.van, "map_1/only_van.json", {"from": "van"})
        write(static, "map_1/only_static.json", {"from": "static"})
        p = model.Port(self.port, self.van, under=[static])
        self.assertEqual(p.json_file("map_1", "x.json")["from"], "seed")
        self.assertEqual(p.json_file("map_1", "only_static.json")["from"], "static")
        self.assertEqual(p.json_file("map_1", "only_van.json")["from"], "van")
        self.assertEqual(p.rel(os.path.join(self.port, "files", "map_1", "x.json")), "map_1/x.json")
        self.assertTrue(p.is_ours(os.path.join(static, "map_1", "only_static.json")))
        self.assertFalse(p.is_ours(os.path.join(self.van, "map_1", "only_van.json")))
        # one copy of a file the layers share: the highest
        got = [p.rel(f) for f in p.walk(lambda f: f == "x.json")]
        self.assertEqual(got, ["map_1/x.json"])

    def test_tables_and_texts_lay_the_ports_rows_over_the_games(self):
        self.table(self.van, "item", [{"id": 1, "buy": 10}, {"id": 2, "buy": 20}])
        self.table(self.port, "item", [{"id": 2, "buy": 99}])
        write(self.van, "message/Assets/GameAssets/Serial/Data/Message/system_en.txt", "A\tone\nB\ttwo\n")
        write(self.port, "message/Assets/GameAssets/Serial/Data/Message/system_en.txt", "B\tdeux\n")
        p = model.Port(self.port, self.van)
        self.assertEqual({i: r["buy"] for i, r in p.table("item").items()}, {1: "10", 2: "99"})
        self.assertEqual(p.vanilla_table("item")[2]["buy"], "20")
        self.assertEqual(p.text("system_en"), {"A": "one", "B": "deux"})
        self.assertEqual(p.port_text_keys("system_en"), frozenset({"B"}))


class Lint(Tmp):
    def test_what_a_ports_script_names_that_nothing_holds(self):
        write(self.van, "message/Assets/GameAssets/Serial/Data/Message/story_mes_en.txt", "KNOWN\thello\n")
        script(self.van, "Map_1_1", "sc_after", [op("Exit")])
        script(self.port, "Map_1_1", "sc_e_0001", [
            op("Msg", s=["KNOWN"]), op("Msg", s=["GONE"]), op("Jump", i=[99]),
            op("ChangeMap", i=[2, 1], s=["sc_after"]), op("ChangeMap", i=[2, 1], s=["sc_nowhere"]),
            op("Msg", s=["PLUGIN_LINE"])])
        p = model.Port(self.port, self.van)
        p.extra_keys.add("PLUGIN_LINE")
        keys = sorted(f["key"] for f in lint.run(p))
        self.assertEqual(keys, ["lint/script/Map_1_1/sc_e_0001.json:1:line", "lint/script/Map_1_1/sc_e_0001.json:2:jump",
                                "lint/script/Map_1_1/sc_e_0001.json:4:script"])

    def test_a_question_of_the_ports_own_starts_on_its_first_choice(self):
        asks = [op("Select", i=[0, 0, n], s=[name, "NO"]) for name, n in (("YES", 1), ("MINE", 0), ("MINE_TOO", 1))]
        script(self.van, "Map_1_1", "sc_e_0002", asks[:1])
        script(self.port, "Map_1_1", "sc_e_0002", asks)
        keys = [f["key"] for f in lint.run(model.Port(self.port, self.van))]
        self.assertEqual(keys, ["lint/script/Map_1_1/sc_e_0002.json:2:cursor"])
        for where in (self.van, self.port):                     # (the game's own, which has no names: not the port's business)
            script(where, "Map_1_1", "sc_e_0002", [op("Select", i=[0, 0, 1])])
        self.assertEqual(lint.run(model.Port(self.port, self.van)), [])

    def test_a_script_of_the_ports_own_is_written_with_its_cursor_first(self):
        import pr_script
        ask = lambda: {"Mnemonics": [op("Select", i=[0, 0, 1])]}  # noqa: E731
        self.assertEqual(pr_script.first_choice(ask())["Mnemonics"][0]["operands"]["iValues"], [0, 0, 0])

    def test_a_fight_needs_its_party(self):
        self.table(self.van, "monster_party", [{"id": 1, "monster1": 5}])
        self.table(self.port, "monster_party", [{"id": 2000, "monster1": 6}])
        script(self.van, "Map_1_1", "sc_e_0003", [op("Encount", i=[77])])
        script(self.port, "Map_1_1", "sc_e_0003", [op("Encount", i=[n], s=["sc_e_0003"]) for n in (1, 2000, 77, 4065)])
        keys = [f["key"] for f in lint.run(model.Port(self.port, self.van))]
        self.assertEqual(keys, ["lint/script/Map_1_1/sc_e_0003.json:3:party"])

    def test_a_payment_takes_a_product_group_and_an_item_a_content(self):
        # the PR's RemoveGil looks its number up as a product group: an amount of gil that is none throws there, and the
        # player never gets the field back (a mod's 3000-gil stone, 2026-12-27)
        self.table(self.van, "product", [{"id": 1, "group_id": 201, "coefficient": 500}])
        self.table(self.port, "product", [{"id": 900, "group_id": 210, "coefficient": 3000}])
        self.table(self.van, "content", [{"id": 1, "type_id": 1}, {"id": 2, "type_id": 1}])
        script(self.van, "Map_1_1", "sc_e_0005", [op("GetItem", i=[77, 1])])
        script(self.port, "Map_1_1", "sc_e_0005", [op("RemoveGil", i=[n]) for n in (201, 210, 3000)] + [op("SetGilTag", i=[500])] +
               [op("GetItem", i=[n, 1]) for n in (1, 77, 78)] + [op("RemoveItem", i=[79, 1])])
        keys = [f["key"] for f in lint.run(model.Port(self.port, self.van))]
        self.assertEqual(keys, [f"lint/script/Map_1_1/sc_e_0005.json:{k}:row" for k in (2, 3, 6, 7)])

    def test_a_glide_needs_an_animation_of_the_sprite(self):
        self.table(self.van, "mapobject", [{"id": 9, "asset_name": "mo_spark"}, {"id": 1009, "asset_name": "mo_the_mods"}])
        write(self.van, "mo_spark/Assets/anim_info.json", {"animation": [{"name": "Default", "frames": []}]})
        room = [{"id": n, "properties": [{"name": "entity_id", "value": n}, {"name": "asset_id", "value": a}]}
                for n, a in ((3, 9), (4, 1009))]
        write(self.van, "map_1/Assets/GameAssets/Serial/Res/Map/Map_1/Map_1_1/entity_default.json", {"layers": [{"objects": room}]})
        glides = [op("Lerp", s=[name] if name else []) for name in ("Default", "WalkR", "Mine", None)]
        script(self.port, "Map_1_1", "sc_e_0004", [op("SetPuppet", i=[0, 3, 4]), op("SetPuppet", i=[1, 4, 4]), op("ExecPuppet"),
                                                   op("Return"), *glides, op("Exit")])
        keys = [f["key"] for f in lint.run(model.Port(self.port, self.van))]
        self.assertEqual(keys, ["lint/glide/Map_1_1/sc_e_0004.json:5", "lint/glide/Map_1_1/sc_e_0004.json:6"])

    def test_a_character_starts_with_what_each_slot_takes(self):
        def char(cid, *items):
            return dict({"id": cid}, **{f"content_id{k}": c for k, c in enumerate(items, 1)})
        self.table(self.van, "content", [{"id": c, "type_id": t, "type_value": v} for c, t, v in
                                         ((93, 2, 1), (94, 2, 2), (201, 3, 5), (198, 3, 2), (199, 3, 3), (217, 3, 21), (200, 3, 4))])
        self.table(self.van, "weapon", [{"id": 1, "parts_group_id": 1}, {"id": 2, "parts_group_id": 1}])
        self.table(self.van, "armor", [{"id": r, "parts_group_id": g} for r, g in ((5, 2), (2, 3), (3, 4), (21, 4), (4, 5))])
        self.table(self.van, "character_status", [char(1, 94, 201, 198, 199, 200, 200), char(7, 93, 93, 198, 217, 200, 200)])
        self.table(self.port, "character_status", [char(1, 201, 94, 198, 199, 200, 200)])    # a shield in the other hand
        self.assertEqual([], lint.run(model.Port(self.port, self.van)))
        self.table(self.port, "armor", [{"id": 21, "parts_group_id": 5}])                    # the hat's row is a relic now
        keys = [f["key"] for f in lint.run(model.Port(self.port, self.van))]
        self.assertEqual(keys, ["lint/gear/7:4"])

    def test_a_room_with_monsters_counts_its_steps(self):
        room = {"id": 5, "map_name": "Map_1_1", "monster_set_id": 9, "subtract_steps": 109}
        self.table(self.van, "map", [room, dict(room, id=6, monster_set_id=0, subtract_steps=0)])
        self.assertEqual([], lint.run(model.Port(self.port, self.van)))
        self.table(self.port, "map", [dict(room, id=600, subtract_steps=0)])
        self.assertEqual([f["key"] for f in lint.run(model.Port(self.port, self.van))], ["lint/battles/600"])
        import snes_rooms
        self.assertEqual(snes_rooms.counts_steps({"monster_set_id": "9", "subtract_steps": "0"})["subtract_steps"], "109")
        self.assertEqual(snes_rooms.counts_steps({"monster_set_id": "0", "subtract_steps": "0"})["subtract_steps"], "0")
        self.assertEqual(snes_rooms.counts_steps({"monster_set_id": "9", "subtract_steps": "121"})["subtract_steps"], "121")

    def test_a_character_who_learns_by_level_has_the_command(self):
        self.table(self.van, "command", [{"id": 7, "ability_group_id": 1}, {"id": 1, "ability_group_id": 0}])
        self.table(self.van, "ability", [{"id": 40, "ability_group_id": 1}])
        self.table(self.van, "content", [{"id": 300, "type_id": 4, "type_value": 40}])
        self.table(self.van, "learning", [{"id": 1, "type_id": 1, "value1": 3, "job_id": 1, "content_id": 300}])
        self.table(self.van, "character_status", [{"id": 1, "job_id": 1, "command_id1": 1, "command_id2": 7},
                                                  {"id": 9, "job_id": 9, "command_id1": 1, "command_id2": 0}])
        self.assertEqual([], lint.run(model.Port(self.port, self.van)))
        self.table(self.port, "learning", [{"id": 2, "type_id": 1, "value1": 1, "job_id": 9, "content_id": 300}])
        keys = [f["key"] for f in lint.run(model.Port(self.port, self.van))]
        self.assertEqual(keys, ["lint/learns/9:1"])
        # somebody else of the job has the command: the lessons are theirs (FF VI's moogles share Mog's job)
        self.table(self.port, "character_status", [{"id": 10, "job_id": 9, "command_id1": 1, "command_id2": 7}])
        self.assertEqual([], [f["key"] for f in lint.run(model.Port(self.port, self.van))])

    def test_what_the_games_own_copy_names_too_is_the_games_business(self):
        script(self.van, "Map_1_1", "sc_e_0002", [op("Msg", s=["THEIRS"]), op("Exit")])
        script(self.port, "Map_1_1", "sc_e_0002", [op("Msg", s=["THEIRS"]), op("Msg", s=["OURS"]), op("Exit")])
        keys = [f["key"] for f in lint.run(model.Port(self.port, self.van))]
        self.assertEqual(keys, ["lint/script/Map_1_1/sc_e_0002.json:1:line"])

    def package(self, dialog):
        """A port whose event 1 says line 7 (C8) and whose entry 5 is a villager with lines 8, 9 and
        another its event 2 never says (A0 0, A0 1)."""
        import base64
        import ff5_events as EV
        code = bytes([0xFF, 0xC8, 7, 0x80, 0xFF, 0xA0, 0, 0xA0, 1, 0xFF])       # bit 15 of a line id: the window's place
        write(self.port, "event_dialect.json", EV.dialect())
        write(self.port, "event_vm.json", {
            "game": "ff5", "code": base64.b64encode(code).decode(), "events": [0, 1, 5], "owned": [3], "maps": {},
            "entries": {"5": {"cases": [[[], 2]], "npc_list": [8, 9, 0x7000]}}, "start": {"event": 1}, "dialog": dialog})
        return model.Port(self.port, self.van)

    def test_a_line_an_event_or_a_villager_says_needs_text(self):
        write(self.van, "message/Assets/GameAssets/Serial/Data/Message/story_mes_en.txt", "KNOWN\thello\n")
        p = self.package({"7": {"key": "KNOWN"}, "8": {"key": "KNOWN", "keys": ["KNOWN", "GONE"]}, "9": {"text": "Hi!"}})
        self.assertEqual([f["key"] for f in lint.run(p)], ["lint/dialog/line:8"])       # a key with no text
        p = self.package({"8": {"text": "Hi!"}})
        self.assertEqual([f["key"] for f in lint.run(p)], ["lint/dialog/line:7", "lint/dialog/line:9"])

    def test_what_an_event_or_a_map_plays_needs_a_piece(self):
        import base64
        import ff5_events as EV
        code = bytes([0xFF, 0xB4, 0x02, 0xB4, 0x05, 0xB5, 0x10, 0xD5, 0x11, 0, 0xF0, 0xD0, 0x81, 0x40, 0xD0, 0xF3, 0, 0xFF])
        pkg = {"game": "ff5", "code": base64.b64encode(code).decode(), "events": [0, 1], "owned": [3, 4], "entries": {},
               "maps": {"3": {"song": 2}, "4": {"song": 9}, "5": {"song": 12}},       # 5 is the PR's own room
               "start": {"event": 1}, "dialog": {}, "songs": {"2": 27}, "sounds": {"16": 55}, "pr_ops": {"11": {"ops": []}}}
        write(self.port, "event_dialect.json", EV.dialect())
        write(self.port, "event_vm.json", pkg)
        self.assertEqual([f["key"] for f in lint.run(model.Port(self.port, self.van))],
                         ["lint/audio/driver:F300", "lint/audio/song:05", "lint/audio/song:09", "lint/audio/sound:11"])

    def test_the_base_translations_wording_is_not_shipped(self):
        import snes_wording as W
        story = "message/Assets/GameAssets/Serial/Data/Message/story_mes_en.txt"
        write(self.van, story, "A\tThe old tower fell long ago.\nB\tWho goes there?\n")
        write(self.port, story, "A\tThat tower has been a ruin since my grandfather's day!\n"
                                "B\tThe old tower fell long ago.\n")
        p = self.package({"7": {"text": "Bring four tablets to reach the end of the Rift."},
                          "8": {"text": "Pip: That tower has been a ruin<P>\\nsince your grandfather's day!"}, "9": {"key": "A"}})
        script = ["Old man: That tower has been a ruin since my grandfather's day!", "The old tower fell long ago."]
        got = lint.wording(p, W.build(script))
        # the mod's own line and the PR's (on another key) stay; the script's, whole or with a name changed, don't
        self.assertEqual(sorted(f["key"] for f in got), ["lint/wording/A", "lint/wording/line:8"])


class Scripts(Tmp):
    """The walk that found the Tycoon return (2026-12-18): a scene behind a story flag the port leaves clear, reached
    through a map change's after-script in a room the mod doesn't own."""

    def setUp(self):
        super().setUp()
        script(self.van, "Map_1_1", "sc_door", [
            op("Branch", i=[36, 0, 3], s=["ScenarioFlag1", "＝", "imm"], label="Main"),
            op("ChangeMap", i=[7, 1]), op("Exit"),
            op("ChangeMap", i=[72, 1], s=["sc_scene"])])
        script(self.van, "Map_1_1", "sc_scene", [op("Msg", s=["L1"]), op("Msg", s=["L2"]), op("SetFlag", i=[36], s=["ScenarioFlag1"])])
        self.scripts = prscript.Scripts(model.Port(self.port, self.van))

    def test_a_clear_flag_plays_the_scene(self):
        r = self.scripts.run("sc_door", flags=lambda seg, idx: 0)
        self.assertEqual(r.lines(), 2)
        self.assertIn("sc_scene", r.scripts)

    def test_a_set_flag_does_not(self):
        r = self.scripts.run("sc_door", flags=lambda seg, idx: 1)
        self.assertEqual(r.lines(), 0)
        self.assertNotIn("sc_scene", r.scripts)

    def test_an_unknown_flag_takes_both_ways_and_is_recorded_as_read(self):
        r = self.scripts.run("sc_door")
        self.assertEqual(r.lines(), 2)
        self.assertEqual(len(r.reads), 1)


class Columns(unittest.TestCase):
    """Vanilla rows whose columns follow their records, and a mod row that kept its template's value."""

    def setUp(self):
        # record: byte 0 = targeting (2 one ally, 0x2A the party), byte 1 = hit rate, bytes 2-3 = power (a word)
        import random
        rnd = random.Random(7)
        self.records, self.rows = {}, {}
        for i in range(1, 31):
            target = 0x2A if i % 3 == 0 else 2
            hit, power = 50 + (i % 5) * 10, 100 * i
            self.records[i] = bytes([target, hit, power & 255, power >> 8])
            self.rows[i] = {"id": str(i), "renge_id": "9" if target == 0x2A else "1", "accuracy_rate": str(hit),
                            "standard_value": str(power), "icon": str(rnd.randrange(4))}

    def test_what_follows_what_is_learned_from_the_games_own_rows(self):
        deps = columns.learn(self.rows, self.records, skip=("id",))
        self.assertEqual(deps["accuracy_rate"][:2], ("same", "byte 1"))
        self.assertEqual(deps["standard_value"][:2], ("same", "word 2"))
        self.assertEqual(deps["renge_id"][0], "follows")
        self.assertNotIn("icon", deps)          # nothing in the record decides it

    def test_a_row_that_kept_its_templates_value(self):
        # the mod's spell 40 is built on vanilla 1 (one ally, hit 60, power 100); its own record says the party, 255, 900
        mod = {40: bytes([0x2A, 60, 900 & 255, 900 >> 8]), 2: self.records[2]}
        port = dict(self.rows)
        port[40] = dict(self.rows[1], id="40", standard_value="900")        # the porter wrote the power only
        spec = columns.Rows("ability", self.records, mod, templates={40: 1})
        found = {f["detail"]["column"]: f for f in columns.check(spec, self.rows, port)}
        self.assertEqual(set(found), {"renge_id"})                          # the hit rate is the template's own: same
        self.assertEqual(found["renge_id"]["severity"], "medium")
        self.assertEqual(found["renge_id"]["detail"]["expected"], "9")
        # ... and once the porter writes the range, nothing
        port[40]["renge_id"] = "9"
        self.assertEqual(columns.check(spec, self.rows, port), [])

    def test_a_number_the_porter_left_is_high(self):
        mod = {5: bytes([2, 99, 0x34, 0x12])}                               # vanilla row 5 re-made: hit 99, power 0x1234
        spec = columns.Rows("ability", self.records, mod)
        found = {f["detail"]["column"]: f["severity"] for f in columns.check(spec, self.rows, dict(self.rows))}
        self.assertEqual(found, {"accuracy_rate": "high", "standard_value": "high"})

    def test_a_row_the_mod_left_alone_is_no_finding(self):
        spec = columns.Rows("ability", self.records, dict(self.records))
        self.assertEqual(columns.check(spec, self.rows, dict(self.rows)), [])


class Checks(Tmp):
    def port_obj(self):
        return model.Port(self.port, self.van)

    def test_a_log_line_that_says_a_step_failed(self):
        write(self.port, "generate.log", "ok\nTraceback (most recent call last):\nWARNING: Patch 3 ignored\nwarning: 12 rows left\nwarning: 15 rows left\n")
        audit = checks.log_clean("generator", "generate.log", allow=(r"^WARNING: Patch ",))
        keys = sorted(f["key"] for f in audit(self.port_obj()))
        self.assertEqual(keys, ["checks/generator/Traceback (most recent call last):", "checks/generator/warning: N rows left"])

    def test_each_failing_test_is_a_finding(self):
        pkg = os.path.join(self.tmp, "t")
        write(pkg, "tests/__init__.py", "")
        write(pkg, "tests/test_x.py", textwrap.dedent("""
            import unittest
            class X(unittest.TestCase):
                def test_good(self): pass
                def test_bad(self): self.assertEqual(1, 2)
        """))
        found = checks.unittests("tests", "tests.test_x", cwd=pkg)(self.port_obj())
        self.assertEqual(len(found), 1)
        self.assertIn("test_bad", found[0]["key"])

    def test_a_command_that_ends_non_zero_with_nothing_parsed(self):
        audit = checks.command("tool", [sys.executable, "-c", "import sys; print('boom'); sys.exit(3)"], cwd=self.tmp)
        found = audit(self.port_obj())
        self.assertEqual([f["key"] for f in found], ["checks/tool/exit"])
        self.assertIn("boom", found[0]["text"])

    def test_once_runs_on_the_first_port_only(self):
        audit = checks.command("tool", [sys.executable, "-c", "import sys; sys.exit(1)"], cwd=self.tmp, once=True)
        self.assertEqual(len(audit(self.port_obj())), 1)
        self.assertEqual(audit(self.port_obj()), [])


PROFILE_TOOL = '''
import json, os, sys
sys.path.insert(0, {tools!r})
from audit import gate, model

def make(spec, dest):
    with open(os.path.join(dest, "x_seed.json"), "w") as f:
        json.dump(spec, f)

def audit(port):
    with open({state!r}) as f:
        return [model.finding("a", "r", k, sev, "text") for k, sev in json.load(f)]

def broken(port):
    raise ValueError("no such table")

PROFILE = gate.Profile("fake", __file__, {root!r}, [{{"name": "one"}}, {{"name": "two"}}], make,
                       lambda folder: model.Port(folder, {root!r}), {{"a": audit}}, depends=[])

if __name__ == "__main__":
    sys.exit(gate.main(PROFILE))
'''


class Gate(Tmp):
    """The verdict: a high or medium finding that isn't in the baseline stops the gate; a baseline entry nothing
    produces any more is named as fixed."""

    def setUp(self):
        super().setUp()
        self.state = os.path.join(self.tmp, "state.json")
        tool = write(self.tmp, "fake_audit.py", PROFILE_TOOL.format(tools=TOOLS, state=self.state, root=self.tmp))
        import importlib.util
        spec = importlib.util.spec_from_file_location("fake_audit", tool)
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.profile = self.mod.PROFILE
        # one after the other, in this process: these tests change the profile as it stands here
        patch = mock.patch.dict(os.environ, PRKIT_AUDIT_JOBS="1")
        patch.start()
        self.addCleanup(patch.stop)

    def findings(self, rows):
        with open(self.state, "w") as f:
            json.dump(rows, f)

    def run_gate(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gate.run(self.profile)
        return code, out.getvalue()

    def test_new_known_and_fixed(self):
        self.findings([["k1", "high"], ["k2", "low"]])
        code, out = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("new: 1", out)                      # the low one doesn't gate
        self.assertTrue(os.path.exists(os.path.join(self.profile.seed_dir, "two", "x_seed.json")))
        with contextlib_null():
            gate.accept(self.profile, [], new="because")
        self.assertEqual(self.run_gate()[0], 0)
        self.findings([["k3", "medium"]])
        code, out = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("FIXED (take it out of the baseline): a/r/k1", out)
        with open(os.path.join(self.profile.work, "report.json"), encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual(doc["new"], ["a/r/k3"])
        self.assertEqual(doc["findings"][0]["ports"], ["one", "two"])

    def test_a_reason_says_somebody_looked(self):
        """What the first run listed stays named until somebody looks, and nothing high goes in without a look."""
        self.findings([["k1", "medium"]])
        self.run_gate()
        with contextlib_null():
            gate.accept(self.profile, [], new="untriaged: listed by the first run")
        code, out = self.run_gate()
        self.assertEqual(code, 0)
        self.assertIn("1 of them never looked at", out)
        self.assertRegex(out, r"NOBODY LOOKED +medium a/r/k1")
        self.findings([["k1", "medium"], ["k2", "high"]])
        self.run_gate()
        for why in ("untriaged", "not reviewed yet: later"):
            with self.assertRaises(SystemExit):
                gate.accept(self.profile, ["a/r/k2", why])
        with contextlib_null():
            gate.accept(self.profile, ["a/r/k1", "right: the mod's own", "a/r/k2", "right: seen in the game"])
        self.assertIn("0 of them never looked at", self.run_gate()[1])

    def test_an_audit_that_breaks_is_a_finding(self):
        self.profile.audits["b"] = self.mod.broken
        self.findings([])
        code, out = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("b/crashed/ValueError", out)

    def test_a_port_is_kept_until_what_it_is_made_from_changes(self):
        self.findings([])
        self.run_gate()
        mark = os.path.join(self.profile.seed_dir, "one", "x_seed.json")
        first = os.path.getmtime(mark)
        self.run_gate()
        self.assertEqual(os.path.getmtime(mark), first)
        dep = write(self.tmp, "dep/data.json", "1")
        self.profile.depends.append((os.path.dirname(dep), lambda f: True))
        os.utime(mark, (first - 100, first - 100))
        self.run_gate()
        self.assertGreater(os.path.getmtime(mark), first - 50)


TOGETHER_TOOL = '''
import os, sys
sys.path.insert(0, {tools!r})
from audit import checks, gate, model

def make(spec, dest):
    open(os.path.join(dest, "x_seed.json"), "w").write("{{}}")

def first(port):
    port.shared["seen"] = port.name
    return [model.finding("first", "r", "base", "medium", "the same in every port"),
            model.finding("first", "r", port.name, "low", port.name)]

def second(port):          # (it reads what the first found: the two share a process)
    return [model.finding("second", "r", port.shared["seen"], "high", "after the first")]

def broken(port):
    raise ValueError("no such table")

def dies(port):
    os._exit(7)

def parse(out, port):
    return [model.finding("cmd", "r", out.strip(), "medium", "a command's")]

ECHO = checks.PY + ["-c", "import sys; print(sys.argv[1])"]
AUDITS = {{"first": first, "each": checks.command("each", ECHO + ["{{name}}"], cwd={root!r}, parse=parse),
          "second": second, "base": checks.command("base", ECHO + ["base-{{name}}"], cwd={root!r}, parse=parse, once=True),
          "fails": checks.command("fails", checks.PY + ["-c", "raise SystemExit(3)"], cwd={root!r}), "broken": broken}}
if {dies!r}:
    AUDITS["dies"] = dies
PROFILE = gate.Profile("fake", __file__, {root!r}, [{{"name": "one"}}, {{"name": "two"}}, {{"name": "three"}}], make,
                       lambda folder: model.Port(folder, {root!r}), AUDITS)

if __name__ == "__main__":
    sys.exit(gate.main(PROFILE))
'''


class Together(Tmp):
    """Audits at the same time: the report of one after the other, and nothing that failed to run reads as clean."""

    def report(self, jobs, dies=False):
        import subprocess
        tool = write(self.tmp, "together_audit.py", TOGETHER_TOOL.format(tools=TOOLS, root=self.tmp, dies=dies))
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", tool, "run"], capture_output=True, text=True,
                           encoding="utf-8", env=dict(os.environ, PRKIT_AUDIT_JOBS=str(jobs)))
        with open(os.path.join(self.tmp, "build", "audit", "report.json"), encoding="utf-8") as f:
            doc = json.load(f)
        doc.pop("seconds")
        for x in doc["findings"]:
            x["detail"].pop("trace", None)
        return p.returncode, doc

    def test_the_report_is_the_same(self):
        self.maxDiff = None
        one, many = self.report(1), self.report(4)
        self.assertEqual(one, many)
        self.assertEqual(one[0], 1)
        keys = {x["key"]: x["ports"] for x in many[1]["findings"]}
        self.assertEqual(keys["first/r/base"], ["one", "two", "three"])
        self.assertEqual(keys["second/r/two"], ["two"])
        self.assertEqual(keys["cmd/r/base-one"], ["one"])            # the base's check: the first port only
        self.assertNotIn("cmd/r/base-two", keys)
        self.assertIn("checks/fails/exit", many[1]["new"])
        self.assertIn("broken/crashed/ValueError", many[1]["new"])

    def test_a_process_that_dies_is_a_finding(self):
        code, doc = self.report(4, dies=True)
        self.assertEqual(code, 1)
        self.assertIn("dies/crashed/process", doc["new"])
        self.assertIn("first/crashed/process", doc["new"])           # (what it had found went with it: not a clean pass)


class Walker(Gate):
    """What the walker saw in the game, applied by the gate: harmless leaves the report, confirmed is high with what
    was seen, and evidence for a finding the audit words differently counts for nothing."""

    def evidence(self, verdict, text=None):
        self.findings([["k1", "medium"]])
        self.profile.after = None
        self.run_gate()
        with open(os.path.join(self.profile.work, "report.json"), encoding="utf-8") as f:
            f1 = json.load(f)["findings"][0]
        if text:
            f1 = dict(f1, text=text)
        path = os.path.join(self.tmp, "walker.json")
        walker.save(path, walker.record({}, [({"key": f1["key"], "content": walker.content(f1), "kind": "live"},
                                              ["own no action", "seconds 2.0"], verdict, "seen in the game")], "one", "t"))
        self.profile.after = walker.after(path)

    def test_harmless_leaves_the_report(self):
        self.evidence("harmless")
        code, out = self.run_gate()
        self.assertEqual(code, 0)
        self.assertIn("walker    harmless", out)
        self.assertNotIn("a/r/k1", out)

    def test_confirmed_is_high_with_what_was_seen(self):
        self.evidence("confirmed")
        code, out = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("NEW high   a/r/k1", out)
        self.assertIn("WALKED (one, ", out)

    def test_evidence_for_other_words_counts_for_nothing(self):
        self.evidence("harmless", text="what the audit said before the port changed")
        code, out = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("NEW medium a/r/k1", out)

    def test_a_record_read_from_a_run_log(self):
        log = write(self.tmp, "run.log", "[Info   :Extra Options] [walk] walk done c0007 | own action started; item 251 1; "
                                         "bit +1A2; prflag +2:17; battle; map 131 4 9; script sc_e_0070; seconds 6.5\n"
                                         "[Info   :Extra Options] [walk] walk error c0008 | NullReferenceException: x in Act\n")
        got = walker.read_log(log)
        self.assertEqual(got["c0008"], ["error NullReferenceException: x in Act"])
        g = walker.game_shape(got["c0007"])
        self.assertEqual((g["items"], g["bits"], g["fights"], g["map"], g["scripts"]),
                         ({251: 1}, {0x1A2: 1}, 1, 131, ["sc_e_0070"]))
        self.assertEqual(walker.judge(None, {"kind": "live", "events": []}, got["c0007"], {}, set())[0], "confirmed")
        self.assertEqual(walker.judge(None, {"kind": "live", "events": []}, ["absent", "seconds 1.0"], {}, set())[0], "harmless")
        # a door whose script left something standing in it
        self.assertIn("stays shut", walker.game_shape(["routed map 385: step", "stuck the door at 14,3 stays shut: something stands on 23,11"])["stuck"])
        # a trigger nothing of the port's answered isn't shown to work, even when its event would leave nothing
        self.assertEqual(walker.judge(None, {"kind": "routed", "events": [7], "snes_map": 1}, ["absent"], {7: {}}, set())[0], "confirmed")

    def test_two_ports_wording_one_finding_two_ways_both_keep_their_evidence(self):
        a = {"key": "a/r/k", "text": "as the website's seeds word it", "detail": {"events": [1]}}
        b = {"key": "a/r/k", "text": "as a legacy seed words it", "detail": {"events": [2]}}
        ev = {}
        for f, port, verdict in ((a, "web", "harmless"), (b, "legacy", "confirmed")):
            walker.record(ev, [({"key": f["key"], "content": walker.content(f), "kind": "look"}, ["near"], verdict, "w")],
                          port, "t")
        self.assertEqual(walker.valid(ev, a)["port"], "web")
        self.assertEqual(walker.valid(ev, b)["port"], "legacy")
        self.assertIsNone(walker.valid(ev, dict(a, text="worded a third way")))
        walker.record(ev, [({"key": "a/r/k", "content": walker.content(a), "kind": "look"}, ["near"], "confirmed", "w")],
                      "web", "t")
        self.assertEqual((walker.valid(ev, a)["verdict"], walker.valid(ev, b)["verdict"], len(ev["a/r/k"]["others"])),
                         ("confirmed", "confirmed", 1))

    def test_two_npcs_on_a_cell_the_one_whose_list_holds_the_event_shown_alone(self):
        class Seed:
            pkg = {"maps": {"9": {"npcs": [[0, 5, 6, 0x200080, 0x280], [1, 5, 6, 0x200385, 0x585], [2, 7, 7, 0x200011, 0x211]],
                                  "rooms": [{"name": "R", "triggers": [["npc", 5, 6, 0x200080, -1, -1, 27],
                                                                       ["npc", 5, 6, 0x200385, -1, -1, 27]]}]}},
                   "entries": {str(0x200080): {"cases": [[[], 0]]}, str(0x200385): {"cases": [[[], 1677]]}}}
            met = staticmethod(lambda room, entity: {True})
        self.assertEqual(walker._tied(Seed, 9, 5, 6)[2], 0x200080)
        self.assertEqual(walker._tied(Seed, 9, 5, 6, event=1677)[2], 0x200385)
        self.assertEqual(walker.shown(Seed, 9, 0x200385), ["+1413", "-640"])
        self.assertEqual(walker.shown(Seed, 9, 0x200999), [])
        self.assertEqual(walker.shown(Seed, 9, 0x100001, (7, 7)), ["-529"])        # a step trigger under an NPC


class VanillaTriggers(unittest.TestCase):
    """A trigger the mod left as the original game has it: the same cell, case list and events."""

    class Rom:
        def __init__(self, triggers, npcs, events):
            self.t, self.n, self.events = triggers, npcs, events

        def map_triggers(self):
            return self.t

        def npcs(self):
            return self.n

    def test_same_cell_same_cases_same_events(self):
        import snes_event_common as C
        cases = lambda rom: [([(None, 1)], []), ([(None, 2)], [])]          # noqa: E731  (list 0 runs event 1, list 1 event 2)
        van = self.Rom({5: [(3, 4, "event", 0, 0, 0), (6, 6, "event", 1, 0, 0)]}, {5: [(0, 0, 9, 9)]}, [b"", b"a", b"b"])
        mod = self.Rom({5: [(3, 4, "event", 0, 0, 0), (7, 6, "event", 1, 0, 0)]}, {5: [(0, 0, 9, 9)]}, [b"", b"a", b"B"])
        got = C.FrontEnd.same_triggers(mod, van, cases, cases, lambda rom, e: {e}, lambda rom, e: rom.events[e])
        self.assertEqual(got, {5: [("tile", 3, 4, 0), ("npc", 9, 9, 0)]})       # the moved trigger (and event 2) is the mod's


class RoomRows(unittest.TestCase):
    """The package's room rows (snes_event_common.FrontEnd.maps): story copies, parts of a map moved apart, and the
    remaster's own events where the SNES map has nothing."""

    @staticmethod
    def obj(eid, x, y, script=0, t=2, **more):
        return (f"ev_{eid}.json", t, x, y, dict(entity_id=eid, script_id=script, **more))

    def maps(self, objs, triggers, rooms, cut=None, area=None, npcs=None, empty=()):
        import snes_event_common as C

        class Game:
            TRIGGER_BASE, NPC_BASE, NPC_BIT, PARTY = 1000, 2000, 0, 0
            part_area = staticmethod(lambda m, r, dx, dy: (area or {}).get((dx, dy)))
            alignment = staticmethod(lambda: {9: rooms})

        class Rom:
            map_triggers = staticmethod(lambda: {9: triggers})
            npcs = staticmethod(lambda: {9: npcs or []})
            empty_npcs = staticmethod(lambda: {9: set(empty)})
        fe = C.FrontEnd.__new__(C.FrontEnd)
        fe.g = Game
        fe.room_objects = lambda name: objs
        return fe.maps(Rom, cut=cut)["9"]["rooms"]

    def ties(self, row):
        return sorted((t[3], t[6]) for t in row["triggers"])

    def test_each_story_layouts_copy_is_the_same_trigger(self):
        objs = [self.obj(1, 5, 5, 11), self.obj(2, 5, 5, 12), self.obj(3, 5, 5), self.obj(4, 9, 9, 13)]
        row, = self.maps(objs, [(5, 5, "event", 0, 0, 0)], [(7, "R", 0, 0, True)])
        self.assertEqual(self.ties(row), [(1000, 1), (1000, 2)])        # 3 does nothing, 4 stands elsewhere

    def test_a_script_laid_over_more_cells_is_one_trigger(self):
        objs = [self.obj(1, 5, 5, 11), self.obj(2, 6, 5, 11), self.obj(3, 7, 5, 11), self.obj(4, 8, 5, 11), self.obj(5, 6, 6, 99)]
        row, = self.maps(objs, [(5, 5, "event", 0, 0, 0)], [(7, "R", 0, 0, True)])
        self.assertEqual(self.ties(row), [(1000, 1), (1000, 2), (1000, 3)])     # within two cells, the same script

    def test_an_emptied_npc_has_no_actor(self):
        objs, npcs = [self.obj(1, -1, 0, 11, t=6)], [(0, 0, 0, 0), (1, 0, 0, 0)]
        row, = self.maps(objs, [], [(7, "R", 0, 0, True)], npcs=npcs, empty=[1])
        self.assertEqual((row["entities"], self.ties(row)), ({"00": 1}, [(2000, 1)]))

    def test_two_parts_of_a_map_in_one_room(self):
        objs = [self.obj(1, 14, 94, 11), self.obj(2, 15, 46, 12)]
        row, = self.maps(objs, [(46, 42, "event", 0, 0, 0), (15, 46, "event", 1, 0, 0)],
                         [(7, "R", -32, 52, True), (7, "R", 0, 0, True)],
                         area={(-32, 52): (32, 0, 63, 63), (0, 0): (0, 0, 31, 63)})
        self.assertEqual(self.ties(row), [(1000, 1), (1001, 2)])
        self.assertEqual(row["parts"], [[-32, 52, 32, 0, 63, 63], [0, 0, 0, 0, 31, 63]])

    def test_a_map_with_nothing_on_it_is_listed_where_a_way_leads_there(self):
        import snes_event_common as C

        class Rom:
            map_triggers = npcs = staticmethod(dict)
        fe = C.FrontEnd.__new__(C.FrontEnd)
        fe.g = type("Game", (), {"PARTY": 0, "NPC_BIT": 0})
        fe.room_objects = lambda name: []
        al = {8: [(7, "R", 1, 2, True)], 9: [(7, "R", 0, 0, True)]}
        got = fe.maps(Rom, al=al, empty={9: {(1, 1)}, 10: {(1, 1)}})
        self.assertEqual({m: [r["name"] for r in d["rooms"]] for m, d in got.items()}, {"9": ["R"]})

    def test_cut_is_asked_once_the_triggers_are_known(self):
        objs = [self.obj(1, 5, 5, 11), self.obj(2, 20, 20, 12)]
        seen = []

        def cut(m, room, objects, trig, cell):
            seen.append((m, room, [t[6] for t in trig], cell(1, 1)))
            return [2]
        row, = self.maps(objs, [(3, 6, "event", 0, 0, 0)], [(7, "R", 2, -1, True)], cut=cut)
        self.assertEqual(seen, [(9, "R", [1], (3, 0))])
        self.assertEqual(row["cut"], [2])
        self.assertNotIn("cut", self.maps(objs, [(3, 6, "event", 0, 0, 0)], [(7, "R", 2, -1, True)], cut=lambda *a: [])[0])

    def test_the_audit_reads_a_row_as_the_kit_does(self):
        import snes_event_common as C
        from audit import native
        row = {"dx": -32, "dy": 52, "parts": [[-32, 52, 32, 0, 63, 63], [0, 0, 0, 0, 31, 63]],
               "triggers": [["tile", 1, 1, 1000, -1, -1, 4]], "cut": [6]}
        for snes, pr in (((46, 42), (14, 94)), ((15, 46), (15, 46))):
            self.assertEqual(C.row_cell(row, *snes), pr)
            self.assertEqual(C.row_snes_cell(row, *pr), snes)
        self.assertEqual(C.row_cell({"dx": 2, "dy": -3}, 5, 5), (7, 2))
        # a cell no part of the room takes: none, or where the room's first offset would have it
        apart = dict(row, parts=[[-32, 52, 32, 0, 63, 63], [0, 0, 0, 0, 31, 20]])
        self.assertIsNone(C.row_cell(apart, 15, 46))
        self.assertEqual(C.row_cell(apart, 15, 46, anyway=True), (-17, 98))
        self.assertEqual(native.Rooms.ours(None, row), {4, 6})

    def test_who_waits_off_the_room(self):
        from audit import native
        obj = lambda t, x, **props: {"type": t, "x": x, "y": 4, "props": props}        # noqa: E731
        # a snake that comes at the party once it is in; one who would only talk; a step trigger a scene uses
        self.assertEqual(native.acts(obj(native.NPC, -1, script_id=7)), ("script", 7))
        self.assertIsNone(native.acts(obj(native.NPC, -1, message_key="hello")))
        self.assertIsNone(native.acts(obj(5, -1, script_id=7)))
        self.assertEqual(native.acts(obj(5, 3, script_id=7)), ("script", 7))


class Weight(Tmp):
    """What a remaster script does to a player who meets it where the mod has something else (prscript.weight)."""

    def weigh(self, *ms):
        self.n = getattr(self, "n", 0) + 1
        script(self.van, "Map_1_1", f"sc_x{self.n}", list(ms) + [op("Exit")])
        return prscript.weight(prscript.Scripts(model.Port(self.port, self.van)).run(f"sc_x{self.n}"))

    def test_weights(self):
        flag = op("SetFlag", i=[9], s=["ScenarioFlag1"])
        self.assertEqual(self.weigh(op("GetItem", i=[23, 1])), "reward")
        self.assertEqual(self.weigh(op("EncountBoss", i=[499])), "reward")
        self.assertEqual(self.weigh(*[op("Msg", s=[f"L{i}"]) for i in range(4)], flag), "scene")
        self.assertEqual(self.weigh(op("Msg", s=["L1"]), flag), "remark")
        self.assertIsNone(self.weigh(op("PlaySE", i=[3])))

    def test_scripts_that_only_show_a_room_change(self):
        def shows(*ms):
            self.n = getattr(self, "n", 0) + 1
            script(self.van, "Map_1_1", f"sc_w{self.n}", list(ms) + [op("Exit")])
            return prscript.shows(prscript.Scripts(model.Port(self.port, self.van)), f"sc_w{self.n}")
        script(self.van, "Map_1_1", "sc_w_after", [op("FadeIn"), op("Hide"), op("Exit")])
        flag = op("SetFlag", i=[9], s=["ScenarioFlag2"])
        self.assertEqual(shows(op("Shake"), op("Hide"), flag), "")
        self.assertEqual(shows(op("Encount", i=[491], s=["sc_w_after"])), "sc_w_after")     # the wall opens after the fight
        self.assertIsNone(shows(op("Hide"), op("Msg", s=["L1"])))
        self.assertIsNone(shows(op("Hide"), op("Move", i=[1])))                              # the SNES event moves the party
        self.assertIsNone(shows(op("Hide"), op("SetPuppet", i=[0, -1, 3]), op("Exit"), op("Move", i=[1])))
        self.assertEqual(shows(op("Hide"), op("SetPuppet", i=[0, 117, 3]), op("Exit"), op("Move", i=[1])), "")    # a statue
        self.assertIsNone(shows(op("Hide"), op("GetItem", i=[2, 1])))
        self.assertIsNone(shows(op("PlaySE", i=[3]), flag))                                  # nothing changes in the room

    def test_scripts_that_are_a_door(self):
        def door(*ms):
            self.n = getattr(self, "n", 0) + 1
            script(self.van, "Map_1_1", f"sc_d{self.n}", list(ms) + [op("Exit")])
            return prscript.door(prscript.Scripts(model.Port(self.port, self.van)), f"sc_d{self.n}")
        way, wall, story = op("ChangeMap", i=[96, 1]), op("SetFlag", i=[182], s=["ScenarioFlag2"]), op("SetFlag", i=[9], s=["ScenarioFlag1"])
        self.assertEqual(door(op("PlaySE", i=[3]), way), [[(96, 1)], []])
        self.assertEqual(door(wall, story, way, op("ResetFlag", i=[7], s=["ScenarioFlag2"])), [[(96, 1)], [[1, 182, 1]]])     # only what is set by then
        self.assertEqual(door(op("Branch"), wall, way, op("ChangeMap", i=[97, 2])), [[(96, 1), (97, 2)], []])                 # by the story: untold
        self.assertIsNone(door(op("Msg", s=["L1"]), way))
        self.assertIsNone(door(wall))


class NeverShown(unittest.TestCase):
    """An NPC whose show switch a new game leaves clear and no event sets isn't one the port misses."""

    def test_unfired(self):
        from audit import native
        from audit.events import Effects, Events

        def fx(*bits):
            out = Effects()
            out.bits, out.events = list(bits), {1}
            return out

        class Seed:
            owned, vanilla_triggers, events, dl = {5}, {}, [0, 1, 2], {"ops": {}}
            pkg = {"entries": {}, "init_bits": {"first": 0x200, "hex": "02"},      # a new game sets 201 alone
                   "maps": {"5": {"tiles": [], "rooms": [], "npcs": [[0, 1, 1, 100, 0x201], [1, 2, 2, 100, 0x202],
                                                                      [2, 3, 3, 100, 0x203], [3, 4, 4, 100, 0x204]]}}}
            place = staticmethod(lambda m: f"map {m}")
            script_names = staticmethod(dict)
            met = staticmethod(lambda room, entity: {True})
        seed = Seed()
        ev = Events(seed)
        ev.effects = lambda e: fx((0x202, 1)) if e == 1 else fx((0x203, 0))        # one event sets 202, one clears 203
        ev.entry_effects = lambda entry: fx((0x40, 1))
        ev.reachable = lambda: frozenset()
        keys = [f["key"] for f in native.unfired(seed, SimpleNamespace(events=ev)) if "/unfired/" in f["key"]]
        self.assertEqual(sorted(k.split(":")[-1] for k in keys), ["1,1", "2,2"])
        # a step trigger with a person of the remaster's in its place: unless the package says they are gone
        room = {"name": "R", "dx": 1, "dy": 0, "entities": {}, "steps": [[8, 8, 100]], "triggers": []}
        seed.pkg["maps"]["5"] = {"tiles": [[8, 8, 100]], "npcs": [], "rooms": [room]}
        seed.room_objects = lambda name: [{"type": 6, "x": 9, "y": 8, "props": {"entity_id": 4}}]
        found = lambda: [f["key"] for f in native.unfired(seed, SimpleNamespace(events=ev))]      # noqa: E731
        self.assertEqual(found(), ["native/unfired/m5:tile:8,8"])
        # (one the port added for another map that shares the room shows only while the room is that map)
        seed.pkg["added"] = {"31": [{"room": "R", "snes_map": 6, "entity": 4}]}
        self.assertEqual(found(), [])
        seed.pkg["added"]["31"][0]["snes_map"] = 5
        self.assertEqual(found(), ["native/unfired/m5:tile:8,8"])
        del seed.pkg["added"]
        room["gone"] = [4]
        self.assertEqual(found(), [])
        # an object that stands on the cell of the trigger beside this one, tied to both: it acts for that one
        seed.pkg["entries"] = {"100": {"cases": [[[], 1]]}, "101": {"cases": [[[], 2]]}}
        seed.pkg["maps"]["5"]["tiles"] = [[8, 8, 100], [8, 9, 101]]
        room.update(steps=[], triggers=[["tile", 8, 8, 100, -1, -1, 6], ["tile", 8, 9, 101, -1, -1, 6]])
        seed.room_objects = lambda name: [{"layer": "ev_a", "type": 2, "x": 9, "y": 9, "props": {"entity_id": 6}}]
        self.assertEqual(found(), ["native/unfired/m5:tile:8,8:R"])
        room.update(steps=[[8, 8, 100]], triggers=room["triggers"][1:])
        self.assertEqual(found(), [])
        # a wall of the remaster's on the step object's own cell, unless the room's load script moves it away
        wall = {"layer": "ev_a", "type": 5, "x": 9, "y": 9, "props": {"entity_id": 7, "collision": True}}
        seed.room_objects = lambda name: [{"layer": "ev_a", "type": 2, "x": 9, "y": 9, "props": {"entity_id": 6}}, wall]
        seed.puppets = lambda name: set()
        self.assertEqual(found(), ["native/unfired/m5:tile:8,9"])
        seed.puppets = lambda name: {7}
        self.assertEqual(found(), [])
        del seed.pkg["init_bits"]                                                   # not told: every one counts
        self.assertIsNone(Events.written_bits(Events(seed)))

    def test_a_door_shut_for_good(self):
        from audit import native
        door = lambda x, to: {"type": 3, "x": x, "y": 5, "name": "", "props": {"entity_id": 100 + x, "map_id": to}}      # noqa: E731
        wall = lambda e, x, **p: {"type": 5, "x": x, "y": 5, "name": "wall", "props": {"entity_id": e, "collision": True, **p}}      # noqa: E731
        objs = [door(1, 70), door(2, 70), door(3, 70), door(4, 70), door(5, 70), door(6, 71),
                wall(1, 1), wall(2, 2), wall(3, 3), wall(4, 4), wall(6, 6), {"type": 5, "x": 9, "y": 9, "name": "", "props": {"entity_id": 9, "script_id": 8}}]
        room = {"name": "R", "dx": 0, "dy": 0, "stands": {"2": [0]}, "triggers": [["tile", 9, 9, 100, -1, -1, 9]]}

        class Seed:
            pkg = {"maps": {"5": {"rooms": [room]}, "7": {"rooms": [{"id": 70, "name": "S"}]}},
                   "exits": {"5": [[x, 5, 7] for x in (1, 2, 3, 5, 6)]}}
            place, script_names = staticmethod(lambda m: f"map {m}"), staticmethod(lambda: {8: "sc_switch"})
            snes_maps_of = staticmethod(lambda: {"R": [(5, room)]})
            room_objects = staticmethod(lambda name: objs)
            room_script = staticmethod(lambda name, script: {"moves": [3]} if script == "sc_switch" else None)
            moved_by = staticmethod(lambda script: set(script["moves"]))
            met = staticmethod(lambda name, entity: {True})
        # 2 goes with an NPC, the tied switch opens 3, the SNES has no way at 4, 5 is open and 6 leads somewhere else
        self.assertEqual([f["key"] for f in native.shut(Seed)], ["native/shut/m5:R:1,5"])
        Seed.met = staticmethod(lambda name, entity: {True, False})
        self.assertEqual(native.shut(Seed), [])


class RoomWays(unittest.TestCase):
    """The rooms audit: what the player can get to and has no room, warps that arrive elsewhere, doors that lead elsewhere."""

    # event -> its warps (command address, map, x, y); entry -> its events
    WARPS = {1: [(10, 5, 4, 4)], 2: [(20, 6, 9, 9)], 3: [(30, 7, 1, 1)], 4: [(40, 5, 30, 4)], 5: [(50, 5, 5, 5)]}
    ENTRIES = {100: [2], 200: [3], 300: [4]}

    def found(self):
        from audit import rooms
        warps, entries = self.WARPS, self.ENTRIES

        class Events:
            def __init__(self, seed):
                pass
            calls = staticmethod(lambda e: {e})
            cmds = staticmethod(lambda e: [SimpleNamespace(pos=p, at=at) for p, *at in warps.get(e, [])])
            prim = staticmethod(lambda c: "warp")
            warp = staticmethod(lambda c: c.at)
            entry_events = staticmethod(lambda entry: entries.get(entry, []))
            written_bits = staticmethod(lambda: {0x201})
            reachable = staticmethod(lambda: {5})

        def obj(t, x, y, **p):
            return {"layer": "entity_default", "type": t, "x": x, "y": y, "props": p}

        class Seed:
            owned, events = {5, 6, 9}, [0] * 6
            pkg = {"start": {"event": 1}, "item_events": {},
                   "maps": {"5": {"rooms": [{"id": 50, "name": "A", "dx": 1, "dy": 0, "scripted_doors": {"8": [[], ["sc_way", 80, 1, 40, 40]]},
                                             "triggers": [["tile", 30, 31, 400, -1, -1, 7], ["tile", 40, 41, 400, -1, -1, 8],
                                                          ["tile", 50, 51, 200, -1, -1, 9]]}],
                                  "tiles": [[3, 3, 100]], "npcs": [[0, 7, 7, 200, 0x201], [1, 8, 8, 300, 0x202]]},
                            "8": {"rooms": [{"id": 80, "name": "B", "dx": 0, "dy": 0, "triggers": []}]}},
                   # (map 9: the port owns it, nothing leads there)
                   "exits": {"5": [[12, 12, 8], [20, 20, 8], [3, 3, -1, 100], [30, 30, 8], [40, 40, 8], [50, 50, 7]], "9": [[1, 1, 5]]},
                   "warps": {"10": [50, 1, 5], "50": [50, 2, 5]}}
            place = staticmethod(lambda m: f"map {m}")
            rooms = staticmethod(lambda: {50: "A", 80: "B", 81: "C"})
            room_objects = staticmethod(lambda room: {"A": [
                obj(0, 5, 5, object_id=1), obj(0, 5, 20, object_id=2),
                obj(3, 13, 13, map_id=80), obj(3, 21, 20, map_id=81),
                # (scripts beside an exit, tied to the step trigger in front: 7 has no way out, 8 has, 9's event warps there)
                *(obj(2, x + 1, x + 1, entity_id=e, script_id=1) for e, x in ((7, 30), (8, 40), (9, 50)))]}.get(room, []))
            script_names = staticmethod(lambda: {1: "sc_way"})
            room_script = staticmethod(lambda room, name: name and {"Mnemonics": [{"mnemonic": "ChangeMap"}]})
        with mock.patch.object(rooms, "Events", Events):
            return {f["key"].split("/", 1)[1]: f for f in rooms.run(Seed())}

    def test_maps_without_a_room(self):
        got = self.found()
        rooms = {k: f["severity"] for k, f in got.items() if k.startswith("no-room")}
        # 6 by a step trigger, 7 by an NPC; 9 is the port's, but nothing leads there
        self.assertEqual(rooms, {"no-room/m6": "high", "no-room/m7": "high", "no-room/m9": "low"})
        self.assertIn("event 2 from SNES map 5", got["no-room/m6"]["text"])

    def test_warps(self):
        got = {k: f["severity"] for k, f in self.found().items() if k.startswith("warp")}
        # event 1 lands a cell off (a doorstep); 2 and 3 have no arrival; 4's NPC never shows; 5 lands far off
        self.assertEqual(got, {"warp/e2:m6:9,9": "high", "warp/e3:m7:1,1": "high", "warp/e5:m5:5,5": "low"})

    def test_steps_in_the_game(self):
        from audit import rooms
        case = {"from": [73, 33, 56], "set": ["+43", "-64"], "map": 50, "point": 2, "cell": [5, 9], "snes_map": 72}
        steps, passes = rooms.steps(case)
        self.assertEqual(steps[:4], ["snesev bit 2B 1", "snesev bit 40 0", "snesev from 73 33 56", "warp 50 2 nofade"])
        self.assertEqual(passes[0], "here: map 50: SNES map 72 ")
        self.assertRegex("positions p@5,9 e3@1,1", passes[1])
        self.assertEqual(rooms.steps(dict(case, **{"from": None, "set": []}))[0][0], "warp 50 2 nofade")   # a scene's warp

    def test_doors(self):
        self.assertEqual([k for k in self.found() if k.startswith("door")], ["door/m5:20,20:A"])

    def test_exits_behind_a_step_trigger(self):
        self.assertEqual([k for k in self.found() if k.startswith("shut")], ["shut/m5:30,30"])


class Unanswered(unittest.TestCase):
    """The mod's triggers and NPCs no PR object stands for: which ones the port answers itself, and how."""

    ENTRIES = {"100": {"cases": [[[[0x40, 1]], 7]]},        # the mod's own step trigger: runs event 7 when flag 40 is set
               "101": {"cases": [[[], 8]]},                 # the original game's own, sets nothing the mod reads
               "102": {"cases": [[[], 9]]},                 # the original game's own, writes flag 40
               "103": {"cases": [[[], 0]]},                 # runs no event
               "200": {"cases": [[[], 10]]}, "201": {"cases": [[[], 11]]}, "202": {"cases": [[[], 12]]}}

    def maps(self):
        return {"5": {"tiles": [[3, 4, 100], [6, 6, 101], [7, 7, 102], [8, 8, 103], [9, 9, 100], [40, 4, 100]],
                      "npcs": [[0, 10, 10, 200, 0x280], [1, 11, 11, 201, 0x281], [2, 50, 50, 202, 0x282]],
                      "rooms": [{"id": 31, "name": "R", "dx": 2, "dy": 1, "entities": {"01": 17},
                                 "triggers": [["tile", 9, 9, 100, -1, -1, 4]]},
                                {"id": 32, "name": "S", "dx": 0, "dy": 0, "entities": {}, "triggers": []}]},
                "6": {"tiles": [[1, 1, 100]], "npcs": [], "rooms": [{"id": 33, "name": "T", "dx": 0, "dy": 0, "triggers": []}]}}

    def test_the_mods_own_and_what_its_lists_wait_on_room_by_room(self):
        import snes_event_common as C
        same = {5: {("tile", 6, 6, 101), ("tile", 7, 7, 102)}}
        got = C.FrontEnd.unanswered(self.maps(), {5}, self.ENTRIES, same, lambda entry: {0x40} if entry == 102 else set())
        self.assertEqual(sorted(got), [5])                                   # (map 6 isn't owned)
        self.assertEqual([r[:4] for r in got[5][0]],
                         [("tile", 3, 4, 100), ("tile", 7, 7, 102), ("tile", 40, 4, 100),
                          ("npc", 10, 10, 200), ("npc", 11, 11, 201), ("npc", 50, 50, 202)])
        # the second room has no object for the trigger the first one ties
        self.assertIn(("tile", 9, 9, 100, -1), got[5][1])

    def test_a_way_out_that_goes_by_a_flag_only_the_port_knows(self):
        # the lifts of the Fire-Powered Ship: the port pulls the lever (its event sets 134), so the lift's door, the original
        # game's own, is the port's too; and the door that goes by what that one's event sets (135). Not the one that goes by
        # a flag the remaster has as well (136), nor by one no event of the port's writes (137)
        import snes_event_common as C
        maps = {"5": {"tiles": [[1, 1, 100], [2, 2, 101], [3, 3, 102], [4, 4, 103], [5, 5, 104]], "npcs": [],
                      "rooms": [{"id": 31, "name": "R", "dx": 0, "dy": 0, "entities": {}, "triggers": [["tile", 1, 1, 100, -1, -1, 4]]}]}}
        ways = lambda bit: {"cases": [[[[bit, 0]], 8], [[], 9]]}                                                    # noqa: E731
        entries = {"100": {"cases": [[[["facing", "==", [3]]], 7]]}, "101": ways(0x134), "102": ways(0x135), "103": ways(0x136),
                   "104": ways(0x137)}
        same = {5: {("tile", t[0], t[1], t[2]) for t in maps["5"]["tiles"]}}
        writes = lambda entry: {100: {0x134, 0x136}, 101: {0x135}}.get(entry, set())                                # noqa: E731
        got = C.FrontEnd.unanswered(maps, {5}, entries, same, writes, known={0x136})
        self.assertEqual([r[1:3] for r in got[5][0]], [(2, 2), (3, 3)])

    def test_a_monster_its_own_fight_takes_off_the_map(self):
        import snes_event_common as C
        maps, same = self.maps(), {5: {("npc", 10, 10, 200), ("npc", 11, 11, 201), ("npc", 50, 50, 202)}}
        maps["5"]["rooms"][0]["entities"] = {"00": 16, "01": 17, "02": 18}
        npcs = lambda met: [r[1:] for r in C.FrontEnd.unanswered(maps, {5}, self.ENTRIES, same, lambda entry: {    # noqa: E731
            200: {0x280}, 201: {0x281}}.get(entry, set()), met)[5][0] if r[0] == "npc"]
        # 16 waits for a scene of the remaster's no port plays, 17 is there; 18 waits too, and its event leaves its switch
        self.assertEqual(npcs(lambda room, e: {e == 17}), [(10, 10, 200, 0)])
        self.assertEqual(npcs(lambda room, e: {True, False}), [])

    def test_a_step_cell_a_door_an_actor_and_an_added_npc(self):
        import ff5_events as EV

        class Rom:
            dl = {"ops": {}}

            def npc_sprites(self):
                return {5: {0: 0x12, 1: 0x12, 2: 0x4D}}
        keep = EV.vanilla_triggers, EV.room_size, EV.room_objects
        EV.vanilla_triggers = lambda rom, vrom: {}
        EV.room_size = lambda name: (32, 32)
        # a door of the remaster's on the first trigger's cell in room R (PR cell = SNES cell + (2, 1))
        # and in room S a scripted object of the remaster's one cell from NPC 0
        EV.room_objects = lambda name: ([("entity_default.json", 3, 5, 5, {"entity_id": 9})] if name == "R" else
                                        [("entity_default.json", 5, 10, 11, {"entity_id": 21, "script_id": 77})])
        added = []

        def add_npc(m, slot, sc, x, y, pid, rname, dx, dy, ents, trig, scene_actor=False, look=None):
            added.append((m, slot, rname, x + dx, y + dy))
            return True
        try:
            maps = self.maps()
            tally = EV._answer_untied(Rom(), None, maps, {5}, self.ENTRIES, b"", [0], add_npc, [])
        finally:
            EV.vanilla_triggers, EV.room_size, EV.room_objects = keep
        r, s2 = maps["5"]["rooms"]
        # steps: the cells inside the room (40 + 2 is outside R's 32 columns; nothing for the entry that runs no event)
        self.assertEqual(r["steps"], [[3, 4, 100], [6, 6, 101], [7, 7, 102]])
        self.assertIn([9, 9, 100], s2["steps"])
        self.assertIn(["tile", 3, 4, 100, -1, -1, 9, 1], r["triggers"])           # the door gives way: a pass trigger
        self.assertIn(["npc", 11, 11, 201, -1, -1, 17, 2], r["triggers"])         # slot 1 has a PR entity already: gated
        self.assertIn((5, 0, "R", 12, 11), added)                                  # slot 0 gets an object of the port's
        self.assertIn(["npc", 10, 10, 200, -1, -1, 21, 3], s2["triggers"])        # the scripted object stands in for it
        self.assertNotIn((5, 0, "S", 10, 10), added)
        self.assertNotIn(2, [a[1] for a in added])                                 # a party character's sprite: none
        self.assertEqual((tally["step_cells"], tally["door_triggers"], tally["actor_talks"]), (7, 1, 1))

    def test_an_object_without_an_id_stands_for_no_trigger(self):
        """The router goes by the entity id. A step trigger a mod added before a door (FF V, map 479) was tied to the door's
        opening, which has none, and never started."""
        import snes_event_common as C
        from audit import events
        opening = ("entity_default.json", 8, 3, 3, {"entity_id": 0})
        silent = ("entity_default.json", C.NPC_TYPE, 6, 6, {"entity_id": 0, "script_id": 0})
        named = ("ev_e_0001.json", 9, 3, 5, {"entity_id": 12, "script_id": 7})
        self.assertIsNone(C.match_object([opening], "tile", 3, 4))
        self.assertIsNone(C.match_object([silent], "npc", 6, 6))
        self.assertEqual(C.match_object([opening, named], "tile", 3, 4)["entity_id"], 12)
        cell = lambda x, y: (x, y)  # noqa: E731
        row = ["tile", 3, 5, 100, -1, -1, 12]
        copy = ("ev_e_0002.json", 9, 3, 5, {"entity_id": 0, "script_id": 7})
        self.assertEqual(C.story_copies([named, copy], [row], cell), [])

        class Seed:
            met = staticmethod(lambda room, entity: {True})
        room = {"name": "R", "triggers": [["tile", 3, 4, 100, -1, -1, 0], ["tile", 5, 5, 101, -1, -1, 0, C.PASS],
                                          ["npc", 6, 6, 200, -1, -1, 0, C.STAND_IN]]}
        self.assertEqual(events.answered(Seed, room), [("tile", 5, 5, 101), ("npc", 6, 6, 200)])

    def test_the_audit_and_the_walker_read_a_step_cell_as_answered(self):
        from audit import events
        room = {"name": "R", "dx": 2, "dy": 1, "triggers": [["npc", 5, 6, 200, -1, -1, 27], ["npc", 7, 7, 201, -1, -1, 28]],
                "steps": [[3, 4, 100]]}

        class Seed:
            pkg = {"maps": {"9": {"npcs": [], "rooms": [room]}}, "entries": self.ENTRIES}
            met = staticmethod(lambda room, entity: {entity != 28})                 # (28 waits for a story never told)
        self.assertEqual(events.answered(Seed, room), [("npc", 5, 6, 200), ("tile", 3, 4, 100)])
        self.assertIsNone(walker._tied(Seed, 9, 7, 7))
        self.assertEqual(walker._tied(Seed, 9, 3, 4)[1:], ("c5,5", 100))            # the PR cell the party steps onto
        self.assertEqual(walker._tied(Seed, 9, 5, 6)[1:], ("e27", 200))
        Seed.met = staticmethod(lambda room, entity: {True, False})
        room["steps"].append([5, 6, 200])
        self.assertEqual(walker._tied(Seed, 9, 5, 6)[1:], ("c7,7", 200))            # (e27 may be missing: the router's cell)
        room["steps"].pop()
        room["triggers"].append(["npc", 5, 6, 200, -1, -1, 29])
        self.assertEqual(walker._tied(Seed, 9, 5, 6)[1:], ("e27/29", 200))          # (either layout's object: the one there)


class StoryLayouts(unittest.TestCase):
    """Objects of the remaster's that wait for a story a port doesn't tell: which ones a player can meet, and the triggers
    tied to the others answered by the port itself."""

    ENTRIES = Unanswered.ENTRIES

    @staticmethod
    def script():
        # ScenarioFlag1 7 adds layer ev_a, ScenarioFlag1 8 adds ev_b; without ScenarioFlag2 3 the script hides entity 6
        return {"Mnemonics": [op("Branch", i=[7, 0, 2], s=["ScenarioFlag1", "＝", "imm"]), op("SetEntities", s=["ev_a"]),
                              op("Branch", i=[8, 0, 4], s=["ScenarioFlag1", "＝", "imm"]), op("SetEntities", s=["ev_b"]),
                              op("Branch", i=[3, 1, 6], s=["ScenarioFlag2", "＝", "imm"]), op("SetPuppet", i=[0, 6, 7]),
                              op("Exit"), op("Hide"), op("Exit")]}

    OBJS = [("entity_default.json", 6, 1, 1, {"entity_id": 5}), ("entity_default.json", 6, 2, 2, {"entity_id": 6}),
            ("ev_a.json", 4, 3, 4, {"entity_id": 7, "script_id": 1}), ("ev_b.json", 6, 10, 10, {"entity_id": 8, "asset_id": 44}),
            ("ev_c.json", 6, 4, 4, {"entity_id": 9})]

    def layouts(self, flags, script=None):
        from room_layouts import Layouts
        return Layouts(lambda room: self.OBJS, lambda room: script or self.script(), flags)

    def test_what_a_player_can_meet(self):
        met = self.layouts([])
        self.assertEqual({e: met("R", e) for e in range(5, 10)}, {5: {True}, 6: {False}, 7: {False}, 8: {False}, 9: {False}})
        self.assertEqual(met("R", 9000), {True})                             # (one the port adds: not in the game's files)
        met = self.layouts([[0, 7, 0x40], [1, 3, 0x41, 1]])                  # one flag mapped to the mod's bit, one always set
        self.assertEqual((met("R", 7), met("R", 6), met("R", 8)), ({True, False}, {True}, {False}))

    def test_no_script_and_too_many_ways(self):
        from room_layouts import Layouts
        met = Layouts(lambda room: self.OBJS, lambda room: None, [])
        self.assertEqual((met("R", 6), met("R", 7)), ({True}, {False}))
        with mock.patch("room_layouts.endings", return_value=None):
            self.assertEqual(self.layouts([])("R", 7), {True, False})        # (can't tell: both)

    def room(self):
        return {"5": {"tiles": [[3, 4, 101]], "npcs": [[2, 1, 1, 200, 0x280], [3, 10, 10, 201, 0x281], [4, 2, 2, 202, 0x282]],
                      "rooms": [{"id": 31, "name": "R", "dx": 0, "dy": 0, "entities": {"02": 5, "03": 8, "04": -3},
                                 "triggers": [["tile", 3, 4, 101, -1, -1, 7], ["npc", 1, 1, 200, -1, -1, 5],
                                              ["npc", 10, 10, 201, -1, -1, 8], ["npc", 2, 2, 202, -1, -1, 6]]}]}}

    def test_answered_whoever_the_trigger_is(self):
        import snes_event_common as C
        maps, met = self.room(), self.layouts([])
        same = {5: {("tile", 3, 4, 101), ("npc", 10, 10, 201)}}              # the original game's own: tied to nothing met
        left = C.FrontEnd.unanswered(maps, {5}, self.ENTRIES, same, lambda entry: set(), met)
        self.assertEqual(left, {5: {0: [("tile", 3, 4, 101, -1), ("npc", 10, 10, 201, 3), ("npc", 2, 2, 202, 4)]}})
        made = []

        def add(m, slot, entry, x, y, r, at, look):
            made.append((slot, look))
            r["entities"][f"{slot:02X}"] = 9000 + len(made)
            return True
        C.FrontEnd.answer(maps, left, lambda m, r: (64, 64), lambda name: self.OBJS, add, lambda m, slot: slot == 4, met)
        r = maps["5"]["rooms"][0]
        self.assertEqual(r["steps"], [[3, 4, 101]])
        self.assertEqual(made, [(3, 44), (4, None)])                         # the missing object's look; a party member with one
        self.assertEqual(r["entities"], {"02": 5, "03": 9001, "04": -3})     # scenes still move the party's character

    def test_one_that_comes_and_goes_keeps_its_scenes(self):
        import snes_event_common as C
        maps, met = self.room(), self.layouts([[0, 8, 0x40]])                # e8 is there while the mod's bit is set
        left = C.FrontEnd.unanswered(maps, {5}, self.ENTRIES, {}, lambda entry: set(), met)

        def add(m, slot, entry, x, y, r, at, look):
            r["entities"][f"{slot:02X}"] = 9001
            return True
        C.FrontEnd.answer(maps, left, lambda m, r: (64, 64), lambda name: self.OBJS, add, met=met)
        r = maps["5"]["rooms"][0]
        self.assertEqual(r["entities"]["03"], 8)
        self.assertEqual([t for t in r["triggers"] if t[6] == 8], [["npc", 10, 10, 201, -1, -1, 8]])    # (tied once)

    def test_two_triggers_and_one_object(self):
        """Two step triggers side by side the remaster made one object: it acts for the cell it stands on, the step on
        the other is the port's to answer."""
        import snes_event_common as C
        objs = [("entity_default.json", 2, 5, 4, {"entity_id": 7, "script_id": 3}),
                ("ev_a.json", 2, 9, 4, {"entity_id": 8, "script_id": 3}), ("ev_b.json", 2, 9, 5, {"entity_id": 8, "script_id": 3})]
        entries = {"101": {"cases": [[[], 1]]}, "102": {"cases": [[[], 2]]}, "103": {"cases": [[[[40, 1]], 0]]}}

        def untied(tiles, walls=()):
            """What is given to the step, and what answers in the finished room."""
            maps = {"5": {"tiles": [t[:3] for t in tiles], "npcs": [],
                          "rooms": [{"id": 31, "name": "R", "dx": 0, "dy": 0, "entities": {},
                                     "triggers": [["tile", *t[:3], -1, -1, t[3]] for t in tiles]}]}}
            took = C.FrontEnd.untie_beside(maps, {5}, entries, lambda name: objs, lambda name: walls)
            left = C.FrontEnd.unanswered(maps, {5}, entries, {}, lambda entry: set())
            C.FrontEnd.answer(maps, left, lambda m, r: (64, 64), lambda name: objs, None)
            r = maps["5"]["rooms"][0]
            return took, [t[1:4] for t in r["triggers"]], r.get("steps", [])
        two = [(5, 4, 101, 7), (5, 5, 102, 7)]
        self.assertEqual(untied(two), ({5: {(5, 5)}}, [[5, 4, 101]], [[5, 5, 102]]))
        self.assertEqual(untied(two, {(5, 5)}), ({}, [[5, 4, 101], [5, 5, 102]], []))                  # (nobody steps there)
        self.assertEqual(untied([(5, 4, 101, 7), (5, 5, 103, 7)]), ({}, [[5, 4, 101], [5, 5, 103]], []))    # (starts nothing)
        self.assertEqual(untied([(5, 5, 102, 7)]), ({}, [[5, 5, 102]], []))                            # (the object's only one)
        # an object two story layouts stand on both cells answers for both
        self.assertEqual(untied([(9, 4, 101, 8), (9, 5, 102, 8)]), ({}, [[9, 4, 101], [9, 5, 102]], []))

    def test_a_stand_in_is_one_npcs(self):
        """Two shopkeepers side by side and one event object: it stands for the one on its cell, the other gets its own."""
        import snes_event_common as C
        objs = [("ev_a.json", 5, 5, 6, {"entity_id": 7, "script_id": 3})]

        def tied(npcs):
            maps = {"5": {"tiles": [], "npcs": npcs,
                          "rooms": [{"id": 31, "name": "R", "dx": 0, "dy": 0, "entities": {}, "triggers": []}]}}
            left = {5: {0: [("npc", x, y, e, slot) for slot, x, y, e, _b in npcs]}}
            made = []
            C.FrontEnd.answer(maps, left, lambda m, r: (64, 64), lambda name: objs, lambda m, slot, *_a: made.append(slot) or True)
            return [t[1:4] for t in maps["5"]["rooms"][0]["triggers"]], made
        self.assertEqual(tied([[0, 5, 5, 201, 0x281], [1, 5, 6, 200, 0x280]]), ([[5, 6, 200]], [0]))
        self.assertEqual(tied([[0, 5, 5, 200, 0x280], [1, 5, 6, 200, 0x280]]), ([[5, 5, 200], [5, 6, 200]], []))   # (one thing, two cells)
        self.assertEqual(tied([[0, 5, 5, 201, 0x281]]), ([[5, 5, 201]], []))                                      # (nobody else's)


class FightsCompared(unittest.TestCase):
    """The SNES's fights against the port's: how many, and which formation (one of the group's two)."""

    def test_formations(self):
        from audit import compare

        class NoEvents:
            ops, reward_op = {}, None

            def __init__(self, seed):
                pass

            def calls(self, e):
                return []
        seed = type("Seed", (), {"pkg": {"packs": {"1": {"formation": 439}, "12": {"formation": 449,
                                                                                    "rare": {"formation": 450}}}}})
        with mock.patch.object(compare, "Events", NoEvents):
            def found(snes, port):
                rec = {"trace": snes, "start_bits": "00" * 192, "map": 5}
                return [t for _r, _s, t in compare.differences(seed, 9, rec, {"trace": port}, {})]
            self.assertEqual(found(["battle 439"], ["battle 1"]), [])
            self.assertEqual(found(["battle 450"], ["battle 12"]), [])
            self.assertEqual(found(["battle 438"], ["battle 1"]),
                             ["event battle 1: the SNES fights formation 438, the port 439"])
            self.assertEqual(found(["battle 438"], ["battle 2"]),
                             ["event battle 2: the SNES fights formation 438, the port nothing"])
            self.assertEqual(found(["battle 439"], []), ["the SNES fights 1 time(s), the port 0"])


class Recheck(unittest.TestCase):
    """The remaster's scripts the walker saw running, played again once the audit no longer lists them."""

    def cases(self, seed, evidence, target, listed=()):
        with mock.patch.object(walker, "Events", lambda seed: None), \
                mock.patch.object(walker, "target_event", lambda seed, ev, entry: target), \
                mock.patch.object(walker, "_point", lambda seed, room, cell=None: 1):
            return walker.recheck_cases(seed, evidence, listed)

    def test_cut_and_tied_objects(self):
        class Seed:
            owned = {5}
            events = [0] * 9
            pkg = {"maps": {"5": {"npcs": [], "rooms": [{"name": "R", "dx": 0, "dy": 0, "cut": [4],
                                                         "triggers": [["tile", 1, 2, 100, -1, -1, 6]]}]},
                            "6": {"npcs": [], "rooms": [{"name": "R", "dx": 0, "dy": 0, "cut": [6], "triggers": []}]}},
                   "entries": {"100": {"cases": [[[[7, 1]], 3]]}}, "owned": [5]}
            room_ids = staticmethod(lambda: {"R": 31})
            room_objects = staticmethod(lambda room: [{"x": 8, "y": 9, "props": {"entity_id": 4}}])
        seen = lambda verdict="confirmed": {"verdict": verdict, "content": "x"}                # noqa: E731
        evidence = {"native/live-reward/R:ev_a:e4": seen(), "native/live-scene/R:ev_a:e6": seen(),
                    "native/live-reward/R:ev_b:e6": seen("harmless"), "native/live-reward/R:ev_c:e4": seen(),
                    "native/unfired/5:1,2": seen(), "native/live-reward/Gone:ev_a:e1": seen()}
        got = self.cases(Seed, evidence, [3], {"native/live-reward/R:ev_c:e4"})
        self.assertEqual([(c["key"], c["kind"], c["snes_map"], c["target"], c["events"], c["near"]) for c in got],
                         [("native/live-reward/R:ev_a:e4", "live", 5, "e4", [], [8, 9]),
                          ("native/live-scene/R:ev_a:e6", "routed", 5, "e6", [3], None)])
        self.assertEqual(got[1]["set"], ["+7"])
        # tied to a trigger whose cases run nothing (the mod emptied it): nothing may happen
        self.assertEqual([(c["kind"], c["target"], c["events"]) for c in self.cases(Seed, evidence, [])],
                         [("live", "e4", []), ("live", "e4", []), ("live", "e6", [])])
        # quiet now: out of the evidence; one of two still at it: stays
        a, b = got
        own, routed = ["own action started"], ["routed map 1: tile (1,2) -> SNES map 5 event 000100"]
        settle = lambda *rows: walker.settle_rechecks(evidence, [(c, w, v, "") for c, w, v in rows])   # noqa: E731
        settle((a, own, "harmless"), (b, routed, "harmless"), (b, own, "confirmed"))
        self.assertNotIn(a["key"], evidence)
        self.assertIn(b["key"], evidence)
        settle((b, ["error no such object"], "confirmed"))
        self.assertIn(b["key"], evidence)
        # the router's, whatever the mod's event then leaves: no longer the remaster's script
        settle((b, routed, "confirmed"))
        self.assertNotIn(b["key"], evidence)


    def test_a_room_of_a_map_the_mod_left_alone(self):
        class Seed:
            name, owned = "web", {5}
            snes_maps_of = staticmethod(lambda: {"R": [(6, {})], "S": [(6, {}), (5, {})]})
        seen = lambda **k: dict({"verdict": "confirmed", "port": "web"}, **k)                  # noqa: E731
        key = "native/live-reward/{}:ev_a:e4".format
        evidence = {key("R"): seen(), key("S"): seen(), key("Unpaired"): seen(), "native/live-scene/R:ev_a:e5": seen(port="x"),
                    "native/live-scene/R:ev_a:e6": seen(verdict="harmless"), "native/live-scene/R:ev_a:e7": seen()}
        self.assertEqual(walker.left_alone(Seed, evidence, {"native/live-scene/R:ev_a:e7"}), {key("R"): [6]})


class UnpairedRoom(unittest.TestCase):
    """A room no SNES map stands for: what the mod made of the place is unknown, so the remaster's reward there is a
    finding, story flag or not; in a room of a map the mod left alone the remaster's own is the port."""

    def test_live(self):
        from audit import native
        from types import SimpleNamespace as NS

        class Seed:
            owned = set()
            shared = {}
            area = staticmethod(lambda room: "")
            place = staticmethod(lambda m: f"SNES map {m}")
            rooms = staticmethod(lambda: {1: "Alone", 2: "Unpaired"})
            snes_maps_of = staticmethod(lambda: {"Alone": [(7, {"dx": 0, "dy": 0})]})
            doors = [{"type": 3, "props": {"map_id": 2}}]
            room_objects = classmethod(lambda cls, room: cls.doors if room == "Alone" else [])
        o = {"layer": "ev_a", "type": 2, "name": "fight", "x": 3, "y": 4, "props": {"entity_id": 9, "script_id": 5}}
        script = NS(reads=set(), ported=False, sets=lambda: [], summary=lambda: "starts battle 1", effects=[])
        rooms = NS(room=lambda room: (None, [o], []), run_object=lambda room, obj: script, names={5: "sc"})
        with mock.patch.object(native, "weight", lambda r: r and "reward"):
            got, _sets = native.live(Seed, rooms)
        self.assertEqual([f["key"] for f in got], ["native/live-reward/Unpaired:ev_a:e9"])
        self.assertIn("No SNES map is known to be this room", got[0]["text"])
        self.assertEqual(got[0]["severity"], "high")
        Seed.doors = []
        with mock.patch.object(native, "weight", lambda r: r and "reward"):
            got, _sets = native.live(Seed, rooms)
        self.assertEqual(got[0]["severity"], "info", "nothing leads into it")


class LoadsAs(unittest.TestCase):
    """An FF V map that loads under another map's id reads that map's event triggers and NPCs, and its own exits."""

    def rom(self):
        import ff5_events as EV
        data = bytearray(0x100000)
        maps = 8

        def table(name, rows):                   # a pointer table and its records: {map: bytes}
            ptr, base, _count = EV.TABLES[name]
            p, off = EV.hirom(ptr), 2 * (maps + 1)
            for m in range(maps + 1):
                data[p + 2 * m:p + 2 * m + 2] = off.to_bytes(2, "little")
                raw = rows.get(m, b"")
                data[EV.hirom(base) + off:EV.hirom(base) + off + len(raw)] = raw
                off += len(raw)
        table("eventTrigger", {6: bytes((3, 4, 9, 0)), 7: bytes((1, 1, 8, 0))})
        table("entranceTrigger", {7: bytes((2, 2, 5, 0, 7, 7))})
        table("npcProp", {6: bytes((0x21, 0, 0x30, 10, 11, 0, 0))})
        for m in range(maps):
            j = EV.hirom(EV.MAP_PROPS) + EV.MAP_PROPS_SIZE * m
            data[j:j + 2] = (6 if m == 7 else m).to_bytes(2, "little")
        rom = object.__new__(EV.Rom)
        rom.data = bytes(data)
        rom.at = {k: (v[0], v[1], maps) for k, v in EV.TABLES.items() if isinstance(v, tuple)}
        rom.vanilla = None                       # no hooks of a mod to look for
        return rom

    def test_triggers_and_npcs_are_the_ids_and_exits_its_own(self):
        rom = self.rom()
        self.assertEqual(rom.loads_as(), {7: 6})
        self.assertEqual(rom.map_triggers()[7], [(3, 4, "event", 9, 0, 0), (2, 2, "exit", 5, 7, 7)])
        self.assertEqual(rom.map_triggers()[6], [(3, 4, "event", 9, 0, 0)])
        self.assertEqual(rom.npcs()[7], rom.npcs()[6])
        self.assertEqual(rom.npcs()[7], [(0, 0x21, 10, 11)])
        self.assertEqual(rom.npc_sprites()[7], {0: 0x30})

    def test_the_snes_names_a_map_by_the_id_it_loads_under(self):
        class Seed:
            pkg, dl = {"loads_as": {"385": 384}, "owned": [384, 385], "items": {}}, {}

            def rooms(self):
                return {418: "room"}

            def snes_maps_of(self):
                return {"room": [(384, {}), (385, {})]}
        g = walker.game_shape(["routed e67", "map 418 3 4", "here 385 owned"])
        self.assertEqual(walker.against_snes(Seed(), g, {"trace": ["map 384 14 53"]}, 386, set()), [])
        g = walker.game_shape(["routed e67", "map 418 3 4", "here 386 unowned"])
        self.assertEqual(len(walker.against_snes(Seed(), g, {"trace": ["map 384 14 53"]}, 386, set())), 1)
        # the SNES ran the event on map 7 and stayed there: no warp for the game, which played it on map 386
        g = walker.game_shape(["routed e6", "here 386 owned"])
        self.assertEqual(walker.against_snes(Seed(), g, {"trace": ["map 7 1 1"], "map": 7}, 386, set()), [])

    def test_a_case_behind_a_screen_is_unplayed(self):
        # a shop left open by the case before: the next ones never reach the field, which says nothing about them
        self.assertTrue(walker.unplayed(["stuck on entering: no field map, no core runs", "absent"]))
        self.assertTrue(walker.unplayed(["error the game is held in a battle"]))
        self.assertFalse(walker.unplayed(["absent", "here 5 owned"]))
        self.assertFalse(walker.unplayed(["stuck on entering: the VM's event, running at 00CEE9", "routed e8"]))

    def test_a_fight_event_is_held_to_its_own_rewards(self):
        """What the two games' fights drop and teach isn't the event's; a fight ended by force hides only what is missing."""
        class Seed:
            pkg, dl = {"items": {"98": 27, "242": 15}}, {"step_clears": [0x1FC]}
        rec = {"trace": ["battle 504", "ability +17", "ability +18", "item 98 1", "bit +75"], "map": 5}
        rewards = [("item", 98), ("ability", 40)]
        seen = ["routed e8", "held battle", "battle", "item 27 1", "item 176 1", "ability +410", "bit +75"]
        self.assertEqual(walker.against_snes(Seed(), walker.game_shape(seen), rec, 5, {0x75}, rewards), [])
        missing = walker.against_snes(Seed(), walker.game_shape(seen[:3]), rec, 5, {0x75}, rewards)
        self.assertEqual(len(missing), 4)                       # the item, the ability, the flag, and why
        self.assertIn("ended by force", missing[0])
        # an ability the kit teaches is told by its content id; a flag the party's next step clears isn't compared
        rec = {"trace": ["ability +39", "bit +1FC"], "map": 5}
        got = walker.game_shape(["routed e8", "taught +914"])
        self.assertEqual(walker.against_snes(Seed(), got, rec, 5, {0x1FC}), [])

    def test_the_party_is_given_the_gil_a_case_asks(self):
        less = lambda n: ["gil", "<", [n]]      # noqa: E731

        class Seed:
            pkg = {"entries": {"9": {"cases": [[[[12, 1]], 2], [[less(65536), less(10000)], 598], [[[7, 1]], 616]]}},
                   "items": {}}
            dl = {}
        self.assertEqual(walker.purse(Seed(), 9, [616]), 10000)
        self.assertEqual(walker.purse(Seed(), 9, [598]), 0)
        rec = {"trace": ["gil -500"], "map": 281}
        g = walker.game_shape(["routed npc", "gil -10000"])
        self.assertEqual(walker.against_snes(Seed(), g, rec, 281, set(), (), {"gil": 10000}), [])
        self.assertEqual(len(walker.against_snes(Seed(), g, rec, 281, set())), 1)

    def test_conditions_pass_over_a_case_that_asks_the_same_facing(self):
        faced = ["facing", "==", [1]]

        class Seed:
            pkg = {"entries": {"9": {"cases": [[[[8, 0], faced], 1780], [[[9, 0], faced], 1781], [[["facing", "==", [2]], [3, 0]], 5],
                                               [[[10, 0], faced], 1782]]}}}
        self.assertEqual(walker.conditions(Seed(), 9, [1781]), (["+8", "-9"], 1))
        self.assertEqual(walker.conditions(Seed(), 9, [1782]), (["+8", "+9", "-10"], 1))     # (5 asks for another facing: never taken)

    def test_what_a_shop_sold_is_no_reward(self):
        class Seed:
            pkg, dl = {"items": {"98": 27, "242": 176}}, {}
        g = walker.game_shape(["routed npc"])
        rec = {"trace": ["gil -147", "item 98 1"], "map": 152}
        self.assertEqual(walker.against_snes(Seed(), g, rec, 152, set(), (), {"trades": True}), [])
        self.assertEqual(len(walker.against_snes(Seed(), g, rec, 152, set())), 2)
        given = [("item", 242)]                                         # what the event itself gives still counts
        self.assertEqual(len(walker.against_snes(Seed(), g, rec, 152, set(), given, {"trades": True})), 1)

    def test_a_case_that_never_comes_up_is_not_played(self):
        class Seed:
            pkg = {"entries": {"9": {"cases": [[[[507, 0]], 266], [[[127, 1], [507, 0]], 291], [[[127, 1]], 3]]}}}

        class Effects:
            def __init__(self, n):
                self.rewards, self.battles, self.warps, self.bits = [], [], [1] * n, []

        class Ev:
            effects = staticmethod(Effects)                             # (the higher event does more)
        self.assertEqual(walker.target_event(Seed(), Ev(), 9), [266])
        Seed.pkg["entries"]["9"]["cases"][0][0].append([12, 1])         # now the first case can be passed over
        self.assertEqual(walker.target_event(Seed(), Ev(), 9), [291])

    def test_gear_that_comes_with_a_member_is_no_reward(self):
        class Seed:
            pkg, dl = {"items": {"98": 27, "242": 176}}, {}
        g = walker.game_shape(["routed step", "item 176 1"])
        rec = {"trace": [], "map": 393}
        self.assertEqual(walker.against_snes(Seed(), g, rec, 393, set(), (), {"swaps": True}), [])
        self.assertEqual(len(walker.against_snes(Seed(), g, rec, 393, set())), 1)
        rec = {"trace": ["item 98 1"], "map": 393}                      # what the event does give is still looked for
        self.assertEqual(len(walker.against_snes(Seed(), g, rec, 393, set(), (), {"swaps": True})), 1)

    def test_a_case_arrives_by_the_way_in_nearest_to_its_target(self):
        class Seed:
            room_objects = staticmethod(lambda room: [{"x": 22, "y": 18, "props": {"entity_id": 6}}])
        kit = SimpleNamespace(points=lambda room: [(1, 17, 3), (2, 22, 18)])
        with unittest.mock.patch("audit.events._kit", lambda: kit):
            self.assertEqual([walker._point(Seed, "R", walker._goal(Seed, "R", t)) for t in ("e6", "e9/6", "c17,5", "e9", "enter")],
                             [2, 2, 1, 1, 1])

    def test_an_event_that_goes_by_a_draw_may_fight_or_not(self):
        class Seed:
            pkg, dl = {"items": {"98": 27, "242": 176}}, {}
        g = walker.game_shape(["routed tile", "item 27 1", "battle", "bit +9"])
        rec = {"trace": ["item 242 1", "bit +9"], "map": 361}
        asked = lambda **more: walker.against_snes(Seed(), g, rec, 361, {9}, [("item", 98)], more)      # noqa: E731
        self.assertEqual(asked(chance=True), [])
        self.assertEqual(asked(), ["the SNES fights 0 time(s), the game 1"])

    def test_a_flag_set_and_cleared_again_is_no_change(self):
        class Seed:
            pkg, dl = {"items": {}}, {}
        g = walker.game_shape(["routed step"])
        rec = {"trace": ["bit +3", "bit -3"], "map": 5, "start_bits": "00"}
        self.assertEqual(walker.against_snes(Seed(), g, rec, 5, {3}), [])
        self.assertEqual(len(walker.against_snes(Seed(), g, dict(rec, start_bits="08"), 5, {3})), 1)
        # nor one the walker set for the case, to get the case list to the event
        rec = {"trace": ["bit +3"], "map": 5, "start_bits": "00"}
        self.assertEqual(walker.against_snes(Seed(), g, rec, 5, {3}, (), {"set": ["+3"]}), [])
        self.assertEqual(len(walker.against_snes(Seed(), g, rec, 5, {3}, (), {"set": ["-3"]})), 1)

    def test_a_door_on_the_triggers_cell_takes_the_party_after_the_event(self):
        class Seed:
            dl = {}
            pkg = {"exits": {"207": [160]}, "items": {}, "maps": {"207": {"rooms": [
                {"triggers": [["tile", 37, 8, 9, -1, -1, 0, 1], ["tile", 45, 8, 9, -1, -1, 0]]}]}}}

            def rooms(self):
                return {}

            def snes_maps_of(self):
                return {}
        g = walker.game_shape(["routed step", "bit +10D", "map 261 10 31", "here 160 unowned"])
        rec, case = {"trace": ["bit +10D"], "map": 207}, {"snes_map": 207, "at": (37, 8)}
        door = lambda c, shape: walker.through_door(Seed(), c, shape)      # noqa: E731
        self.assertTrue(door(case, g))
        self.assertEqual(walker.against_snes(Seed(), g, rec, 207, {0x10D}, (), case), [])
        self.assertEqual(len(walker.against_snes(Seed(), g, rec, 207, {0x10D})), 1)
        self.assertFalse(door({"snes_map": 207, "at": (45, 8)}, g))      # no door on the cell
        self.assertFalse(door(case, walker.game_shape(["here 12 owned"])))  # not where its exits lead


def contextlib_null():
    import contextlib
    import io
    return contextlib.redirect_stdout(io.StringIO())


class Ff5Recorder(unittest.TestCase):
    def test_what_the_party_gained_between_two_snapshots(self):
        size = snes_ff5.DATA[1] if isinstance(snes_ff5.DATA, tuple) else 0x1000
        before = bytearray(size)
        after = bytearray(before)
        base = snes_ff5.DATA[0]
        after[snes_ff5.GIL - base:snes_ff5.GIL - base + 3] = (500).to_bytes(3, "little")
        at = snes_ff5.SPELLS[0] - base
        after[at + 1] |= 0x80 >> 4                      # spell 12: byte 1, the fifth bit from the top
        self.assertEqual(sorted(snes_ff5.gains(bytes(before), bytes(after))), ["gil +500", "spell +12"])


class Package(SimpleNamespace):
    __hash__ = object.__hash__      # (what is read from a port is kept by the port)


class Arrivals(unittest.TestCase):
    """The start states of `walk --starts` (tools/audit/party_ff5.py) on a made-up package in FF V's own dialect: which
    scenes can go by who is there, the parties a player can bring, and the SNES's side of a start."""
    # event: its commands. 1 the New Game (all four), 2 Faris falls asleep, 3 she wakes, 4 Galuf becomes Krile, 5 the
    # tower's gate (Lenna and Faris stay outside), 6 the way out (both again), 7 nobody named, 8 hurts Lenna,
    # 9 asks for a flag nothing sets, 10 hides the figure on object 3, 11 calls 8, 12 the ending (Krile joins, credits)
    EVENTS = {1: "B701 B702 B703", 2: "A210 B783", 3: "A310 B703", 4: "A211 B70C", 5: "A212 B781 B783 E08901010100",
              6: "A312 B701 B703 E00500010100", 7: "A213", 8: "BB0180", 9: "B782", 10: "830A", 11: "CD0800",
              12: "B70C B6F0"}
    CELLS = {5: (2, 3, 4, 5, 7, 8, 9, 10, 11, 12), 393: (6, 7)}         # SNES map: the events its step triggers start
    FLAGS = {2: [[0x10, 0]], 3: [[0x10, 1]], 4: [[0x11, 0]], 5: [[0x10, 0], [0x12, 0]], 6: [[0x12, 1]], 9: [[0x55, 1]]}

    def setUp(self):
        import ff5_events as EV
        code, events = bytearray(b"\xFF"), [0]
        for e in range(1, len(self.EVENTS) + 1):
            events.append(len(code))
            code += bytes.fromhex(self.EVENTS[e]) + b"\xFF"
        maps = {str(m): {"rooms": [{"name": f"room{m}", "entities": {"3": -4},
                                    "triggers": [["tile", x, 1, 100 + e, 0, 0, 100 + e] for x, e in enumerate(cells)]}]}
                for m, cells in self.CELLS.items()}
        self.s = Package(
            dl=EV.dialect(), code=bytes(code), events=events, owned=set(self.CELLS), met=lambda room, entity: {True},
            pkg={"maps": maps, "start": {"event": 1},
                 "entries": {str(100 + e): {"cases": [[self.FLAGS.get(e, []), e]]} for e in self.EVENTS}})

    def test_scenes_by_what_their_commands_do(self):
        got = {e: r["why"] for e, r in party_ff5.scenes(self.s).items()}
        self.assertEqual(sorted(got), [2, 3, 4, 5, 6, 8, 9, 10, 11, 12])       # 7 names nobody
        self.assertEqual(got[2], ["leaves Faris"])
        self.assertEqual(got[4], ["joins Krile"])
        self.assertEqual(got[5], ["leaves Lenna, Faris"])
        self.assertEqual(got[10], ["moves Faris"])                             # by the figure the package gives object 3
        self.assertEqual(got[8], got[11])                                      # (a called event's commands are its own)
        self.assertNotIn(9, party_ff5.startable(self.s))                       # nothing sets the flag it asks for

    def test_the_party_command_as_the_snes_runs_it(self):
        krile = party_ff5.command(((0, True), (1, True), (2, True), (3, True)), 0x0C)
        self.assertEqual(party_ff5.members(krile), (1, 2, 5, 4))               # she takes Galuf's own record
        gone = party_ff5.command(krile, 0x82)
        self.assertEqual(party_ff5.members(gone), (1, 2, 4))                   # either name takes it out
        self.assertEqual(party_ff5.members(party_ff5.command(gone, 0x02)), (1, 2, 5, 4))
        self.assertEqual(party_ff5.command(((0, True),), 0x81), ((0, True),))

    def test_the_parties_a_player_can_bring(self):
        made, meets = party_ff5.parties(self.s)
        self.assertEqual({p for p, tower, _way in made if not tower}, {(1, 2, 3, 4), (1, 2, 3), (1, 2, 5, 4), (1, 2, 5)})
        # the gate asks that Faris is awake: she and Lenna are the ones who stay outside
        self.assertEqual({p for p, tower, _way in made if tower}, {(1, 3), (1, 5)})
        self.assertEqual({p for e, p, _way in meets if e == 6}, {(1, 3), (1, 5)})
        self.assertFalse({9, 12} & {e for e, _p, _way in meets})

    def test_the_plays(self):
        plays, by = party_ff5.plays(self.s), {}
        for e, start in plays:
            by.setdefault(start.name.split("-")[0].rstrip("0123456789"), []).append((e, start))
        self.assertEqual(sorted(by), ["chain", "full", "krile", "tower", "trio", "walks"])
        self.assertFalse({9, 12} & {e for e, _s in plays})                     # (the ending is played on its own)
        self.assertEqual({(s.party, s.down, s.leader, s.bits[0x10]) for _e, s in by["trio"]}, {((1, 2, 3), (1,), 2, 1)})
        # who walks for the party is the one sent away, once each, from the fullest party (4: Krile in Galuf's place)
        self.assertEqual([(e, s.leader, s.party) for e, s in by["walks"]],
                         [(2, 4, (1, 2, 3, 4)), (4, 3, (1, 2, 3, 4)), (5, 2, (1, 2, 3, 4)), (5, 4, (1, 2, 3, 4))])
        self.assertNotIn(5, {e for e, _s in by["trio"]})                       # (its gate is shut while Faris sleeps)
        for i, (e, start) in enumerate(plays):
            if start.after:                                                    # each goes on from the play before it
                self.assertEqual((plays[i - 1][0], plays[i - 1][1].name), (start.after[-1], start.name))

    def test_a_scene_that_lands_on_the_next_trigger(self):
        self.s.pkg["maps"]["5"]["tiles"] = [[1, 1, 103]]                       # (where 6 takes the party: she wakes there)
        self.assertEqual(party_ff5.goes_on(self.s, 6, ["+16"]), 3)
        self.assertIsNone(party_ff5.goes_on(self.s, 6))                        # she never fell asleep
        self.assertIsNone(party_ff5.goes_on(self.s, 2, ["+16"]))               # no warp

    def test_a_start_in_both_games_words(self):
        s = party_ff5.Start("x", (1, 2, 5), down=(1,), leader=2)
        self.assertEqual(s.options(), ["party=1,2,5", "down=1", "leader=2"])
        self.assertEqual(s.snes().hex(), "b70cb783bb0080")                     # Krile for Galuf, Faris out, Bartz down
        self.assertEqual(party_ff5.Start("x", (2,)).snes().hex(), "b780b782b783")
        self.assertEqual(s.text(), "Bartz, Lenna, Krile; knocked out: Bartz; Lenna walks for the party")

    def test_who_is_there_at_the_end_of_a_record(self):
        ram = dict.fromkeys(range(0x0500, 0x0640), 0)
        ram.update({0x0550: 1, 0x05A0: 0x0C, 0x05F0: 0x43, 0x056A: 0x80, 0x060A: 0x80})      # Krile; Faris isn't there
        self.assertEqual(party_ff5._party_of(ram), {"party": [1, 2, 5], "down": [2]})


class StartCases(Tmp):
    """The start states in the walker: its batch, what it reads in a run's log, and how it judges the party."""

    def case(self, i, **more):
        return dict({"id": f"c{i:04d}", "kind": "start", "key": f"start/x/event:{i}", "map": 1, "point": 1,
                     "snes_map": 5, "target": "@1,2"}, **more)

    def test_a_chain_stays_in_one_launch(self):
        todo = [self.case(0, words=["party=1,2", "leader=2"]), self.case(1), self.case(2, keep=True, words=["party=1"]),
                self.case(3, keep=True)]
        runs = walker.batch("n", "port", "dll", todo, {}, per_launch=2)["runs"]
        steps = [[r["steps"][0] for r in run["requests"][1:]] for run in runs]
        self.assertEqual([len(s) for s in steps], [1, 3])
        self.assertIn(" party=1,2 leader=2", steps[0][0])
        self.assertIn(" keep", steps[1][1])
        self.assertNotIn("party=", steps[1][1])                                # nothing is put back between
        self.assertEqual(runs[0]["requests"][0]["steps"][-2:], [walker.STRONG, "snesev walk base"])
        plain = walker.batch("n", "port", "dll", [self.case(0, kind="look")], {})["runs"]
        self.assertEqual(plain[0]["requests"][0]["steps"], walker.START)

    def test_a_mod_s_own_build_is_walked_as_a_player_gets_it(self):
        build = walker.Build("mod.zip", "ff4", ["newgame", "snesev walk base"])
        run, = walker.batch("n", "port", "dll", [self.case(0, kind="routed")], {}, build=build)["runs"]
        self.assertEqual((run["game"], run["requests"][0]["steps"]), ("ff4", build.start))
        self.assertFalse({"setup", "undo", "reqfile", "set"} & set(run))       # (nothing is put in over it)
        runs = walker.batch("n", "port", "dll", [self.case(0), dict(self.case(1), ends=True), dict(self.case(2), ends=True)], {},
                            build=build)["runs"]
        self.assertEqual([len(r["requests"]) for r in runs], [3, 2], "a case that ends the game is the last of its launch")
        write(self.port, "event_vm.json", '{"game": "ff4"}')
        path = os.path.join(self.tmp, "mod.zip")
        for package, fails in ((None, True), ("{}", True), ('{"game": "ff4"}', False)):
            with zipfile.ZipFile(path, "w") as z:
                if package is not None:
                    z.writestr("Mod/event_vm.json", package)
            port = SimpleNamespace(port=self.port)
            if fails:
                self.assertRaises(SystemExit, walker.holds, path, port)
            else:
                walker.holds(path, port)

    def test_a_play_s_flags_go_with_its_case(self):
        play, = walker.case_plays({"events": [7], "answers": [1], "gil": 5, "bits": [[3, 1]]}).values()
        self.assertEqual(play, compare.Play(7, (1,), 5, bits=((3, 1),)))

    def test_an_event_that_goes_on_into_another_is_judged_by_both(self):
        first = {"trace": ["battle", "bit +1B7", "map 403 45 34"], "map": 413, "event": 1387, "start_bits": "00", "party": [5], "down": []}
        last = {"trace": ["bit +2", "map 394 19 41"], "map": 394, "event": 1385, "start_bits": "01", "party": [1, 2, 4], "down": []}
        both = walker.joined(first, last, (394,))
        self.assertEqual((both["trace"], both["map"], both["start_bits"], both["party"]),
                         (first["trace"] + ["bit +2"], 413, "00", [1, 2, 4]))
        self.assertIs(walker.joined(None, last), last)

    def test_a_chain_remembers_the_flags_put_for_it(self):
        c = [self.case(0, set=["+5"], keep=False), self.case(1, set=["-6", "+7"], keep=True), self.case(2, set=["+8"], keep=True),
             self.case(3, set=None, keep=False)]
        seen = {"c0001": ["bit -007"]}                                          # (event 1 changed what was put for it)
        self.assertEqual(walker.flags_put(c, seen), [["+5"], ["+5", "-6", "+7"], ["+5", "-6", "+8"], []])

    def test_the_first_error_logged_during_a_case(self):
        log = write(self.tmp, "run.log", "[Info   :Host] [walk] walk done c0000 | members 1,2; cell 3,4\n"
                                         "[Error  :Il2CppInterop] During invoking\nException: NullReferenceException: a\n"
                                         "  at Last.Map.FieldPlayerKeyController.OnKeyDown () [0x0]\n"
                                         "[Error  :Il2CppInterop] During invoking\nException: NullReferenceException: b\n"
                                         "--- BEGIN ---\n  at Last.Map.Other.Run (int x) [0x0]\n[Error  : Unity] another\n"
                                         "[Info   :Host] [walk] walk done c0001 | members 1; placeless 5; up 2\n")
        got = walker.read_log(log)
        lost = write(self.tmp, "lost.log", "[Info   :Host] [snesev] end its game ended\n"
                                           "[Info   :Host] [walk] walk done c0000 | battle; map 189 3 4\n"
                                           "[Info   :Host] [walk] walk done c0001 | battle\n")
        self.assertEqual(walker.read_log(lost), {"c0000": ["battle", "map 189 3 4", "over"], "c0001": ["battle"]})
        self.assertEqual(got["c0000"], ["members 1,2", "cell 3,4"])
        self.assertEqual(got["c0001"][-1], "logged Exception: NullReferenceException: b at Last.Map.Other.Run")
        g = walker.game_shape(got["c0001"])
        self.assertEqual((g["members"], g["placeless"], g["up"]), ([1], [5], {2}))

    def test_the_party_at_the_end(self):
        g = walker.game_shape(["members 1,2,3,4", "cell 5,6", "map 7 5 6"])
        four = {"party": [1, 2, 3, 4], "down": []}
        self.assertEqual(walker.party_differs(g, four, {}), [])
        self.assertEqual(len(walker.party_differs(g, dict(four, party=[1, 2, 5, 4]), {})), 1)
        self.assertEqual(walker.party_differs(g, dict(four, down=[1]), {"down": [1]}), [])
        self.assertEqual(len(walker.party_differs(g, four, {"down": [1]})), 1)
        full = walker.game_shape(["members 1,2,3,4", "cell 5,9", "map 7 5 9"])
        self.assertIn("ends at 5,6", walker.party_differs(g, {}, {}, full)[0])
        full = walker.game_shape(["members 1,2,3,4", "cell 5,7", "map 7 5 7"])      # (a step: the walker's own key)
        self.assertEqual(walker.party_differs(g, {}, {}, full), [])
        lost = walker.game_shape(["members 1,2,3,4", "placeless 5"])
        self.assertIn("in no place", walker.party_differs(lost, {}, {})[0])


if __name__ == "__main__":
    unittest.main()
