"""The tag in the names of a mod's own generated files (tools/prdata.py: file_tag): the live AI slots and key lists a
port and a seed mod's baseline write follow PRKIT_FILE_TAG, so a mod keeps the names its released folders and seeds use.
Offline: no ROM, no port is run.

    .venv/Scripts/python -m unittest tests.test_file_tag -v
"""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import prdata as P  # noqa: E402
import seed_live  # noqa: E402


class FileTag(unittest.TestCase):
    def test_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PRKIT_FILE_TAG", None)
            self.assertEqual(P.file_tag(), "bnw")
            self.assertTrue(seed_live.ai_files()[0].endswith("/sc_ai_bnw_000.json"))

    def test_a_mod_sets_its_own(self):
        """Read on each use: a mod's tools set it after the kit's modules are imported."""
        with mock.patch.dict(os.environ, {"PRKIT_FILE_TAG": "mod"}):
            self.assertEqual(P.file_tag(), "mod")
            files = seed_live.ai_files()
            self.assertEqual(len(files), seed_live.AI_SLOTS)
            self.assertTrue(files[95].endswith("/sc_ai_mod_095.json"))


if __name__ == "__main__":
    unittest.main()
