"""Offline tests for the pictures of a mod's own party member in FF IV (tools/ff4_party_art.py).

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_ff4_party_art.py" -v

  * the thirteen battle frames stand where the remaster's own do, the fallen one flat, color 0 clear
  * the rows: a portrait for every character in that job, the walking sprite on all of them, nothing twice
  * the files: every frame, portrait and changed form has a name in the asset list; the changed forms are the game's files
"""
import json
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import ff4_party_art as P  # noqa: E402
import snes_disasm as D  # noqa: E402
from ff4_art import PictureError, rgb  # noqa: E402

ART = {"battle": 0x018000, "colors": 0x01A000, "face": 0x019000, "face_colors": 0x01A100, "walks": "mo_n001", "changed_like": "p001"}


def rom():
    """Battle tile n is all color n % 15 + 1, but tile 0's top left pixel is clear; face tile n is all color n % 7 + 1."""
    d = bytearray(b"\xff" * 0x10000)

    def flat(v, bpp):
        rows = [0xFF if v >> k & 1 else 0 for k in range(4)]
        return bytes(rows[:2] * 8) + (bytes(rows[2:] * 8) if bpp == 4 else bytes(rows[2:3] * 8))
    for n in range(64):
        d[0x8000 + 32 * n:0x8000 + 32 * n + 32] = flat(n % 15 + 1, 4)
    for at in (0, 1, 16, 17):
        d[0x8000 + at] &= 0x7F
    for n in range(16):
        d[0x9000 + 24 * n:0x9000 + 24 * n + 24] = flat(n % 7 + 1, 3)
    for k in range(16):
        d[0xA000 + 2 * k:0xA000 + 2 * k + 2] = k.to_bytes(2, "little")
        d[0xA100 + 2 * k:0xA100 + 2 * k + 2] = (k << 5).to_bytes(2, "little")
    return bytes(d)


def at(px, x, y):
    return tuple(px[4 * (32 * y + x):4 * (32 * y + x) + 4])


class Table:
    def __init__(self, rows):
        self.rows = {int(r["id"]): r for r in rows}

    def set(self, i, column, value):
        self.rows[i][column] = str(value)

    def add(self, values, copy_of=None):
        i = max(self.rows) + 1
        self.rows[i] = {**self.rows[copy_of], **{k: str(v) for k, v in values.items()}, "id": str(i)}


def a_port(out=None):
    row = lambda i, c, j, kind, name: {"id": str(i), "character_id": str(c), "job_id": str(j), "asset_type": kind,  # noqa: E731
                                       "asset_name": name, "field_character_asset_id": "16"}
    tables = {"character_asset": Table([row(1, 1, 1, "1", "bc_ff4_p013"), row(2, 1, 1, "2", "fa_ff4_p013"),
                                        row(3, 1, 15, "1", "bc_ff4_n001"), row(4, 2, 15, "1", "bc_ff4_n001")]),
              "field_character_asset": Table([{"id": "16", "asset_name": "mo_v005"}, {"id": "22", "asset_name": "mo_n001"}])}
    return types.SimpleNamespace(mm=types.SimpleNamespace(table=tables.__getitem__), report={}, log=lambda text: None, out=out,
                                 mod=types.SimpleNamespace(img=types.SimpleNamespace(data=rom())))


class FrameTest(unittest.TestCase):
    def test_frames(self):
        frames = P.battle_frames(P.Sheet(D.Rom(rom(), "lorom"), ART["battle"], 4, ART["colors"]))
        self.assertEqual(len(frames), 13)
        stand, fallen = frames["Default_00"], frames["Down_00"]
        self.assertEqual(at(stand, 8, 8), (0, 0, 0, 0))                     # a pixel of color 0
        self.assertEqual(at(stand, 9, 8)[:3], rgb(1))                        # tile 0 in color 1
        self.assertEqual(at(stand, 23, 31)[:3], rgb(6))                      # tile 5, bottom right
        self.assertEqual((at(stand, 7, 20)[3], at(stand, 24, 20)[3], at(stand, 12, 7)[3]), (0, 0, 0))
        self.assertEqual((at(fallen, 4, 16)[3], at(fallen, 27, 31)[3], at(fallen, 12, 15)[3]), (255, 255, 0))

    def test_outside_the_rom(self):
        with self.assertRaises(PictureError):
            P.Sheet(D.Rom(rom(), "lorom"), 0x3A8000, 4, ART["colors"])


class RowTest(unittest.TestCase):
    def test_rows(self):
        p = a_port()
        self.assertEqual(P.port(p, {15: ART}), {"bc_ff4_n001": ART})
        rows = p.mm.table("character_asset").rows
        faces = [r for r in rows.values() if r["asset_name"] == "fa_ff4_n001"]
        self.assertEqual([(r["character_id"], r["asset_type"]) for r in faces], [("1", "2"), ("2", "2")])
        self.assertEqual({r["field_character_asset_id"] for r in rows.values() if r["job_id"] == "15"}, {"22"})
        self.assertEqual(rows[1]["field_character_asset_id"], "16")
        P.port(p, {15: ART})
        self.assertEqual(len(rows), 6)                                      # a second run adds none

    def test_nothing_to_do(self):
        self.assertEqual(P.port(None, {}), {})
        P.write(None, {})

    def test_unknown_names(self):
        for fighters in ({9: ART}, {15: {**ART, "walks": "mo_n999"}}):
            with self.assertRaises(PictureError):
                P.port(a_port(), fighters)


class FileTest(unittest.TestCase):
    def test_files(self):
        with tempfile.TemporaryDirectory() as folder:
            p = a_port(folder)
            P.write(p, P.port(p, {15: ART}))
            art = json.load(open(os.path.join(folder, "art", "art.json"), encoding="utf-8"))
            self.assertEqual({g: len(k) for g, k in art["keys"].items()},
                             {"bc_ff4_n001": 13, "fa_ff4_n001": 4, "bc_ff4_n001_p": 13, "bc_ff4_n001_t": 13, "bc_ff4_n001_m": 13})
            base = "Assets/GameAssets/Serial/Res/Chara/"
            self.assertEqual(art["keys"]["bc_ff4_n001_t"]["Down_00"], base + "Battle/BC_FF4_P001_T/Down_00")
            self.assertEqual(art["keys"]["fa_ff4_n001"]["Pig_00"], base + "Face/FA_FF4_P001/Pig_00")
            for address, sprite in art["sprites"].items():
                self.assertTrue(os.path.exists(os.path.join(folder, "art", sprite["png"])), address)
            own = {a for g in ("bc_ff4_n001", "fa_ff4_n001") for a in art["keys"][g].values()}
            self.assertEqual(set(art["sprites"]) - own, set())              # the game's own files are named, not served


if __name__ == "__main__":
    unittest.main()
