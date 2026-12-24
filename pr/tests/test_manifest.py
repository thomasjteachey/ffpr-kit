"""prkit/manifest.py: the release manifest in a player zip, and what an installer removes with it.

    .venv/Scripts/python -m unittest tests.test_manifest -v
"""
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from prkit import manifest, mods  # noqa: E402


def mod(root, **extra):
    doc = {"name": "TestMod", "game": "ff6", "version": "1.2.3", "plugin": {"files": [["build/T.dll", "T.dll"]]},
           "magicite": "mods/TestMod"}
    doc.update(extra)
    return mods.Mod("test", doc, root=root)


class Manifest(unittest.TestCase):
    def test_build_lists_files_and_provenance(self):
        with tempfile.TemporaryDirectory() as d:
            m = mod(os.path.join(d, "pr"))
            doc = manifest.build(m, {"b": "2", "a": "1"}, kit="k1", source="s1")
            self.assertEqual((doc["mod"], doc["id"], doc["version"], doc["kit"], doc["source"]),
                             ("TestMod", "test", "1.2.3", "k1", "s1"))
            self.assertEqual(list(doc["files"]), ["a", "b"])
            self.assertEqual(doc["complete"], [])
            self.assertEqual(manifest.manifest_path(m), "BepInEx/plugins/TestMod/release_manifest.json")

    def test_complete_only_for_a_mod_that_asks_and_makes_nothing_on_the_players_machine(self):
        with tempfile.TemporaryDirectory() as d:
            root = os.path.join(d, "pr")
            folder = manifest.magicite_folder(mod(root))
            self.assertTrue(folder.endswith("_Data/StreamingAssets/Magicite/TestMod"))
            self.assertEqual(manifest.complete_folders(mod(root, package_complete=True)), [folder])
            self.assertEqual(manifest.complete_folders(mod(root)), [])
            self.assertEqual(manifest.complete_folders(mod(root, package_complete=True, player_setup="x.py")), [])
            self.assertEqual(manifest.complete_folders(mod(root, package_complete=True, package_magicite=False)), [])

    def test_the_ports_miss_counts_ride_along(self):
        with tempfile.TemporaryDirectory() as d:
            root = os.path.join(d, "pr")
            os.makedirs(os.path.join(root, "mods", "TestMod"))
            with open(os.path.join(root, "mods", "TestMod", "port_misses.json"), "w") as f:
                json.dump({"counts": {"kept": 2}}, f)
            self.assertEqual(manifest.build(mod(root), {}, kit="k", source="s")["misses"], {"kept": 2})

    def test_stamp_keeps_every_entry_and_replaces_an_old_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            m = mod(os.path.join(d, "pr"))
            zp = os.path.join(d, "t.zip")
            with zipfile.ZipFile(zp, "w") as z:
                z.writestr("BepInEx/plugins/TestMod/T.dll", b"dll")
                z.writestr("FINAL FANTASY VI_Data/StreamingAssets/Magicite/TestMod/master/a.csv", b"id\n1\n")
                z.writestr("TestMod-README.txt", b"read me")
                z.writestr("BepInEx/plugins/TestMod/release_manifest.json", b'{"manifest": 1, "files": {"old": "x"}}')
            self.assertEqual(manifest.read(zp)["files"], {"old": "x"})
            doc = manifest.stamp(zp, m, kit="k2", source="s2")
            with zipfile.ZipFile(zp) as z:
                names = z.namelist()
                self.assertEqual(z.read("BepInEx/plugins/TestMod/T.dll"), b"dll")
            self.assertEqual(names.count("BepInEx/plugins/TestMod/release_manifest.json"), 1)
            self.assertEqual(sorted(doc["files"]), ["BepInEx/plugins/TestMod/T.dll",
                                                    "FINAL FANTASY VI_Data/StreamingAssets/Magicite/TestMod/master/a.csv"])
            self.assertEqual(manifest.read(zp), doc)

    def test_a_zip_without_one_reads_none(self):
        with tempfile.TemporaryDirectory() as d:
            zp = os.path.join(d, "t.zip")
            with zipfile.ZipFile(zp, "w") as z:
                z.writestr("BepInEx/plugins/TestMod/T.dll", b"dll")
            self.assertIsNone(manifest.read(zp))


class Stale(unittest.TestCase):
    M = "G_Data/StreamingAssets/Magicite/TestMod"

    def test_what_the_last_install_had_and_this_one_dropped(self):
        doc = {"files": {f"{self.M}/a.json": "1"}, "complete": []}
        prev = [f"{self.M}/a.json", f"{self.M}/sc_ai_bnw_001.json", "BepInEx/config/T.cfg", "BepInEx/plugins/TestMod/old.dll"]
        self.assertEqual(manifest.stale(prev, doc), ["BepInEx/plugins/TestMod/old.dll", f"{self.M}/sc_ai_bnw_001.json"])

    def test_a_complete_folder_loses_everything_the_zip_does_not_hold(self):
        doc = {"files": {f"{self.M}/a.json": "1"}, "complete": [self.M]}
        on_disk = [f"{self.M}/a.json", f"{self.M}/sc_ai_bnw_001.json", f"{self.M}x/other.json"]
        self.assertEqual(manifest.stale(None, doc, on_disk), [f"{self.M}/sc_ai_bnw_001.json"])

    def test_without_complete_a_first_install_removes_nothing(self):
        doc = {"files": {f"{self.M}/a.json": "1"}, "complete": []}
        self.assertEqual(manifest.stale(None, doc, [f"{self.M}/seed_123.json"]), [])


if __name__ == "__main__":
    unittest.main()
