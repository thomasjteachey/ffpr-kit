"""Offline tests for the FF IV blind porter and the shared SNES layer it stands on.

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_port_ff4.py" -v

  * snes_rip: a synthetic description (fixed records, properties with masks, a pointer table,
    text with a terminator and a DTE pair) read from a synthetic ROM, and written back
  * snes_patch: IPS (RLE, truncation, a headered patch) and BPS (all four actions, CRCs)
  * snes_font: StripReader reads names drawn across tiles with a synthetic font
  * snes_pr_map: fit (identity / ratio / table), match, GroupTable (bit masks -> group rows)
  * ff4snes: the variable-length monster record round-trips
  * port_ff4: a ROM made from the vanilla one with known edits (a monster's gil and name, an
    item's name, a battle line) ports those edits and nothing else into PR rows and keys
    (skipped without the vanilla ROM, the disassembly's asset list or the FF IV PR tables)
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
PR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PR, "tools"))
import snes_font as F  # noqa: E402
import snes_pr_map as SM  # noqa: E402
import snes_patch as P  # noqa: E402
import snes_rip as R  # noqa: E402

LETTERS = {0x41 + i: chr(0x41 + i) for i in range(26)}

DOC = {
    "mode": "loROM",
    "charTable": {"base": {"char": {**{f"0x{c:02X}": t for c, t in LETTERS.items()},
                                    "0x00": "\\0", "0xFF": " ", "0x01": "\\n"}}},
    "textEncoding": {"fixedLength": {"charTable": ["base"]}, "nullTerminated": {"charTable": ["base"]}},
    "assembly": {
        "stats": {"range": "0x008000-0x00800B", "arrayLength": 4, "itemLength": 3,
                  "assembly": {"type": "assembly", "assembly": {
                      "hp": {"type": "property", "begin": 0, "length": 2},
                      "level": {"type": "property", "begin": 2, "mask": "0x7F"},
                      "boss": {"type": "property", "begin": 2, "mask": "0x80", "bool": True}}}},
        "gold": {"range": "0x008010-0x008017", "arrayLength": 4, "itemLength": 2,
                 "assembly": {"type": "property", "length": 2, "mask": "0xFFFF", "multiplier": 10}},
        "names": {"range": "0x008020-0x00803F", "arrayLength": 4, "itemLength": 8,
                  "assembly": {"type": "text", "encoding": "fixedLength", "length": 8}},
        "lines": {"range": "0x008100-0x0081FF", "arrayLength": 3,
                  "pointerTable": {"range": "0x008040-0x008045", "offset": "0x008100"},
                  "assembly": {"type": "text", "encoding": "nullTerminated"}},
    },
}


def synthetic_rom():
    rip = R.Rip(DOC)
    data = bytearray(0x10000)
    for i, (hp, lv, boss) in enumerate([(100, 5, False), (2500, 30, True), (0, 1, False), (65535, 99, True)]):
        R.put(data, rip, "stats", i, {"hp": hp, "level": lv, "boss": boss})
        R.put(data, rip, "gold", i, {"g": 10 * (i + 1) * 7})
        R.put_name(data, rip, "names", i, ["GOBLIN", "BOMB", "", "ZEROMUS"][i])
    c = R.Codec(rip.char_table("nullTerminated"), terminator=0)
    off = 0
    for k, text in enumerate(["HELLO", "A\\nB", "BYE"]):
        raw = c.encode(text)
        data[0x100 + off:0x100 + off + len(raw)] = raw
        data[0x40 + 2 * k:0x42 + 2 * k] = off.to_bytes(2, "little")
        off += len(raw)
    return rip, data


class SnesRipTest(unittest.TestCase):
    def test_lorom(self):
        self.assertEqual(R.lorom_file(0x0F8000), 0x78000)
        self.assertEqual(R.lorom_file(0x8F8000), 0x78000)
        self.assertEqual(R.lorom_addr(0x78000), 0x0F8000)

    def test_records_and_props(self):
        rip, data = synthetic_rom()
        img = R.Image(bytes(data), rip)
        stats = img.read("stats")
        self.assertEqual(stats[1], {"hp": 2500, "level": 30, "boss": True})
        self.assertEqual(stats[3]["hp"], 65535)
        self.assertEqual(img.read("gold"), [70, 140, 210, 280])

    def test_text_and_pointers(self):
        rip, data = synthetic_rom()
        img = R.Image(bytes(data), rip)
        self.assertEqual(img.texts("names"), ["GOBLIN", "BOMB", "", "ZEROMUS"])
        self.assertEqual(img.texts("lines"), ["HELLO", "A\\nB", "BYE"])

    def test_dte_pairs_and_params(self):
        c = R.Codec({b"A": "A", b"B": "B", b"\x00": "\\0", b"\x02": "\\song["}, dte={0x80: "AB"})
        self.assertEqual(c.decode(b"\x80A\x02\x0c\x00B"), "ABA\\song[0C]")
        self.assertEqual(c.encode("BA", length=4, pad=0xFF), b"BA\xff\xff")

    def test_write_back(self):
        rip, data = synthetic_rom()
        R.put(data, rip, "stats", 2, {"hp": 777})
        self.assertEqual(R.Image(bytes(data), rip).read("stats")[2]["hp"], 777)
        self.assertEqual(R.Image(bytes(data), rip).read("stats")[2]["level"], 1)


# --- patches --------------------------------------------------------------------------------------

def _bps_varint(v):
    out = bytearray()
    while True:
        x = v & 0x7F
        v >>= 7
        if not v:
            out.append(0x80 | x)
            return bytes(out)
        out.append(x)
        v -= 1


def make_bps(source, target, actions):
    """actions: ("src", n) | ("tgt", bytes) | ("scopy", offset, n) | ("tcopy", offset, n)."""
    import zlib
    d = bytearray(b"BPS1" + _bps_varint(len(source)) + _bps_varint(len(target)) + _bps_varint(0))
    for a in actions:
        if a[0] == "src":
            d += _bps_varint((a[1] - 1) << 2)
        elif a[0] == "tgt":
            d += _bps_varint((len(a[1]) - 1) << 2 | 1) + a[1]
        else:
            rel = a[1]
            d += _bps_varint((a[2] - 1) << 2 | (2 if a[0] == "scopy" else 3))
            d += _bps_varint(abs(rel) << 1 | (rel < 0))
    d += zlib.crc32(source).to_bytes(4, "little") + zlib.crc32(target).to_bytes(4, "little")
    d += zlib.crc32(bytes(d)).to_bytes(4, "little")
    return bytes(d)


class PatchTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="snes_patch_test_")
        self.van = bytes(range(256)) * 128            # 32 KB "ROM"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_ips(self):
        ips = b"PATCH" + (0x10).to_bytes(3, "big") + (3).to_bytes(2, "big") + b"abc"
        ips += (0x20).to_bytes(3, "big") + b"\0\0" + (4).to_bytes(2, "big") + b"Z" + b"EOF"
        got = P.load(self.write("m.ips", ips), self.van)
        self.assertEqual(got[0x10:0x13], b"abc")
        self.assertEqual(got[0x20:0x24], b"ZZZZ")
        self.assertEqual(got[:0x10] + got[0x24:], self.van[:0x10] + self.van[0x24:])
        # made against a headered ROM: offsets 512 on, the last record ends past the plain ROM
        hdr = b"PATCH" + (0x200 + 0x7FFF).to_bytes(3, "big") + (1).to_bytes(2, "big") + b"!" + b"EOF"
        self.assertEqual(P.load(self.write("h.ips", hdr), self.van)[0x7FFF:], b"!")

    def test_bps(self):
        tgt = bytearray(self.van)
        tgt[100:104] = b"WXYZ"
        tgt[200:208] = self.van[0:8]
        tgt[300:306] = b"ababab"
        acts = [("src", 100), ("tgt", b"WXYZ"), ("src", 96), ("scopy", 0, 8), ("src", 92), ("tgt", b"ab"),
                ("tcopy", 300, 4)]
        # sourceRel after the copy is 8; the next action resumes source reads at 306
        acts += [("src", len(self.van) - 306)]
        patch = make_bps(self.van, bytes(tgt), acts)
        self.assertEqual(P.load(self.write("m.bps", patch), self.van), bytes(tgt))
        with self.assertRaises(ValueError):
            P.load(self.write("m2.bps", patch), self.van[:-1] + b"?")
        # a ROM file as it is (copier header dropped)
        self.assertEqual(P.load(self.write("m.sfc", b"\0" * 0x200 + bytes(tgt))), bytes(tgt))


# --- font -----------------------------------------------------------------------------------------

GLYPHS = {   # 3x5 letters
    "A": ["###", "#.#", "###", "#.#", "#.#"], "B": ["##.", "#.#", "##.", "#.#", "##."],
    "C": ["###", "#..", "#..", "#..", "###"], "D": ["##.", "#.#", "#.#", "#.#", "##."],
    "E": ["###", "#..", "##.", "#..", "###"], "L": ["#..", "#..", "#..", "#..", "###"],
    "O": ["###", "#.#", "#.#", "#.#", "###"], "M": ["#.#", "###", "###", "#.#", "#.#"],
}


def draw(text):
    """Columns of a string in the 3x5 font, one blank column between letters."""
    cols = []
    for ch in text:
        g = GLYPHS[ch]
        cols += [[g[y][x] == "#" for y in range(5)] for x in range(3)] + [[False] * 5]
    return cols


def tiles_of(cols):
    cols = cols + [[False] * 5] * (-len(cols) % 8)
    out = []
    for t in range(0, len(cols), 8):
        tile = [[0] * 8 for _ in range(8)]
        for x in range(8):
            for y in range(5):
                if cols[t + x][y]:
                    tile[y + 1][x] = 3
        out.append(tile)
    return out


class FontTest(unittest.TestCase):
    def test_strip_reader_reads_across_tiles(self):
        tiles = [[[0] * 8 for _ in range(8)] for _ in range(0x100)]
        letters = {}
        for k, ch in enumerate(sorted(GLYPHS)):
            tiles[0x41 + k] = tiles_of(draw(ch))[0]
            letters[0x41 + k] = ch
        # a mod's ligature tiles: "CAMEL" drawn as one strip, cut into tiles 0x90..
        strip = tiles_of(draw("CAMEL"))
        for k, t in enumerate(strip):
            tiles[0x90 + k] = t
        r = F.StripReader(tiles, letters, vocab={"camel"})
        self.assertEqual(r.read([0x90 + k for k in range(len(strip))]), "CAMEL")
        got = r.code_letters([[0x90 + k for k in range(len(strip))]])
        self.assertEqual("".join(got[0x90 + k] for k in range(len(strip))), "CAMEL")


# --- mapping --------------------------------------------------------------------------------------

class MapTest(unittest.TestCase):
    def test_fit_kinds(self):
        self.assertEqual(SM.fit([(i, i) for i in range(10)]).kind, "identity")
        f = SM.fit([(i, i // 2) for i in range(2, 40, 2)])
        self.assertEqual((f.kind, f.ratio), ("ratio", 0.5))
        f = SM.fit([(1, 10), (2, 15), (3, 35)] * 4)
        self.assertEqual(f.kind, "table")
        self.assertEqual(f.convert(3), 35)
        self.assertEqual(SM.fit([(i, 7) for i in range(10)]).kind, "none")
        # an unchanged value keeps the PR's own
        self.assertEqual(SM.Fit("ratio", ratio=0.5).convert(100, pr_vanilla=61, snes_vanilla=100), 61)

    def test_match_names_and_fields(self):
        class S:
            def __init__(self, i, name, atk):
                self.id, self.name, self.atk = i, name, atk
        snes = [S(0, "Excalbur", 100), S(1, "Dagger", 10), S(2, "Rat", 1)]
        pr = [{"id": "7", "name": "Rat Tail", "attack": "1"}, {"id": "8", "name": "Excalibur", "attack": "100"},
              {"id": "9", "name": "Dagger", "attack": "10"}]
        got = SM.match(snes, pr, [("atk", "attack", 2)], snes_name=lambda s: s.name, pr_name=lambda r: r["name"])
        self.assertEqual({s.id: int(r["id"]) for s, r, _ in got}, {0: 8, 1: 9, 2: 7})

    def test_group_table(self):
        from prkit.data import Table
        from prkit.magicite import TableEdit
        rows = [(1, 1, 10), (2, 2, 20), (3, 3, 10), (4, 3, 20), (5, 3, 99), (6, 4, 99)]
        base = Table.__new__(Table)
        base.name, base.columns = "condition_group", ["id", "group_id", "condition_id"]
        base.rows = {i: {"id": str(i), "group_id": str(g), "condition_id": str(c)} for i, g, c in rows}
        g = SM.GroupTable(TableEdit(base)).learn([(1, 1), (2, 2), (3, 3), (0, 0), (1, 1), (2, 2)])
        self.assertEqual(g.bits[0], {("10",)})
        self.assertEqual(g.bits[1], {("20",)})
        self.assertEqual(g.group_for(1), 1)
        # bit 1 removed from group 3 keeps what the PR added beyond the bits (99)
        self.assertEqual(g.change(3, 1, 3), g._group({("10",), ("99",)}, add=False) or g.change(3, 1, 3))
        new = g.change(3, 1, 3)
        self.assertEqual(g.groups[new], {("10",), ("99",)})
        self.assertIsNone(g.group_for(4))          # bit 2: nothing learned
        self.assertEqual(g.change(3, 0, 3), 0)

    @staticmethod
    def _table(name, columns, rows):
        from prkit.data import Table
        t = Table.__new__(Table)
        t.name, t.columns = name, columns
        t.rows = {int(r[0]): {c: str(v) for c, v in zip(columns, r)} for r in rows}
        return t

    def test_port_masks_group_ids(self):
        """A mask column holds a group id, never the mask: an equipment row whose SNES mask the mod
        changes takes the group that holds exactly its members (an existing one, else a new one)."""
        from prkit.magicite import TableEdit
        from snes_port import SnesPort
        cg = self._table("condition_group", ["id", "group_id", "condition_id"],
                         [(1, 1, 10), (2, 2, 20), (3, 3, 10), (4, 3, 20)])
        armor = self._table("armor", ["id", "resistance_condition"], [(1, 1), (2, 2), (3, 3), (4, 0), (5, 0)])

        class Rec:
            def __init__(self, i, mask):
                self.id, self.mask, self.name = i, mask, ""

        class Tables:                    # the mod's tables (mm) or the game's (gd)
            def __init__(self, tables):
                self.tables = tables

            def table(self, name):
                return self.tables[name]

        class Stub:                      # what port_masks reads of a SnesPort
            def __init__(self):
                self.mm = Tables({"condition_group": TableEdit(cg), "armor": TableEdit(armor)})
                self.gd = Tables({"condition_group": cg, "armor": armor})
                self.tables = self.mm.tables
                self.report, self.skips = {"fits": {}}, []

            def skip(self, msg):
                self.skips.append(msg)

        s = Stub()
        van = [Rec(1, 1), Rec(2, 2), Rec(3, 3), Rec(4, 0), Rec(5, 0)]
        mod = [Rec(1, 1), Rec(2, 2), Rec(3, 3), Rec(4, 1), Rec(5, 4)]
        mod[0].mask, mod[1].mask = 3, 2                  # row 1: bits 0+1 now; row 2 unchanged
        van.append(Rec(6, 0))                            # a record with no PR row
        mod.append(Rec(6, 1))
        touched = SnesPort.port_masks(s, "armor", "armor", van, mod, lambda r: r.id if r.id <= 5 else None,
                                      [("status", lambda r: r.mask, "resistance_condition", "condition_group")])
        t = s.tables["armor"]
        self.assertEqual(t[1]["resistance_condition"], "3")      # 1 -> 3: group 3 already holds 10 + 20
        self.assertEqual(t[4]["resistance_condition"], "1")      # 0 -> 1: group 1 (10)
        self.assertEqual(t[5]["resistance_condition"], "0")      # bit 2 never seen: skipped, not the mask 4
        self.assertTrue(any("armor 5" in m for m in s.skips))
        self.assertEqual(touched, {1, 4})
        # a mask no group holds makes one: row 2's own group (4) has a member of the PR's own (99) beyond
        # bit 1's 20; gaining bit 0 (10) gives 10 + 20 + 99, which no group holds
        cg.rows[5] = {"id": "5", "group_id": "4", "condition_id": "99"}
        cg.rows[6] = {"id": "6", "group_id": "4", "condition_id": "20"}
        armor.rows[2]["resistance_condition"] = "4"
        s = Stub()
        mod[1].mask = 3
        SnesPort.port_masks(s, "armor", "armor", van, mod, lambda r: r.id if r.id <= 5 else None,
                            [("status", lambda r: r.mask, "resistance_condition", "condition_group")])
        gid = int(s.tables["armor"][2]["resistance_condition"])
        self.assertNotIn(gid, (0, 1, 2, 3, 4))
        self.assertEqual({r["condition_id"] for r in s.tables["condition_group"].rows.values()
                          if r["group_id"] == str(gid)}, {"10", "20", "99"})

    def test_group_change_keeps_members_a_kept_bit_gives(self):
        from prkit.magicite import TableEdit
        cg = self._table("condition_group", ["id", "group_id", "condition_id"],
                         [(1, 1, 10), (2, 2, 10), (3, 2, 20), (4, 3, 10), (5, 3, 20), (6, 3, 30)])
        g = SM.GroupTable(TableEdit(cg))
        g.bits = {0: {("10",), ("20",)}, 1: {("20",)}, 2: {("30",)}}
        # bits 0+1+2 -> 0+2: bit 1's 20 stays, bit 0 still gives it
        self.assertEqual(g.groups[g.change(7, 5, 3)], {("10",), ("20",), ("30",)})

    def test_bit_ids(self):
        """A mask the PR keeps as one id (a weapon's element): each bit's id from vanilla's one-bit
        masks; a mask takes its lowest bit with an id; a bit never seen alone gives None."""
        b = SM.BitIds().learn([(1, 1), (2, 2), (4, 3), (32, 0), (33, 1), (48, 5), (16, 5), (0, 0)])
        self.assertEqual((b.id_for(0), b.id_for(4), b.id_for(33), b.id_for(48), b.id_for(32)), (0, 3, 1, 5, 0))
        self.assertIsNone(b.id_for(8))
        self.assertEqual(b.id_for(8 | 2), 2)
        self.assertEqual(b.agree, 1.0)


# --- FF IV ----------------------------------------------------------------------------------------

class Ff4RecordTest(unittest.TestCase):
    def test_monster_round_trip(self):
        import ff4snes
        rec = bytes(range(9)) + b"\0" + bytes([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
        for parts in (0, 0xFF):
            r = bytearray(rec)
            r[9] = parts
            enc = ff4snes.encode_monster(bytes(r))
            dec = ff4snes.decode_monster(enc + b"\xEE" * 16)
            self.assertEqual(ff4snes.encode_monster(dec), enc)


def _port_inputs():
    try:
        import ff4snes
        from prkit import data
        rom = ff4snes.vanilla_rom_path()
        if not (rom and os.path.exists(rom) and os.path.exists(R.default_rip_path("ff4"))):
            return None
        with open(rom, "rb") as f:
            return f.read(), data.GameData("ff4")
    except Exception:
        return None


@unittest.skipUnless(_port_inputs(), "needs the vanilla FF IV ROM, the disassembly's asset list and FF IV PR tables")
class PortTest(unittest.TestCase):
    """A ROM with known edits ports exactly those edits."""

    @classmethod
    def setUpClass(cls):
        import ff4snes
        import port_ff4
        van, cls.gd = _port_inputs()
        rip = R.Rip.load(R.default_rip_path("ff4"))
        mod = bytearray(van)
        g = ff4snes.Game(van, rip)
        cls.goblin = g.monsters()[0]
        R.put(mod, rip, "monsterGP", 0, {"GP": cls.goblin.gp + 500})
        R.put_name(mod, rip, "monsterName", 0, "Gremlin")
        sym = g.img.symbols("itemNames")[206]
        R.put_name(mod, rip, "itemNames", 206, "Tonic", symbol=sym)
        # battle line 0: its first letter swapped for another (same length, pointers unchanged)
        s, e = g.img.offsets("battleDialog")[0]
        cls.line = g.img.texts("battleDialog")[0]
        i = next(k for k in range(s, e) if 0x42 <= mod[k] <= 0x59)
        mod[i] = 0x5A if mod[i] != 0x5A else 0x42
        cls.out = tempfile.mkdtemp(prefix="port_ff4_test_")
        cls.p = port_ff4.Port(bytes(mod), "SynthTest", vanilla_data=van, gd=cls.gd, out=cls.out, read_font=False)
        cls.report = cls.p.run(write=False)

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_monster_gil(self):
        t = self.p.mm.table("monster")
        pid = self.p.idm.monster(0)
        self.assertEqual(int(t[pid]["gill"]), self.goblin.gp + 500)
        self.assertEqual(t.changed, {pid})

    def test_names(self):
        msg = self.p.mm.text("system_en")
        key = self.gd.table("monster")[self.p.idm.monster(0)]["mes_id_name"]
        self.assertEqual(msg[key], "Gremlin")
        cid = self.p.idm.item_content(206)
        self.assertTrue(msg[self.gd.table("content")[cid]["mes_id_name"]].endswith("Tonic"))

    def test_dialogue(self):
        story = self.p.mm.text("story_mes_en")
        # every line is written (events find them by SNES number); only the edited one is marked
        import port_ff4
        self.assertEqual(self.report["text"]["dialogue"]["changed"], 1)
        self.assertIn("SynthTest_B_000", story)
        tags = port_ff4.speaker_tags(self.gd)
        self.assertNotEqual(story["SynthTest_B_000"], port_ff4.pr_text(self.line, tags))
        self.assertEqual(story["SynthTest_B_001"], port_ff4.pr_text(self.p.van.dialogue()[("battle", 1)], tags))

    def test_nothing_else(self):
        for name in ("weapon", "armor", "item", "ability", "monster_party", "monster_set", "product",
                     "character_status", "learning", "growth_curve", "exp_table"):
            self.assertFalse(self.p.mm.table(name).changed, name)


class UltimaSpellsTest(unittest.TestCase):
    def test_elemental_spells_replace_status_effects_without_changing_learning_ids(self):
        import ff4snes
        import port_ff4
        from prkit import data

        rom = Path(os.environ.get("FF4_ULTIMA_ROM", Path(PR).parent / "build" / "ff4-ultima" / "ultima.sfc"))
        gd = data.GameData("ff4")
        if not rom.is_file() or not gd.extracted or not Path(ff4snes.vanilla_rom_path()).is_file():
            self.skipTest("requires the Ultima ROM and local FF IV data")
        port = port_ff4.Port(rom.read_bytes(), "UltimaTest", gd=gd)
        port.run(write=False, only=("port_spells", "port_learning", "port_names"))
        abilities = port.mm.table("ability")
        content = port.mm.table("content")
        messages = port.mm.text("system_en")
        learning = port.mm.table("learning")
        for ability, content_id, element, name in (
            (42, 352, "1", "Fire4"), (252, 564, "2", "Ice4"), (46, 356, "3", "Lit4")
        ):
            with self.subTest(spell=name):
                row = abilities[ability]
                self.assertEqual((row["attribute_id"], row["battle_function_group_id"], row["battle_renge_id"]),
                                 (element, "10", "4"))
                self.assertEqual((row["use_value"], row["standard_value"], row["invalid_reflection"]), ("40", "48", "1"))
                spell = content[content_id]
                self.assertEqual(spell["type_value"], str(ability))
                self.assertEqual(messages[spell["mes_id_name"]], f"<IC_BMGC>{name}")
                self.assertIn("damage", messages[spell["mes_id_description"]])
                self.assertEqual({learning[rid]["job_id"] for rid in learning.changed
                                  if learning[rid]["content_id"] == str(content_id)},
                                 {"7", "12"})


if __name__ == "__main__":
    unittest.main()
