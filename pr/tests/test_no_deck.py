"""~/.prkit/no-deck-installs: a PC that keeps this note never pushes a mod to a Steam Deck.

    .venv/Scripts/python tests/test_no_deck.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

PR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(PR, "tools"))
from prkit import deploy  # noqa: E402

NOTE = "Never from this PC."


class NoDeck(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"USERPROFILE": self.home, "HOME": self.home})
        env.start()
        self.addCleanup(env.stop)

    def note(self, text=NOTE):
        os.makedirs(os.path.join(self.home, ".prkit"), exist_ok=True)
        with open(os.path.join(self.home, ".prkit", "no-deck-installs"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_no_note_allows(self):
        self.assertEqual(deploy.no_deck(), "")

    def test_note_is_the_reason(self):
        self.note()
        self.assertEqual(deploy.no_deck(), NOTE)
        self.note("")
        self.assertTrue(deploy.no_deck())

    def test_install_deck_refuses(self):
        self.note()
        d = deploy.Deployer.__new__(deploy.Deployer)
        d.dry = False
        with self.assertRaises(deploy.DeployError):
            d.install_deck()

    def test_deploy_sh_refuses_before_any_ssh(self):
        bash = next((b for b in deploy.GIT_BASH if os.path.isfile(b)), shutil.which("bash"))
        if not bash:
            self.skipTest("no bash")
        self.note()
        env = {**os.environ, "PATH": self.home + os.pathsep + os.environ["PATH"], "HOME": self.home.replace("\\", "/")}
        for t in ("ssh", "scp"):  # were it to go on, it would only reach these
            with open(os.path.join(self.home, t), "w", newline="\n") as f:
                f.write("#!/bin/sh\necho REACHED\nexit 255\n")
            os.chmod(os.path.join(self.home, t), 0o755)
        for flag in ("--deck", "--full"):
            r = subprocess.run([bash, os.path.join(PR, "tools", "deploy.sh"), "--bnw", flag], capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn(NOTE, r.stdout)
            self.assertNotIn("REACHED", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
