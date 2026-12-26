"""tools/test_batch.py: waits on the game's log. The game writes its log in bursts (BepInEx, every 2 s), so the line a second
wait is for can arrive together with the first one's. Offline: a file for the log, no game."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import test_batch  # noqa: E402


class LogWaits(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = os.path.join(folder.name, "LogOutput.log")
        self.write("old: act ends\n")
        patch = mock.patch.object(test_batch, "RUN_LOG", self.log)
        patch.start()
        self.addCleanup(patch.stop)
        test_batch._after_match[0] = None

    def write(self, text):
        with open(self.log, "a", encoding="utf-8", newline="") as f:
            f.write(text)

    def wait(self, step, written=""):
        """the step's verdict; `written` reaches the log while it waits"""
        def pause(_):
            nonlocal written
            self.write(written)
            written = ""
        with mock.patch.object(test_batch.time, "sleep", pause):
            return test_batch.run_step(None, step, [])[0]

    def test_two_lines_of_one_burst(self):
        self.assertTrue(self.wait("until act starts 1 check log", "act starts\r\nact ends\r\n"))
        self.assertTrue(self.wait("until act ends 0 check log"))

    def test_each_line_counts_once(self):
        self.assertTrue(self.wait("until act ends 1 check log", "act ends\n"))
        self.assertFalse(self.wait("until act ends 0 check log"))

    def test_another_step_between_starts_anew(self):
        self.assertTrue(self.wait("until act starts 1 check log", "act starts\nact ends\n"))
        self.wait("sleep 0")
        self.assertFalse(self.wait("until act ends 0 check log"))


if __name__ == "__main__":
    unittest.main()
