"""Offline end-to-end checks for the FF6 binding review and Magicite build."""
import os
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import event_bindings as B  # noqa: E402
import magicite_check  # noqa: E402
from prkit.data import GameData, MASTER_PATH  # noqa: E402
from prkit.magicite import MagiciteMod, validate  # noqa: E402


SOURCE = "Map_20011_7"
DEST = "Map_20011_9"
NEIGHBOR = "Map_20011_8"
PACKAGE = ("map_20011", f"{B.MAP_PATH}/Map_20011/package.json")
SCRIPT_ID = 31000
ADDITIONS = {SOURCE: ["sc_binding_tile", "sc_binding_tile_m1_m1"], DEST: ["sc_binding_tile_m1"]}


def write(root, path, value):
    full = root.joinpath(*path)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")


def source_rom(directory, gil=None, npc_x=None):
    """A small legal FF6 table layout with changed entries at existing Narshe room coordinates."""
    E = B.E
    tables = E.Tables(maps=26, entrance=0x20, tile_ptrs=0xA0, tile_data=0x160,
                      npc_ptrs=0xE0, npc_data=0x170, code_end=0x100)
    image = bytearray(0xA8000)
    for m in range(tables.maps + 1):
        at = tables.entrance + m * 3
        image[at] = 0x40 if m == 24 else 0x10
    for m in range(25, tables.maps + 2):
        at = tables.tile_ptrs + m * 2
        image[at] = 10
    image[tables.tile_data:tables.tile_data + 10] = bytes([45, 51, 0x50, 0, 0, 46, 51, 0x60, 0, 0])
    for at in (0x10, 0x40, 0x50, 0x60):
        image[0xA0000 + at] = 0xFE
    if npc_x is not None:
        for m in range(25, tables.maps + 2):
            image[tables.npc_ptrs + 2 * m] = 9
        image[tables.npc_data:tables.npc_data + 9] = bytes([0x70, 0, 0, 0, npc_x, 42, 6, 0, 0])
        image[0xA0070:0xA0074] = bytes([0x85, 100, 0, 0xFE])
    if gil is not None:
        image[0xA0040:0xA0044] = bytes([0x85, 80, 0, 0xFE])
        # Warp into a different PR room and back. The gil command runs in the second continuation.
        image[0xA0050:0xA0060] = bytes([0x6B, 26, 0, 44, 13, 0, 0x6B, 24, 0, 46, 47, 0,
                                       0x85, gil, 0, 0xFE])
        image[0xA0060:0xA0064] = bytes([0x85, 150, 0, 0xFE])
    path = directory / f"source-{gil}-{npc_x}.sfc"
    path.write_bytes(image)
    return E.Rom(path, E.US_DIALECT, tables=tables)


def match(room, dx, dy):
    return B.SM.Match(room, None, dx, dy, "exits", 1, 1, 1, 0, [1, 1], [1, 1])


def fixture_matches(map_id):
    return {24: [match(SOURCE, -38, -38), match(NEIGHBOR, 0, 0)],
            26: [match(DEST, -37, 2)]}.get(map_id, ())


def entity(oid, name, x, y, **properties):
    return {"id": oid, "name": name, "x": x * 16, "y": y * 16,
            "properties": [{"name": k, "value": v} for k, v in properties.items()]}


def vanilla_fixture(root, trigger_type=2):
    game = GameData("ff6", vanilla=root)
    entries = []
    for i, room in enumerate((SOURCE, DEST, NEIGHBOR), 1):
        path = "map_20011", f"{B.MAP_PATH}/Map_20011/{room}"
        name = f"sc_map_{room.removeprefix('Map_')}"
        script = B.T.Translator(None, name, prog=True).assemble(
            name, [B.T.lab("Main"), B.T.op("RemoveGil", i=[11]), B.T.op("Exit")], [])
        write(root, (path[0], path[1] + f"/{name}.json"), script)
        point = (8, 9) if room == SOURCE else (7, 15)
        objects = [entity(1, "PointIn", *point, object_id=1, direction=1)]
        if room == SOURCE:
            objects.extend([entity(8, "Trigger", 7, 13, object_type=trigger_type, script_id=2, action_id=2),
                            entity(9, "Unrelated", 3, 3, object_type=2, script_id=2, action_id=2),
                            entity(10, "NPC", 4, 4, object_type=6, script_id=0, action_id=0)])
        write(root, (path[0], path[1] + "/entity_default.json"),
              {"layers": [{"name": "nested", "layers": [{"name": "GroundObject", "objects": objects}]}]})
        entries.append({"name": room, "entity_default": f"{room}/entity_default", "entity": [],
                        "script": [{"name": name, "asset": f"{room}/{name}"}]})
    write(root, PACKAGE, {"map": entries})
    write(root, ("master", MASTER_PATH, "map.csv"),
          "id,map_name,script_id\n" + "".join(f"{i},{entry['name']},{i}\n" for i, entry in enumerate(entries, 1)))
    write(root, ("master", MASTER_PATH, "map_script.csv"),
          "id,script_name\n" + "".join(f"{i},{e['script'][0]['name']}\n" for i, e in enumerate(entries, 1)))
    write(root, ("master", MASTER_PATH, "script.csv"), "id,script_name\n2,sc_original\n")
    return game


