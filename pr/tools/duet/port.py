"""The Pixel Remaster side of a route: a batch for a test machine's own copy of the game, made from the route and from what the
SNES game did (tape.py), and its log read back. The stops are played by the kit's story player (snesev play: the walk is skipped,
the last step or the talk is real), so what the story runs of the audit know holds here too (audit/story.py)."""
import collections
import hashlib
import json
import os
import re
import shutil
import zipfile

from audit import story

from .route import bets, buys

PICTURE = re.compile(r"\[picture\] (\S+) (before|after) (\{.*\})\s*$")
CROWD = re.compile(r"\[crowd\] (\S+) (\{.*\})\s*$")
CAST = re.compile(r"\[cast\] (\S+) (\{.*\})\s*$")
MESSAGE = re.compile(r"\[(?:script|person) message\] (\S+)(?: = (.*))?")
OWN = ["scriptmessages on", "snesev play names on", "kitmenu off", "fights wear on"]    # (nobody closes a menu a scene opens)
ANSWER = {"ff6": "answer"}                    # the harness's word for the choices to come; the others' events run on the kit's VM
OPENING = ["snesev play opening.0 free secs=400", r"until play (done|failed) opening\.0\b 420 check snesev play status every 1",
           r"until play done opening\.0\b 2 check snesev play status every 1"]
START = ["titlesettle", "newgame"]
GAU, MEAT = 549, 24                            # who stands in for Gau after a fight on the Veldt, and the dried meat
BEGUN = 20                                    # the save slot a New Game's first free moment is kept in (the legs begin at 1)
LOAD = ["titlesettle", "load SLOT title", r"until scene field.*field state Player 60 check state every 1"]


class Unplaced(Exception):
    """A stop whose cell no room of the remaster stands for: the route has to say where (port=)."""


FAR = 12        # cells: further than that from home somebody was led by a scene, or is at large


def lives(stop, rec, ids):
    """["home=<x>,<y>"]: where the room has the person who was met far from there (a dragon at large), for the port's own."""
    at = next((x[1:3] for x in rec["log"] if x[0] == "person"), None)
    home = at and stop.target[0] == "e" and ids.home(rec["from"][0], int(stop.target[1:]))
    cell = home and max(abs(a - b) for a, b in zip(home, at)) > FAR and ids.place(rec["from"][0], *home)
    return [f"home={cell[1]},{cell[2]}"] if cell else []


def person(rec, stop=None, ids=None):
    """Where the person a stop talks to stood, "x,y"; None when the tape doesn't say. A step away from the place the room
    gives them, it is that place: of three stones side by side that a scene moved a little, the port's must be the same one. And for who strolls about near there: the
    port's has strolled elsewhere, and somebody else stands where the SNES one was met."""
    at = next((x[1:3] for x in rec["log"] if x[0] == "person"), None)
    if at and stop is not None and stop.target[0] == "e":
        home = ids.home(rec["from"][0], int(stop.target[1:]))
        off = home and max(abs(a - b) for a, b in zip(home, at))
        if home and (off <= 1 or off <= FAR and ids.strolls(rec["from"][0], int(stop.target[1:]))):
            at = home
    return at and f"{at[0]},{at[1]}"


def groups(stop, rec):
    """The parties a party menu of the stop is to make: the route's, or the one the SNES party made there."""
    if stop.parties or rec is None:
        return stop.parties
    made = [[c for c in x[1] if c != 0xFF] for x in rec["log"] if x[0] == "party menu" and len(x[1]) == 4]
    return made[:1]


def target(stop, rec, ids):
    """The story player's target of a stop, with its cells in the remaster's room."""
    own = stop.option("port")
    if own:
        return own
    if stop.target in ("ride", "deck", "land", "free", "wait", "veldt", "switch"):
        return stop.target
    if stop.target == "hunt":                                       # (the fight that takes the party away is begun by `batch`)
        return "wait"
    kind, cell = stop.target[0], stop.target.lstrip("caepfly")
    if stop.target.startswith("fly"):
        kind = "fly"
    if kind in "ep":
        kind, cell = "n", person(rec, stop, ids)
        if cell is None:
            raise Unplaced(f"{stop.id}: the tape doesn't say where person {stop.target} stood")
    where = rec["from"][0], *map(int, cell.split(","))
    if kind == "a" and (step := ids.faced(*where)):
        return f"c{step[1]},{step[2]}"
    door = ids.door(*where, near=rec["from"][1:], to=rec["at"][0]) if kind == "c" else None
    # (a step that did nothing on the SNES is a step here too)
    did = rec["at"] != [*where] or rec.get("log") or rec.get("change")
    if kind == "c" and not door and did and "over" not in stop.options and (step := ids.used(*where)):
        return f"a{step[1]},{step[2]}"
    at = ids.place(*where) if kind != "c" else door or ids.step(*where)
    if at is None:
        raise Unplaced(f"{stop.id}: no room of the remaster for {stop.target} on SNES map {rec['from'][0]}")
    return f"{kind}{at[1]},{at[2]}"


