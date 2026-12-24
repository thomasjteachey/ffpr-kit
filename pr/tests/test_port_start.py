"""snes_port.set_start: a port's own New Game start in the remaster's initialize_data rows."""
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
        self.assertEqual((t.value("INIT_ITEM_1"), t.value("INIT_ITEM_2")), ("40", "2"))   # the items are left alone

    def test_a_missing_row_is_loud(self):
        p, _ = port([r for r in ROWS if r[1] != "INIT_GIL"])
        with self.assertRaises(KeyError):
            p.set_start(dict(self.START, gil=0))

    def test_ff5_names_the_figure(self):
        import ff5_events as E
        self.assertEqual(E.NEW_GAME_GIL, 0)


if __name__ == "__main__":
    unittest.main()
