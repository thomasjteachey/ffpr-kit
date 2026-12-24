"""tools/port_diff.py: two ports (folders or player zips) compared cell by cell.

    .venv/Scripts/python -m unittest tests.test_port_diff -v
"""
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import port_diff as D  # noqa: E402

MASTER = "master/Assets/GameAssets/Serial/Data/Master/ability.csv"
TEXT = "message/Assets/GameAssets/Serial/Data/Message/system_en.txt"
MAG = "FINAL FANTASY VI_Data/StreamingAssets/Magicite/TestMod/"


def folder(d, name, files):
    root = os.path.join(d, name)
    for rel, data in files.items():
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
    return root


A = {MASTER: b"id,power,mp\r\n1,10,5\r\n2,20,8\r\n", TEXT: b"K1\tFire\r\nK2\tIce\r\n",
     "x.json": b'{"a": 1, "b": [1, 2]}', "port_report.txt": b"one", "art/p.png": b"\x89PNG1"}
B = {MASTER: b"id,power,mp\r\n1,10,5\r\n2,33,8\r\n3,1,1\r\n", TEXT: b"K1\tFire\r\nK2\tBlizzard\r\nK3\tNew\r\n",
     "x.json": b'{\n "a": 1,\n "b": [1, 3]\n}', "port_report.txt": b"two", "art/p.png": b"\x89PNG22", "new.json": b"{}"}


class Diff(unittest.TestCase):
    def test_cells_rows_text_and_json(self):
        with tempfile.TemporaryDirectory() as d:
            doc = D.compare(D.Source(folder(d, "a", A)), D.Source(folder(d, "b", B)))
        t = doc["files"][MASTER]
        self.assertEqual(t["cells"], [["2", "power", "20", "33"]])
        self.assertEqual((t["rows_added"], t["rows_removed"]), (["3"], []))
        m = doc["files"][TEXT]
        self.assertEqual((m["changed"], m["added"]), ([["K2", "Ice", "Blizzard"]], ["K3"]))
        self.assertEqual(doc["files"]["x.json"]["paths"], [["/b/1", "2", "3"]])
        self.assertEqual(doc["files"]["art/p.png"]["sizes"], [5, 6])
        self.assertEqual(doc["only_b"], ["new.json"])
        self.assertNotIn("port_report.txt", doc["files"])
        self.assertEqual(doc["summary"]["cells"], 1)

    def test_formatting_only_is_the_same(self):
        with tempfile.TemporaryDirectory() as d:
            a = D.Source(folder(d, "a", {"x.json": b'{"a":1}', MASTER: b"id,p\n1,2\n"}))
            b = D.Source(folder(d, "b", {"x.json": b'{\n "a": 1\n}', MASTER: b"id,p\r\n1,2\r\n"}))
            doc = D.compare(a, b)
        self.assertEqual((doc["files"], doc["summary"]["same"]), ({}, 2))

    def test_a_zips_magicite_folder_lines_up_with_a_port_folder(self):
        with tempfile.TemporaryDirectory() as d:
            zp = os.path.join(d, "r.zip")
            with zipfile.ZipFile(zp, "w") as z:
                for rel, data in A.items():
                    z.writestr(MAG + rel, data)
                z.writestr("BepInEx/plugins/TestMod/T.dll", b"dll")
            doc = D.compare(D.Source(zp), D.Source(folder(d, "b", B)))
            self.assertEqual(doc["files"][MASTER]["cells"], [["2", "power", "20", "33"]])
            self.assertEqual(doc["only_a"], [])          # the DLL beside the Magicite folder: only zip against zip
            self.assertEqual(D.main([zp, folder(d, "c", A), "--exit-code"]), 0)
            self.assertEqual(D.main([zp, os.path.join(d, "b"), "--exit-code", "--only", "ability.csv"]), 1)


if __name__ == "__main__":
    unittest.main()
