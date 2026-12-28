"""Offline tests for how an FF IV ROM's tables are found: the interpreter that runs the ROM's own loaders
(tools/snes_cpu.py) and the reader built on it (tools/ff4_layout.py).

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_ff4_layout.py" -v

  * snes_cpu: small routines (widths, indexed and indirect loads, calls, the stack, the multiply registers), and a
    routine that never ends is an error, not a hang
  * ff4_layout: vanilla's rooms, and the same rooms in a ROM whose loader was hooked to read a table moved into an added
    bank for one world only; vanilla's tables where the asset list has them, and the same data read from a ROM whose code
    reads moved tables; a table whose load is gone is an error when it is read (all skipped without the vanilla ROM)
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PR, "tools"))
import ff4_layout as FL  # noqa: E402
import ff4snes as F4  # noqa: E402
import snes_cpu as C  # noqa: E402
import snes_disasm as D  # noqa: E402


def vanilla():
    path = F4.vanilla_rom_path()
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return f.read()


def lorom(addr):
    return ((addr >> 16) & 0x7F) * 0x8000 + (addr & 0x7FFF)


def rom_with(*parts, size=0x10000):
    """A LoROM image with bytes at SNES addresses."""
    data = bytearray(size)
    for addr, code in parts:
        data[lorom(addr):lorom(addr) + len(code)] = code
    return data


class CpuTest(unittest.TestCase):
    def cpu(self, code, *parts):
        return C.Cpu(D.Rom(bytes(rom_with((0x008000, bytes.fromhex(code)), *parts)), "lorom"))

    def test_widths_and_indexed_loads(self):
        # REP #$20; LDA $018000,X; STA $10; SEP #$20; LDA #$7F; STA $12; RTS
        c = self.cpu("C220 BF008001 8510 E220 A97F 8512 60", (0x018000, bytes([1, 2, 3, 4])))
        c.x = 2
        c.run(0x008000)
        self.assertEqual((c.ram_word(0x10), c.ram[0x12], c.a), (0x0403, 0x7F, 0x047F))
        self.assertEqual([a for _, a in c.reads], [0x018002, 0x018003])

    def test_indirect_calls_and_stack(self):
        # LDA #$00 STA $20; LDA #$90 STA $21; LDA #$01 STA $22; LDY #$0003; JSR $8020; PHA; LDA #$00; PLA; RTL
        c = self.cpu("A9008520 A9908521 A9018522 A00300 202080 48 A900 68 6B" + "00" * 9 + "B720 1A 60",
                     (0x019003, b"\x41"))
        c.run(0x008000)
        self.assertEqual((c.a & 0xFF, c.s), (0x42, 0x1FFF))

    def test_arithmetic_flags(self):
        # SEC; LDA #$10; SBC #$20 (borrow); ROL $10 (carry clear in); CLC; LDA #$F0; ADC #$20 (carry); ROL $11; RTS
        c = self.cpu("38 A910 E920 2610 18 A9F0 6920 2611 60")
        c.run(0x008000)
        self.assertEqual((c.ram[0x10], c.ram[0x11], c.a & 0xFF), (0, 1, 0x10))

    def test_multiply_registers(self):
        # LDA #$0C STA $4202; LDA #$15 STA $4203; REP #$20; LDA $4216; RTS
        c = self.cpu("A90C 8D0242 A915 8D0342 C220 AD1642 60")
        c.run(0x008000)
        self.assertEqual(c.a, 0x0C * 0x15)

    def test_a_routine_that_never_ends_is_an_error(self):
        with self.assertRaises(C.Stuck):
            self.cpu("80FE").run(0x008000, limit=100)


@unittest.skipUnless(vanilla(), "needs the vanilla FF IV ROM")
class MapLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.van = vanilla()

    def test_vanilla(self):
        ml = FL.MapLayouts(self.van)
        # each world's first layout starts its own block of the asset list (mapLayouts1, mapLayouts2)
        self.assertEqual(ml.span(0)[0], lorom(0x178300))
        self.assertEqual(ml.span(0, under=1)[0], lorom(0x18F12E))
        self.assertEqual(ml.span(5, msb=1), ml.span(5, under=1))
        for index in range(0, 256, 17):
            self.assertEqual({len(r) for r in ml.cells(index)}, {32})

    def test_every_room_is_whole(self):
        import ff4_maps
        maps = ff4_maps.Maps(self.van)
        for m in range(ff4_maps.MAPS):
            maps.map(m)
        self.assertEqual(maps.layouts.short, [])
        self.assertEqual(maps.map(258)[1], maps.layouts.cells(maps.props(258)[1], under=1))

    def moved(self):
        """Vanilla with the layouts of maps 256 up copied two banks into an added bank ($22), read through hooks that
        pick the table by $1701, and vanilla's own copy overwritten."""
        mod = bytearray(self.van) + bytes(0x200000 - len(self.van))
        table = lorom(0x178000)
        mod[lorom(0x228000):lorom(0x228000) + 0x18000] = self.van[table:table + 0x18000]
        for k in range(4):              # LDA $178000+k,X -> JSL $21F0k0: LDA $1701; BEQ; LDA $228000+k,X; RTL / vanilla's
            site, stub = (0x00FC4E, 0x00FC54, 0x00FC62, 0x00FC68)[k], 0x21F000 + 16 * k
            self.assertEqual(self.van[lorom(site)], 0xBF)
            mod[lorom(site):lorom(site) + 4] = b"\x22" + stub.to_bytes(3, "little")
            mod[lorom(stub):lorom(stub) + 15] = (bytes.fromhex("AD0117F005BF") + (0x228000 + k).to_bytes(3, "little") + b"\x6B"
                                                 + b"\xBF" + (0x178000 + k).to_bytes(3, "little") + b"\x6B")
        # the bank the pointer is read with ($06): LDA #$17 -> #$22 for that world
        site = lorom(0x00FC34)
        self.assertEqual(self.van[site:site + 4], bytes.fromhex("643EA917"))
        mod[site:site + 4] = b"\x22" + (0x21F080).to_bytes(3, "little")
        mod[lorom(0x21F080):lorom(0x21F080) + 13] = bytes.fromhex("643E AD0117 F003 A922 6B A917 6B")
        lo = lorom(0x18F12E)
        mod[lo:lo + 0x3000] = b"\x55" * 0x3000
        return bytes(mod)

    def test_a_moved_table_is_followed(self):
        a, b = FL.MapLayouts(self.van), FL.MapLayouts(self.moved())
        self.assertEqual(b.span(3)[0], a.span(3)[0])
        self.assertEqual(b.span(3, under=1)[0], a.span(3, under=1)[0] + (0x22 - 0x17) * 0x8000)
        for index in (0, 3, 40):
            self.assertEqual(a.cells(index, under=1), b.cells(index, under=1))

    def test_a_broken_loader_is_an_error(self):
        mod = bytearray(self.van)
        mod[lorom(0x00FC4C):lorom(0x00FC4C) + 2] = b"\x80\xFE"       # BRA to itself
        with self.assertRaises(FL.LayoutError):
            FL.MapLayouts(bytes(mod)).cells(0)


