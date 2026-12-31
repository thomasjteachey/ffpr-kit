"""The story run: one game of a port from New Game to its end, stop by stop, in an order a player can follow
(docs/port-audit.md, "The story run").

Every other test starts each case from a state of its own; this one looks for what earlier scenes left behind. So nothing
is ever put back: the party, the items, the flags, the vehicles and the story carry over, and the only save it loads is
one it made itself. What it skips is the walking: at each stop the party is put on a cell beside the target, then takes the
last step or the talk for real (`snesev play`, plugin/PrKit/Events/SnesEventStory.cs). Each record says whether the game's
own route search knows a way from where the last scene left the party ("way 12", "way none": worth a look).

A route is a text file, one line per stop:

    # a comment
    seed 12345                      what the game's seed is made from
    leg shrine The Wind Shrine      a leg: an id, a title. Each leg ends with a picture and a save of its own
    c26,13 -> 203                   a target of `snesev play` (its options may follow), then what must come of it
    e4 answer 0 1 -> fight, key Bracelet
    e4 follow -> 1, riding 6        approach a roaming NPC again if it walks away before the action
    do press menu                   a step of the batch language (tools/test_batch.py), as it stands
    def shard                       the lines up to the next leg or def, under a name (before the first leg)
    use shard                       those lines here

After "->", divided by commas: a number, the PR map the party ends on; "x,y" can't be (use "at 203 5,6"); `fight`, a battle
is fought (without it none may be); `party`, who is in it may change; `song N`; `loose`, the way may be none; anything else
is a line the record must hold, by a name the port's own tool knows ("key Bracelet") or as the record has it ("item 224 1").
Use `fight 12=Win 15=Forced` for a scripted battle sequence. Every party and ending must match in order.
A stop with no "->" may do anything but fail, fight or change the party."""
import collections
import json
import os
import re
import shutil
import tempfile
import time

from . import fights, walker

SECONDS = 420           # real seconds a stop may take in all, its battles counted
SLOTS = 20              # the save list's slots, used in turn: a leg's save is there until twenty legs later
DONE = re.compile(r"\[play\] play (done|failed) (\S+) \| (.*?)\s*$")
ERROR = re.compile(r"\[Error|^(?!.*Il2CppInterop\]).*Exception")    # (the loader names methods it leaves alone)
AWAY = re.compile(r"at (\d+) (-?\d+),(-?\d+)$")
FAIL = r"play failed|error: (snesev|play|fights|save|fixture)"
# the run's own ways: events' battles keep their HP, nobody ends one, the party stays on its feet, no random battles
OWN = ["skipmsg on", "snesev play on", "fast on", "keepalive fit", "fights on auto", "fights random off"]


class Stop:
    def __init__(self, leg, n, target, options, answers, wants, line):
        self.leg, self.n, self.target, self.options, self.answers, self.wants, self.line = leg, n, target, options, answers, wants, line

    @property
    def id(self):
        return f"{self.leg}.{self.n}"

    @property
    def fight(self):
        return next((w for w in self.wants or [] if w == "fight" or w.startswith("fight ")), None)


class Leg:
    def __init__(self, leg, title):
        self.id, self.title, self.steps = leg, title, []        # steps: Stop, or a batch step

    @property
    def stops(self):
        return [s for s in self.steps if isinstance(s, Stop)]


