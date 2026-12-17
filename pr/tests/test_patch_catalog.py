"""tools/patch_catalog.py (kit): fingerprints match a patch wherever a mod relocates it, never store
the game's own bytes, and the catalogue file stays valid.

  .venv/Scripts/python -m unittest tests.test_patch_catalog -v

Synthetic ROMs only (no SNES ROM needed), plus a check of data/snes_patches.json itself and of how
mod catalogues are read.
"""
import hashlib
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PR, "tools"))
import patch_catalog as C  # noqa: E402

SIZE = 0x30000            # banks C0-C2
HOOK = 0x22340            # C2/2340: the game's code the patch hooks
FREE = 0x2F000            # C2/F000: vanilla free space


def vanilla():
    rom = bytearray(range(256)) * (SIZE // 256)
    rom[FREE:FREE + 0x800] = b"\xFF" * 0x800
    return bytes(rom)


BODY = bytes([0xA9, 0x10, 0x8D, 0x54, 0x3B, 0xBD, 0x00, 0x30, 0xC9, 0x80, 0xB0, 0x03])


def patched(base, body_at, extra=b""):
    """The hook JSLs to the body (with a JSR into its own subroutine) wherever it's placed."""
    rom = bytearray(base)
    target = C.snes(body_at)
    rom[HOOK:HOOK + 4] = bytes([0x22, target & 0xFF, target >> 8 & 0xFF, target >> 16])
    sub = (body_at + len(BODY) + 4) & 0xFFFF
    code = BODY + bytes([0x20, sub & 0xFF, sub >> 8, 0x6B]) + bytes([0x60]) + extra
    rom[body_at:body_at + len(code)] = code
    return bytes(rom), (body_at, body_at + len(code))


class Fingerprints(unittest.TestCase):
    def setUp(self):
        self.base = vanilla()
        self.rom, self.body = patched(self.base, FREE)
        groups = {"demo": {"name": "demo patch", "blocks": [(HOOK, HOOK + 4), self.body]}}
        self.entry = C.entries_from_blocks(self.base, self.rom, groups, "test", "unit")[0]
        self.entry["pr"] = {"status": "unreviewed"}
        self.cat = {"patches": [self.entry]}

    def test_shape(self):
        self.assertEqual(len(self.entry["sites"]), 1)
        self.assertEqual(len(self.entry["bodies"]), 1)
        self.assertEqual(self.entry["sites"][0]["bytes"], "22 ?? ?? ??")   # the JSL target is the mod's
        self.assertIn("20 ?? ??", self.entry["bodies"][0]["bytes"])       # so is its own JSR target
        self.assertEqual(C.check_entry(self.entry), [])

    def test_present_where_harvested(self):
        res, claimed = C.scan(self.rom, self.base, self.cat)
        self.assertEqual(res[0]["state"], "present")
        self.assertEqual(C.unclaimed(self.rom, self.base, claimed), [])

    def test_present_when_relocated(self):
        other, _ = patched(self.base, FREE + 0x400)
        res, _ = C.scan(other, self.base, self.cat)
        self.assertEqual(res[0]["state"], "present")
        self.assertEqual(res[0]["bodies_at"], [C.snes_str(FREE + 0x400)])

    def test_absent_in_vanilla(self):
        res, _ = C.scan(self.base, self.base, self.cat)
        self.assertEqual(res[0]["state"], "absent")

    def test_unclaimed_lists_unknown_code(self):
        other = bytearray(self.rom)
        other[0x21000:0x21006] = b"\xEA" * 6            # C2/1000: something no entry explains
        res, claimed = C.scan(bytes(other), self.base, self.cat)
        spans = C.unclaimed(bytes(other), self.base, claimed)
        self.assertEqual([(s["at"], s["size"], s["region"]) for s in spans], [("C2/1000", 6, "engine")])

    def test_never_stores_vanilla_bytes(self):
        rom = bytearray(self.base)
        rom[HOOK:HOOK + 6] = bytes([0x00, self.base[HOOK + 1], self.base[HOOK + 2], 0x00, 0x00, 0x00])
        groups = {"x": {"name": "x", "blocks": [(HOOK, HOOK + 6)]}}
        e = C.entries_from_blocks(self.base, bytes(rom), groups, "t", "unit")[0]
        self.assertEqual(e["sites"][0]["bytes"], "00 ?? ?? 00 00 00")

    def test_long_pieces_compact(self):
        toks = [f"{i & 0xFF:02X}" for i in range(200)]
        p = C.compact(toks)
        self.assertEqual((p["len"], len(p["head"].split()), len(p["tail"].split())), (200, C.HEAD, C.HEAD))
        data = bytes(range(200))
        self.assertTrue(C.piece_at(b"\x00" * 7 + data, 7, p))
        self.assertEqual(C.piece_find(b"\x01" * 9 + data, p), 9)

    def test_merge_keeps_review(self):
        cat = {"patches": [dict(self.entry, pr={"status": "prkit", "feature": "PrKit.Ff6.X", "evidence": "t"})]}
        added, refreshed = C.merge(cat, [dict(self.entry)])
        self.assertEqual((added, refreshed), (0, 1))
        self.assertEqual(cat["patches"][0]["pr"]["status"], "prkit")


def piece(text, at=None):
    p = {"bytes": text}
    if at:
        p["at"] = at
    return p


class GenericBytes(unittest.TestCase):
    """Pieces made of generic bytes match by chance in any ROM, so they never count (2026-12-09:
    T-Edition 'carried' BNW's random battle songs, title cinematic and custom animations, and
    every ROM WC's Magitek upgrade)."""

    def test_runs_are_not_evidence(self):
        for text in ("00 " * 40,                                   # a fill (the 1 MB zero block)
                     "00 01 02 03 04 05 06 07",                    # a counter table (WC Magitek)
                     " ".join(f"{0x66 + i:02X}" for i in range(40)),  # a tile-index run
                     "B8 E9 BA E9 BC E9 BE E9 C0 E9 C2 E9 C4 E9 C6 E9",  # an interleaved pointer run
                     "8B 0C 00 8C 8B 0C 00 8C 8B 0C 00 8C",        # a short repeated step
                     "FF ?? FF ?? FF 00 FF 00 FF 00 FF 00 FF 00 FF 00",
                     "FE FE FE FE",
                     "0F 1F 1F 2F 2F 3F 3F 4F 4F 5F 5F 6F 6F 7F 7F 6F 6F 5F 5F 4F 4F 3F 3F 2F 2F 1F 1F 0F 0F",  # a ramp
                     "00 01 02 FF 04 FF FF FF"):                    # runs every byte belongs to
            self.assertFalse(C.informative(piece(text)), text)
            self.assertFalse(C.informative(piece(text, "C2/2340")), text)

    def test_code_is_evidence(self):
        for text in ("22 ?? ?? ??", "EA EA 22 ?? ?? ??", "80 CA", "55 ?? 48 80 43 B9 54 3B 48 EA",
                     " ".join(f"{b:02X}" for b in BODY)):
            self.assertTrue(C.informative(piece(text, "C2/2340")), text)

    def test_long_piece_runs_checked_apart(self):
        ramp = [f"{i & 0xFF:02X}" for i in range(0x58, 0x58 + 200)]
        self.assertFalse(C.informative(C.compact(ramp)))
        noise = hashlib.sha256(b"patch").digest() * 7               # no run: code-like bytes
        self.assertTrue(C.informative(C.compact([f"{b:02X}" for b in noise[:200]])))

    def test_body_vanilla_has_is_not_evidence(self):
        base = bytearray(vanilla())
        base[0x11234:0x11234 + len(BODY)] = BODY                   # vanilla's own code
        base = bytes(base)
        code = piece(" ".join(f"{b:02X}" for b in BODY))
        self.assertFalse(C.informative(code, base))
        self.assertTrue(C.informative(code))                       # no vanilla: content alone
        self.assertTrue(C.informative(dict(code, at="C1/1234"), base))   # a site: its address counts

    def test_scan_leaves_generic_pieces_out(self):
        base = vanilla()
        rom, body = patched(base, FREE)
        table = bytes(range(8))                         # occurs in every ROM (and in this vanilla)
        groups = {"demo": {"name": "demo", "blocks": [(HOOK, HOOK + 4), body]}}
        e = C.entries_from_blocks(base, rom, groups, "t", "unit")[0]
        e["bodies"].append(piece("00 01 02 03 04 05 06 07"))
        e["pr"] = {"status": "unreviewed"}
        lone = {"id": "t/counter", "name": "counter", "base": "us", "pr": {"status": "unreviewed"},
                "bodies": [piece("00 01 02 03 04 05 06 07")]}
        cat = {"patches": [e, lone]}
        res = {r["id"]: r for r in C.scan(rom, base, cat)[0]}
        self.assertEqual((res["t/demo"]["state"], res["t/demo"]["hits"], res["t/demo"]["uninformative"]),
                         ("present", "2/2", 1))
        self.assertEqual((res["t/counter"]["state"], res["t/counter"]["hits"]), ("absent", "0/0"))
        self.assertIn(table, base)
        res = {r["id"]: r for r in C.scan(base, base, cat)[0]}
        self.assertEqual(res["t/demo"]["state"], "absent")    # vanilla alone carries neither


class Ips(unittest.TestCase):
    def test_roundtrip(self):
        recs = [(0x10, b"\x01\x02"), (0x20, b"\x07" * 5)]
        raw = b"PATCH" + b"".join(o.to_bytes(3, "big") + len(b).to_bytes(2, "big") + b for o, b in recs[:1])
        raw += (0x20).to_bytes(3, "big") + b"\x00\x00" + (5).to_bytes(2, "big") + b"\x07" + b"EOF"
        with tempfile.NamedTemporaryFile(suffix=".ips", delete=False) as f:
            f.write(raw)
        try:
            self.assertEqual(C.read_ips(f.name), recs)
        finally:
            os.unlink(f.name)
        self.assertEqual(C.apply_ips(b"\x00" * 0x30, recs)[0x10:0x12], b"\x01\x02")


class AsmSize(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(C.asm_size(["  LDA #$10", "  STA $3B54,X", "  JSL Foo", "  BNE .x", "  RTS",
                                     "  db $01,$02", '  db "AB"', "  dw $1234"]), 2 + 3 + 4 + 2 + 1 + 2 + 2 + 2)
        self.assertIsNone(C.asm_size(["  %nop($C2008E)"]))


class CatalogFile(unittest.TestCase):
    def test_catalog_valid(self):
        cat = C.read_file(C.CATALOG)          # shipped with the kit: missing is a failure, not a skip
        errors = [e for p in cat["patches"] for e in C.check_entry(p)]
        self.assertEqual(errors, [])
        ids = [p["id"] for p in cat["patches"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_mod_entries_stay_out(self):
        """Entries of a source whose harvest goes to its own file (KNOWN_CATALOG) never sit in the kit's."""
        own = set(C.KNOWN_CATALOG)
        leaked = [p["id"] for p in C.read_file(C.CATALOG)["patches"] if p["id"].split("/")[0] in own]
        self.assertEqual(leaked, [])


class Catalogues(unittest.TestCase):
    """read_catalog: the kit's file plus each mod's registered one; a missing file is loud."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (C.CATALOG, list(C._added), os.environ.pop(C.CATALOGS_ENV, None))
        C.CATALOG = self.file("kit.json", [self.entry("kit/a")])
        C._added.clear()

    def tearDown(self):
        C.CATALOG, added, env = self.saved
        C._added[:] = added
        if env is not None:
            os.environ[C.CATALOGS_ENV] = env
        else:
            os.environ.pop(C.CATALOGS_ENV, None)     # a test's own setting never reaches the next test
        self.tmp.cleanup()

    def entry(self, pid):
        return {"id": pid, "name": pid, "base": "us", "pr": {"status": "unreviewed"},
                "sites": [{"at": "C2/2340", "bytes": "22 ?? ?? ??"}]}

    def file(self, name, patches):
        path = os.path.join(self.tmp.name, name)
        C.write_catalog({"version": 1, "patches": patches}, path)
        return path

    def test_missing_kit_catalog_is_an_error(self):
        C.CATALOG = os.path.join(self.tmp.name, "gone.json")
        with self.assertRaises(C.CatalogMissing):
            C.read_catalog()

    def test_mod_catalog_added(self):
        mod = self.file("mod.json", [self.entry("mod/b")])
        C.add_catalog(mod)
        cat = C.read_catalog()
        self.assertEqual([p["id"] for p in cat["patches"]], ["kit/a", "mod/b"])
        self.assertEqual(cat["patches"][1]["catalog"], os.path.abspath(mod))

    def test_missing_mod_catalog_is_an_error(self):
        with self.assertRaises(C.CatalogMissing):
            C.add_catalog(os.path.join(self.tmp.name, "gone.json"))
        os.environ[C.CATALOGS_ENV] = os.path.join(self.tmp.name, "gone.json")
        with self.assertRaises(C.CatalogMissing):
            C.read_catalog()

    def test_files_beside_the_kits(self):
        """data/snes_patches_<mod>.json beside the kit's file are read too (a checkout with several mods' sources)."""
        beside = self.file("kit_mod.json", [self.entry("mod/d")])
        self.file("other.json", [self.entry("other/e")])            # not named after the kit's file: not read
        ids = [p["id"] for p in C.read_catalog()["patches"]]
        self.assertEqual(ids, ["kit/a", "mod/d"])
        C.add_catalog(beside)                                       # registered as well: read once
        self.assertEqual([p["id"] for p in C.read_catalog()["patches"]], ids)

    def test_environment(self):
        os.environ[C.CATALOGS_ENV] = self.file("env.json", [self.entry("env/c")])
        self.assertIn("env/c", [p["id"] for p in C.read_catalog()["patches"]])

    def test_same_id_twice_is_an_error(self):
        C.add_catalog(self.file("mod.json", [self.entry("kit/a")]))
        with self.assertRaises(ValueError):
            C.read_catalog()

    def test_writes_go_to_one_file(self):
        mod = self.file("mod.json", [self.entry("mod/b")])
        self.assertEqual(C.main(["--catalog", mod, "set", "mod/b", "--status", "missing", "--evidence", "t"]), 0)
        self.assertEqual(C.read_file(mod)["patches"][0]["pr"]["status"], "missing")
        self.assertEqual([p["id"] for p in C.read_file(C.CATALOG)["patches"]], ["kit/a"])


if __name__ == "__main__":
    unittest.main()
