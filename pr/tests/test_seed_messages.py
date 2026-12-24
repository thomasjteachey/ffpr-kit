"""tools/seed_live.py's message files: the lines a port adds of its own, and several steps writing one file."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import seed_live as L  # noqa: E402

GAME = {"E0001_00": "The game's line."}


class Messages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def test_only_the_ports_own_lines_are_added(self):
        L.merge_messages(self.dir, "story_mes_en", {"E0001_00": "Reworded.", "PORT_GIFT": "Obtained (KINGAKU) gil!"})
        L.merge_messages(self.dir, "story_cha_en", {"PORT_GIFT": ""})
        with mock.patch.object(L.P, "messages", return_value=dict(GAME)):
            self.assertEqual(L.added_lines(self.dir), {"story_mes_en": {"PORT_GIFT": "Obtained (KINGAKU) gil!"},
                                                       "story_cha_en": {"PORT_GIFT": ""}})

    def test_a_port_with_no_story_text_adds_nothing(self):
        with mock.patch.object(L.P, "messages", return_value=dict(GAME)):
            self.assertEqual(L.added_lines(self.dir), {})

    def test_steps_write_the_same_file(self):
        L.merge_messages(self.dir, "story_mes_en", {"A": "one", "B": "two"})
        L.merge_messages(self.dir, "story_mes_en", {"B": "three", "C": "a\ttab"})
        self.assertEqual(L.read_messages(L.message_file(self.dir, "story_mes_en")), {"A": "one", "B": "three", "C": "a\ttab"})


if __name__ == "__main__":
    unittest.main()
