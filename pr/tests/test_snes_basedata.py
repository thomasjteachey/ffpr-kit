"""snes_basedata (ROM-free porter inputs: traced reads, packed regions, recorded code facts, zeroed text)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import snes_basedata as BD  # noqa: E402

PR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))


@BD.fact
def _scan(rom, at):
    return {"found": rom.find(b"\x5c", at), "tail": [rom[at], rom[at + 1]]}


class BaseData(unittest.TestCase):
    def tearDown(self):
        BD.off()
        BD.reset()

    def test_traced_reads_by_function(self):
        BD.reset()
        t = BD.Traced(bytes(range(64)), "v")
        _ = t[3], t[10:12], t.find(b"\x20", 30, 40)
        offs = set().union(*BD.reads()["v"].values())
        self.assertEqual(offs, {3, 10, 11} | set(range(30, 40)))
        self.assertEqual(BD.regions({1, 2, 3, 40}, join=4), [(1, 4), (40, 41)])
        self.assertEqual(BD.cut([(0, 10)], [(3, 5)]), [(0, 3), (5, 10)])

    def test_write_load_and_facts(self):
        data = bytes(range(256)) * 4
        BD.record()
        rec = _scan(BD.Traced(data, "mod"), 5)
        self.assertEqual(BD.reads(), {})                     # a fact's own reads aren't noted
        facts = BD.facts()
        BD.off()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "b.bin")
            BD.write(p, {"mod": (len(data), [(0, 16), (100, 104)], data)}, facts)
            imgs, got = BD.load(p)
            self.assertEqual(len(imgs["mod"]), len(data))
            self.assertEqual(imgs["mod"][:16], data[:16])
            self.assertEqual(imgs["mod"][16:100], bytes(84))
            self.assertEqual(imgs["mod"].label, "mod")
            BD.replay(got)
            self.assertEqual(_scan(imgs["mod"], 5), rec)     # replayed, not scanned (the zeros would differ)
            with self.assertRaises(KeyError):
                _scan(imgs["mod"], 6)                        # not recorded: the file is out of date

    def test_zero_shared_and_rezero(self):
        van = b"AAAA" + b"BBBB" + b"CCCC"
        mod = b"AAAA" + b"XXXX" + b"CCCC"
        recs = {"t:0": ((0, 4), (0, 4)), "t:1": ((4, 8), (4, 8)), "t:2": ((8, 12), (8, 12))}
        v, m, kept = BD.zero_shared(van, mod, recs)
        self.assertEqual(bytes(v), bytes(12))                # no vanilla text carried
        self.assertEqual(bytes(m), bytes(4) + b"XXXX" + bytes(4))
        seed = bytes(m[:4]) + b"BBBB" + bytes(m[8:])         # a seed writes vanilla's string back
        self.assertEqual(BD.rezero(seed, recs, kept), bytes(12))

    def test_zero_shared_leaves_none_of_vanillas_words_behind(self):
        van = b"ABCDEFG\0" + b"HIJKLMN\0" + b"OPQRSTU\0"
        # a shorter line over a longer one; another line of the mod's put in what the first left; a line barely changed
        mod = b"xy\0DEFG\0" + b"zw\0kk\0N\0" + b"OPQrSTU\0"
        recs = {"t:0": ((0, 8), (0, 8)), "t:1": ((8, 16), (8, 16)), "t:2": ((16, 24), (16, 24)),
                "t:3": ((0, 3), (11, 14))}
        _v, m, kept = BD.zero_shared(van, mod, recs, same=lambda k, a, b: k == "t:2")
        self.assertEqual(bytes(m), b"xy" + bytes(6) + b"zw\0kk" + bytes(3) + bytes(8))
        self.assertEqual(set(kept), set(recs))
        norm = lambda k, b: b.rstrip(b" ").decode()          # noqa: E731  (what a port compares)
        v, m, kept = BD.zero_shared(b"AB  ", b"AB  ", {"t:0": ((0, 4), (0, 4))}, norm)
        self.assertEqual(BD.rezero(b"AB\x20\x20", {"t:0": ((0, 4), (0, 4))}, kept, norm), bytes(4))

    def test_blanked(self):
        van = b"AAAA" + b"BBBB" + bytes(4)
        recs = {"t:0": ((0, 4), (0, 4)), "t:1": ((4, 8), (4, 8)), "t:2": ((8, 12), (8, 12))}
        _, _, kept = BD.zero_shared(van, van, recs)
        # the seed's patch wrote a terminator over t:1's first byte, and over t:2 (empty in vanilla too)
        self.assertEqual(BD.blanked(recs, kept, {4: 0, 8: 0, 1: 0x41}), ["t:1"])
        self.assertEqual(BD.blanked(recs, kept, {}), [])

    def test_no_rom_and_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "sub"))
            for f in ("a.sfc", os.path.join("sub", "b.json")):
                with open(os.path.join(d, f), "w", encoding="ascii") as h:
                    h.write("x")
            got = BD.manifest(d)
            self.assertEqual(sorted(got), ["a.sfc", "sub/b.json"])
            self.assertEqual(len(set(got.values())), 1)
            with BD.NoRom():
                self.assertRaises(PermissionError, open, os.path.join(d, "a.sfc"), "rb")
                self.assertRaises(PermissionError, open, os.path.join(d, "ff5-disasm", "x"), "rb")
                open(os.path.join(d, "sub", "b.json"), encoding="ascii").close()
            open(os.path.join(d, "a.sfc"), "rb").close()


if __name__ == "__main__":
    unittest.main()
