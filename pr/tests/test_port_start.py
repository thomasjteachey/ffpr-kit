"""snes_port: a port's own New Game start in the remaster's initialize_data rows (set_start), and the level of a room its
added people and arrival points go on (added_npcs, added_points)."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import snes_port  # noqa: E402

# FF V's rows (the remaster's own new game: Tule's world map point, 500 gil, a Memento and three Potions)
ROWS = [(2, "INIT_GIL", 500), (3, "INIT_ITEM_1", 40), (4, "INIT_ITEM_2", 2), (41, "INT_START_MAP_ID", 71),
        (42, "INT_MAP_POINTIN", 10001)]


class Table:
    def __init__(self, rows):
        self.rows = {i: {"key_name": k, "value1": str(v)} for i, k, v in rows}

    def set(self, i, column, value):
        self.rows[i][column] = str(value)

    def add(self, values):
        self.rows[max(self.rows) + 1] = {k: str(v) for k, v in values.items()}

    def items(self):
        return {r["key_name"]: (r["value1"], r.get("value2")) for r in self.rows.values() if r["key_name"].startswith("INIT_ITEM")}

    def value(self, key):
        return next(r["value1"] for r in self.rows.values() if r["key_name"] == key)


def port(rows=ROWS):
    t = Table(rows)
    p = object.__new__(snes_port.SnesPort)
    p.mm = NS(table=lambda name: {"initialize_data": t}[name])
    return p, t


class Start(unittest.TestCase):
    START = {"map": 1, "point": 22, "event": 0x5C, "snes_map": 0}

    def test_the_map_and_point(self):
        p, t = port()
        p.set_start(self.START)
        self.assertEqual((t.value("INT_START_MAP_ID"), t.value("INT_MAP_POINTIN")), ("1", "22"))
        self.assertEqual(t.value("INIT_GIL"), "500")      # a game whose module names no gil keeps the remaster's

    def test_the_gil_before_the_start_event(self):
        """FF V: the remaster's 500 stands for the SNES intro's grant; the mod's own start event grants its own."""
        p, t = port()
        p.set_start(dict(self.START, gil=0))
        self.assertEqual(t.value("INIT_GIL"), "0")
        self.assertEqual((t.value("INIT_ITEM_1"), t.value("INIT_ITEM_2")), ("40", "2"))   # no items named: left alone

    def test_the_items_before_the_start_event(self):
        """FF V: the SNES game holds nothing before its event, so the remaster's Memento and Potions go (the game skips
        a row whose key it doesn't find)."""
        p, t = port()
        p.set_start(dict(self.START, gil=0, items=[]))
        self.assertEqual(set(t.items()), {"INIT_ITEM_1_UNUSED", "INIT_ITEM_2_UNUSED"})

    def test_a_games_own_items(self):
        p, t = port()
        p.set_start(dict(self.START, items=[(7, 2), (8, 1), (9, 4)]))
        self.assertEqual(t.items(), {"INIT_ITEM_1": ("7", "2"), "INIT_ITEM_2": ("8", "1"), "INIT_ITEM_3": ("9", "4")})
        with self.assertRaises(ValueError):
            p.set_start(dict(self.START, items=[(1, 1)] * 6))

    def test_a_missing_row_is_loud(self):
        p, _ = port([r for r in ROWS if r[1] != "INIT_GIL"])
        with self.assertRaises(KeyError):
            p.set_start(dict(self.START, gil=0))

    def test_ff5_names_the_figure(self):
        import ff5_events as E
        self.assertEqual((E.NEW_GAME_GIL, E.NEW_GAME_ITEMS), (0, ()))


