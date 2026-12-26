"""port_exits: a mod's deleted and rewired exits on the PR's entity files (kit tool)."""
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import port_exits as X  # noqa: E402
import pr_chests as PC  # noqa: E402


def _doc(*objs):
    return {"layers": [{"objects": [{"id": i, "properties": [{"name": k, "type": "int", "value": v} for k, v in p.items()]}
                                    for i, p in objs]}]}


class Entities(unittest.TestCase):
    def test_drop_nested(self):
        doc = {"layers": [{"objects": [{"id": 1}, {"id": 2}]}, {"layers": [{"objects": [{"id": 3}, {"id": 4}]}]}]}
        self.assertEqual(X._drop(doc, {2, 3}), 2)
        self.assertEqual(doc, {"layers": [{"objects": [{"id": 1}]}, {"layers": [{"objects": [{"id": 4}]}]}]})

    def test_retarget_props(self):
        doc = _doc((7, {"map_id": 566, "point_id": 5}), (8, {"map_id": 1, "point_id": 1}))
        self.assertEqual(X._set(doc, {7: {"map_id": 565, "point_id": 8}}), 1)
        self.assertEqual(PC.entity_props(doc, 7), {"map_id": 565, "point_id": 8})
        self.assertEqual(PC.entity_props(doc, 8), {"map_id": 1, "point_id": 1})


class OptIn(unittest.TestCase):
    def test_nothing_without_settings(self):
        """A mod that turns nothing on: its ROM isn't even read, no file is written, nothing is logged."""
        with tempfile.TemporaryDirectory() as out:
            said = []
            X.port(out, said.append, types.SimpleNamespace(rom=os.path.join(out, "no such.sfc")))
            self.assertEqual((os.listdir(out), said), ([], []))


if __name__ == "__main__":
    unittest.main()