def find_row(review, kind, selector=None):
    return next(row for row in review["entries"] if (row["source"]["kind"], row["source"]["selector"])
                == (kind, selector))


def select(row, room, name, script_id=None):
    choice = next(c["target"] for c in row["candidates"] if c["target"]["room"] == room)
    row["decision"] = {"target": choice, "script_name": name}
    if script_id is not None:
        row["decision"]["script_id"] = script_id
    return row["decision"]


def approvals(review):
    entry = select(find_row(review, "entrance"), SOURCE, "sc_binding_entrance")
    tile = find_row(review, "tile", [45, 51])
    decision = select(tile, SOURCE, "sc_binding_tile", SCRIPT_ID)
    decision["arrivals"] = [
        {"source": arrival["source"], "target": next(c["target"] for c in arrival["candidates"]
                                                   if c["target"]["room"] == room)}
        for arrival, room in zip(tile["arrivals"], (SOURCE, DEST))]
    return entry, decision


class Bindings(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base, self.rom = source_rom(self.root), source_rom(self.root, 200)
        self.program = B.E.Program(self.rom).walk_all()
        self.inventory = json.loads(json.dumps(B.EP.inventory(self.base, self.rom)))
        self.game = vanilla_fixture(self.root / "vanilla")

    def review(self, previous=None):
        return B.suggest(self.inventory, self.program, B.RoomAssets(self.game), previous=previous,
                         map_matches=fixture_matches)

    def check_build(self, game, review, *, preserve_staged=False):
        index = B.RoomAssets(game)
        map_rows = index.map_rows()
        package = index.load(PACKAGE)
        original = copy.deepcopy(package)
        if preserve_staged:
            package["map"][2]["existing_mod_edit"] = True
        target = find_row(review, "tile", [45, 51])["decision"]["target"]
        entity_path = index.path(SOURCE, target["asset"])
        native = find_row(review, "entrance")["decision"]["target"]["asset"]
        native_script = index.load(index.path(SOURCE, native))
        outputs = []
        for repeat in range(2):
            mod = MagiciteMod(self.root / f"stage-{repeat}", game)
            if preserve_staged:
                mod.asset(*PACKAGE, package)
                doc = index.load(entity_path)
                doc["existing_mod_edit"] = 1
                mod.asset(*entity_path, doc)
            B.stage(mod, self.inventory, review, self.program)
            staged = copy.deepcopy((mod.assets, mod.table("script").to_csv(mod.table("script").changed)))
            B.stage(mod, self.inventory, review, self.program)
            self.assertEqual(staged, (mod.assets, mod.table("script").to_csv(mod.table("script").changed)))
            mod.write()
            outputs.append({p.relative_to(mod.out): p.read_bytes() for p in mod.out.rglob("*") if p.is_file()})
            self.assertFalse(validate(mod.out, game)[0])
            checked = magicite_check.check([mod.out], vanilla=game.root)
            self.assertFalse(checked.errors, checked.errors)
            B.S.require_continuations(mod.out, map_rows=game.table("map").rows)

            expected_package = copy.deepcopy(package)
            for room in expected_package["map"]:
                B.S.register_room_assets(room, scripts=ADDITIONS.get(room["name"], []))
            self.assertEqual(B.read_json(mod.out.joinpath(*PACKAGE)), expected_package)
            self.assertEqual(index.load(PACKAGE), original)
            changed_entity = B.read_json(mod.out.joinpath(*entity_path))
            if preserve_staged:
                self.assertEqual(changed_entity.pop("existing_mod_edit"), 1)
            original_entity = index.load(entity_path)
            matched = next(o for _, o in B.SM._pr_objects_nested(original_entity) if o.get("id") == target["object_id"])
            next(p for p in matched["properties"] if p["name"] == "script_id")["value"] = SCRIPT_ID
            self.assertEqual(changed_entity, original_entity)

            main = B.read_json(mod.out.joinpath(*index.path(SOURCE, "sc_binding_tile")))
            first = B.read_json(mod.out.joinpath(*index.path(DEST, "sc_binding_tile_m1")))
            last = B.read_json(mod.out.joinpath(*index.path(SOURCE, "sc_binding_tile_m1_m1")))
            for script, room, continuation in ((main, DEST, "sc_binding_tile_m1"),
                                               (first, SOURCE, "sc_binding_tile_m1_m1")):
                warp = next(op["operands"] for op in script["Mnemonics"] if op["mnemonic"] == "ChangeMap")
                self.assertEqual(warp["iValues"][:2], [map_rows[room][0], 1])
                self.assertEqual(warp["sValues"][0], continuation)
            paid = B.T.P.gil_group(dict(B.T.P.Table("product").rows), dict(B.T.P.Table("product_group").rows), 200)[0]
            self.assertTrue(any(op["mnemonic"] == "RemoveGil" and op["operands"]["iValues"][0] == paid
                                for op in last["Mnemonics"]))
            linked = B.read_json(mod.out.joinpath(*index.path(SOURCE, native)))
            self.assertEqual(linked["SystemFlag"], native_script["SystemFlag"])
            ms = linked["Mnemonics"]
            self.assertEqual([o["mnemonic"] for o in ms[:3]], ["Nop", "Call", "Jump"])
            self.assertTrue(ms[ms[1]["operands"]["iValues"][0]]["label"].startswith("G0"))
            self.assertTrue(ms[ms[2]["operands"]["iValues"][0]]["label"].startswith("G1"))
            self.assertEqual(mod.out.joinpath("master", MASTER_PATH, "script.csv").read_text(),
                             f"id,script_name\n{SCRIPT_ID},sc_binding_tile\n")
        self.assertEqual(*outputs)

    def test_stage_reviewed_entities_entrance_and_continuations(self):
        review = self.review()
        self.assertEqual(find_row(review, "tile", [46, 51])["status"], "missing")
        self.assertEqual(find_row(review, "entrance")["status"], "ambiguous")
        self.assertEqual(find_row(review, "tile", [45, 51])["status"], "candidate")
        self.assertEqual(json.dumps(review), json.dumps(self.review()))
        approvals(review)
        self.check_build(self.game, review, preserve_staged=True)

    def test_real_narshe_rooms(self):
        game = GameData()
        if not game.extracted:
            self.skipTest("no FF6 Pixel Remaster extract")
        review = B.suggest(self.inventory, self.program, B.RoomAssets(game))
        approvals(review)
        self.check_build(game, review)

    def test_npc_uses_the_patched_position_and_enables_talk(self):
        base = source_rom(self.root, npc_x=35)
        rom = source_rom(self.root, npc_x=42)
        inventory = json.loads(json.dumps(B.EP.inventory(base, rom)))
        program = B.E.Program(rom).walk_all()
        index = B.RoomAssets(self.game)
        review = B.suggest(inventory, program, index, map_matches=fixture_matches)
        row = find_row(review, "npc", [35, 42, 6])
        self.assertEqual(row["source"]["source_detail"]["x"], 42)
        choice = select(row, SOURCE, "sc_binding_npc", SCRIPT_ID)["target"]
        self.assertEqual(choice["object_type"], 6)
        mod = MagiciteMod(self.root / "output", self.game)
        B.stage(mod, inventory, review, program)
        entity_doc = json.loads(mod.assets[index.path(SOURCE, "entity_default")][1])
        actor = next(o for _, o in B.SM._pr_objects_nested(entity_doc) if o["id"] == choice["object_id"])
        self.assertEqual(B._properties(actor), {"object_type": 6, "script_id": SCRIPT_ID, "action_id": 2})

    def test_ambiguous_and_conflicting_bindings_are_rejected(self):
        vanilla_fixture(self.game.root, trigger_type=5)
        review = self.review()
        entrance = find_row(review, "entrance")
        entrance["decision"] = {"script_name": "sc_binding_entrance"}
        mod = MagiciteMod(self.root / "output", self.game)
        with self.assertRaisesRegex(ValueError, "ambiguous binding"):
            B.stage(mod, self.inventory, review, self.program)
        entrance["decision"] = None
        left, right = [find_row(review, "tile", [x, 51]) for x in (45, 46)]
        self.assertTrue(left["conflicts"] and right["conflicts"])
        select(left, SOURCE, "sc_left", SCRIPT_ID)
        select(right, SOURCE, "sc_right", SCRIPT_ID + 1)
        with self.assertRaisesRegex(ValueError, "conflicting .* PR target"):
            B.stage(mod, self.inventory, review, self.program)
        self.assertEqual((mod.assets, mod.tables), ({}, {}))

    def test_stale_after_patch_and_missing_arrival(self):
        review = self.review()
        _, decision = approvals(review)
        self.assertEqual(self.review(previous=review)["entries"], review["entries"])
        mod = MagiciteMod(self.root / "output", self.game)
        rom = source_rom(self.root, 24)
        inventory = B.EP.inventory(self.base, rom)
        program = B.E.Program(rom).walk_all()
        updated = B.suggest(inventory, program, B.RoomAssets(self.game), previous=review,
                            map_matches=fixture_matches)
        self.assertTrue(find_row(updated, "tile", (45, 51))["stale"])
        self.assertIsNone(find_row(updated, "entrance")["decision"])
        with self.assertRaisesRegex(ValueError, "manifest is stale"):
            B.stage(mod, inventory, review, program)
        decision["arrivals"].pop(0)
        with self.assertRaisesRegex(ValueError, "missing approved PR arrival"):
            B.stage(mod, self.inventory, review, self.program)
        self.assertEqual((mod.assets, mod.tables), ({}, {}))

    def test_actors_no_scene_uses(self):
        """An added NPC with no script stays only for a scene that names it."""
        npc = lambda eid, sid: {"properties": [{"name": "entity_id", "value": eid}, {"name": "script_id", "value": sid}]}
        scene = {"Mnemonics": [{"mnemonic": "SetPuppets", "operands": {"iValues": [5901, 0], "sValues": [""]}}]}
        self.assertEqual(B.idle_actors([npc(5900, 7), npc(5901, 0), npc(5902, 0)], [scene]), {5902})

    def test_somebody_who_waits_for_two_bits(self):
        """Hidden while either is clear: two tests, each going past its own hiding."""
        t = mock.Mock(flag=lambda b: ("ScenarioFlag3", b - 0x600), untied=lambda b: False,
                      puppet_ops=lambda ids, moves: [B.T.op("Call", i=ids)])
        ops, hidden = B.visibility_ops(t, [(1, 2, 0x601, 5900), (1, 2, 0x602, 5900)])
        self.assertEqual(hidden, [(5900, 0x601), (5900, 0x602)])
        labels = [o["label"] for o in ops if o["label"]]
        self.assertEqual(len(set(labels)), 2)
        self.assertEqual([o["operands"]["iValues"][2] for o in ops if o["mnemonic"] == "Branch"], ["@" + x for x in labels])

    def test_ambiguous_arrival_point_id_is_visible(self):
        index = B.RoomAssets(self.game)
        path = index.path(DEST, "entity_default")
        doc = index.load(path)
        doc["layers"][0]["layers"][0]["objects"].append(entity(16, "PointIn", 15, 10, object_id=1, direction=2))
        write(self.game.root, path, doc)
        review = self.review()
        row = find_row(review, "tile", [45, 51])
        self.assertEqual(row["arrivals"][1]["status"], "ambiguous")
        self.assertEqual(len(row["arrivals"][1]["candidates"]), 2)
        approvals(review)
        mod = MagiciteMod(self.root / "output", self.game)
        with self.assertRaisesRegex(ValueError, "ambiguous PointIn 1"):
            B.stage(mod, self.inventory, review, self.program)
        self.assertEqual((mod.assets, mod.tables), ({}, {}))


class Rows(unittest.TestCase):
    def test_the_binder_reads_what_the_inventory_has(self):
        """A key the inventory's rows don't have stopped the first port whose rooms lacked an event tile."""
        import re
        tools = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools")
        with open(os.path.join(tools, "event_port.py"), encoding="utf-8") as f:
            has = set(re.findall(r'"(\w+)":', f.read()))
        with open(os.path.join(tools, "event_autobind.py"), encoding="utf-8") as f:
            bind = f.read().split("def bind(")[1].split("\ndef ")[0]
        self.assertLessEqual(set(re.findall(r'\b(?:s|source)\["(\w+)"\]', bind)), has)


if __name__ == "__main__":
    unittest.main()
