"""snes_asm (asar text patches as byte writes) and snes_patch.load's .asm, base and header handling."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import snes_asm as A  # noqa: E402
import snes_patch as SP  # noqa: E402

PR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))


class Reader(unittest.TestCase):
    def test_data_labels_defines_conditions(self):
        p = A.read("""hirom
!x = 3
!1count = $08F3
org $C0BEC9
db $01, $02, 3, "AB"   ; a comment
dw $1234, label
if !x = 3
  dl $123456
elseif !x == 2
  db $EE
else
  db $EF
endif
label:
LDA #$12
STA $7E0000
lda !1count, y
BNE +
NOP
+ db $AA
""")
        self.assertEqual(p.problems, [])
        self.assertEqual(p.labels["label"], 0xC0BED5)
        w = p.written()
        self.assertEqual(bytes(w[0xBEC9 + i] for i in range(12)), b"\x01\x02\x03AB\x34\x12\xd5\xbe\x56\x34\x12")
        # LDA # (2) + STA long (4) + LDA abs,Y (3) + BNE (2) + NOP (1) = 12 bytes of code, sized not written
        self.assertEqual([s for _, s, _ in p.code], [2, 4, 3, 2, 1])
        self.assertEqual(w[0xBED5 + 12], 0xAA)

    def test_while_and_evaluated_define(self):
        # a generator's patch (a randomizer's palette writes): while closed by endif, the counter set with #=
        p = A.read("""hirom
org $C33320
dw $0100
!n = 3
while !n > 0
    if !n == 2
        db $22
    endif
    dw $BFD3
    !n #= !n-1
endif
while !n > 0
    db $EE
endwhile
db $AA
""")
        self.assertEqual(p.problems, [])
        w = p.written()
        self.assertEqual(bytes(w[0x33320 + i] for i in range(10)), bytes.fromhex("0001d3bf22d3bfd3bfaa"))

    def test_pad_fill_skip_pushpc_base(self):
        p = A.read("""hirom
org $C00000
padbyte $FF
db 1
pad $C00004
fillbyte $00
fill 2
skip 2
pushpc
org $C10000
base $7E2000
here:
db 9
base off
pullpc
dw here
""")
        w = p.written()
        self.assertEqual([w.get(i) for i in range(10)], [1, 0xFF, 0xFF, 0xFF, 0, 0, None, None, 0x00, 0x20])
        self.assertEqual(w[0x10000], 9)

    def test_unknown_size_stops_writes_until_the_next_org(self):
        p = A.read("""hirom
org $C00000
LDA somewhere
db 1
org $C00010
db 2
""")
        self.assertEqual(p.written(), {0x10: 2})
        self.assertTrue(any("can't size" in x for x in p.problems))
        self.assertTrue(any("unknown" in x for x in p.problems))

    def test_lorom(self):
        p = A.read("lorom\norg $018000\ndb 7\n")
        self.assertEqual(p.written(), {0x8000: 7})


class Load(unittest.TestCase):
    def test_asm_on_a_base_and_defines(self):
        with tempfile.TemporaryDirectory() as d:
            base = os.path.join(d, "base.sfc")
            with open(base, "wb") as f:
                f.write(bytes(0x10000))
            seed = os.path.join(d, "seed.asm")
            with open(seed, "w") as f:
                f.write("hirom\norg $C00010\nif !flag == 1\ndb $11\nelse\ndb $22\nendif\n")
            rom = SP.load(seed, b"\xFF" * 0x10000, base=base, defines=SP.defines(["flag=1"]))
            self.assertEqual((rom[0x10], rom[0x11], len(rom)), (0x11, 0, 0x10000))
            self.assertEqual(SP.load(seed, bytes(0x10000))[0x10], 0x22)

    def test_headered_ips_that_grows_the_rom(self):
        # one record at 0x200 + 0x8000 (a headered file's offset 0x8000) running past the base's end
        rec = (0x8200).to_bytes(3, "big") + (0x8000).to_bytes(2, "big") + b"\x07" * 0x8000
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "grow.ips")
            with open(p, "wb") as f:
                f.write(b"PATCH" + rec + b"EOF")
            rom = SP.load(p, bytes(0x8000))
        self.assertEqual((len(rom), rom[0x7FFF], rom[0x8000]), (0x10000, 0, 7))

    def test_defines_arg(self):
        self.assertEqual(SP.defines(["a=1", "!b = 2", "c"]), {"a": "1", "b": "2", "c": "1"})


if __name__ == "__main__":
    unittest.main()
