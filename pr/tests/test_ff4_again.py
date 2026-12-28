import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import ff4_again as A  # noqa: E402


def rom():
    """A ROM with a New Game+ of its own at 20/9000, its tables at 20/A000, and the jump to its talk at 00/9000."""
    d = bytearray(0x21 * 0x8000)

    def put(address, data):
        at = (address >> 16) * 0x8000 + (address & 0x7FFF)
        d[at:at + len(data)] = data
    put(0x209000, bytes.fromhex("08DA ADEB14 2920 D004 22008B20 5A"
                                "A200A0 A0A014 A95F 547E20  A260A0 A0C016 7B A93F 547E20"
                                "A21F00 9E0C17 CA 10FA  A20000 BF00B020 9DF015 E8 E01800 D0F3 7AFA 287B6B"))
    put(0x20A040 + 9, b"\x01")                   # event switch 48
    put(0x20A060, b"\x03")                       # NPC switches 0 and 1
    put(0x20B000, bytes([5, 6]))
    put(0x009000, bytes.fromhex("4C00A0"))
    put(0x00A000, bytes.fromhex("64B1 ADF514 300160 ADF514 297F 8DF514"))
    return bytes(d)


class NewGamePlus(unittest.TestCase):
    def test_what_the_code_writes(self):
        ram, taught, turns = A.written(rom(), "20/9000")
        self.assertEqual([b for b, on in A.story_bits(ram) if on], [0x48, 0x100, 0x101])
        self.assertEqual(len(A.story_bits(ram)), 256 + 512)
        self.assertEqual((taught, turns), ((6, [5, 6]), (0x5D, 0x208B00)))
        self.assertEqual((A.block(ram, A.CHESTS), A.block(ram, A.VEHICLES)), (bytes(64), bytes(32)))

    def test_the_talk_that_begins_it(self):
        self.assertEqual(A.begins(rom(), "00/9000"), 0xAF)
        with self.assertRaises(ValueError):
            A.begins(rom(), "00/9001")

    def test_the_switch_it_stays_with(self):
        d = bytearray(rom())
        d[0x13 * 0x8000 + 0x2480:0x13 * 0x8000 + 0x2485] = bytes.fromhex("ADF814 3008")
        self.assertEqual(A.stays(bytes(d), "13/A480"), 0xC7)
        with self.assertRaises(ValueError):
            A.stays(bytes(d), "13/A481")


if __name__ == "__main__":
    unittest.main()
