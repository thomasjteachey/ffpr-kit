"""ROM-free event layout fixtures, plus a check with the local US vanilla ROM."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import runpy
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import event_layout as L
import event_port as EP
import snes_events as E


MAPS = 32
ENTRANCE = 0x110673
TILE_PTRS = 0x038001
TILE_DATA = 0x039010
NPC = 0x062000
COPY = 0x066000
DECOY = 0x068000


def fixture(*, npc_reads=True, tile_width=5):
    data = bytearray(b"\xFF" * 0x120000)

    def put(at, raw):
        data[at:at + len(raw)] = raw

    def addr(offset):
        return (0xC00000 + offset).to_bytes(3, "little")

    def script(map_id):
        return 0x0100 + map_id * 8

    for m in range(MAPS):
        put(0x0A0000 + script(m), bytes((0xD0, m, 0xFE)))
        put(ENTRANCE + m * 3, script(m).to_bytes(3, "little"))

    def records(pointer, base, width, record):
        first = 2 * (MAPS + 1) if pointer == base else 0x20
        offsets = [first] * 4 + [first + n * width for n in range(1, MAPS - 2)]
        put(pointer, struct.pack(f"<{MAPS + 1}H", *offsets))
        for m in range(3, MAPS):
            put(base + offsets[m], record(m))

    def npc_record(target):
        return target.to_bytes(3, "little") + bytes((0, 3, 4, 5, 0, 0))

    records(TILE_PTRS, TILE_DATA, tile_width,
            lambda m: bytes((3, 4)) + script(m).to_bytes(3, "little") + bytes(tile_width - 5))
    records(NPC, NPC, 9, lambda m: npc_record(script(m)))
    records(COPY, COPY, 9, lambda m: npc_record(script(m)))
    records(DECOY, DECOY, 9, lambda m: npc_record(0x9000 + m))
    put(0x0A9000, bytes((0x66,)) * MAPS)
    # Retain valid-looking decoys. Only the actual locations are read by the
    # fixture's engine, and DECOY's targets cannot decode in field mode.
    put(0x1111, b"\xBF" + addr(ENTRANCE) + b"\x8D\x25\x06\x85\x2A\xBF"
        + addr(ENTRANCE + 1) + b"\x8D\x26\x06\x85\x2B\xBF"
        + addr(ENTRANCE + 2) + b"\x8D\x27\x06")
    span_read = b"\xC2\x20\xA5\x82\x0A\xAA\xBF"
    put(0x2222, span_read + addr(TILE_PTRS + 2) + b"\x85\x1E\xBF" + addr(TILE_PTRS) + b"\xC5\x1E\xF0\x13\xAA")
    put(0x2240, b"\xBF" + addr(TILE_DATA) + b"\xC5\xAF\xF0\x0E\x8A\x18\x69"
        + bytes((tile_width, 0)) + b"\xAA\xE4\x1E\xD0")
    if npc_reads:
        put(0x3333, span_read + addr(NPC + 2) + b"\x85\x1E\xBF" + addr(NPC) + b"\xAA\x7B\xE2\x20")
        put(0x3350, b"\xBF" + addr(NPC) + b"\x99\x89\x08\xBF" + addr(NPC + 1)
            + b"\x99\x8A\x08\xBF" + addr(NPC + 2) + b"\x29\x03\x99\x8B\x08")
    return bytes(data)


class EventLayout(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def rom(self, data, *, header=False):
        path = self.root / "source.smc"
        path.write_bytes(bytes(0x200) + data if header else data)
        return E.Rom(path, E.US_DIALECT)

    def run_discovery(self, rom, *args):
        out = self.root / "layout.json"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = L.main([str(rom.path), "--map-count", str(MAPS), "--json", str(out), *args])
        return code, json.loads(out.read_text(encoding="utf-8"))

    @unittest.skipUnless(Path(E.US_ROM).is_file(), "local US vanilla ROM required")
    def test_vanilla_file_recognizes_layout_without_a_map_hint(self):
        rom = E.Rom(E.US_ROM, E.US_DIALECT)
        report = L.discover(rom)
        self.assertEqual(report["status"], "vanilla")
        self.assertEqual(report["map_count"], 416)
        self.assertEqual(report["selected"], vars(E.Tables()))
        self.assertEqual(report["initial_layout_problems"], [])

    def test_relocation_ranks_engine_reads_and_reference_decoys(self):
        data = fixture()
        rom = self.rom(data, header=True)
        output = self.root / "adapt.py"
        code, report = self.run_discovery(rom, "--scaffold", str(output), "--loader", "layout_fixture")
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "resolved")
        self.assertEqual(report["rom_sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual({field: report["selected"][field] for field in L.FIELDS},
                         dict(zip(L.FIELDS, (ENTRANCE, TILE_PTRS, TILE_DATA, NPC, NPC))))
        npc = report["map_count_candidates"][0]["tables"]["npc"]
        rows = {row["offsets"]["npc_ptrs"]: row for row in npc["candidates"]
                if row["offsets"]["npc_ptrs"] == row["offsets"]["npc_data"]}
        self.assertEqual(rows[COPY]["references"]["coherent"], rows[NPC]["references"]["coherent"])
        self.assertEqual(rows[COPY]["conflicting_engine_reads"], ["npc_ptrs", "npc_data"])
        self.assertEqual(rows[DECOY]["references"]["coherent"], 0)
        self.assertTrue(rows[DECOY]["issues"])

        with patch.dict(E.LOADERS):
            runpy.run_path(str(output))
            adapted = E.load("layout_fixture")
        self.assertEqual(EP.layout_problems(adapted), [])
        entries = E.entry_points(adapted)
        for kind in L.RECORDS:
            self.assertEqual(E.entry_points(adapted, kind=kind), [row for row in entries if row[1] == kind])
        self.assertIn((0x118, "tile", 3, (3, 4)), entries)
        self.assertEqual(len(E.entry_points(adapted, kind="npc")), MAPS - 3)

    def test_equal_packed_copies_are_ambiguous_until_selected(self):
        rom = self.rom(fixture(npc_reads=False))
        output = self.root / "adapt.py"
        code, report = self.run_discovery(rom, "--scaffold", str(output))
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "ambiguous")
        self.assertEqual(report["problems"], ["npc layout is ambiguous"])
        self.assertIsNone(report["selected"])
        self.assertFalse(output.exists())
        code, report = self.run_discovery(rom, "--select", f"npc_ptrs={COPY:x}", "--scaffold", str(output))
        self.assertEqual(code, 0)
        self.assertEqual(report["selected"]["npc_data"], COPY)
        self.assertTrue(output.is_file())

    def test_accepts_one_descending_final_span_with_a_populated_previous_map(self):
        data = bytearray(fixture())
        previous = struct.unpack_from("<H", data, NPC + 2 * (MAPS - 1))[0]
        struct.pack_into("<H", data, NPC + 2 * MAPS, previous - 9)
        code, report = self.run_discovery(self.rom(bytes(data)))
        self.assertEqual(code, 0)
        self.assertEqual(report["selected"]["npc_ptrs"], NPC)
        self.assertEqual(report["selected"]["npc_data"], NPC)
        _, issues = L._record_span(struct.pack("<5H", 10, 19, 10, 28, 37) + bytes(30), 4, 9, 0, 0, ())
        self.assertIn("pointer sequence descends before its unused tail", issues)

    def test_unsupported_width_is_reported_without_scaffold(self):
        rom = self.rom(fixture(tile_width=6))
        output = self.root / "adapt.py"
        code, report = self.run_discovery(rom, "--scaffold", str(output))
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "unknown")
        tables = report["map_count_candidates"][0]["tables"]
        self.assertEqual(tables["entrance"]["status"], "resolved")
        self.assertEqual(tables["tile"]["status"], "unknown")
        row = next(row for row in tables["tile"]["candidates"]
                   if row["offsets"] == {"tile_ptrs": TILE_PTRS, "tile_data": TILE_DATA})
        self.assertEqual(row["span"]["span_gcd"], 6)
        self.assertIn("engine record stride [6] differs from the decoder's 5", row["issues"])
        self.assertFalse(output.exists())

    def test_registered_scaffold_preserves_the_adapter_dialect(self):
        rom = self.rom(fixture())
        dialect = rom.dialect = E.Dialect("fixture")
        report = L.discover(rom, map_count=MAPS)
        output = self.root / "adapt.py"
        output.write_text(L.scaffold(rom, report, output, "new_fixture", adapter=("old_fixture", ())),
                          encoding="utf-8")
        with patch.dict(E.LOADERS, {"old_fixture": lambda name: rom}):
            runpy.run_path(str(output))
            adapted = E.load("new_fixture")
        self.assertIs(adapted.dialect, dialect)
        self.assertEqual(adapted.tables.tile_data, TILE_DATA)
        self.assertEqual(rom.tables.tile_data, E.Tables().tile_data)


class GrowCommandsTest(unittest.TestCase):
    """A mod's own event commands, read from the engine's table of handlers (event_layout.grow_commands)."""

    def rom(self, handlers):
        """{command: its handler's code}: every other unused number points where vanilla's do."""
        import types
        data = bytearray(0x10000)
        for number in range(0x35, 0x100):
            at = L.COMMANDS + (number - 0x35) * 2
            data[at:at + 2] = L.NO_COMMAND.to_bytes(2, "little")
        for k, (number, code) in enumerate(handlers.items()):
            where, at = 0xD600 + k * 0x40, L.COMMANDS + (number - 0x35) * 2
            data[at:at + 2] = where.to_bytes(2, "little")
            data[where:where + len(code)] = code
        return types.SimpleNamespace(data=bytes(data), dialect=E.Dialect("test"))

    def test_length_and_menu(self):
        rom = self.rom({0x66: bytes.fromhex("A5EB A902 4C5C9B"),                       # a character's level: two bytes
                        0x9E: bytes.fromhex("9C0002 9C0102 20CAC6 A901 4C709B"),       # the party's menu
                        0x67: bytes.fromhex("EA60")})                                  # one that ends another way: not known
        self.assertEqual(L.grow_commands(rom), {0x66: "mod_66", 0x9E: "main_menu"})
        self.assertEqual((rom.dialect.ops[0x66].size, rom.dialect.ops[0x9E].size), (2, 1))
        self.assertNotIn(0x9E, E.Dialect("other").ops)

    def test_vanilla_has_none(self):
        self.assertEqual(L.grow_commands(self.rom({})), {})


if __name__ == "__main__":
    unittest.main()
