"""tools/snes_music.py: a randomizer's songs read from a ROM and from data without the sound code.

    .venv/Scripts/python -m unittest tests.test_snes_music_home   (from pr/)"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import snes_music as MUSIC  # noqa: E402
import snes_songs as SS  # noqa: E402

SONG, BRR = bytes(range(1, 41)), bytes(range(9)) * 2
AT = {"song": 0x53000, "inst": 0x53100, "brr": 0x53200, "loop": 0x53300, "pitch": 0x53400, "adsr": 0x53500}
DATA, SAMPLE = 0x54000, 0x54100


def snes(offset):
    return (0xC00000 + offset).to_bytes(3, "little")


def tables(pause=(0x24, 0x33, 0x80)):
    """One song with one sample in FF6's tables; no code anywhere."""
    rom = bytearray(0x60000)

    def put(at, data):
        rom[at:at + len(data)] = data
    for key, at in AT.items():
        put(SS.rom_offset(SS.FF6_POINTERS[key]), snes(at))
    rom[SS.rom_offset(SS.FF6_POINTERS["count"])] = 1
    put(AT["song"], snes(DATA))
    put(DATA, (len(SONG) - 1).to_bytes(2, "little") + SONG)
    put(AT["inst"], b"\x01\x00")
    put(AT["brr"], snes(SAMPLE))
    put(SAMPLE, len(BRR).to_bytes(2, "little") + BRR)
    put(MUSIC.PAUSE_LIST, bytes(pause))
    return rom


def with_code(rom):
    """The same with the driver loader's readers, as a ROM has them."""
    rom = bytearray(rom)
    operands = {**{k: snes(at) for k, at in AT.items()}, "count": SS.FF6_POINTERS["count"], "pause": snes(MUSIC.PAUSE_LIST)}
    operands["count"] = snes(SS.rom_offset(operands["count"]))
    for key, (site, pre, post) in MUSIC.READERS.items():
        pre = bytes.fromhex(pre)
        code = pre + operands[key] + bytes.fromhex(post)
        start = site + 1 - len(pre)
        rom[start:start + len(code)] = code
    return rom


class HomeDriver(unittest.TestCase):
    def test_songs_without_the_sound_code(self):
        rom = tables()
        with self.assertRaises(ValueError):
            MUSIC.main_driver(rom)
        driver = MUSIC.home_driver(rom)
        got = MUSIC.read(rom, driver)
        self.assertEqual(list(got["songs"]), [0])
        self.assertEqual(bytes(got["songs"][0]["data"]), SONG)
        self.assertEqual(bytes(got["samples"][1]["brr"]), BRR)
        self.assertEqual(MUSIC.pause_songs(rom, driver), [0x24, 0x33])

    def test_the_same_as_through_the_code(self):
        rom = with_code(tables())
        main, home = MUSIC.main_driver(rom), MUSIC.home_driver(rom)
        self.assertEqual(main["delta"], 0)
        self.assertEqual(MUSIC.read(rom, main), MUSIC.read(rom, home))
        self.assertEqual(MUSIC.pause_songs(rom, main), MUSIC.pause_songs(rom, home))


if __name__ == "__main__":
    unittest.main()