class Route:
    """A route file: its settings ({"seed": ...}) and its legs."""

    def __init__(self, text):
        self.settings, self.legs, blocks, block = {}, [], {}, None
        for k, raw in enumerate(text.splitlines(), 1):
            line = re.sub(r"(^|\s)#.*", "", raw).strip()
            if not line:
                continue
            word, _, rest = line.partition(" ")
            if word == "leg":
                leg, _, title = rest.strip().partition(" ")
                if any(x.id == leg for x in self.legs):
                    raise ValueError(f"line {k}: a second leg {leg}")
                self.legs.append(Leg(leg, title.strip()))
                block = None
            elif word == "def":
                block = blocks[rest.strip()] = []
            elif block is not None:
                block.append((k, line))
            elif not self.legs:
                self.settings[word] = rest.strip()
            elif word == "use":
                if rest.strip() not in blocks:
                    raise ValueError(f"line {k}: no block {rest.strip()}")
                for n, x in blocks[rest.strip()]:
                    self._add(x, n)
            else:
                self._add(line, k)

    def _add(self, line, k):
        leg = self.legs[-1]
        leg.steps.append(line[3:].strip() if line.startswith("do ") else self._stop(leg, line, k))

    @staticmethod
    def _stop(leg, line, k):
        head, arrow, tail = line.partition("->")
        words = head.split()
        answers = []
        if "answer" in words:
            at = words.index("answer")
            words, answers = words[:at], [int(x) for x in words[at + 1:]]
        if not re.fullmatch(r"[ca]-?\d+,-?\d+|e\d+(/\d+)*|fly\d+,\d+|ride|land|climb|free", words[0]):
            raise ValueError(f"line {k}: {words[0]}?")
        if "follow" in words[1:] and (not words[0].startswith("e") or any(w.startswith("stand=") for w in words)):
            raise ValueError(f"line {k}: follow needs an entity and no fixed stand")
        bad = [w for w in words[1:] if w != "follow" and not re.match(r"(side|stand|face|secs)=", w)]
        if bad:
            raise ValueError(f"line {k}: {bad[0]}?")
        # (a comma inside a want's cell, "at 203 5,6", isn't one between two)
        wants = [w.strip() for w in re.split(r",(?!\d)", tail) if w.strip()] if arrow else None
        fights = [w for w in wants or [] if w == "fight" or w.startswith("fight ")]
        if len(fights) > 1 or any(not re.fullmatch(r"fight(?: \d+=(?:Win|Forced))+", w) for w in fights if w != "fight"):
            raise ValueError(f"line {k}: expected fight or one sequence like fight 12=Win 15=Forced")
        return Stop(leg.id, len(leg.stops) + 1, words[0], words[1:], answers, wants, k)

    @classmethod
    def read(cls, path):
        with open(path, encoding="utf-8") as f:
            return cls(f.read())

    def leg(self, name):
        hit = next((x for x in self.legs if x.id == name), None)
        if hit is None:
            raise SystemExit(f"story: no leg {name} (legs: {', '.join(x.id for x in self.legs)})")
        return hit

    def slot(self, leg):
        return self.legs.index(leg) % SLOTS + 1


def steps_of(stop, seconds=SECONDS):
    """The batch steps that play a stop."""
    secs = next((float(o[5:]) for o in stop.options if o.startswith("secs=")), 0)
    room = next((w for w in stop.wants or [] if w.isdigit()), None)
    battle = r"(?=.*; battle;)" if stop.fight else ""
    return [f"fights case {stop.id}",
            *([f"snesev answer {' '.join(map(str, stop.answers))}"] if stop.answers else []),
            " ".join(["snesev play", stop.id, stop.target, *stop.options]),
            f"until play (done|failed) {re.escape(stop.id)}\\b {int(max(seconds, 2 * secs))} check snesev play status every 0.5",
            # (a stop that failed, or one that led to the wrong room, ends the run here: nothing after it would tell a thing)
            rf"until play done {re.escape(stop.id)}\b{battle}" + (rf".*; at {room} \d" if room else "") + " 2 check snesev play status every 0.5",
            *(["snesev answer"] if stop.answers else [])]


def leg_steps(route, leg, shots, seconds=SECONDS, save=True):
    """The batch steps of a leg, its picture and its save at the end."""
    out = []
    for s in leg.steps:
        out += steps_of(s, seconds) if isinstance(s, Stop) else [s]
    return [*out, "sleep 1", f"shot {shots}/{leg.id}.png 1280", *([f"save {route.slot(leg)}"] if save else [])]


def tries(name, route, only, load, again, shots, frame, seconds=SECONDS):
    """A batch to try legs of the route by themselves, while a route is being made: each of `only` is
    "LEG@BASE" and starts from the save the leg BASE left, whatever became of the one before it, and saves nothing. No
    part of a full run. load, again: the steps to that save from the launch, and from wherever the leg before ended."""
    legs, requests = [], []
    for k, (one, _, base) in enumerate(x.partition("@") for x in only):
        leg, slot = route.leg(one), str(route.slot(route.leg(base)))
        legs.append(leg)
        head = [*(s.replace("SLOT", slot) for s in (again if k else load)), *([] if k else OWN)]
        requests.append({"id": leg.id, "from": f"{leg.title} (from the save of {base})", "fail": FAIL, "turbo": 1,
                         "steps": [*head, *leg_steps(route, leg, shots, seconds, save=False)]})
    run = {"name": name, "kind": "kit", "graphics": True, "reuse": False, "yield": False,
           "minutes": int(20 + sum(len(x.stops) for x in legs) * 1.5), **frame.get("run", {}), "requests": requests}
    return {"name": name, "about": "generated by the story runner (kit tools/audit/story.py): edit the route, not this file",
            **frame.get("batch", {}), "runs": [run]}


