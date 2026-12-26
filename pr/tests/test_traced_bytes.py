"""traced_bytes.TracedBytes: the offsets read and who read them. Offline.

    .venv/Scripts/python -m unittest tests.test_traced_bytes -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
from traced_bytes import TracedBytes  # noqa: E402


class Traced(unittest.TestCase):
    def test_reads_are_noted_by_offset_and_reader(self):
        TracedBytes.LOG.clear()
        TracedBytes.FOLDERS.add(os.path.normcase(HERE))
        self.addCleanup(TracedBytes.FOLDERS.discard, os.path.normcase(HERE))
        data = TracedBytes(bytes(range(16)))
        data.label = "image"
        self.assertEqual((data[3], data[-1], bytes(data[4:10:2])), (3, 15, bytes((4, 6, 8))))
        me = "test_traced_bytes.py:test_reads_are_noted_by_offset_and_reader"
        self.assertEqual({k: sorted(v) for k, v in TracedBytes.LOG.items()}, {("image", me): [3, 4, 6, 8, 15]})


if __name__ == "__main__":
    unittest.main()