class Levels(unittest.TestCase):
    """A room 3 cells wide and 2 high, as Kaipo has its levels: the ground's cells are the left column, the upper's the middle
    one; the right column is shut on both, (0, 1) open on both."""

    def setUp(self):
        prop = lambda k, v: {"name": k, "value": v}                                                  # noqa: E731
        door = {"id": 1, "x": 0, "y": 0, "properties": [prop("object_type", 3)]}
        point = {"id": 2, "x": 16, "y": 0, "properties": [prop("object_type", 0), prop("object_id", 1), prop("entity_id", 7)]}
        room = {"entity_default.json": {"layers": [{"name": "GroundObject", "objects": [door]}, {"name": "UpperObject", "objects": [point]},
                                                   {"name": "MinimapObject", "objects": []}]},
                "collision.json": {"layers": [{"name": "GroundCollision", "width": 3, "data": [0, 1, 1, 0, 1, 1]},
                                              {"name": "UpperCollision", "width": 3, "data": [1, 0, 1, 0, 0, 1]}]}}
        self.port = p = object.__new__(snes_port.SnesPort)
        p.gd, p._levels, p.log, self.files = NS(root="game"), {}, lambda text: None, {}
        p.mm = NS(assets={p._group_path("game/" + "/".join(p._room_rel("Map_1_1")) + "/" + fn): (0, json.dumps(d)) for fn, d in room.items()},
                  asset=lambda group, rel, doc: self.files.update({rel.rsplit("/", 1)[-1]: doc}))

    def on(self):
        """{layer: [the cells of what was added to it]}"""
        return {l["name"]: [(o["x"] // 16, o["y"] // 16 - ("gid" in o)) for o in l["objects"] if o["id"] > 2]
                for l in self.files["entity_default.json"]["layers"]}

    CELLS = [(0, 0), (1, 1), (2, 0), (0, 1)]

    def test_arrival_points(self):
        self.port.added_points({"9": [{"room": "Map_1_1", "point": 5 + k, "x": x, "y": y} for k, (x, y) in enumerate(self.CELLS)]})
        # (shut on both, or open on both: the level of the room's first arrival point)
        self.assertEqual(self.on(), {"GroundObject": [(0, 0)], "UpperObject": [(1, 1), (2, 0), (0, 1)], "MinimapObject": []})

    def test_people(self):
        self.port.added_npcs({"9": [{"room": "Map_1_1", "entity": 90 + k, "x": x, "y": y, "look": 1, "snes_map": 3, "npc": k, "show_bit": 0}
                                    for k, (x, y) in enumerate(self.CELLS)]})
        self.assertEqual(self.on(), {"GroundObject": [(0, 0), (2, 0), (0, 1)], "UpperObject": [(1, 1)], "MinimapObject": []})


class SeedSettings(unittest.TestCase):
    """What a seed's options tell the FF V porter."""

    def test_combat_json_carries_the_settings(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = object.__new__(snes_port.SnesPort)
            p.out, p.report, p.log = d, {}, lambda *a: None
            p.combat_rules, p.snes_atb = "pr", "snes"
            p.write_combat()
            self.assertEqual(json.loads((Path(d) / "combat.json").read_text()), {"rules": "pr", "atb": "snes"})
            p.combat_settings = {"encounters": "every_step", "rewards": {"experience": {"times": 4, "max": 65535}}}
            p.write_combat()
            self.assertEqual(json.loads((Path(d) / "combat.json").read_text()),
                             {"rules": "pr", "atb": "snes", **p.combat_settings})

    def test_the_starting_jobs_a_patch_names(self):
        import port_ff5 as PF
        p = object.__new__(PF.Port)
        p.patches = [{"id": "a", "data": {}}]
        self.assertIsNone(p.starting_job_slots())
        p.patches.append({"id": "b", "data": {"starting_jobs": ["E7/9F00", "E7/9F02"]}})
        self.assertEqual(p.starting_job_slots(), [0x279F00, 0x279F02])

    def test_the_levels_a_mod_changed(self):
        import port_ff5 as PF
        at, n = PF.LEVEL_EXP
        rom = bytearray(at + 3 * n)
        for i in range(n):
            rom[at + 3 * i: at + 3 * i + 3] = (i * 100).to_bytes(3, "little")
        van = bytes(rom)
        rom[at + 3 * 50: at + 3 * 50 + 3] = (4000).to_bytes(3, "little")
        rows = {i + 1: {"type_id": "1", "group_id": "1", "lv": str(i + 1), "total_exp": str(i * 100)} for i in range(n)}
        rows[200] = {"type_id": "101", "group_id": "2", "lv": "51", "total_exp": "7"}
        table = Table([])
        table.rows = rows
        p = object.__new__(PF.Port)
        p.van, p.mod, p.report = NS(data=van), NS(data=bytes(rom)), {"tables": {}}
        p.mm = NS(table=lambda name: {"exp_table": table}[name])
        p.port_levels()
        self.assertEqual((rows[51]["total_exp"], rows[52]["total_exp"], rows[200]["total_exp"]), ("4000", "5100", "7"))
        self.assertEqual(p.report["tables"]["exp_table"], 1)

    def test_the_names_of_the_party(self):
        import port_ff5 as PF
        at, n, size = PF.CHARACTER_NAMES
        rom = bytearray(at + n * size)
        rom[at:] = b"".join(x.ljust(size, b"\xff") for x in (b"AB", b"C", b"DEF", b"G"))
        van, rom[at + size] = bytes(rom), ord("X")
        letters = NS(decode=lambda raw: raw.decode("ascii"))
        p = object.__new__(PF.Port)
        p.van = NS(data=van, rl=NS(codec=lambda name: letters))
        p.mod, p.report, texts = NS(data=bytes(rom)), {"text": {}}, {}
        p.mm = NS(text=lambda name: texts)
        p.port_character_names()
        self.assertEqual(texts, {"MSG_CHAR_NAME_03": "X"})


if __name__ == "__main__":
    unittest.main()
