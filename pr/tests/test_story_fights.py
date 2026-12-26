"""The PR's story battles against a mod's event packs (tools/port_events.py story_parties and refight), on small made-up
packs and scripts: no ROM and no game data needed."""
import json
import os
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import port_events as PV  # noqa: E402
import pr_script as Sc  # noqa: E402


def packs(**held):
    """A ROM of event packs: p7=(3, 4) is pack 7."""
    data = bytearray(PV.C.PACK2 + 1024)
    for name, (a, b) in held.items():
        at = PV.C.PACK2 + 4 * int(name[1:])
        data[at:at + 4] = a.to_bytes(2, "little") + b.to_bytes(2, "little")
    return NS(data=bytes(data))


def script(*parties, name="Encount", comment=""):
    return {"Mnemonics": [{"mnemonic": name, "comment": comment, "operands": {"iValues": [*parties, 0, 0, 0, 0][:4 + (name != "Encount")]}}]}


class StoryParties(unittest.TestCase):
    def parties(self, van, mod, called, battles):
        with mock.patch.object(PV, "event_battles", lambda: battles), \
                mock.patch.object(PV.C, "miab_scripts", lambda: ["sc_box"]), \
                mock.patch.object(PV, "anchored_packs", lambda v, m: set()), \
                mock.patch.object(PV.M, "party", lambda f: f + 1):
            return PV.story_parties(van, mod, called, lambda f, was: f + 1 if f == was else 2000 + f if f else None)

    def test_a_pack_with_another_fight(self):
        van, mod = packs(p7=(40, 40), p8=(50, 50)), packs(p7=(60, 60), p8=(50, 50))
        self.assertEqual(self.parties(van, mod, {7, 8}, {41: ["sc_a"], 51: ["sc_b"]}), ({41: [2060]}, {}))

    def test_the_pack_the_event_calls_decides(self):
        van, mod = packs(p7=(40, 40), p8=(40, 40)), packs(p7=(60, 60), p8=(70, 70))
        self.assertEqual(self.parties(van, mod, {8}, {41: ["sc_a"]}), ({41: [2070]}, {}))
        self.assertEqual(self.parties(van, mod, {7, 8}, {41: ["sc_a"]}), ({}, {41: [(2060,), (2070,)]}))

    def test_one_fight_that_became_two(self):
        van, mod = packs(p7=(40, 40)), packs(p7=(60, 61))
        self.assertEqual(self.parties(van, mod, {7}, {41: ["sc_a"]}), ({41: [2060, 2061]}, {}))

    def test_an_emptied_pack_and_a_box_are_left_alone(self):
        van, mod = packs(p7=(40, 40)), packs(p7=(0, 0))
        self.assertEqual(self.parties(van, mod, {7}, {41: ["sc_a"]}), ({}, {}))
        self.assertEqual(self.parties(van, packs(p7=(60, 60)), {7}, {41: ["sc_box"]}), ({}, {}))


class Refight(unittest.TestCase):
    def test_every_script_once(self):
        with tempfile.TemporaryDirectory() as root:
            vanilla, out, ours = (os.path.join(root, d) for d in ("vanilla", "out", "ours"))
            rel = "map_1/Assets/%s.json"

            def put(folder, name, sc):
                path = os.path.join(folder, *(rel % name).split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(sc, f)

            def fought(folder, name):
                path = os.path.join(folder, *(rel % name).split("/"))
                if not os.path.exists(path):
                    return None
                with open(path, encoding="utf-8") as f:
                    return json.load(f)["Mnemonics"][0]["operands"]["iValues"]
            put(vanilla, "sc_a", script(41))
            put(vanilla, "sc_b", script(41, 41, 41, 42))
            put(ours, "sc_b", script(41, 41, 41, 42))
            put(ours, "sc_mine", script(41, comment="the builder's own"))
            os.makedirs(out)
            battles = {41: ["sc_a", "sc_b"], 42: ["sc_b"]}
            with mock.patch.object(PV, "event_battles", lambda: battles), mock.patch.object(PV.P, "VANILLA", vanilla), \
                    mock.patch.object(PV.C, "miab_scripts", lambda: []), mock.patch.object(PV.C, "asset_keys", lambda: {}), \
                    mock.patch.object(Sc, "all_paths", lambda n: [os.path.join(vanilla, *(rel % n).split("/"))]):
                PV.refight(out, [ours], {41: [2060, 2061]})
                self.assertEqual(fought(out, "sc_a"), [2060, 2061, 0, 0])
                self.assertEqual(fought(ours, "sc_b"), [2060, 2060, 2060, 42])
                self.assertEqual(fought(ours, "sc_mine"), [41, 0, 0, 0])
                self.assertIsNone(fought(out, "sc_b"))
                put(ours, "sc_a", script(41))               # a folder ships it now: the copy goes
                PV.refight(out, [ours], {41: [2060]})
                self.assertIsNone(fought(out, "sc_a"))
                self.assertEqual(fought(ours, "sc_a"), [2060, 0, 0, 0])


if __name__ == "__main__":
    unittest.main()
