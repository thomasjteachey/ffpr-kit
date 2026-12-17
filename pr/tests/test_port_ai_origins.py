"""port_ai finds the kit's own battle-origins table when it runs from a host repository whose pr/data lacks it
(the kit pinned as a submodule: P.ROOT is the host's pr/), so a port made there drops the same vanilla AI remnants."""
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


if __name__ == "__main__":
    unittest.main()