def batch(name, route, start, load, party, shots, frame, first=None, last=None, turbo=1, seconds=SECONDS, minutes=None):
    """A tools/test_batch.py batch of the route's legs from `first` to `last`: one launch. start: the steps from the launch
    to the New Game's own first field; load: those from the launch to the title with the seed there, and `slot` for the
    place of the number, to go on from the save the leg before `first` left. party: the help the party gets, after the
    New Game. frame: the batch's and the run's own keys ({"batch": {}, "run": {}})."""
    legs = route.legs
    a = legs.index(route.leg(first)) if first else 0
    b = legs.index(route.leg(last)) if last else len(legs) - 1
    if first and a:
        slot = route.slot(legs[a - 1])
        head = [*(s.replace("SLOT", str(slot)) for s in load), *OWN]
        why = f"the save the leg before ({legs[a - 1].id}) left in slot {slot}"
    else:
        head, why = [*start, *OWN, *party], "a New Game"
    requests = [{"id": "start", "from": why, "steps": head, "fail": r"cdgen: error|\[Error|error: (snesev|fixture|load)", "turbo": 1}]
    for leg in legs[a:b + 1]:
        requests.append({"id": leg.id, "from": leg.title, "steps": leg_steps(route, leg, shots, seconds), "fail": FAIL, "turbo": turbo,
                         "pass": [f"play done {re.escape(leg.stops[-1].id)}\\b"] if leg.stops else []})
    n = sum(len(x.stops) for x in legs[a:b + 1])
    run = {"name": name, "kind": "kit", "graphics": True, "reuse": False, "yield": False,
           "minutes": minutes or int(20 + n * 1.5), **frame.get("run", {}), "requests": requests}
    return {"name": name, "about": "generated by the story runner (kit tools/audit/story.py): edit the route, not this file",
            **frame.get("batch", {}), "runs": [run]}


# --- the verdict -----------------------------------------------------------------------------------------------------

def read_log(path):
    """{stop id: {"how": done|failed, "lines": [...], "fights": [...], "errors": [...]}} of a run's log, in its order."""
    out = collections.OrderedDict()
    errors = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = DONE.search(line)
            if m:
                out[m.group(2)] = {"how": m.group(1), "lines": [x.strip() for x in m.group(3).split(";")], "errors": errors}
                errors = []
            elif ERROR.search(line) and len(errors) < 5:
                errors.append(line.strip()[:240])
    for k, v in fights.read_log(path).items():
        if k in out:
            out[k]["fights"] = v["fights"]
            out[k]["under"] = v["under"]
    return out


def judge(port, stop, seen, names, harmless=()):
    """([fault], [look]) of a played stop. names: {a want's words: the record's line}. harmless: what the game itself logs."""
    bad, look = [], []
    lines = seen["lines"]
    if seen["how"] == "failed":
        return [lines[0]], []
    wants = stop.wants or []
    at = next((m for x in lines if (m := AWAY.match(x))), None)
    for w in wants:
        if w in (stop.fight, "party", "loose"):
            continue
        if re.fullmatch(r"\d+", w):
            if at and at.group(1) != w:
                bad.append(f"the party is on PR map {at.group(1)}, not {w}")
        elif w.startswith("song "):
            if w not in lines:
                bad.append(f"{next((x for x in lines if x.startswith('song ')), 'no song')} plays, not {w}")
        elif names.get(w, w) not in lines:
            bad.append(f"no {w} ({names[w]})" if w in names else f"no {w}")
    fought = fights.fought({"fights": seen.get("fights") or []})
    battles = lines.count("battle")
    if stop.fight and not battles:
        bad.append("no battle")
    if battles and not stop.fight:
        bad.append(f"{battles} battle(s) nobody asked for")
    if battles and len(fought) < 1:
        bad.append("its battle never came to its end")
    sequence = (stop.fight or "").split()[1:]
    if sequence:
        actual = [f"{f['party']}={f['end']}" for f in fought]
        if actual != sequence or battles != len(sequence) or not all(f["over"] for f in fought):
            bad.append(f"expected {' '.join(sequence)}, saw {battles} battle(s): {' '.join(actual)}")
    for f in fought:
        if not sequence and f["end"] != "Win":
            bad.append(f"a battle ended {f['end']}")
        for kind, word in (("unseen", "stood undrawn"), ("outside", "stood outside the picture")):
            for who, secs in f[kind].items():
                if secs >= fights.GONE:
                    bad.append(f"{fights.name_of(port, who.split(':')[1])} {word} for {secs:.0f} s, alive")
    if "party" not in wants:
        bad += [f"the party changed: {x}" for x in lines if x.startswith("party ")]
    bad += [x for x in lines if x.startswith("screen ") or x == "player hidden"]
    if "song 0" in lines:
        look.append("no song plays")
    if "way none" in lines and "loose" not in wants:
        look.append(f"no way on foot to where it starts ({next((x for x in lines if x.startswith('from ')), '')})")
    if "stepped, nothing answers" in lines and wants:
        bad.append("nothing answers the step")
    bad += [f"error: {e}" for e in seen["errors"] if not any(h in e for h in harmless)]
    return bad, look


