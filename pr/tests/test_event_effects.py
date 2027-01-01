import json
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import event_diff as D  # noqa: E402


def program(*commands):
    return types.SimpleNamespace(code={(at, "field"): types.SimpleNamespace(name=name, args=args) for at, name, args in commands})


class Effects(unittest.TestCase):
    VAN = program((1, "item_add", {"item": 5}), (2, "word_add", {"word": 7, "value": 32}), (3, "obj", {"obj": 1}), (4, "gil_add", {"gil": 9}))
    MOD = program((1, "item_add", {"item": 5}), (2, "word_add", {"word": 7, "value": 64}), (3, "obj", {"obj": 2}),
                  (8, "item_add", {"item": 6}), (9, "gil_add", {"gil": 50}))

    def test_what_a_mod_changed(self):
        got = {(name, dict(args).get("item") or dict(args).get("value") or dict(args).get("gil")): (gone, new, more)
               for name, args, gone, new, more in D.effect_changes(self.VAN, self.MOD)}
        self.assertEqual(got, {("item_add", 6): ([], [8], 1), ("word_add", 32): ([2], [], -1), ("word_add", 64): ([], [2], 1),
                               ("gil_add", 9): ([4], [], -1), ("gil_add", 50): ([], [9], 1)})

    def test_a_gift_the_port_lacks(self):
        give = lambda *what: {"Mnemonics": [{"mnemonic": "GetItem", "operands": {"iValues": list(w)}} for w in what]}  # noqa: E731
        with tempfile.TemporaryDirectory() as root:
            for folder, doc in (("van", give((105, 1))), ("port", give((105, 1), (1, 50)))):
                os.makedirs(os.path.join(root, folder, "map"))
                with open(os.path.join(root, folder, "map", "sc_e_1.json"), "w", encoding="utf-8") as f:
                    json.dump(doc, f)
            changes = D.effect_changes(self.VAN, self.MOD)
            lost = D.not_ported(changes, os.path.join(root, "port"), lambda i: i + 100, os.path.join(root, "van"))
        self.assertEqual([(name, args) for name, args, _ in lost], [("item_add", {"item": 6})])     # (the money is given)

    def test_a_gift_the_port_took_out(self):
        give = lambda *what: {"Mnemonics": [{"mnemonic": "GetItem", "operands": {"iValues": list(w)}} for w in what]}  # noqa: E731
        van = program((1, "esper_add", {"esper": 7}), (2, "esper_add", {"esper": 8}), (3, "item_add", {"item": 5}))
        mod = program((1, "esper_add", {"esper": 7}), (9, "esper_add", {"esper": 8}))
        files = {"van": {"sc_e_1": give((207, 1)), "sc_e_2": give((208, 1)), "sc_e_3": give((105, 1))},
                 "port": {"sc_e_1": give(), "sc_e_2": give(), "sc_e_3": give(), "sc_new": give((208, 1))}}
        with tempfile.TemporaryDirectory() as root:
            for folder, scripts in files.items():
                os.makedirs(os.path.join(root, folder, "map"))
                for name, doc in scripts.items():
                    with open(os.path.join(root, folder, "map", name + ".json"), "w", encoding="utf-8") as f:
                        json.dump(doc, f)
            lost = D.not_ported(D.effect_changes(van, mod), os.path.join(root, "port"), lambda i: i + 100, os.path.join(root, "van"),
                                esper=lambda e: e + 200, given=D.effects(mod))
        # (the second esper is another script's now, and the mod gives no item either)
        self.assertEqual([(name, args) for name, args, _ in lost], [("esper_add", {"esper": 7})])


if __name__ == "__main__":
    unittest.main()
