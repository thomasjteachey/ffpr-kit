"""What can be done from here, on the SNES game: every door, trigger, person and chest within reach is tried on a copy of the
machine's state, and what came of it told. `explore` goes on by itself from what it finds: the way that got the story furthest
first, so it drafts a route."""
import hashlib
import heapq
import itertools
import os
import pickle
import re
import time
import zlib
from concurrent.futures import ProcessPoolExecutor

from . import tape
from .route import Route

_game = None


def _start(make):
    global _game
    _game = make()
    _game.snes.run(5)


def offers(game, state, everything=False):
    game.snes.restore(state)
    game.frames(2)
    return offered(game, everything)


def offered(game, everything=False):
    """What is on offer in the next second or two: somebody who walks about may stand in the only way at first."""
    out = game.offers(everything)
    for _ in range(4):
        game.frames(30)
        out += [t for t in game.offers(everything) if t not in out]
    return out


def after(make, state, lines, out=print, shot=None, keep=None):
    """The machine's state after these lines of a route, each told; None where one can't be played (shot: where the
    screen it stopped at goes). keep: a folder that holds where each line got to, so that the same way isn't played twice."""
    stops = Route("\n".join(["leg then", *lines])).legs[0].stops
    names = [os.path.join(keep, hashlib.sha1(repr((zlib.crc32(pickle.dumps(state)), made(), [s.line for s in stops[:n + 1]])).encode()).hexdigest()[:20])
             for n in range(len(stops))] if keep else []
    done = next((n + 1 for n in reversed(range(len(names))) if os.path.exists(names[n])), 0)
    for name in names[:done]:
        with open(name, "rb") as f:
            told, state = pickle.load(f)
        out(told)
    if done == len(stops):
        return state
    g = make()
    try:
        g.snes.run(5)
        g.snes.restore(state)
        g.frames(2)
        for n, stop in enumerate(stops[done:], done):
            g.wanted = [stop.parties] if stop.parties else []
            rec = g.play(stop.target, stop.options, stop.answers)
            told = f"  {stop.line}: {tape.tell(rec)}"
            out(told)
            if rec["how"] != "done":
                if shot:
                    g.snes.screenshot(shot, scale=2)
                    out(f"  the screen: {shot}")
                return None
            if keep:
                os.makedirs(keep, exist_ok=True)
                with open(f"{names[n]}.{os.getpid()}", "wb") as f:
                    pickle.dump((told, g.snes.state()), f)
                os.replace(f.name, names[n])
        return g.snes.state()
    finally:
        g.close()


def made():
    """What the player that plays the lines is made of: another one may get elsewhere."""
    here = os.path.dirname(os.path.abspath(__file__))
    return [zlib.crc32(open(os.path.join(here, f), "rb").read()) for f in sorted(os.listdir(here)) if re.fullmatch(r"snes\.py|ff\d\.py", f)]


def loose(game):
    """With several parties on the map somebody hunts them: the battles on the way are chance."""
    return ("loose",) if "switch" in game.offers() else ()


def _try(job):
    state, target, answers = job
    g = _game
    g.snes.restore(state)
    g.frames(2)
    g.wanted = []
    words = target.split()                      # (what is on offer may say from which side)
    try:
        rec = g.play(words[0], (*words[1:], "secs=300", *loose(g)), answers)
    except ValueError:                          # (somebody to talk to, and the party stands on the world by now)
        return target, answers, {"how": "failed", "why": "no longer there", "log": []}, 0, state, None, []
    asked = max((x[1] for x in rec["log"] if x[0] == "choice"), default=0)
    if rec["how"] != "done":
        return target, answers, rec, asked, g.snes.state(), None, []
    return target, answers, rec, asked, g.snes.state(), g.standing(), offered(g)


class Scout:
    def __init__(self, make, workers=4):
        self.pool = ProcessPoolExecutor(workers, initializer=_start, initargs=(make,))

    def close(self):
        self.pool.shutdown(cancel_futures=True)

    def look(self, state, targets):
        """Each target tried from the state, and again with each other answer where it asks. -> [(target, answers, record, the
        state after, where the story stands, what is on offer there)]"""
        out, todo = [], [(state, t, ()) for t in targets]
        while todo:
            more = []
            for target, answers, rec, asked, after, standing, offered in self.pool.map(_try, todo):
                out.append((target, answers, rec, after, standing, offered))
                if asked > 1 and not answers:
                    more += [(state, target, (n,)) for n in range(1, asked)]
            todo = more
        return out

    def explore(self, state, standing, offered, until=None, budget=600, avoid=(), log=print):
        """Best first from `state`: the most story behind it, then the fewest stops. until(standing): it is there.
        -> the lines of the way that got furthest, its state. self.failed: {(room, target): why} of what couldn't be tried."""
        self.failed = {}
        tick, began = itertools.count(), time.time()
        # (a story sets bits and takes them back: each such change on the way is a step of it, once)
        seen, best = {standing.key}, (0, [], state)
        queue = [(0, 0, next(tick), standing, frozenset(), [], state, offered)]
        while queue and time.time() - began < budget:
            _, _, _, at, moved, way, here, targets = heapq.heappop(queue)
            for target, answers, rec, after, then, more in self.look(here, [t for t in targets if t not in avoid]):
                if then is None:
                    self.failed[at.key[0], target] = rec.get("why")
                if then is None or then.key in seen:
                    continue
                seen.add(then.key)
                line = target + (" loose" if "switch" in targets and target[0] in "ace" else "") + (f" answer {' '.join(map(str, answers))}" if answers else "")
                now, story = [*way, line], moved | {(b, b in then.bits) for b in then.bits ^ at.bits if b in then.bits or b not in then.fleeting}
                if len(story) > best[0]:
                    best = (len(story), now, after)
                    log(f"[{time.time() - began:.0f} s] {len(now)} stops, {len(story)} story bits changed: {line}: {tape.tell(rec)}")
                if until and until(then):
                    return now, after
                heapq.heappush(queue, (-len(story), len(now), next(tick), then, story, now, after, more))
        return best[1], best[2]


class Standing:
    """Where the story stands: a key (the same place in the same story is not gone on from twice) and the story's bits. fleeting:
    those a room forgets, whose going is no step of the story."""

    def __init__(self, key, bits, fleeting=()):
        self.key, self.bits, self.fleeting = key, frozenset(bits), frozenset(fleeting)


def run(make, state, limit=None, out=print):
    """Print what each thing on offer does."""
    g = make()
    g.snes.run(5)
    targets = offers(g, state, True)
    s = Scout(make, min(os.cpu_count() // 2, 6))
    try:
        for target, answers, rec, _, _, _ in s.look(state, targets):
            out(f"  {target}{' answer ' + ' '.join(map(str, answers)) if answers else ''}: {tape.tell(rec)}")
    finally:
        s.close()
