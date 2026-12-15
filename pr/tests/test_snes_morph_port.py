"""Regression checks for handing battle-script morphs over to the SNES AI host."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import port_ai
import snes_ai


class MorphPort(unittest.TestCase):
    def setup(self):
        scripts = {481: "f50e0201f50e0102ffff", 482: "f50e0202f50e0101ffff"}
        calls = {"another_battle": {"native morph"}}
        users = {(482, "another_battle"): {719}, (483, "another_battle"): {719}}
        party = [[482, 9, 1, 1], [481, 7, 0, 1]]
        data = {"plugin": [481, 482], "scripts": scripts, "party_members": {719: party}}
        return calls, users, data

    def test_hosted_pair_displaces_native_morph(self):
        calls, users, data = self.setup()
        self.assertEqual(port_ai.host_morph_calls(calls, users, data, ()), calls)

    def test_native_form_keeps_shared_routine(self):
        calls, users, data = self.setup()
        self.assertEqual(port_ai.host_morph_calls(calls, users, data, (481,)), {})

    def test_fallback_also_defers_the_other_forms_host_entries(self):
        calls, users, data = self.setup()
        native = {481}
        self.assertEqual(port_ai.resolve_host_morphs(calls, users, data, native), {})
        self.assertEqual(native, {481, 482})

    def test_every_party_using_the_script_needs_a_hosted_pair(self):
        calls, users, data = self.setup()
        users[(482, "another_battle")].add(720)
        self.assertEqual(port_ai.host_morph_calls(calls, users, data, ()), {})

    def test_only_adjacent_distinct_single_slot_commands_morph(self):
        code = bytes.fromhex("f50e0203f50e0101f50e0201f50e0101fff50e0201f50e0102ff")
        self.assertEqual(list(snes_ai.morph_slots(code, 0)), [(1, 0)])
        self.assertEqual(list(snes_ai.morph_slots(bytes.fromhex("f50e0201fff50e0102ff"), 0)), [])

    def test_zero_mask_targets_the_script_owner(self):
        code = bytes.fromhex("f50e0202f50e0100ffff")
        self.assertEqual(list(snes_ai.morph_slots(code, 0)), [(0, 1)])


if __name__ == "__main__":
    unittest.main()