@unittest.skipUnless(vanilla(), "needs the vanilla FF IV ROM")
class TablesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.van = vanilla()
        cls.game = F4.Game(cls.van)

    def test_vanilla(self):
        lay = self.game.layout
        self.assertEqual((lay.moved, lay.blocked, lay.notes, self.game.doubts()), ({}, {}, [], []))
        self.assertEqual([(r.start, r.stop) for r in (lay.weapons, *(lay.parts[k] for k in ("shield", "helmet", "body", "arms")),
                                                      lay.consumables, lay.bows, lay.arrows)],
                         [(0, 96), (97, 109), (109, 129), (129, 156), (156, 176), (176, 222), (77, 84), (84, 96)])
        self.assertEqual(lay.stat_bonus, [(3, 0), (5, 0), (10, 0), (15, 0), (5, -5), (10, -10), (15, -15), (5, -10)])
        self.assertEqual((lay.level_cap(), len(self.game.chests())), (99, 407))
        items = self.game.items()
        self.assertEqual(items[6].stats, {"strength": 5, "agility": 5})                 # Cat Claw
        self.assertEqual(items[76].stats, {"strength": 10, "agility": 10, "vitality": 10, "intelligence": -10, "spirit": -10})

    def bank(self):
        """Vanilla with an empty bank $20 behind it."""
        return bytearray(self.van) + bytes(0x200000 - len(self.van))

    def test_moved_tables_are_followed(self):
        mod = self.bank()
        # the shops: LDA #lo / LDA #bank of the one load; the old copy is overwritten
        a, b = self.game.rip.span("shopProperties")
        mod[lorom(0x20A000):lorom(0x20A000) + b - a] = mod[a:b]
        mod[a:b] = b"\x01" * (b - a)
        site = FL.SITES["shopProperties"][0]
        mod[lorom(site[0]) + 1:lorom(site[0]) + 3] = b"\x00\xA0"
        mod[lorom(site[1]) + 1] = 0x20
        # the item properties, through a hook in place of one load and a changed operand in the other
        a, b = self.game.rip.span("itemProperties")
        mod[lorom(0x20B000):lorom(0x20B000) + b - a] = mod[a:b]
        mod[a:b] = b"\x01" * (b - a)
        first, second = FL.SITES["itemProperties"]
        mod[lorom(first):lorom(first) + 4] = bytes.fromhex("2200F020")
        mod[lorom(0x20F000):lorom(0x20F000) + 5] = bytes.fromhex("BF00B0206B")
        mod[lorom(second) + 1:lorom(second) + 4] = bytes.fromhex("00B020")
        g = F4.Game(bytes(mod))
        self.assertEqual(set(g.layout.moved), {"shopProperties", "itemProperties"})
        self.assertEqual((g.shops(), [i.price for i in g.items()]), (self.game.shops(), [i.price for i in self.game.items()]))

    def test_an_unproven_table_is_an_error_when_read(self):
        mod = bytearray(self.van)
        for site in FL.SITES["monsterGP"]:
            at = lorom(site[0] if isinstance(site, tuple) else site)
            mod[at:at + 4] = b"\xEA" * 4
        g = F4.Game(bytes(mod))
        self.assertIn("monsterGP", g.layout.blocked)
        self.assertEqual(g.shops(), self.game.shops())
        with self.assertRaises(FL.LayoutError):
            g.monsters()

    def test_garbage_is_doubted(self):
        mod = bytearray(self.van)
        a, b = self.game.rip.span("itemNames")
        mod[a:b] = b"\xFF" * (b - a)
        self.assertTrue(any("nameless" in x for x in F4.Game(bytes(mod)).doubts()))


