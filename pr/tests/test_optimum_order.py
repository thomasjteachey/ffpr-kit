"""The list a mod's Optimum goes by (tools/optimum_order.py), without the game's files."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import optimum_order as O  # noqa: E402


def rom(sort, never):
    r = bytearray(0x300000)
    r[0x39825:0x39825 + 15] = bytes.fromhex("BD6918FADFE482EDF009E8E00A00D0")
    r[0x3A243:0x3A243 + len(sort)] = sort
    r[0x2D82E4:0x2D82EE] = bytes(never) + b"\xFF" * (10 - len(never))
    return r


class Order(unittest.TestCase):
    def test_a_mods_own_list(self):
        r = rom(bytes.fromhex("B96918AABFE7FECE8D8021"), (28, 102))
        r[0x0EFEE7:0x0EFFE7] = b"\xFF" * 256
        r[0x0EFEE7 + 19], r[0x0EFEE7 + 28], r[0x0EFEE7 + 2] = 39, 4, 15
        self.assertEqual(O.read(r), ({2: 15, 19: 39, 28: 4}, [28, 102]))
        self.assertEqual(O.port_order(r, lambda i: i + 94 if i != 102 else 0), {"rank": {"122": 4, "96": 15, "113": 39}, "never": [122]})

    def test_the_unchanged_menu(self):
        power = bytes.fromhex("B96918202183AE3421BF1450D88D8021")
        self.assertEqual(O.port_order(rom(power, O.VANILLA_NEVER), int), {})
        self.assertEqual(O.port_order(rom(power, (5, 6)), int), {"rank": {}, "never": [5, 6]})
        self.assertIsNone(O.read(rom(b"", (5, 6))))


if __name__ == "__main__":
    unittest.main()
