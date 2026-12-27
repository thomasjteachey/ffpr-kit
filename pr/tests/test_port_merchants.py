"""port_merchants: a merchant a mod adds stands in the PR room its profile names, with the counter it is spoken to across.

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_port_merchants.py" -v

Needs the PR extract (pr/vanilla).
"""
import json
import os
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import port_merchants as PM  # noqa: E402
import prdata as P  # noqa: E402


def rom(items):
    data = bytearray(PM.SHOPS + 9 * 128)
    data[PM.SHOPS + 9 * 86:PM.SHOPS + 9 * 87] = bytes([1, *items]).ljust(9, b"\xff")
    return types.SimpleNamespace(data=bytes(data))


@unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
class Counter(unittest.TestCase):
    def objects(self, **more):
        spot = {"shop": 86, "group": "map_30851", "map": "Map_30851_2", "x": 55, "y": 12, "script": "sc_npc_new_shop", **more}
        with tempfile.TemporaryDirectory() as out:
            PM.port(rom([]), rom([232, 233]), {}, out, lambda *_: None, types.SimpleNamespace(added_merchants=[spot]))
            path = os.path.join(PM.map_dir(out, "map_30851", "Map_30851", "Map_30851_2"), "entity_default.json")
            with open(path, encoding="utf-8") as fh:
                return [o for layer in json.load(fh)["layers"] for o in layer.get("objects") or []]

    def test_counter(self):
        cell = lambda o: (o["x"] // 16, o["y"] // 16 - 1)
        plain, behind = self.objects(), self.objects(counter=[(54, 12), (55, 11)])
        relays = [o for o in behind if o["name"] == "RelayInteraction"]
        self.assertEqual([cell(o) for o in relays], [(54, 12), (55, 11)])
        self.assertEqual({p["name"]: p["value"] for p in relays[0]["properties"]}["object_type"], 16)
        self.assertEqual([o for o in behind if o not in relays], plain)      # the merchant and the room are the same
        self.assertEqual([cell(o) for o in plain if o["name"].endswith("merchant")], [(55, 12)])
        self.assertEqual(len({o["id"] for o in behind}), len(behind))


if __name__ == "__main__":
    unittest.main()