def elsewhere(stop, rec, ids, where):
    """["in=<map>:<x>,<y>"]: the target's cell in the remaster's other rooms for the SNES one, where it isn't the same."""
    if where == "wait":                                         # (a scene that leads elsewhere: where it is over)
        leads = ids.everywhere(False, *rec["at"]) if rec["at"][0] != rec["from"][0] else {}
        return [f"in={m}:{x},{y}" for m, (x, y) in sorted(leads.items())]
    kind = where[0]
    if stop.option("port") or kind not in "can" or "," not in where or {kind, stop.target[0]} == {*"ca"}:
        return []
    cells = ids.everywhere(kind == "c", rec["from"][0], *map(int, (person(rec, stop, ids) if kind == "n" else stop.target[1:]).split(",")), near=rec["from"][1:], to=rec["at"][0])
    return [f"in={m}:{x},{y}" for m, (x, y) in sorted(cells.items()) if f"{kind}{x},{y}" != where]


def ends(rec, ids):
    """["to=<map>/<map>"]: the remaster's rooms a scene leads to, where it leaves the one it began in. What the party waits for
    after an answer (somebody who comes when the escape's clock has nearly run down) isn't over because nothing happens."""
    if rec is None or rec["at"][0] == rec["from"][0] or not any(x[0] == "text" for x in rec["log"]):
        return []
    leads = ids.everywhere(False, *rec["at"])
    return ["to=" + "/".join(map(str, sorted(leads)))] if leads else []


def begins(rec, ids):
    """["from=<map>:<x>,<y>"]: the remaster's rooms the stop begins in, the usual one first. A party that an earlier stop left
    in another one is taken there, so one stop that went wrong isn't the end of the play. A world map has no such place."""
    if rec is None or rec["from"][0] < 3:
        return []
    usual = ids.place(*rec["from"])
    cells = ids.everywhere(False, *rec["from"])
    first = lambda m: not usual or ids.names.get(m) != usual[0]  # noqa: E731
    return [f"from={m}:{x},{y}" for m, (x, y) in sorted(cells.items(), key=lambda c: (first(c[0]), c[0]))]


def between(rec, ids, rooms):
    """["door=<map>:<x>,<y>:<map>"]: the doors between the remaster's rooms for the one the stop is in, to one of `rooms` (the
    target's, "in=<map>:<x>,<y>"): somebody who stands behind one is out of reach until the party goes through it."""
    there = {int(r[3:].split(":")[0]) for r in rooms if r.startswith("in=")}
    return [f"door={m}:{x},{y}:{to}" for m, x, y, to in ids.inside(rec["from"][0]) if to in there]


def chance_fights(rec, ids):
    """([the port's battle], [monsters it has no battle of]): what walked into the SNES party before a loose stop's own battle.
    The port fights the same ones first, so that both come out with the same experience, gil and levels."""
    parties, found, missing = ids.parties(), [], []
    fights = [x[2] for x in rec["log"] if x[0] == "battle"]
    for monsters in fights[:rec.get("came", len(fights) - 1)]:
        inside = ids.battle(monsters)
        party = next((i for i, m in sorted(parties.items()) if ids.pr_monsters(m) == inside), None)
        (missing.append(inside) if party is None else found.append(party))
    return found, missing


def picks(rec, ids=None):
    """What the SNES party answered: the remaster's cursor often starts on another choice than the SNES one's. With ids, each
    with the messages that are that answer on the port ("0:KEY+KEY"), which may list them the other way round."""
    out, line = [], None
    for x in (rec or {"log": []})["log"]:
        if x[0] == "text":
            line = x[1]
        elif x[0] == "choice":
            keys = ids.answer(line, x[2]) if ids and line is not None else ()
            out.append(f"{x[2]}:{'+'.join(keys)}" if keys else x[2])
    return out


def draws(rec, ids):
    """["92,310"]: the port's battles with the monsters of each battle of the SNES stop, for a scene that draws one of several."""
    fights, out = [x[2] for x in rec["log"] if x[0] == "battle"], []
    parties = ids.parties() if fights else {}
    for monsters in fights:
        inside = ids.battle(monsters)
        same = [str(i) for i, m in sorted(parties.items()) if ids.pr_monsters(m) == inside]
        out += [",".join(same)] if same else []
    return out


