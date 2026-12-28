"""The SNES against the port, event by event, with no game: every event a ported seed's triggers, timers and items can
start is run on the original game in the emulator (tools/audit/snes_ff5.py, snes_ff4.py) and on the port's own event VM offline
(tools/audit/vmrun: the kit's VM sources with a recording host), from the same flags, and what each did is set side by side.

An event that asks something is played once per way it can go (snes_ff5.Play), both sides given the same: each answer of
each question, each number its random draw can give, and the gil for what it sells where a new game has too little. An
event the SNES run doesn't come to the end of isn't compared, and that fails the audit ("unrecorded", high) until the
baseline names the event with why, and what the game itself showed.

Compared, as what is left afterwards:
  flags      every event and NPC flag the event set or cleared (the VM's "bit" lines against the SNES's RAM)
  map        the SNES map the party is on at the end (the VM's last warp)
  questions  how many answers were asked for
  over       whether the game itself is over there (its credits, a game over)
  fights     how many fights started, and against which formation
  gil        the party's gil, where neither side fought (a fight's spoils differ)
  items      what the bag has more or less of, and the spells learned (a game whose events give them by their own commands)
  songs      the songs started, in order (a game whose recorder tells them)
  rewards    each reward slot the port's run reached (the mod's reward command), as the porter read the seed's table
             (port_report.json), against what the SNES party really received: an independent check of that reading
  lines      a line the event shows that the package has no text for (a game whose lines go by the map; lint has the others)
  left-*     what lasts past the event (left.py): who is in the party, the vehicle it rides and where the others stand,
             the timer that runs, whether the party or a person of the map is hidden, a picture left black or tinted

A timer's event the port leaves to a script of the remaster's own is held to that script: it has to end as the SNES's does.

A difference is a finding: the port's VM would leave the story somewhere the SNES doesn't. A command the VM has no
primitive for is named beside a flag difference (STORY_GAPS); what it leaves undone is a finding of its own (left-*).
lasting.py reads the same states for what the player can walk away with.

SNES records are kept in build/audit/snes/ under the event's bytes (with every event it calls) and its play, so a seed
costs the emulator only for events no earlier seed had, and a rerun costs nothing.
"""
import functools
import importlib
import inspect
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from . import lasting, left
from .events import Events, Play, answered, game_of
from .model import finding

AUDIT = "snes"
MOST = 40                   # ways to play one event: more is said, not left out quietly
ENOUGH = 500                # gil beyond a price, for the play that can pay it
HERE = os.path.dirname(os.path.abspath(__file__))
STORY_GAPS = {"party_change", "job_add", "vehicle", "vehicle_show", "vehicle_hide", "vehicle_if", "char_data",
              "starting_jobs", "galuf_to_krile", "destination"}


def snes_of(seed):
    """The recorder of a port's game (snes_ff5, snes_ff4)."""
    return importlib.import_module(f".snes_{seed if isinstance(seed, str) else game_of(seed)}", __package__)


# --- the jobs --------------------------------------------------------------------------------------------------------

def jobs(seed):
    """{event: (SNES map, x, y, why)}: each event a routed trigger, NPC or item of the seed can start, at the first
    place that starts it."""
    ev = Events(seed)
    out = {}
    for m, d in sorted(seed.pkg["maps"].items(), key=lambda kv: int(kv[0])):
        if int(m) not in seed.owned:
            continue
        for r in d.get("rooms", []):
            for kind, x, y, entry in answered(seed, r):
                for e in ev.entry_events(entry):
                    out.setdefault(e, (int(m), x, y, f"{kind} at ({x},{y}) of {seed.place(int(m))}"))
    return out


