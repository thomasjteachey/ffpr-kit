"""The seed generator a player's download carries: every tool its entry scripts import comes with it."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import gen_bundle as GB  # noqa: E402


class Tools(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for patch in (mock.patch.object(GB, "HERE", os.path.join(self.tmp.name, "tools")),
                      mock.patch.object(GB, "kitpath", None)):
            patch.start()
            self.addCleanup(patch.stop)
        for name, text in {
            "seed.py": "import port\n",
            "port.py": "def f():\n    from checks.events import Events\n    from checks import rows\n",
            "other.py": "",
            "checks/__init__.py": "",
            "checks/events.py": "import helper\nfrom .names import WORDS\n",
            "checks/rows.py": "", "checks/names.py": "WORDS = ()\n", "checks/walker.py": "import other\n",
            "helper.py": "",
        }.items():
            path = os.path.join(GB.HERE, *name.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)

    def test_a_package_brings_the_modules_asked_for(self):
        out = os.path.join(self.tmp.name, "out")
        GB.copy_tools(out, ["seed"])
        got = sorted(os.path.relpath(os.path.join(r, f), out).replace(os.sep, "/") for r, _, fs in os.walk(out) for f in fs)
        self.assertEqual(got, ["checks/__init__.py", "checks/events.py", "checks/names.py", "checks/rows.py",
                               "helper.py", "port.py", "seed.py"])

    def test_a_skipped_module_stays_out(self):
        self.assertNotIn("checks.events", GB.generator_tools(["seed"], {"checks"}))


if __name__ == "__main__":
    unittest.main()