@unittest.skipUnless(vanilla(), "needs the vanilla FF IV ROM")
class IdMapTest(unittest.TestCase):
    def test_pairs_the_names_mislead_on(self):
        import ff4_idmap as M4
        m = M4.load()
        self.assertEqual((m.item(50), m.item(91)), (("weapon", 32), ("weapon", 85)))    # both "Mute": Mage Masher, Mute Arrow
        # an actor's level table is its PR character's growth group (actors: dark knight, Kain, Rydia, Tellah, paladin)
        self.assertEqual([m.level_tables[a] for a in (1, 2, 3, 4, 11)], [1, 2, 4, 6, 13])


@unittest.skipUnless(vanilla(), "needs the vanilla ROM")
class RulesInTheCodeTest(unittest.TestCase):
    """The ids the ROM's code itself names: what a shop won't take, what has a rule of its own."""

    @classmethod
    def setUpClass(cls):
        cls.lay = F4.Game(vanilla()).layout

    def test_sell_rules(self):
        r = self.lay.sell_rules()
        self.assertEqual(set(r["one_gil"]), {209, 210, 211})
        self.assertEqual(set(r["never"]), {25, 200, *range(238, 256)})

    def test_exceptions(self):
        got = {k: (set(a), set(b)) for k, (a, b) in self.lay.exceptions().items()}
        self.assertEqual(got, {"misses_floating": ({40, 85, 161}, {199}), "saps_undead_only": ({11}, {200}),
                               "fills_one_target": ({17}, set()), "raises_to_full": ({20, 171, 172}, set()),
                               "cures_all": ({18, 134}, {221})})


if __name__ == "__main__":
    unittest.main()
