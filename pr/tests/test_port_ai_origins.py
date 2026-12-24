"""The porters find the kit's own data tables when they run from a host repository whose pr/data lacks them (the kit
pinned as a submodule: prdata.ROOT is the host's pr/; prdata.data_file): a port made there drops the same vanilla AI
remnants and ties the same story flags."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
KIT_TABLE = TOOLS.parent / "data" / "pr_battle_origins_ff6.json"


@unittest.skipUnless(KIT_TABLE.exists(), "the kit's data/pr_battle_origins_ff6.json is not in this checkout")
class TestOriginsTable(unittest.TestCase):
    def origins(self, root):
        env = dict(os.environ, FF6PR_ROOT=root, PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, "-c", "import port_ai; print(port_ai.ORIGINS)"], cwd=str(TOOLS), env=env,
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        return Path(p.stdout.strip().splitlines()[-1]).resolve()

    def test_host_without_the_table_reads_the_kits(self):
        with tempfile.TemporaryDirectory() as host:
            os.makedirs(os.path.join(host, "data"))
            self.assertEqual(self.origins(host), KIT_TABLE.resolve())

    def test_host_with_its_own_table_keeps_it(self):
        with tempfile.TemporaryDirectory() as host:
            os.makedirs(os.path.join(host, "data"))
            own = Path(host, "data", "pr_battle_origins_ff6.json")
            own.write_text("{}", encoding="utf-8")
            self.assertEqual(self.origins(host), own.resolve())

    def test_story_flag_ties_from_the_kit(self):
        with tempfile.TemporaryDirectory() as host:
            env = dict(os.environ, FF6PR_ROOT=host, PYTHONIOENCODING="utf-8")
            p = subprocess.run([sys.executable, "-c", "import event_translate as T; print(len(T.maps()['flags']))"],
                               cwd=str(TOOLS), env=env, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(p.returncode, 0, p.stderr[-800:])
            self.assertGreater(int(p.stdout.strip().splitlines()[-1]), 400)


if __name__ == "__main__":
    unittest.main()
