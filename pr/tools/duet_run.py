"""Play one route on the SNES game and on its Pixel Remaster port, and tell where they differ (docs/duet.md).

    python tools/duet_run.py CONFIG tape [--to LEG]          record the SNES side (only what changed since the last time)
    python tools/duet_run.py CONFIG scout [--at LEG]         from the end of a leg: what each thing within reach does
    python tools/duet_run.py CONFIG explore [--at LEG] [--minutes N] [--bit HEX | --map N]
                                                             ... and go on by itself: drafts the lines of the next leg
CONFIG: a mod's duet file (its game, ROM and route), e.g. pr/data/duet/<mod>.json in its repository."""
import argparse
import functools
import importlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from duet import scout, tape  # noqa: E402
from duet.route import Route  # noqa: E402

GAMES = {"ff6": "Ff6"}


class Duet:
    """A mod's duet: {"mod", "game": "ff6", "rom": beside the workshop's root, "route": beside the file}."""

    def __init__(self, path, workshop):
        self.path = os.path.abspath(path)
        with open(self.path, encoding="utf-8") as f:
            self.doc = json.load(f)
        self.workshop = workshop
        self.rom = os.path.join(workshop, self.doc["rom"])
        self.route_path = os.path.join(os.path.dirname(self.path), self.doc["route"])
        self.work = os.path.join(workshop, "pr", "build", "duet", self.doc["mod"])
        self.module = importlib.import_module("duet." + self.doc["game"])
        self.make = functools.partial(getattr(self.module, GAMES[self.doc["game"]]), self.rom)

    @property
    def route(self):
        return Route.read(self.route_path)

    def record(self, to=None):
        with open(self.rom, "rb") as f:
            rom = f.read()
        return tape.record(self.make, self.route, rom, self.module.DRIVER, self.work, to)

    def state(self, leg):
        """The machine's state at the end of a leg (None: where a New Game gives the party to the player)."""
        if leg is None:
            path = os.path.join(self.work, "tape", "newgame.state")
            if not os.path.exists(path):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                g = self.make()
                tape.boot(g)
                g.snes.save_state(path)
                g.close()
        else:
            tapes, game = self.record(leg)
            if game:
                game.close()
            if leg not in tapes or tapes[leg].get("failed"):
                raise SystemExit(f"duet: the tape stops before the end of {leg}")
            path = os.path.join(tape.folder(self.work, leg), "end.state")
        with open(path, "rb") as f:
            return f.read()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config")
    ap.add_argument("do", choices=("tape", "scout", "explore"))
    ap.add_argument("--to"), ap.add_argument("--at"), ap.add_argument("--bit"), ap.add_argument("--map", type=int)
    ap.add_argument("--minutes", type=float, default=10), ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--workshop", default=os.environ.get("FFPR_WORKSHOP", r"C:\Projects\Gamedev\ffpr\workshop"))
    a = ap.parse_args(argv)
    d = Duet(a.config, a.workshop)
    if a.do == "tape":
        tapes, game = d.record(a.to)
        if game:
            game.close()
        bad = next((t["failed"] for t in tapes.values() if t.get("failed")), None)
        print(f"duet: {sum(len(t['stops']) for t in tapes.values())} stops of {len(tapes)} legs on tape" + (f"; stopped: {bad}" if bad else ""))
        return int(bool(bad))
    state = d.state(a.at)
    if a.do == "scout":
        scout.run(d.make, state)
        return 0
    g = d.make()
    g.snes.run(5)
    offered = scout.offers(g, state)
    start = g.standing()
    g.close()
    until = None
    if a.bit:
        until = lambda s: int(a.bit, 16) in s.key[2]
    elif a.map is not None:
        until = lambda s: s.key[0] == a.map
    s = scout.Scout(d.make, a.jobs)
    try:
        way, _ = s.explore(state, start, offered, until, a.minutes * 60)
    finally:
        s.close()
    print("\n".join(["", *way]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