def lasts(leg, step, stops):
    """How many seconds a stop took on the SNES, with the ones after it that the port plays in the same scene."""
    steps = [x for x in leg.steps if not isinstance(x, str)]
    frames = 0
    for x in steps[steps.index(step):]:
        if x is not step and "with" not in x.options:
            break
        frames += (stops.get(x.id) or {}).get("frames", 0)
    return frames // 60


def translated(route, tapes, ids):
    """The route as the story runner's: (Route, [problem])."""
    out, bad = story.Route(""), []
    for leg in route.legs:
        if leg.id not in tapes:
            break
        mine = story.Leg(leg.id, leg.title)
        for step in leg.steps:
            if isinstance(step, str):
                mine.steps.append(step)
                continue
            if step.skip == "port" or "with" in step.options:
                continue
            rec = tapes[leg.id]["stops"].get(step.id)
            if rec is None and step.skip != "snes":
                break
            try:
                where = target(step, rec, ids)
            except Unplaced as e:
                bad.append(str(e))
                continue
            told = picks(rec, ids)
            if step.answers and [str(x).split(":")[0] for x in told][:len(step.answers)] != [str(x) for x in step.answers]:
                told = step.answers
            stop = story.Stop(leg.id, step.n, where, [o for o in step.options if o.startswith(("side=", "secs=", "idle=")) or o in ("loose", "tame")] + elsewhere(step, rec, ids, where), told, None, step.number)
            # (what the SNES party ended a monster with that waits for it: `fights skill`)
            stop.skills = [s for x in (rec or {"log": []})["log"] if x[0] == "skill" and (s := ids.skill(*x[1:]))]
            if step.does:
                stop.skills = ["first", *filter(None, [ids.skill(*step.does)])]
            if stop.skills and not step.option("secs"):
                stop.options.append("secs=600")         # (a boss that heals itself: how long that goes on is chance)
            elif (many := len([x for x in (rec or {"log": []})["log"] if x[0] == "battle"])) > 2 and not step.option("secs"):
                stop.options.append(f"secs={210 + 60 * many}")      # (a row of fights with no step between them, on a slow machine)
            elif (long := lasts(leg, step, tapes[leg.id]["stops"])) > 60 and not step.option("secs"):
                stop.options.append(f"secs={150 + 3 * long}")       # (a long scene, more so where the remaster plays several stops in one)
            stop.options += ["buy=" + ",".join(f"{ids.item(i)}x{n}" for i, n in buys(step.options))] * bool(step.option("buy"))
            cell = [rec["from"][0], *map(int, step.target[1:].split(","))] if rec and where[0] == "c" and not step.option("port") else None
            if cell and not ids.door(*cell, near=rec["from"][1:], to=rec["at"][0]) and (other := ids.also(*cell)):
                stop.options += ["or=" + "/".join(f"{x},{y}" for x, y in other)]
            stop.options += begins(rec, ids) + (ends(rec, ids) if where != "wait" else [])
            if where[0] == "n" and rec:
                stop.options += lives(step, rec, ids)
            if where[0] == "n" and "," in where:
                stop.options += between(rec, ids, stop.options) if rec else []
            if where[0] == "n" and (own := ids.doers(rec["from"], ((rec.get("change") or {}).get("flags") or {}).get("+", ()))):
                stop.options += ["by=" + "/".join(map(str, own))]
            stop.options += ["party=" + "/".join(",".join(str(ids.who(c)) for c in g) for g in groups(step, rec))] * bool(groups(step, rec))
            stop.lose = "lose" in step.options
            stop.draws = draws(rec, ids) if rec else []
            stop.hunts = stop.draws.pop().split(",")[0] if step.target == "hunt" and stop.draws else None
            stop.bets = (ids.item(own[0]), own[1]) if (own := bets(step.options)) else None
            if "loose" in step.options and rec:
                stop.before, missing = chance_fights(rec, ids)
                bad += [f"{stop.id}: the port has no battle of {', '.join(m)}" for m in missing]
            mine.steps.append(stop)
        out.legs.append(mine)
    return out, bad


def wager(item, fighter):
    """The steps that bet an item at the Coliseum and send a fighter, in the game's own menu."""
    at = lambda what: rf"until coliseum: window open; arena False; {what} 60 check coliseumstate"  # noqa: E731
    # (the list takes no key until it has an item under its cursor, which is some time after the window opens)
    return [at("ItemSelect, wager [1-9]"), "sleep 0.5", f"coliseumfocus {item}", "wait 24", f"coliseumfocus {item}", "sleep 0.5", "press action", "sleep 0.5",
            "press left 2", "press action", at(f"ChallengerSelect, wager {item}"), "wait 90", *["press down", "wait 12"] * fighter,
            "until in battle 60 check state every 0.5 repeat press action"]


