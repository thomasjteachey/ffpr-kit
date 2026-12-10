"""Offline coverage checks with synthetic ROM tables and event scripts."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import event_coverage as C  # noqa: E402
import snes_events as E  # noqa: E402


class Coverage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        no_cache = patch.dict("os.environ", {"SNES_EVENTS_NO_CACHE": "1"})
        no_cache.start()
        self.addCleanup(no_cache.stop)

    def rom(self, name, *, glyph=0x20, main=0x10, sub=0x50, text_pointer=0x100, rng_bank=0xC0, bad=False):
        rom = bytearray(0x100000)
        tables = E.Tables(maps=3, entrance=0x100, tile_ptrs=0x200, tile_data=0x300,
                          npc_ptrs=0x400, npc_data=0x500, code_end=0xA0)
        rom[0x100:0x10C] = bytes.fromhex("90 00 00 90 00 00 90 00 00") + main.to_bytes(3, "little")
        rom[0x208:0x20A] = b"\x05\x00"
        rom[0x300:0x305] = bytes((2, 7)) + (0x80 if bad else main).to_bytes(3, "little")
        script = bytes.fromhex("4B 2A 80 D0 41 4D 09 00 80 05 B2") + sub.to_bytes(3, "little") + b"\xFE"
        rom[0xA0000 + main:0xA0000 + main + len(script)] = script
        rom[0xA0000 + sub] = 0x6D if bad else 0xFE
        rom[0xA0080] = 0x6D
        rom[0xA0090] = 0xFF
        rom[0xCE600:0xCE602] = (3084).to_bytes(2, "little")
        rom[0xCE656:0xCE658] = text_pointer.to_bytes(2, "little")
        rom[0xD0000 + text_pointer] = glyph
        rom[0x24B5A:0x24B65] = bytes.fromhex("DA E6 BE A6 BE BF 00 FD") + bytes((rng_bank, 0xFA, 0x60))
        path = self.root / f"{name}.sfc"
        path.write_bytes(rom)
        return E.Rom(path, E.US_DIALECT, tables, name=name)

    def assess(self, base, rom, **kw):
        reader = C.DIALOGUE_READERS["us"]
        return C.coverage(base, rom, base_dialogue=reader, source_dialogue=reader, routines=C.US_ROUTINES, **kw)

    def test_same_dialogue_id_reaches_unchanged_event_through_two_entries(self):
        base = self.rom("base")
        rom = self.rom("patched", glyph=0x21, text_pointer=0x180)
        report = self.assess(base, rom)
        self.assertEqual(report["inventory"]["triggers"], [])
        self.assertEqual(report["dialogue"]["compared"], 3084)
        change, = report["dialogue"]["changes"]
        self.assertEqual(change["id"], "dialogue/42")
        self.assertEqual(change["dialogue_id"], 42)
        self.assertNotEqual(change["base_sha256"], change["source_sha256"])
        self.assertEqual(change["sites"], [{"address": "CA/0010", "mode": "field", "command": "dialog",
                                            "triggers": ["trigger/3/entrance", "trigger/3/tile/2:7"]}])
        self.assertEqual(report["event_entries"]["trigger/3/tile/2:7"]["entry"], "CA/0010")
        self.assertEqual(self.assess(base, self.rom("moved", text_pointer=0x180))["dialogue"]["changes"], [])

    def test_reference_and_text_ids_survive_relocation(self):
        base = self.rom("base")
        mappings = {"dialogue": {"42": ["msg:42"]}, "flag": {}, "pack": {"9": ["party:2", "party:1", "party:1"]}}
        reports = [self.assess(base, self.rom("patched", glyph=0x21, main=at), mappings=mappings)
                   for at in (0x10, 0x20)]
        for report in reports:
            refs = report["references"]
            self.assertEqual(refs["kinds"]["item"]["status"], "unassessed")
            self.assertEqual(refs["kinds"]["item"]["seen"], 1)
            flag, pack = refs["findings"]
            self.assertEqual((flag["id"], flag["status"], flag["candidates"]),
                             ("reference/flag/65", "unresolved", []))
            self.assertEqual((pack["id"], pack["status"], pack["candidates"]),
                             ("reference/pack/9", "ambiguous", ["party:1", "party:2"]))
            self.assertEqual(pack["sites"][0]["triggers"], ["trigger/3/entrance", "trigger/3/tile/2:7"])
        self.assertEqual([report["dialogue"]["changes"][0]["id"] for report in reports], ["dialogue/42"] * 2)
        self.assertEqual([report["references"]["findings"][0]["sites"][0]["address"] for report in reports],
                         ["CA/0013", "CA/0023"])

    def test_undecoded_command_and_unwalked_trigger_link_to_inventory(self):
        report = self.assess(self.rom("base"), self.rom("patched", bad=True))
        command, entry = report["undecoded"]["findings"]
        self.assertEqual(command["id"], "undecoded/command/field/6D")
        self.assertEqual(command["sites"], [{"address": "CA/0050", "mode": "field", "command": None,
                                             "triggers": ["trigger/3/entrance"]}])
        trigger, = entry["sites"][0]["triggers"]
        self.assertEqual(entry["kind"], "unwalked-entry")
        self.assertEqual(report["event_entries"][trigger]["entry"], "CA/0080")
        self.assertIn(trigger, [row["id"] for row in report["inventory"]["triggers"]])

    def test_known_routine_edit_and_clean_baseline(self):
        base = self.rom("base")
        clean = self.assess(base, base)
        self.assertEqual(clean["inventory"]["changes"], [])
        self.assertEqual(clean["dialogue"]["changes"], [])
        self.assertEqual(clean["undecoded"]["findings"], [])
        self.assertEqual([row["status"] for row in clean["engine"]["routines"]], ["unchanged"] * 3)
        modified = self.assess(base, self.rom("patched", rng_bank=0xC1))
        change, = [row for row in modified["engine"]["routines"] if row["status"] == "changed"]
        self.assertEqual((change["id"], change["source_address"], change["changed_bytes"]),
                         ("routine/rand256", "C2/4B5A", 1))
        diff = change["disassembly"]["diff"]
        self.assertTrue(any(line.startswith("-C2/4B5F:") and "$C0FD00,X" in line for line in diff))
        self.assertTrue(any(line.startswith("+C2/4B5F:") and "$C1FD00,X" in line for line in diff))

    def test_missing_or_incompatible_evidence_is_unassessed(self):
        base = self.rom("base")
        report = C.coverage(base, base)
        self.assertTrue(all(report[kind]["status"] == "unassessed" for kind in ("dialogue", "engine", "references")))
        report = C.coverage(base, base, base_dialogue=C.DIALOGUE_READERS["us"],
                            source_dialogue=C.DIALOGUE_READERS["jp"])
        self.assertIn("different comparison formats", report["dialogue"]["reason"])
        invalid = self.rom("invalid")
        invalid.tables.entrance = len(invalid.data)
        report = self.assess(base, invalid)
        self.assertTrue(report["inventory"]["layout_problems"])
        self.assertEqual(report["undecoded"]["status"], "unassessed")
        self.assertEqual(report["engine"]["status"], "assessed")

    def test_routine_disassembly_ends_at_bank_boundary(self):
        rom = C.S.Rom(bytes(0x100000))
        self.assertEqual(len(C.routine_listing(rom, 0xC2FFFE, 2, True, True)), 1)
        with self.assertRaisesRegex(ValueError, "crosses the window"):
            C.routine_listing(rom, 0xC2FFFE, 1, True, True)

    def test_cli_writes_profile_evidence_and_summary(self):
        base, rom = self.rom("base"), self.rom("patched", glyph=0x21)
        profile = self.root / "bindings.json"
        profile.write_text(json.dumps({"references": {"pack": {"9": ["a", "b"]}},
                                       "routines": [{"id": "probe", "base": "C2/4B5A", "size": 11,
                                                     "evidence": "engine.asm"}]}), encoding="utf-8")
        out = self.root / "coverage.json"
        with patch.dict(E.LOADERS, {"sample": lambda _: rom}), patch.object(E, "load", side_effect=[base, rom]):
            with patch("builtins.print") as print_call:
                self.assertEqual(C.main(["sample", "--dialogue-layout", "us", "--profile", str(profile),
                                         "--json", str(out)]), 0)
        text = print_call.call_args_list[0].args[0]
        self.assertIn("1 same-ID text changes", text)
        self.assertIn("1 ambiguous references", text)
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(report["profile_file"], str(profile))
        self.assertEqual(report["engine"]["routines"][0]["evidence"], "engine.asm")


if __name__ == "__main__":
    unittest.main()
