"""An image's bytes that note which offsets are read, and by which tool: what a ROM-free generator's shipped data
must hold (a mod's trace tool runs its port with every image it reads wrapped in TracedBytes, then collects LOG).
"""
import collections
import os
import sys

GENERIC = ("traced_bytes.py", "ff6snes.py")          # readers that ask for others: a read is put on the caller past them
_HERE = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
_places = {}          # a code file's path as Python has it -> (its folder, its name)


class TracedBytes(bytes):
    """bytes noting each index and slice read in LOG: {(label, "file.py:function"): {offsets}}. Set `label` after
    making one (which image it is); add the caller's own tools folder to FOLDERS."""
    LOG = collections.defaultdict(set)
    FOLDERS = {_HERE}
    label = ""

    @staticmethod
    def _who():
        f = sys._getframe(2)
        while f is not None:
            path = f.f_code.co_filename
            place = _places.get(path)
            if place is None:
                full = os.path.abspath(path)
                place = _places[path] = (os.path.normcase(os.path.dirname(full)), os.path.basename(full))
            if place[0] in TracedBytes.FOLDERS and place[1] not in GENERIC:
                return f"{place[1]}:{f.f_code.co_name}"
            f = f.f_back
        return "?"

    def __getitem__(self, i):
        noted = TracedBytes.LOG[(self.label, self._who())]
        if isinstance(i, slice):
            noted.update(range(*i.indices(len(self))))
        else:
            noted.add(i if i >= 0 else len(self) + i)
        return bytes.__getitem__(self, i)