def batch(name, route, game, mod, first, last, shots, turbo, run=None, begun=False, without=()):
    """begun: a New Game's opening was played before with this very data: go on from its save (keep_opening).
    without: harness commands the mod's plugin doesn't have (the kit part behind them is off in it)."""
    start = [x.replace("SLOT", str(BEGUN)) for x in LOAD] if begun else START
    frame = {"batch": {"mod": mod}, "run": {"game": game, **(run or {})}}
    doc = story.batch(name, route, start, LOAD, [], shots, frame, first, last, turbo)
    if not shots:
        doc["runs"][0]["graphics"] = False                      # (a game that draws nothing: any machine can, the Deck's copies too)
    word = ANSWER.get(game, "snesev answer")
    skills = {f"fights case {s.id}": s.skills for leg in route.legs for s in leg.stops if getattr(s, "skills", None)}
    drawn = {f"fights case {s.id}": s.draws for leg in route.legs for s in leg.stops if getattr(s, "draws", None)}
    lost = {f"fights case {s.id}" for leg in route.legs for s in leg.stops if getattr(s, "lose", False)}
    veldt = {f"fights case {s.id}": s.id for leg in route.legs for s in leg.stops if s.target == "veldt"}
    hunts = {f"fights case {s.id}": s.hunts for leg in route.legs for s in leg.stops if getattr(s, "hunts", None)}
    wagers = {s.id: s.bets for leg in route.legs for s in leg.stops if getattr(s, "bets", None)}
    before = {f"fights case {s.id}": s.before for leg in route.legs for s in leg.stops if getattr(s, "before", None)}
    for k, r in enumerate(doc["runs"][0]["requests"]):
        steps = []
        for s in r["steps"]:
            s = re.sub(r"^snesev answer(?=$| )", word, s)
            if s.startswith("shot ") and not shots:
                continue
            if s == word and word == "answer":
                s = "answer none"                               # (one the port never asked must not answer the next stop's)
            steps.append(s)
            if s in skills:
                steps.append("fights skill " + " ".join(skills[s]))
            if s in lost:
                steps.append("fights lose")
            if s in veldt:
                steps += ["veldtopen", f"fights feed {GAU}:{MEAT}", "fights random on"]     # (the port's party has met few of its fights)
            if s in drawn:
                steps.append("fights next " + " ".join(drawn[s]))
            if s in hunts:
                steps += ["fights lose", f"encount {hunts[s]}"]  # (its monster keeps its HP: beaten, it would take nobody anywhere)
            if s.startswith("snesev play ") and (own := wagers.get(s.split()[2])):
                steps += wager(*own)
            for party in before.get(s, ()):
                steps += [f"encount {party}", "until in battle 60 check state every 0.5", "sleep 5", "endfight",
                          r"until scene field.*field state Player 60 check state every 0.5 repeat press action"]
            if any(s.startswith(f"until play done {re.escape(i)}\\b") for i in veldt.values()):
                steps.append("fights random off")
            m = re.match(r"until play done (\S+?)\\b", s)
            if m and shots:
                stop = m.group(1).replace("\\", "")
                steps.insert(-1, f"shot {shots}/{stop}.png 640")     # (before the check: a stop that failed has its picture too)
        if k == 0:
            steps += [s for s in OWN if s.split()[0] not in without] + ([] if "load" in " ".join(steps) else [*OPENING, f"save {BEGUN}"])
        r["steps"] = steps
    return doc


def plain_batch(name, requests, game, mod, run=None, begun=False):
    """A batch without a story: a New Game's first field (or the save made there: begun), then [(id, title, steps)]."""
    start = [x.replace("SLOT", str(BEGUN)) for x in LOAD] if begun else START
    # (an attack asked for outside its own scene can throw inside the game: the loader's note of that is no fault)
    first = {"id": "start", "from": "a New Game", "steps": [*start, *story.OWN[:4], *([] if begun else OPENING)], "fail": r"\[Error|error:", "turbo": 1}
    return {"name": name, "about": "generated by tools/duet_run.py", "mod": mod,
            "runs": [{"name": name, "kind": "kit", "graphics": False, "reuse": False, "yield": False, "minutes": 30, "game": game, **(run or {}),
                      "requests": [first, *({"id": i, "from": t, "steps": x, "fail": r"\[Error(?!\s*:Il2CppInterop\])", "keep_going": True, "turbo": 1} for i, t, x in requests)]}]}


