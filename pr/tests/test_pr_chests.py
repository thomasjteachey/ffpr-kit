"""pr_chests: a chest's "obtained" line, a room's free entity_id, entity property edits (kit tool)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import pr_chests as PC  # noqa: E402


def _doc(*objs):
    return {"layers": [{"objects": [{"id": i, "x": 0, "y": 0, "properties": [{"name": k, "type": "int", "value": v}
                                                                            for k, v in p.items()]}
                                    for i, p in objs]}]}


class Helpers(unittest.TestCase):
    def test_message_key(self):
        self.assertEqual(PC.message_key("T0001_01_01", True), "T0001_03_01")
        self.assertEqual(PC.message_key("T0003_03_01", False), "T0003_01_01")
        self.assertEqual(PC.message_key("N999_01_01", True), "N999_01_01")     # a special line is kept
        self.assertEqual(PC.message_key("", True), "")

    def test_set_and_read_props(self):
        doc = _doc((3, {"action_id": 6, "content_id": 12, "content_num": 1}))
        self.assertEqual(PC.set_props(doc, {3: {"content_id": 1, "content_num": 500, "message_key": "T0001_03_01"}}), 1)
        self.assertEqual(PC.entity_props(doc, 3), {"action_id": 6, "content_id": 1, "content_num": 500,
                                                   "message_key": "T0001_03_01"})
        self.assertEqual(doc["layers"][0]["objects"][0]["properties"][-1]["type"], "string")

    def test_max_entity_id(self):
        with tempfile.TemporaryDirectory() as room:
            with open(os.path.join(room, "entity_default.json"), "w") as f:
                json.dump(_doc((4, {"entity_id": 0}), (9, {"entity_id": 31})), f)
            with open(os.path.join(room, "ev_e_0001.json"), "w") as f:
                json.dump(_doc((40, {"entity_id": 2})), f)
            self.assertEqual(PC.max_entity_id(room), 40)


class FlagOrder(unittest.TestCase):
    def test_swapped_and_moved_chests(self):
        # PR flags follow the SNES chests (flag = id + 10); chests 2 and 12 hold the same item and were swapped, chest 7's
        # room was re-laid out (unmatched, its PR chest free)
        same = (2, 12)
        snes = {i: {"map": i, "x": 0, "y": 0, "item": 50 if i in same else i} for i in range(15)}
        ents = [{"file": f"r{i}", "group": "g", "obj": i, "key": ("content", 50 if i in same else i), "x": 0, "y": 0,
                 "script": 0, "flag": i + 10} for i in range(15)]
        st = PC.Claims(snes)
        for i in range(15):
            if i != 7:
                j = {2: 12, 12: 2}.get(i, i)
                st.take(i, ents[j], ents[j]["file"])
        moved = PC.flag_order(st, snes, ents, lambda c: ("content", c["item"]))
        self.assertEqual(moved, {2: (22, 12), 12: (12, 22), 7: (None, 17)})
        self.assertEqual({i: st.claim[i] for i in range(15)}, {i: i + 10 for i in range(15)})


class DeletedChests(unittest.TestCase):
    def test_deleted_not_moved_or_merged(self):
        import port_chests as C
        chest = {"type": C.ITEM, "contents": 1}
        gone, kept, moved_from, moved_to, other_map = (370, 7, 6), (1, 1, 1), (44, 121, 45), (44, 121, 43), (343, 5, 5)
        merged = next(iter(C.MERGED))
        vc = {k: chest for k in (gone, kept, moved_from, other_map, merged, (9, 9, 9))}
        bc = {k: chest for k in (kept, moved_to, (next(iter(C.MOVED_MAPS)), 5, 5))}
        flags = {k: [{}] for k in vc if k != (9, 9, 9)}     # (9, 9, 9): no PR chest
        self.assertEqual(C.deleted_chests(vc, bc, flags, {moved_to: moved_from}), [gone])


class DroppedExits(unittest.TestCase):
    def test_drop_nested(self):
        import port_exits as X
        doc = {"layers": [{"objects": [{"id": 1}, {"id": 2}]}, {"layers": [{"objects": [{"id": 3}, {"id": 4}]}]}]}
        self.assertEqual(X._drop(doc, {2, 3}), 2)
        self.assertEqual(doc, {"layers": [{"objects": [{"id": 1}]}, {"layers": [{"objects": [{"id": 4}]}]}]})

    def test_retarget_props(self):
        import port_exits as X
        doc = _doc((7, {"map_id": 566, "point_id": 5}), (8, {"map_id": 1, "point_id": 1}))
        self.assertEqual(X._set(doc, {7: {"map_id": 565, "point_id": 8}}), 1)
        self.assertEqual(PC.entity_props(doc, 7), {"map_id": 565, "point_id": 8})
        self.assertEqual(PC.entity_props(doc, 8), {"map_id": 1, "point_id": 1})


if __name__ == "__main__":
    unittest.main()
