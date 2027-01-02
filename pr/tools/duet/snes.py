"""The SNES half of a duet, whatever the game: a stop of the route played on the emulator, and what came of it.

A game module (ff6.py) subclasses Player and supplies what the game's memory means: is the party free, where it stands, what it
owns, how a cell is walked to, how a battle is fought. Everything here drives that: the party really walks (no cell is ever
written), every scene and battle is played to its end, and the record is what differs between two pictures of the game's memory.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from snes_harness import Snes  # noqa: E402

FPS = 60


class Failed(Exception):
    """A stop that can't be played: why, in the record's words."""


class Player:
    """The game in the emulator. A game module fills in the methods that raise NotImplementedError."""

    def __init__(self, rom_path):
        self.rom_path = rom_path
        self.snes = Snes(rom_path)
        self.cast = {}                          # who of the characters a scene showed: {who: [frames, cells walked, first, last cell]}
        self.crowd = {}                         # the room's people a scene walks about, and "leader": {who: [cells walked, last cell]}
        self.answers, self.log = [], []         # the answers still to give; what happened in the stop under way
        self.watchers = [self.watch]

    # --- what a game supplies ---------------------------------------------------------------------------------------
    def busy(self):
        """None when the party is the player's, else what goes on ("an event", "a battle", ...)."""
        raise NotImplementedError

    def picture(self):
        """The state a record compares, as plain data: {"map", "cell", "flags": set, "items": {id: n}, ...}."""
        raise NotImplementedError

    def tend(self):
        """One frame's input while the game is busy: close a message, answer, fight. -> the buttons to hold."""
        raise NotImplementedError

    def watch(self):
        """Called after each frame: note what starts (a message, a battle, a song) in self.log."""

    def go(self, target, options):
        """Walk to the target and set it off. Raises Failed."""
        raise NotImplementedError

    # --- driving ----------------------------------------------------------------------------------------------------
    def frame(self, *buttons):
        self.snes.press(*buttons)
        self.snes.run(1)
        for w in self.watchers:
            w()

    def frames(self, n, *buttons):
        for _ in range(n):
            self.frame(*buttons)

    def reroll(self, n):
        """Before the n-th try of a stop whose outcome is drawn by lot: whatever makes this game draw something else."""
        self.frames(37 * n)

    def note(self, kind, *what):
        self.log.append((kind, *what))

    def settle(self, seconds=1800, quiet=20):
        """Play on until the party has been the player's for `quiet` frames."""
        calm = 0
        for _ in range(int(seconds * FPS)):
            why = self.busy()
            calm = calm + 1 if why is None else 0
            if calm >= quiet:
                self.snes.release()
                return
            self.frame(*(self.tend() if why else ()))
        raise Failed(f"never over: {self.busy()}")

    def play(self, target, options=(), answers=()):
        """A stop -> its record: {"how": "done" | "failed", "why", "from", "at", "came", "change": {...}, "log": [...]}."""
        self.answers, self.log, self.cast, self.crowd = list(answers), [], {}, {}
        secs = next((float(o[5:]) for o in options if o.startswith("secs=")), 1800)
        began = self.snes.frame
        out = {"how": "done"}
        before = None
        try:
            self.settle(secs)
            before = self.picture()
            if target == "wait":
                idle = next((int(o[5:]) for o in options if o.startswith("idle=")), None)
                for _ in range((idle or 300) * FPS):
                    if self.busy():
                        break
                    self.frame()
                else:
                    if idle is None:
                        raise Failed("nothing begins by itself")
                self.settle(secs)
            elif target != "free":
                for _ in range(8):
                    led = self.go(target, options)
                    # (the battles somebody walked into the party for, before the stop's own began)
                    out["came"] = sum(x[0] == "battle" for x in self.log) - (led == "beaten")
                    self.settle(secs)
                    # (a word to somebody who had just walked on: nothing said, nothing changed. Once more)
                    if led == "answered" or target[0] not in "ep" or any(x[0] != "person" for x in self.log) or differ(before, self.picture()):
                        break
        except Failed as e:
            out.update(how="failed", why=str(e))
        finally:
            self.snes.release()
        after = self.picture()
        before = before or after
        out.update({"from": [before["map"], *before["cell"]], "at": [after["map"], *after["cell"]], "change": differ(before, after),
                    "log": [list(x) for x in self.log],
                    "cast": {str(k): list(v) for k, v in self.cast.items()},
                    "crowd": {"people": [sum(v[0] > 0 for k, v in self.crowd.items() if k != "leader"), sum(v[0] for k, v in self.crowd.items() if k != "leader")],
                              "leader": self.crowd.get("leader", [0])[0]}, "frames": self.snes.frame - began})
        return out

    def close(self):
        self.snes.close()


def differ(a, b):
    """What changed between two pictures: sets as {"+": [...], "-": [...]}, counts as {key: by how much}, numbers as the
    difference, records ({name: {field: value}}) as {name: {field: [was, is]}}."""
    out = {}
    for k in b:
        x, y = a.get(k), b[k]
        if k in ("map", "cell") or x == y:
            continue
        if isinstance(y, (set, frozenset)):
            out[k] = {s: sorted(v) for s, v in (("+", y - x), ("-", x - y)) if v}
        elif isinstance(y, dict) and all(isinstance(v, dict) for v in (*x.values(), *y.values())):
            rows = {}
            for name in sorted({*x, *y}, key=str):
                p, q = x.get(name) or {}, y.get(name) or {}
                fields = {f: [p.get(f), q.get(f)] for f in sorted({*p, *q}) if p.get(f) != q.get(f)}
                if fields:
                    rows[str(name)] = fields
            out[k] = rows
        elif isinstance(y, dict):
            out[k] = {str(i): y.get(i, 0) - x.get(i, 0) for i in sorted({*x, *y}) if x.get(i, 0) != y.get(i, 0)}
        elif isinstance(y, int) and not isinstance(y, bool):
            out[k] = y - x
        else:
            out[k] = [x, y]
    return out
