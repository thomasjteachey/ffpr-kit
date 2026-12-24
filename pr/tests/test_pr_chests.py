"""pr_chests: a chest's "obtained" line, a room's free entity_id, entity property edits (kit tool)."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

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


class MatchFlags(unittest.TestCase):
    """Which PR chest is which SNES chest (port_chests.match_flags), on a room of two chests."""
    HERE, COPY = (1, 20, 20), (2, 20, 20)        # one treasure bit: map 2 holds a second copy of map 1's room

    def match(self, changed, overrides=None):
        import idmap as M
        import port_chests as C
        ents = [{"file": "a/r/x.json", "group": "g", "obj": i, "x": 16 * at, "y": 16 * at, "script": 0, "flag": 50 + i,
                 "key": ("content", M.default_item(i))} for i, at in enumerate((10, 20))]
        chest = {"type": C.ITEM, "size": (32, 32), "id": 9999}     # an id no area lists
        vanilla = {(1, 10, 10): dict(chest, map=1, x=10, y=10, contents=0, bit=7),
                   self.HERE: dict(chest, map=1, x=20, y=20, contents=1, bit=8),
                   self.COPY: dict(chest, map=2, x=20, y=20, contents=1, bit=8)}
        with mock.patch.multiple(C, pr_chests=lambda: ents, _flags=lambda e: e, miab_scripts=dict,
                                 pr_size=lambda d: None), \
                mock.patch.object(M, "item_content", M.item), mock.patch.dict(M.ITEM_OVERRIDES, overrides or {}):
            out = C.match_flags(vanilla, changed=changed)
            self.assertEqual(M.ITEM_OVERRIDES, overrides or {})
        return {k: [e["flag"] for e in v] for k, v in out.items()}

    def test_a_changed_copy_takes_the_chest(self):
        self.assertEqual(self.match(set()), {(1, 10, 10): [50], self.HERE: [51]})
        self.assertEqual(self.match({self.COPY}), {(1, 10, 10): [50], self.COPY: [51]})
        self.assertEqual(self.match({self.COPY, self.HERE}), {(1, 10, 10): [50], self.HERE: [51]})

    def test_a_mods_item_numbering_changes_nothing(self):
        self.assertEqual(self.match(set(), {0: ("armor", 9), 1: None}), {(1, 10, 10): [50], self.HERE: [51]})


if __name__ == "__main__":
    unittest.main()