def started(seed, todo):
    """{event: (SNES map, x, y, why)}: the events no place starts, beside `todo` (jobs): an item's, on the first map that
    lets it be used, and a timer's, where the event that sets it is played."""
    ev, out = Events(seed), {}
    for content, it in sorted((seed.pkg.get("item_events") or {}).items()):
        at = next((at for _e, at in sorted(todo.items()) if at[0] not in it.get("deny_snes_maps", [])), None)
        for e in ev.entry_events(it["entry"]):
            if at and e not in todo:
                out.setdefault(e, (*at[:3], f"item content {content}"))
    line = sorted({**todo, **out}.items())
    while line:
        e, at = line.pop(0)
        for t in ev.timers(e):
            if t not in todo and t not in out:
                out[t] = (*at[:3], f"the timer of event {e}")
                line.append((t, out[t]))
    return out


def first_plays(ev, e, at=()):
    """The plays of an event before anything it asks is known: one, or one for each number its random draw can give."""
    masks = [ev.arg(c, "mask") for x in ev.within(e) for c in ev.cmds(x) if ev.prim(c) == "random_skip"]
    if masks:
        return [Play(e, draw=n) for n in range(max(masks) + 1)]
    # the flags it is started with (its trigger's conditions), and those with each flag it asks for the other way round
    given = dict(at)
    asked = sorted({ev.arg(c, "bit") for x in ev.within(e) for c in ev.cmds(x) if ev.prim(c) == "skip_if"})
    new = ev.new_game_bits()
    bits = lambda more: tuple(sorted({**given, **more}.items()))                                    # noqa: E731
    return [Play(e, bits=bits({}))] + [Play(e, bits=bits({n: 1 - given.get(n, n in new)})) for n in asked]


def given(seed, places):
    """{event: ((flag, 0 or 1), ...)}: the flags the place that starts an event asks for: the conditions of its case, and one
    of every case before it not met."""
    ev, out = Events(seed), {}
    for m, d in sorted(seed.pkg["maps"].items(), key=lambda kv: int(kv[0])):
        for r in d.get("rooms", []) if int(m) in seed.owned else ():
            for _kind, _x, _y, entry in answered(seed, r):
                before = []
                for conds, e in (ev.entries.get(str(entry)) or {}).get("cases", []):
                    plain = all(isinstance(c, list) and len(c) == 2 and all(isinstance(v, int) for v in c) for c in conds)
                    if plain and e in places and e not in out:
                        want = {n: v for n, v in conds}
                        for other in before:
                            if all(want.get(n) == v for n, v in other):
                                break                   # (never reached)
                            if not any(n in want and want[n] != v for n, v in other):
                                n, v = next((n, v) for n, v in other if n not in want)
                                want[n] = 1 - v
                        else:
                            out[e] = tuple(sorted(want.items()))
                    if plain:
                        before.append(conds)
    return out


def starts_at(seed):
    """({event: where it starts (jobs)}, {event: the flags its trigger asks for (given)})."""
    places = jobs(seed)
    places.update(started(seed, places))
    return places, given(seed, places) if snes_of(seed).TELLS_ITEMS else {}


def plays(seed):
    """The first ways to play each event a trigger starts, by event."""
    ev = Events(seed)
    places, at = starts_at(seed)
    return [p for e in sorted(places) for p in first_plays(ev, e, at.get(e, ()))]


def start_key(play):
    """What a play's start state is kept under: its event, and the flags it is given."""
    return (play.event, play.bits) if play.bits else play.event


def questions(vm):
    """[(the command's place, the answer)] of a VM run."""
    return list(zip((a[1] for a in vm.get("acts") or () if a[0] == "asked"), answers(vm)))


def answers(vm):
    """What a VM run was answered: a line's choices, and an item asked for ("picked": the one asked for, or -1)."""
    return [int(p[1]) if p[0] == "choice" else int(p[1].startswith("-")) for t in vm["trace"] if (p := t.split())[0] in ("choice", "picked")]


def other_plays(play, vm):
    """The plays that part from this one: the other answer to each question it was the first to come to, and the gil to pay
    with where it had too little. (A question that comes again once its other answer was given isn't parted at again: the
    event goes round.)"""
    asked, out = questions(vm), []
    for i in range(len(play.answers), len(asked)):
        if (asked[i][0], 1) not in asked[:i]:
            out.append(play._replace(answers=tuple(a for _at, a in asked[:i]) + (1,)))
    if play.gil is None and (price := next((int(t.split()[-1]) for t in vm["trace"] if t.startswith("end ") and " gil of " in t), 0)
                             or -taken(vm) * (taken(vm) < vm.get("gil", 0))):
        out.append(play._replace(answers=tuple(a for _at, a in asked), gil=price + ENOUGH))
    return out


