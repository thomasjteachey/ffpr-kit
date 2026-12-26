"""tools/port_specials.py: which ability carries a mod's monster special."""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import port_specials as SP  # noqa: E402

HIT, POISON = 0x40, 0x42


class Plan(unittest.TestCase):
    def plan(self, moved):
        """Monster 2's special (ability 602, its own) changes from HIT to POISON in the mod, 1's stays"""
        def enemies(rom):
            return [types.SimpleNamespace(raw=bytes(31) + bytes([POISON if rom is mod and e == 2 else HIT])) for e in range(3)]
        van, mod = (types.SimpleNamespace(table=lambda *a: [b""] * 3) for _ in range(2))
        with mock.patch.object(SP, "pr_specials", return_value={1: 601, 2: 602}), \
                mock.patch.object(SP, "moved_bosses", return_value=moved), mock.patch.object(SP, "ROM_BITS", set()), \
                mock.patch.object(SP.S, "enemies", enemies), mock.patch.object(SP.S, "blank_enemy", return_value=False), \
                mock.patch.object(SP.S, "layout", return_value=()), mock.patch.object(SP.S, "decode_name", return_value="Poison"):
            return SP.plan(van, mod)

    def test_a_special_of_one_monster_is_rebuilt_in_place(self):
        owner, writes = self.plan(set())
        self.assertEqual(owner, {1: 601, 2: 602})
        self.assertEqual(writes, {602: (602, POISON, [2])})

    def test_a_boss_at_a_new_number_keeps_the_special_its_script_names(self):
        owner, writes = self.plan({2})
        self.assertEqual(owner, {1: 601, 2: SP.COPY_BASE})
        self.assertEqual(writes, {SP.COPY_BASE: (602, POISON, [2])})


if __name__ == "__main__":
    unittest.main()