def table(port, route, seen, names, harmless=()):
    """(the run as text, how many faults): every stop played, with what is wrong and what is worth a look."""
    out, faults = [], 0
    for leg in route.legs:
        played = [s for s in leg.stops if s.id in seen]
        if not played:
            continue
        out.append(f"\n{leg.id}: {leg.title}" + (f" ({len(played)} of {len(leg.stops)} stops)" if len(played) < len(leg.stops) else ""))
        for s in played:
            bad, look = judge(port, s, seen[s.id], names, harmless)
            faults += len(bad)
            quiet = [x for x in seen[s.id]["lines"] if not re.match(r"(from|members|cell|here|seconds|map|bit|prflag|way|song) ", x)]
            out.append(f"  {s.id} {s.target}: " + ("ok" if not bad else "FAULT") + f" | {'; '.join(quiet)[:300]}" +
                       "".join(f"\n      FAULT {b}" for b in bad) + "".join(f"\n      look: {x}" for x in look))
    return "\n".join(out), faults


def replace_saves(back, saves):
    """Swap complete test save directories. A busy file must never leave a partial save list."""
    if not any(files for _, _, files in os.walk(back)):
        raise ValueError(f"empty save list returned in {back}")
    parent = os.path.dirname(os.path.abspath(saves))
    backup = tempfile.mkdtemp(prefix="story-previous-", dir=parent)
    old = os.path.join(backup, "saves")
    try:
        os.rename(saves, old)
        try:
            os.rename(back, saves)
        except OSError:
            os.rename(old, saves)
            raise
    except OSError:
        if not os.path.exists(old):
            os.rmdir(backup)
        raise
    shutil.rmtree(backup, ignore_errors=True)


class SavesLost(RuntimeError):
    """The run is over and its log is here; its saves aren't (the next run took the copy first). logs: the run's."""

    def __init__(self, why, logs):
        super().__init__(why)
        self.logs = logs


def play(doc, work, workshop, machine, saves, env, dry=False, whole=True, *, zip_path=None):
    """Run the batch on a test machine through the workshop's runner -> [run log]. saves: this PC's folder with the run's
    own saves. zip_path sends a player package through the same installer as a walk. The save folder
    goes with the launch under a name of its own (the machine keeps what a folder of that name held), the
    game writes there and nowhere else (writesaves=1), and it is back here afterwards. whole: the legs go on from each
    other, so the first fault ends the run (not whole: `tries`, whose saves stay where they are)."""
    os.makedirs(work, exist_ok=True)
    sent = os.path.join(work, time.strftime("story-%Y%m%d-%H%M%S"))
    shutil.copytree(saves, sent)
    path = os.path.join(work, doc["name"] + ".json")
    run = doc["runs"][0]
    run["set"] = {**run.get("set", {}), "savesandbox": sent.replace("\\", "/"), "writesaves": "1"}
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=1)
    if dry:
        shutil.rmtree(sent)
        print(f"story: wrote {path}")
        return []
    logs, tail = walker.run_batch(workshop, path, machine, more=("--fail-fast",) if whole else (), env=env,
                                  zip_path=os.path.abspath(zip_path) if zip_path else None)
    print(tail)
    if logs and whole:
        back = os.path.join(work, "back")
        shutil.rmtree(back, ignore_errors=True)
        # The package installer may choose a free twin of the requested lane. Its run log
        # names that copy (STAMP_RUN@machine+lane.log). Only that copy has this sandbox.
        source = machine
        if zip_path:
            suffix = os.path.basename(logs[-1]).partition(f"_{run['name']}@")[2]
            if suffix.endswith(".log"):
                source = suffix[:-4]
        if walker.fetch(workshop, source, run["game"], "BepInEx/test-sandbox/" + os.path.basename(sent), back):
            replace_saves(back, saves)
        elif zip_path:
            raise SavesLost(f"story: couldn't recover the run's saves from {source} ({os.path.basename(sent)})", logs)
        else:
            print("story: the run's saves didn't come back: --from goes on from the ones before")
    shutil.rmtree(sent, ignore_errors=True)
    return logs
