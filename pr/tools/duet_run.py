"""Play one route on the SNES game and on its Pixel Remaster port, and tell where they differ (docs/duet.md).

    python tools/duet_run.py CONFIG tape [--to LEG]          record the SNES side (only what changed since the last time)
    python tools/duet_run.py CONFIG scout [--at LEG] [--then LINE ...]
                                                             from the end of a leg (and these route lines): what each thing within
                                                             reach does
    python tools/duet_run.py CONFIG explore [--at LEG] [--minutes N] [--bit HEX | --map N]
                                                             ... and go on by itself: drafts the lines of the next leg
    python tools/duet_run.py CONFIG play --zip ZIP [--dll DLL] [--machine laptop+LANE] [--from LEG] [--to LEG] [--dry]
                                             [--no-pictures]   (... without screenshots: faster, and on the Deck's test copy too)
                                             [--beside ZIP]    (... with another mod's plugins, as players run it)
                                             [--fresh]         (... through the New Game's opening again)
                                                             play it on the port, on a test machine, and compare
    python tools/duet_run.py CONFIG compare [--log LOG ...]  compare again (the last run, or these logs)
    python tools/duet_run.py CONFIG mechanics --zip ZIP [--dll DLL] [--machine laptop+LANE] [--log LOG ...]
                                                             the rules without the story: gear, hit rates
CONFIG: a mod's duet file (its game, ROM and route), e.g. pr/data/duet/<mod>.json in its repository."""
import argparse
import functools
import importlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
WORKSHOP = os.environ.get("FFPR_WORKSHOP", r"C:\Projects\Gamedev\ffpr\workshop")
os.environ.setdefault("FF6PR_ROOT", os.path.join(WORKSHOP, "pr"))       # where the game's own tables are (prdata reads it as it loads)
import prdata  # noqa: E402
from duet import compare, page, port, scout, tape  # noqa: E402
from duet.route import Route  # noqa: E402