def taken(vm):
    """What a VM run's gil commands add up to: more than the party had, where its "gil" fell by less."""
    return sum(int(t.split()[1]) for t in vm["trace"] if t.startswith("gil "))


# --- the SNES side ---------------------------------------------------------------------------------------------------

_BASE = _SNES = None


def _start(image, game, *pieces):
    """A worker: the ROM image, and the title played once (its state is kept for every event)."""
    global _BASE, _SNES
    _SNES = snes_of(game)
    with open(image, "rb") as f:
        _BASE = _SNES.Base(f.read(), *pieces)
    _SNES.boot(_BASE)


def _worker(args):
    play, m, x, y = args
    more = {"bits": play.bits} if play.bits else {}
    return _SNES.record(_BASE, play.event, m, x, y, answers=play.answers, gil=play.gil, draw=play.draw, **more)


def record_path(cache, key, version):
    """A record's file: the layout's version is in the name, so a checkout with an older recorder keeps its own files in
    a shared folder, and this one never reads a record that lacks what it compares."""
    return os.path.join(cache, f"{key}.v{version}.json")


def kept(cache, key, plain, snes=None):
    """A record from the cache, or None. plain: the event was played with nothing given, can't end the game and has no
    shop (an older recorder bought something), so what an older recorder came to the end of is what this one would write
    (snes.FINISHED). snes: the game's recorder (FF V's)."""
    snes = snes or snes_of("ff5")
    for version in (snes.VERSION, snes.FINISHED)[:1 + plain]:
        path = record_path(cache, key, version)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
            if version == snes.VERSION or "end" in rec.get("ram", ()) and "stuck" not in rec["trace"]:
                return rec
    return None


def alone(folder):
    """A function only one process runs at a time in the folder its argument `folder` names: the ports of a mod are audited
    side by side, and the second one finds what the first made there."""
    def wrap(fn):
        @functools.wraps(fn)
        def run_alone(*args, **kw):
            at = inspect.signature(fn).bind(*args, **kw).arguments[folder]
            os.makedirs(at, exist_ok=True)
            if os.path.dirname(HERE) not in sys.path:
                sys.path.insert(1, os.path.dirname(HERE))
            import keep
            with keep.Alone(os.path.join(at, f"{fn.__name__}.lock")):
                return fn(*args, **kw)
        return run_alone
    return wrap


