import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import port_native_counters as C  # noqa: E402
import pr_script as Sc  # noqa: E402
import snes_events as E  # noqa: E402


CORAL = next(r for r in C.rules("ff6") if "coral" in r["name"])


class TestCoralPort(unittest.TestCase):
    def rom(self, threshold=22, *, relocated=False, reset=True, switch=True):
        rom = E.Rom.__new__(E.Rom)
        rom.data = bytearray(0x300000)
        rom.size = len(rom.data)
        rom.tables = E.Tables(code_ranges=[(0, 0x360000)])
        rom.dialect = E.US_DIALECT
        body = bytes((0xEB, 7, threshold - 1, 0))
        body += bytes.fromhex("BE 03 27 71 21 27 71 01 41 71 11") if switch else b"\xFE"
        body += bytes.fromhex("E8 07 00 00") if reset else b""
        body += b"\xFE"
        at = int(CORAL["feed"], 16)
        if relocated:
            start = E.event_file(at, rom.size)
            rom.data[start:start + 5] = bytes.fromhex("B2 44 CD 1C FE")
            at = 0x1CCD44
            body = bytes.fromhex("C0 D8 01 1B 71 01") + body
        start = E.event_file(at, rom.size)
        rom.data[start:start + len(body)] = body
        return rom

    def test_reads_stock_and_relocated_rules(self):
        self.assertEqual(C.rule(self.rom(), CORAL), (22, False))
        self.assertEqual(C.rule(self.rom(relocated=True, reset=False), CORAL), (22, True))
        self.assertEqual(C.rule(self.rom(15, relocated=True), CORAL), (15, False))
        self.assertIsNone(C.rule(self.rom(relocated=True, switch=False), CORAL))

    def test_keeps_counter_on_partial_feeding_and_resets_on_success(self):
        ops = [Sc.op("Nop") for _ in range(42)]
        ops[11] = Sc.op("Branch", i=[7, 22, 36], s=["ScenarioVariable", "＜", "imm"])
        ops[30] = ops[39] = Sc.op("Calc", i=[7, 0], s=["ScenarioVariable", "←", "imm"])
        ops[40] = Sc.op("RemoveItem", i=[47, 99])
        ops[35] = ops[41] = Sc.op("Jump", i=[44])
        self.assertIsNotNone(C.apply({"Mnemonics": ops}, 7, 15, True))
        self.assertEqual(ops[11]["operands"]["iValues"][:3], [7, 15, 36])
        self.assertEqual(ops[39]["mnemonic"], "Nop")
        self.assertEqual(ops[30]["mnemonic"], "Calc")
        self.assertEqual(ops[40]["mnemonic"], "RemoveItem")

    def test_a_changed_native_script_is_logged_not_raised(self):
        ops = [Sc.op("Nop") for _ in range(42)]
        ops[11] = Sc.op("Branch", i=[7, 22, 36], s=["ScenarioVariable", "＜", "imm"])
        ops[37] = Sc.op("Jump", i=[44])
        ops[39] = Sc.op("Calc", i=[7, 0], s=["ScenarioVariable", "←", "imm"])   # past the path's end
        seen = []
        self.assertIsNone(C.apply({"Mnemonics": ops}, 7, 15, True, log=seen.append))
        self.assertEqual(ops[11]["operands"]["iValues"][1], 22)
        self.assertEqual(len(seen), 1)
        self.assertIsNone(C.apply({"Mnemonics": [Sc.op("Nop")]}, 7, 15, True, log=seen.append))


FISH = next(r for r in C.rules("ff6") if "amounts" in r)


class TestAmounts(unittest.TestCase):
    """What a choice adds to a counter: the fish on the island."""

    def rom(self, *worth):
        rom = E.Rom.__new__(E.Rom)
        rom.data = bytearray(0x300000)
        rom.size = len(rom.data)
        rom.tables = E.Tables(code_ranges=[(0, 0x360000)])
        rom.dialect = E.US_DIALECT
        for (at, _, _), n in zip(FISH["amounts"], worth):
            start = E.event_file(int(at, 16), rom.size)
            rom.data[start:start + 4] = bytes((0xE9 if n > 0 else 0xEA, FISH["word"])) + abs(n).to_bytes(2, "little")
        return rom

    def test_reads_the_roms_amounts(self):
        self.assertEqual(C.amounts(self.rom(64, 32, -4, -16), FISH), [64, 32, -4, -16])
        self.assertIsNone(C.amounts(self.rom(64, 32), FISH))     # the other two commands are gone

    def test_writes_them_over_the_remasters_own(self):
        sign = {True: "＋", False: "－"}
        ops = [Sc.op("Calc", i=[FISH["pr_variable"], abs(own)], s=["ScenarioVariable", sign[own > 0], "imm"])
               for _, _, own in FISH["amounts"]]
        self.assertIsNotNone(C.apply_amounts({"Mnemonics": ops}, FISH, [64, 32, -4, 16]))
        self.assertEqual([(o["operands"]["sValues"][1], o["operands"]["iValues"][1]) for o in ops],
                         [("＋", 64), ("＋", 32), ("－", 4), ("＋", 16)])
        seen = []
        self.assertIsNone(C.apply_amounts({"Mnemonics": ops[:2]}, FISH, [64, 32, -4, -16], log=seen.append))
        self.assertEqual(len(seen), 1)


class TestRomInMemory(unittest.TestCase):
    """A ROM-free generator keeps its output in ff6snes.MEMORY (no file): the event reader takes it from there."""

    def test_reads_a_rom_held_in_memory(self):
        import os
        import tempfile
        import ff6snes
        path = os.path.abspath(os.path.join(tempfile.gettempdir(), "prkit-no-such-rom.bin"))
        self.assertFalse(os.path.exists(path))
        data = bytearray(0x300000)
        ff6snes.MEMORY[path] = data
        try:
            rom = E.Rom(path, E.US_DIALECT)
            self.assertIs(rom.data, data)
            self.assertEqual(rom.size, len(data))
            with tempfile.TemporaryDirectory() as out:
                self.assertEqual(tuple(C.port(path, out, log=lambda *_: None)), ())
        finally:
            del ff6snes.MEMORY[path]