prdata.KIT_FIRST = True         # the room, flag and line tables beside these tools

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
        self.work = os.path.join(workshop, "pr", "build", "duet", self.doc.get("work", self.doc["mod"]))
        self.module = importlib.import_module("duet." + self.doc["game"])
        for more in self.doc.get("tools", ()):                    # (the mod's own modules, for its ids)
            sys.path.insert(0, os.path.join(os.path.dirname(self.path), more))
        self.make = functools.partial(getattr(self.module, GAMES[self.doc["game"]]), self.rom)

    @property
    def route(self):
        return Route.read(self.route_path)

    def record(self, to=None):
        with open(self.rom, "rb") as f:
            rom = f.read()
        return tape.record(self.make, self.route, rom, self.module.DRIVER, self.work, to)

    def ids(self, zip_path=None):
        """The SNES game's numbers as the port has them."""
        return importlib.import_module(f"duet.{self.doc['game']}_ids").Ids(self.rom, self.doc, zip_path)

    def tapes(self, to=None):
        tapes, game = self.record(to)
        if game:
            game.close()
        return tapes

    def play(self, a):
        """The route on the port -> [log]."""
        tapes = self.tapes(a.to)
        ids = self.ids(a.zip)
        route, bad = port.translated(self.route, tapes, ids)
        for b in bad:
            print("  no place: " + b)
        for b in ids.no_floor(tapes) if hasattr(ids, "no_floor") else ():
            print("  no floor: " + b)
        shots = os.path.join(self.work, "port", "shots")
        os.makedirs(shots, exist_ok=True)
        key, first = port.data_key(a.zip), getattr(a, "from")
        first = None if first == route.legs[0].id else first
        begun = first is None and not a.fresh and port.opening(self.work, key)
        doc = port.batch(f"duet-{self.doc['mod']}", route, self.doc["game"], self.doc["mod"], first, a.to or route.legs[-1].id,
                         None if a.no_pictures else shots.replace("\\", "/"), a.turbo, self.doc.get("run"), begun, self.doc.get("without", ()))
        if a.dry:
            print(json.dumps(doc, indent=1))
            return []
        zip_path = port.package(a.zip, a.dll, os.path.join(self.work, "build.zip"), a.beside)
        if begun:
            port.opening(self.work, key, os.path.join(self.work, "saves"))
        logs = port.play(doc, self.work, self.workshop, a.machine, zip_path)
        if first is None and not begun and port.began(self.work, logs):
            port.keep_opening(self.work, key)
        # (a run of some legs joins the runs before it, so the report stays whole: a stop counts as its last run played it)
        path = os.path.join(self.work, "port", "last.json")
        before = []
        if first and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                before = [log for log in json.load(f)["logs"] if os.path.exists(log)]
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"zip": zip_path, "logs": before + logs}, f)
        return logs

    def rules(self):
        return importlib.import_module(f"duet.{self.doc['game']}_mechanics")

    def mechanics(self, a):
        """-> (report, differences)"""
        ids, rules = self.ids(a.zip), self.rules()
        logs = a.log
        if not logs:
            work, key = os.path.join(self.work, "rules"), port.data_key(a.zip)
            begun = not a.fresh and port.opening(self.work, key, os.path.join(work, "saves"))
            doc = port.plain_batch(f"duet-{self.doc['mod']}-rules", rules.requests(ids), self.doc["game"], self.doc["mod"], self.doc.get("run"), begun)
            zip_path = port.package(a.zip, a.dll, os.path.join(self.work, "build.zip"), a.beside)
            logs = port.play(doc, work, self.workshop, a.machine, zip_path)
        lines, bad = rules.compare(ids, logs)
        return "\n".join([*lines, f"{bad} differences"]), bad

    def compare(self, logs=None):
        with open(os.path.join(self.work, "port", "last.json"), encoding="utf-8") as f:
            last = json.load(f)
        seen = {}
        for path in logs or last["logs"]:
            seen.update(port.read(path))
        ids = self.ids(last["zip"])
        rows = compare.run(ids, self.route, self.tapes(), seen, (*self.doc.get("accepted", ()), *getattr(ids, "ACCEPTED", ())))
        said, bad = compare.text(rows)
        said += f"\n{len(rows)} stops on both, {bad} differences"
        with open(os.path.join(self.work, "report.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write(said + "\n")
        page.write(os.path.join(self.work, "report.html"), f"{self.doc['mod']}: SNES beside port", f"{len(rows)} stops on both, {bad} differences", rows,
                   lambda s: os.path.join(tape.folder(self.work, s.leg), f"{s.id}.png"), lambda s: os.path.join(self.work, "port", "shots", f"{s.id}.png"))
        return said, bad

    def unplayed(self, a, logs):
        """The stops a run was to play and didn't come to."""
        seen = {k for path in logs for k in port.read(path)}
        ids = [leg.id for leg in self.route.legs]
        first, last = ids.index(getattr(a, "from") or ids[0]), ids.index(a.to or ids[-1])
        return [s.id for leg in self.route.legs[first:last + 1] for s in leg.stops
                if s.id not in seen and s.skip != "port" and "with" not in s.options]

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
    ap.add_argument("do", choices=("tape", "scout", "explore", "play", "compare", "mechanics"))
    ap.add_argument("--to"), ap.add_argument("--at"), ap.add_argument("--bit"), ap.add_argument("--map", type=int), ap.add_argument("--then", nargs="*"), ap.add_argument("--avoid", nargs="*", default=())
    ap.add_argument("--minutes", type=float, default=10), ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--zip"), ap.add_argument("--dll"), ap.add_argument("--beside", nargs="*", default=()), ap.add_argument("--machine", default="laptop"), ap.add_argument("--from")
    ap.add_argument("--turbo", type=int, default=1), ap.add_argument("--dry", action="store_true"), ap.add_argument("--log", nargs="*")
    ap.add_argument("--fresh", action="store_true"), ap.add_argument("--no-pictures", action="store_true")
    ap.add_argument("--workshop", default=WORKSHOP)
    a = ap.parse_args(argv)
    d = Duet(a.config, a.workshop)
    if a.do == "tape":
        tapes, game = d.record(a.to)
        if game:
            game.close()
        bad = next((t["failed"] for t in tapes.values() if t.get("failed")), None)
        print(f"duet: {sum(len(t['stops']) for t in tapes.values())} stops of {len(tapes)} legs on tape" + (f"; stopped: {bad}" if bad else ""))
        goals = d.doc.get("goals")
        if goals and not bad and not a.to:
            missed = tape.missed(tapes, goals)
            print(f"duet: {len(goals) - len(missed)} of {len(goals)} goals reached" + (": never " + ", ".join(missed) if missed else ""))
        return int(bool(bad))
    if a.do == "mechanics":
        if not a.zip:
            ap.error("mechanics needs --zip")
        said, bad = d.mechanics(a)
        print(said)
        with open(os.path.join(d.work, "rules.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write(said + "\n")
        return int(bool(bad))
    if a.do in ("play", "compare"):
        if a.do == "play":
            if not a.zip:
                ap.error("play needs --zip")
            logs = d.play(a)
            if not logs:
                return 0 if a.dry else 1
            left = d.unplayed(a, logs)
        said, bad = d.compare(a.log if a.do == "compare" else None)
        print(said)
        if a.do == "play" and left:
            print(f"the run stopped: {len(left)} stops not played, from {left[0]} on (what is said of them above is an earlier run's)")
            return 1
        return int(bool(bad))
    state = d.state(a.at)
    if a.then:
        state = scout.after(d.make, state, a.then, shot=os.path.join(d.work, "stopped.png"), keep=os.path.join(d.work, "then"))
        if state is None:
            return 1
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
        way, _ = s.explore(state, start, offered, until, a.minutes * 60, a.avoid)
    finally:
        s.close()
    print("\n".join(["", *way]))
    for (room, target), why in s.failed.items():
        print(f"not tried: {target} of room {room}: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