def package(zip_path, dll, out, beside=()):
    """The player's zip as `out`, with another build of its plugin in it (dll) and the plugins of other mods' zips (beside: what
    a player runs with it. A test copy may hold an old build of one, with an old kit that blocks the run's own saves)."""
    if not dll and not beside:
        return zip_path
    name = os.path.basename(dll or "")
    with zipfile.ZipFile(zip_path) as a, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as b:
        hit = [i for i in a.namelist() if dll and i.endswith("/" + name)]
        if len(hit) != bool(dll):
            raise SystemExit(f"duet: {name} is in {zip_path} {len(hit)} times")
        for i in a.namelist():
            if i in hit:
                b.write(dll, i)
            else:
                b.writestr(a.getinfo(i), a.read(i))
        for other in beside:
            with zipfile.ZipFile(other) as c:
                for i in c.namelist():
                    if i.startswith("BepInEx/plugins/") and not i.endswith("/") and i not in a.namelist():
                        b.writestr(c.getinfo(i), c.read(i))
    return out


def data_key(zip_path):
    """The player's zip without its code: what a save made with it holds."""
    with zipfile.ZipFile(zip_path) as z:
        return hashlib.sha1(repr(sorted((i.filename, i.CRC) for i in z.infolist() if not i.filename.lower().endswith((".dll", ".pdb")))).encode()).hexdigest()


def opening(work, key, saves=None):
    """Whether the opening's save for this data is here. saves: put it among the port's saves."""
    here = os.path.join(work, "opening")
    try:
        with open(os.path.join(here, "key.txt"), encoding="utf-8") as f:
            fine = f.read() == key
    except OSError:
        fine = False
    if fine and saves:
        shutil.copytree(os.path.join(here, "saves"), saves, dirs_exist_ok=True)
    return fine


def began(work, logs):
    """Whether a run got through the opening and its save after it came back."""
    def through(log):
        with open(log, encoding="utf-8", errors="replace") as f:
            return "play done opening.0" in f.read()
    return any(map(through, logs)) and bool(set(os.listdir(os.path.join(work, "saves"))) - {"about.txt", "writesaves"})


def keep_opening(work, key):
    """The saves of a run that began with a New Game, kept as the opening's."""
    here = os.path.join(work, "opening")
    shutil.rmtree(here, ignore_errors=True)
    shutil.copytree(os.path.join(work, "saves"), os.path.join(here, "saves"))
    with open(os.path.join(here, "key.txt"), "w", encoding="utf-8") as f:
        f.write(key)


def play(doc, work, workshop, machine, zip_path):
    """-> [run log]"""
    saves = os.path.join(work, "saves")
    if not os.path.isdir(saves):
        os.makedirs(saves)
        with open(os.path.join(saves, "about.txt"), "w", encoding="utf-8") as f:
            f.write("the duet's own saves of the port, one a leg\n")
    with open(os.path.join(saves, "writesaves"), "w") as f:         # (for a mod whose own request starts its runs: TestRun.cs)
        f.write("1")
    try:
        logs = story.play(doc, work, os.path.join(workshop, "pr"), machine, saves, {"TEST_BATCH_NO_REUSE": "1"}, zip_path=zip_path)
    except story.SavesLost as e:
        print(f"duet: {e}: what was played is compared all the same; the legs after it can't begin from here")
        logs = e.logs
    keep = os.path.join(work, "port")
    os.makedirs(keep, exist_ok=True)
    out = []
    for path in logs:
        out.append(os.path.join(keep, os.path.basename(path)))
        shutil.copyfile(path, out[-1])
    return out


def read(path):
    """A run's log -> {stop: {"how", "lines", "fights", "errors", "before", "after", "messages": [key]}}, in its order."""
    out = story.read_log(path)
    more, pending, words = collections.defaultdict(dict), [], {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = PICTURE.search(line)
            if m:
                more[m.group(1)][m.group(2)] = json.loads(m.group(3))
                if m.group(2) == "before":
                    pending = []
                continue
            m = CAST.search(line)
            if m:
                more[m.group(1)]["cast"] = json.loads(m.group(2))
                continue
            m = CROWD.search(line)
            if m:
                more[m.group(1)]["crowd"] = json.loads(m.group(2))
                continue
            m = MESSAGE.search(line)
            if m:
                pending.append(m.group(1))
                if m.group(2):
                    words[m.group(1)] = m.group(2).strip()
                continue
            m = story.DONE.search(line)
            if m:
                more[m.group(2)]["messages"], more[m.group(2)]["words"] = pending, words
                pending, words = [], {}
    for k, v in more.items():
        if k in out:
            out[k].update(v)
    return out