@alone("cache")
def snes_records(seed, image, todo, cache, workers=None, say=print):
    """{play: record} for the jobs, from the cache where the event's bytes were played so before. image: the ROM file (the
    mod's, with the seed written in). todo: {play, or an event's number for its plain play: (SNES map, x, y, why)}."""
    os.makedirs(cache, exist_ok=True)
    snes = snes_of(seed)
    ev, over = Events(seed), snes.over(seed)
    with open(image, "rb") as f:
        rom = snes.Rom(seed, f.read())
    plays = {k: k if isinstance(k, Play) else Play(k) for k in todo}
    keys = {k: snes.event_key(seed, p.event, todo[k][0]) + p.tag() for k, p in plays.items()}
    out, need = {}, {}
    for k, p in plays.items():
        plain = not p.tag() and not any(c.pos in over or ev.prim(c) == "shop" for x in ev.within(p.event) for c in ev.cmds(x))
        if (rec := kept(cache, keys[k], plain, snes)) is not None:
            out[k] = rec
        else:
            need.setdefault(keys[k], k)       # (two events with the same bytes on one map: one record)
    if need:
        workers = min(len(need), workers or max(1, min(8, (os.cpu_count() or 4) // 2)))
        say(f"snes: {len(need)} event(s) to record ({len(out)} kept), {workers} at a time")
        with ProcessPoolExecutor(max_workers=workers, initializer=_start, initargs=(image, game_of(seed), *rom.pieces())) as ex:
            for k, rec in zip(need.values(), ex.map(_worker, [(plays[k], *todo[k][:3]) for k in need.values()])):
                e = plays[k].event
                rec["event"], rec["calls"] = e, sorted(ev.calls(e))
                path = record_path(cache, keys[k], snes.VERSION)
                part = f"{path}.{os.getpid()}"
                with open(part, "w", encoding="utf-8", newline="\n") as f:
                    json.dump(rec, f)
                os.replace(part, path)        # (whole or not there: other checkouts read this folder too)
                for other in (x for x in keys if keys[x] == keys[k]):
                    out[other] = dict(rec, event=plays[other].event)
    return out, rom.marker


# --- the port's VM ---------------------------------------------------------------------------------------------------

@alone("work")
def vm_runner(seed, work):
    """The offline VM, built from the kit's sources the seed's port came from -> the command to run it."""
    events = os.path.join(os.path.dirname(os.path.dirname(HERE)), "plugin", "PrKit", "Events")
    out = os.path.join(work, "vmrun")
    dll = os.path.join(out, "bin", "VmRun.dll")
    srcs = [os.path.join(events, f) for f in os.listdir(events) if f.endswith(".cs")] + \
           [os.path.join(HERE, "vmrun", f) for f in os.listdir(os.path.join(HERE, "vmrun"))]
    if not os.path.exists(dll) or any(os.path.getmtime(p) > os.path.getmtime(dll) for p in srcs):
        r = subprocess.run(["dotnet", "build", os.path.join(HERE, "vmrun", "VmRun.csproj"), "-c", "Release", "-nologo",
                            "-v", "q", f"-p:KitEvents={events}", "-o", os.path.join(out, "bin"),
                            f"-p:BaseIntermediateOutputPath={os.path.join(out, 'obj')}{os.sep}"],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("the offline VM didn't build:\n" + r.stdout[-2000:])
    return ["dotnet", dll]


def new_gil(seed):
    """What the party has once a New Game's own event is over: what it starts with and what the event gives."""
    start, ev = seed.pkg.get("start") or {}, Events(seed)
    return (start.get("gil") or 0) + sum((-1 if ev.ops[c.op]["name"].endswith("remove") else 1) * ev.arg(c, "gil")
                                         for x in ev.within(start.get("event") or 0) for c in ev.cmds(x) if ev.prim(c) == "gil")


def vm_records(seed, todo, starts, marker, work):
    """{play: {"trace", "error", "running", "acts", "gil"}}: the port's VM on each play, from the flags the SNES started its
    event with (starts: {start_key: them, in hex}); a play whose event never started is left out. "gil":
    what the party's changed by."""
    js, plays = [], {str(i): p for i, p in enumerate(todo) if starts.get(start_key(p))}
    purse = new_gil(seed)
    for i, p in plays.items():
        b = bytearray.fromhex(starts[start_key(p)])
        if marker is not None:
            b[marker >> 3] &= ~(1 << (marker & 7)) & 0xFF
        js.append({"id": i, "event": p.event, "map": todo[p][0], "bits": b.hex(), "answers": p.answers,
                   "gil": purse if p.gil is None else p.gil, **({} if p.draw is None else {"draw": p.draw})})
    with tempfile.TemporaryDirectory() as tmp:
        jf, of = os.path.join(tmp, "jobs.json"), os.path.join(tmp, "out.json")
        with open(jf, "w") as f:
            json.dump({"over": sorted(snes_of(seed).over(seed)), "jobs": js}, f)
        r = subprocess.run(vm_runner(seed, work) + [os.path.join(seed.port, "event_dialect.json"),
                                                    os.path.join(seed.port, "event_vm.json"), jf, of],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("the offline VM failed:\n" + (r.stdout + r.stderr)[-2000:])
        with open(of, encoding="utf-8") as f:
            return {plays[i]: v for i, v in json.load(f).items()}


def every_play(seed, places, starts, marker, work, at=None):
    """({play: the port's run of it}, [events with more ways than MOST]): each event of `places` ({event: (SNES map, x, y,
    why)}) every way it can go, found as the port's runs come to its questions."""
    ev, runs, many = Events(seed), {}, set()
    wave = {p: places[e] for e in places for p in first_plays(ev, e, (at or {}).get(e, ()))}
    ways = Counter(p.event for p in wave)
    while wave:
        got = vm_records(seed, wave, starts, marker, work)
        runs.update(got)
        wave = {}
        for p in (q for play, vm in got.items() for q in other_plays(play, vm)):
            if p in runs or p in wave:
                continue
            if ways[p.event] == MOST:
                many.add(p.event)
                continue
            ways[p.event] += 1
            wave[p] = places[p.event]
    return runs, sorted(many)


# --- side by side ----------------------------------------------------------------------------------------------------

def _net(lines, kind):
    """{number: +1 or -1}: what `kind` lines ("bit +1F", "item 12 +1") leave changed."""
    out = {}
    for line in lines:
        parts = line.split()
        if parts[0] != kind:
            continue
        sign, n = parts[-1][0], parts[-1][1:]
        if kind == "bit":
            out[int(n, 16)] = 1 if sign == "+" else -1
    return out


def shape(lines, vm, pr_ops=None):
    """A record as what it leaves: {"bits": {n: ±1}, "map": m or None, "fights": k, "items": {...}, ...}.
    foes: each fight's formation (a VM record: its event battle).
    pr_ops: the package's (a VM record): a command the offline VM can't run but the port gives PR commands and flag
    writes (a reward: its key item's flags) counts with those flags, as the game's host applies them."""
    out = {"bits": _net(lines, "bit"), "map": None, "fights": 0, "foes": [], "items": {}, "got": set(), "gaps": [],
           "stuck": False, "over": False, "learn": set(), "songs": []}
    for line in lines:
        p = line.split()
        if p[0] == ("warp" if vm else "map"):
            out["map"] = int(p[1])
        elif p[0] == "battle":
            out["fights"] += 1
            out["foes"].append(int(p[1]) if len(p) > 1 else None)
        elif p[0] == "item" and vm:
            out["items"][int(p[1][1:])] = out["items"].get(int(p[1][1:]), 0) + (1 if p[1][0] == "+" else -1)
        elif p[0] == "item":
            out["items"][int(p[1])] = int(p[2])
            out["got"].add(("item", int(p[1])))
        elif p[0] in ("job", "spell", "ability") and p[1][0] == "+":
            out["got"].add((p[0], int(p[1][1:])))
        elif p[0] == "learn":
            out["learn"].add((int(p[1]), int(p[2])))
        elif p[0] == "song":
            out["songs"].append(int(p[1]))
        elif p[0] == "gil":
            out["gil"] = out.get("gil", 0) + int(p[1])
            if not vm:
                out["got"].add(("gil", int(p[1])))
        elif p[0] == "over":
            out["over"] = True
        elif p[0] == "unsupported" and len(p) > 2:
            row = (pr_ops or {}).get(str(int(p[-1], 16))) if p[-2] == "at" else None
            if row is not None:
                for bit, on in row.get("bits") or []:
                    out["bits"][bit] = 1 if on else -1
                out["learn"].update(map(tuple, row.get("learn") or ()))
            elif p[2].rstrip(":") in STORY_GAPS:
                out["gaps"].append(p[2].rstrip(":"))
        elif p[0] == "pr" and line.endswith(": a scene"):       # (the run writes its flags itself; what it teaches is told by the row)
            row = (pr_ops or {}).get(str(int(p[-3].rstrip(":"), 16)))
            while row:
                out["learn"].update(map(tuple, row.get("learn") or ()))
                row = row.get("else")
        elif p[0] in ("stuck", "no"):
            out["stuck"] = True
    return out


def differences(seed, e, rec, vm, slots):
    """[(rule, severity, text)] for one event."""
    out = []
    ev = Events(seed)
    s, v = shape(rec["trace"], False), shape(vm["trace"], True, seed.pkg.get("pr_ops"))
    # the SNES names a map by the id it loads under (the package's loads_as: a few maps load under another's)
    ids = {int(k): i for k, i in (seed.pkg.get("loads_as") or {}).items()}
    v["map"] = ids.get(v["map"], v["map"])
    rec = dict(rec, map=ids.get(rec.get("map"), rec.get("map")))
    if s["map"] == rec.get("map"):
        s["map"] = None             # the same map, another cell: the event moved the party, it didn't warp
    if vm.get("error") or vm.get("running"):
        out.append(("vm-error", "high", f"the port's VM {'stopped: ' + str(vm['error']) if vm.get('error') else 'never finished'}"))
    if s["over"] != v["over"]:
        f = lambda on: "is over there (the credits, or a game over)" if on else "goes on"           # noqa: E731
        return out + [("over", "high", f"on the SNES the game {f(s['over'])}, in the port it {f(v['over'])}")]
    asks = answers(vm)
    if "asked" in rec and len(rec["asked"]) != len(asks):
        out.append(("questions", "high", f"the SNES asks {len(rec['asked'])} question(s), the port {len(asks)}"))
    only_s = {n: d for n, d in s["bits"].items() if v["bits"].get(n) != d}
    only_v = {n: d for n, d in v["bits"].items() if s["bits"].get(n) != d}
    # a flag the event leaves as it found it is no difference: the VM traces every write, the SNES shows what changed
    # (nor is one only the port has, past the SNES's own)
    start = bytes.fromhex(rec["start_bits"])
    only_v = {n: d for n, d in only_v.items() if n >> 3 < len(start) and bool(start[n >> 3] & (1 << (n & 7))) != (d > 0) or n in s["bits"]}
    if only_s or only_v:
        f = lambda d: ", ".join(f"{'+' if x > 0 else '-'}{n:03X}" for n, x in sorted(d.items())[:10])   # noqa: E731
        why = f" (the VM has no primitive for: {', '.join(sorted(set(v['gaps'])))})" if v["gaps"] else ""
        story = any(n < 512 for n in list(only_s) + list(only_v))
        out.append(("flags", "high" if story else "medium",
                    "flags differ: " + "; ".join(x for x in (only_s and f"only the SNES {f(only_s)}",
                                                             only_v and f"only the port {f(only_v)}") if x) + why))
    if s["map"] != v["map"] and not (s["map"] is None and v["map"] == rec.get("map")):
        f = lambda m: "stays on its map" if m is None else f"ends on map {m}"      # noqa: E731
        out.append(("map", "high", f"the SNES {f(s['map'])}, the port {f(v['map'])}"))
    if s["fights"] != v["fights"]:
        out.append(("fights", "high", f"the SNES fights {s['fights']} time(s), the port {v['fights']}"))
    else:
        packs = seed.pkg.get("packs") or {}
        for f, b in zip(s["foes"], v["foes"]):
            row = packs.get(str(b)) or {}
            mine = [r["formation"] for r in (row, row.get("rare")) if r and "formation" in r]
            if f is not None and b is not None and f not in mine:
                out.append(("fights", "high", f"event battle {b}: the SNES fights formation {f}, the port "
                                              + (" or ".join(map(str, mine)) or "nothing")))
    ours = vm.get("gil", v.get("gil", 0))
    if not s["fights"] and not v["fights"] and s.get("gil", 0) != ours:
        out.append(("gil", "high", f"the SNES party's gil changes by {s.get('gil', 0)}, the port's by {ours}"))
    if snes_of(seed).TELLS_ITEMS:
        # (what is taken of an item the party hasn't got changes nothing on the SNES)
        f = lambda d: ", ".join(f"{n} x{k:+d}" for n, k in sorted(d.items())) or "none"              # noqa: E731
        a, b = ({n: k for n, k in d["items"].items() if k and (k > 0 or n in s["items"])} for d in (s, v))
        if not s["fights"] and a != b:
            out.append(("items", "high", f"the SNES party's items change by {f(a)}, the port's by {f(b)}"))
        if s["learn"] - v["learn"]:
            out.append(("learn", "high", "only on the SNES these are learned: "
                        + ", ".join(f"spell {n} of list {k}" for k, n in sorted(s["learn"] - v["learn"]))))
        if s["songs"] != v["songs"]:
            out.append(("songs", "medium", f"the SNES starts the songs {s['songs']}, the port {v['songs']}"))
    # the reward commands the port's run reached (their places in its record)
    reached = {int(t.split()[-1], 16) for t in vm["trace"] if t.startswith("unsupported") and " at " in t}
    given = [ev.arg(c, "slot") for x in ev.calls(e) for c in ev.cmds(x) if c.op == ev.reward_op and c.pos in reached]
    for n in given:
        slot = slots.get(n)
        if not slot or slot["kind"] in (None, "key") or (slot["kind"] == "gil" and not slot["value"]):
            continue            # a key item is its flags: the flags rule
        # a progressive reward names a chain: the game gives the first of it the party doesn't have
        wants = [(slot["kind"], v) for v in (slot.get("chain") or [slot["value"]])]
        if slot["kind"] == "gil":
            ok = any(k == "gil" and val >= slot["value"] for k, val in s["got"])
        else:
            ok = any(w in s["got"] for w in wants)
        if not ok:
            out.append(("reward", "high", f"reward slot {n}: the port's table reads {slot['kind']} {slot['value']}"
                                          + (f" (chain {slot['chain']})" if slot.get("chain") else "") + ", "
                                          f"the SNES party received {sorted(s['got']) or 'nothing'}"))
    return out


def silent(seed, ev, vm):
    """The lines a play showed that the package has no row for, of a game whose lines go by the map (lint checks the others)."""
    if not any("map_shift" in (spec[2] if len(spec) > 2 else {}) for row in ev.ops.values() for spec in row.get("args", [])):
        return []
    table = seed.pkg.get("dialog") or {}
    said = {int(t.split()[1]) for t in vm["trace"] if t.startswith("line ") and t.split()[1].isdigit()}
    return sorted(d for d in said if str(d) not in table)       # (a row with no text: the ROM's own line is empty)


def skipped(rec, ops):
    """Why a play has no SNES run to compare with, or None. ops: the dialect's commands."""
    if not rec.get("start_bits"):
        return "the SNES run never came to it"
    if "stuck" not in rec["trace"]:
        return None
    at = rec.get("stopped")
    return "the SNES run did not finish" + (
        f": it stood at command {at['op']:02X} ({(ops.get(f'{at['op']:02X}') or {}).get('name', '?')}) at {at['at']:06X}"
        + (f", menu {at['menu']} open" if at["menu"] is not None else "") + f", {rec['frames']} frames in" if at else "")


def acts_of(vm):
    """What lasts of a VM run (vmrun's acts), or None: it didn't finish, or the run kept none."""
    return None if vm.get("error") or vm.get("running") else vm.get("acts")


def port_states(snes, rec, vm, facts):
    """(the state the event started from, the one the port's run leaves), or None without a kept RAM or a finished run."""
    ram, acts = rec.get("ram") or {}, acts_of(vm)
    if "start" not in ram or acts is None:
        return None
    start = snes.state(ram["start"])
    start["map"] = rec["map"]
    if start["people"] is not None:
        start["people"] = {k: v for k, v in start["people"].items() if k in facts.slots(rec["map"])}
    return start, left.play(start, acts, facts)


def left_behind(seed, rec, states, facts):
    """[(rule, severity, text)]: what the event leaves otherwise than flags, maps and rewards (left.py). states: its
    port_states. An SNES run that didn't finish has nothing to compare, nor one the game is over in."""
    if states is None or {"stuck", "over"} & set(rec["trace"]) or "end" not in rec["ram"]:
        return []
    ids = {int(k): i for k, i in (seed.pkg.get("loads_as") or {}).items()}
    a, b = ({**st, "map": ids.get(st["map"], st["map"])} for st in (snes_of(seed).state(rec["ram"]["end"]), states[1]))
    return [(f"left-{kind}", severity, text) for kind, severity, text in left.compare(a, b, facts, rec["frames"])]


def run(seed, image, work=None, workers=None, say=print, cache=None):
    """image: the path of the port's SNES ROM (a randomizer's: its base with this seed written in). cache: where the
    SNES records are kept (default <work>/snes); a record's name is a digest of everything it depends on, so one
    folder can serve every checkout of the mod (a record costs seconds of emulator time, a seed's worth minutes)."""
    work = work or os.path.join(os.path.dirname(os.path.dirname(seed.dir)))
    cache = cache or os.path.join(work, "snes")
    snes = snes_of(seed)
    ev, ops = Events(seed), seed.dl["ops"]
    places, at = starts_at(seed)
    firsts = {p: places[e] for e in sorted(places) for p in first_plays(ev, e, at.get(e, ()))}
    records, marker = snes_records(seed, image, firsts, cache, workers, say)
    vms, many = every_play(seed, places, {start_key(p): rec.get("start_bits") for p, rec in records.items()}, marker, work, at)
    if more := {p: places[p.event] for p in vms if p not in records}:
        records.update(snes_records(seed, image, more, cache, workers, say)[0])
    slots = {s["n"]: s for s in seed.report.get("slots", [])}
    with open(image, "rb") as f:
        facts = snes.Facts(seed, f.read())
    scripts = facts.timer_scripts()
    name = lambda p: snes.event_key(seed, p.event, places[p.event][0]) + p.tag()                    # noqa: E731
    out, states, said = [], {}, set()

    def add(play, rule, severity, text, summary=True, **detail):
        if (play.event, rule, text) in said:
            return                  # (the same from another way to play it)
        said.add((play.event, rule, text))
        m, _x, _y, why = places[play.event]
        detail.update({k: v for k, v in (("answers", play.answers), ("gil", play.gil), ("draw", play.draw), ("bits", play.bits)) if v})
        about = "; ".join(t for t in (why, summary and ev.effects(play.event).summary(), play.words()) if t)
        out.append(finding(AUDIT, rule, f"event:{name(play)}", severity, f"event {play.event} ({about}): {text}", event=play.event,
                           snes_map=m, **detail))
    for e in many:
        add(Play(e), "unrecorded", "high", f"it can go more than {MOST} ways: not all of them are compared")
    for p in sorted(records, key=lambda p: (p.event, p.tag())):
        rec, m = records[p], places[p.event][0]
        if why := skipped(rec, ops):
            add(p, "unrecorded", "high", f"{why}: not compared", summary=False, snes=rec["trace"][:40])
            continue
        vm, rec["map"] = vms[p], m
        if p.event in scripts:
            vm = facts.by_script(scripts[p.event])
        elif (both := port_states(snes, rec, vm, facts)) is not None:
            states[p] = both
        for rule, severity, text in differences(seed, p.event, rec, vm, slots) + left_behind(seed, rec, states.get(p), facts):
            add(p, rule, severity, text, snes=rec["trace"][:40],
                port=[t for t in vm["trace"] if not t.startswith(("sound", "song", "start"))][:40])
    for p, vm in sorted(vms.items(), key=lambda kv: (kv[0].event, kv[0].tag())):
        if lines := silent(seed, ev, vm):
            add(p, "lines", "medium", f"it shows line {', '.join(map(str, lines))}, which the package has no text for", summary=False)
    runs = {}
    for p, vm in vms.items():
        if not p.answers and not p.gil and not p.draw and (acts := acts_of(vm)) is not None:
            runs.setdefault(p.event, acts)
    if snes.TELLS_ITEMS:
        return out              # (lasting.py asks what gives a state back: a game with timers and swapped parties)
    return out + lasting.run(seed, facts, runs, states, key=name)
