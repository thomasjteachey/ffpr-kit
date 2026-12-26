"""The walker: the audit's candidates played in the game, many to a launch, and what the game did set against the
finding (docs/port-audit.md, "The walker").

The offline audits say what could go wrong; some of it only the game can settle: whether a script of the remaster's
that still stands in an owned room really gives its reward from a ported game's story state, whether the object on
an unfired trigger's cell does the mod's event anyway, where a warp the SNES and the offline VM disagree on really
lands. A case is one such question:

  live      a finding of the native audit's `live-*` rules: the object's action is asked in its room. Harmless when
            the game then gives nothing, fights nothing and goes nowhere (the object isn't on the field from a ported
            game's story state, its script ends at once, or the router gives it to the mod's event after all).
  enter     `entry-scene`: the room is entered. Harmless likewise.
  unfired   an unfired trigger with a PR object on its cell (the finding's `objects`): that object's action, against
            the SNES record of the trigger's events. Harmless when the game leaves what the SNES leaves.
  look      an unfired trigger with nothing on its cell: the room is loaded and the objects near the cell listed.
            Never harmless; the record is the evidence that nothing there answers the player.
  routed    a difference the SNES comparison found on a routed trigger: its PR object's action, from the SNES run's
            flags, against the SNES record. Harmless when the game agrees with the SNES.
  start     a scene that can depend on who is there, from a start state a player can arrive in (`walk --starts`): its
            trigger's action, against the SNES record from the same state, the party compared too.

The game's side is PrKit's `snesev walk` (plugin/PrKit/Events/SnesEventWalker.cs): one case from the base story state
(a New Game of the port, past its opening), the record in the SNES recorder's lines. A launch installs one port on
the mod's host build, starts a New Game, and plays every case of that port; the cases go in a tools/test_batch.py
batch, the records come back in its run log.

Evidence (the mod's data/audit/walker.json): one entry per finding key, with the verdict, what was seen, and a digest
of the finding as the audit words it. The gate (gate.py, a profile's `after`) drops a finding the walker showed
harmless and raises one it confirmed to high with what was seen; evidence whose digest no longer matches the finding
(the port, the script or the event changed) counts for nothing until the case is walked again.
"""
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from functools import lru_cache

import snes_event_common as C

from . import compare
from .events import Events, answered
from .model import finding

VERSION = 1
RULES = {"live-reward": "live", "live-scene": "live", "entry-scene": "enter", "unfired": "unfired"}
SNES_RULES = ("map", "flags", "fights", "gil", "reward", "asked")
OWN = "own action started"         # the game's word for an object whose own script ran (SnesEventWalker)
DONE = re.compile(r"walk (done|error) (\S+) \| (.*)$")


def content(f):
    """A digest of a finding as the audit words it: evidence holds while this does."""
    d = {k: v for k, v in sorted((f.get("detail") or {}).items()) if k not in ("depth", "snes", "port")}
    raw = json.dumps([VERSION, f["key"], f["text"], d], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


# --- cases -----------------------------------------------------------------------------------------------------------

def _point(seed, room, cell=None):
    """The arrival point of a PR room nearest to a cell of it (cell None: its first), or 1. A room can have two floors,
    one over the other, and an object answers on its own: the way in that is nearest is the likeliest to be on it."""
    try:
        from .events import _kit
        pts = _kit().points(room)
        return min(pts, key=lambda p: abs(p[1] - cell[0]) + abs(p[2] - cell[1]) if cell else 0)[0] if pts else 1
    except Exception:  # noqa: BLE001  (a room with no point list: the game's default)
        return 1


def _goal(seed, room, target):
    """The PR cell a case's target is on, or None: "c<x>,<y>", or the first of "e<entity>[/<entity>]"."""
    if target[0] == "c":
        return tuple(int(v) for v in target[1:].split(","))
    ids = [int(v) for v in target[1:].split("/")] if target[0] == "e" and target != "enter" else []
    return next(((o["x"], o["y"]) for o in seed.room_objects(room) if o["props"].get("entity_id") in ids), None)


def _tied(seed, m, x, y, entry=None, event=None):
    """(room row, target, entry) of what answers SNES map m's trigger at (x, y) in the game, or None: "e<entity>", the
    PR object the package ties to it ("e<entity>/<entity>": objects of different story layouts, whichever is there), else "c<x>,<y>", the PR cell of a step trigger the router answers by cell (a
    room's "steps").
    A step cell of the router's comes before an object that can be missing: the router leaves the cell to the object
    only while it is there. Of several objects, the one that stands for the fewest other cells: the others may be a
    neighbour the game would take the action for.
    event: of several triggers on the cell (two NPCs, one shown at a time), the one whose case list holds it."""
    rooms = seed.pkg["maps"].get(str(m), {}).get("rooms", [])
    hits = [(r, f"e{t[6]}", t[3]) for r in rooms for t in r.get("triggers", [])
            if (t[1], t[2]) == (x, y) and (entry is None or t[3] == entry) and t[6] and t[6] > 0
            and True in seed.met(r["name"], t[6])]
    steps = [(r, "c%d,%d" % C.row_cell(r, x, y, anyway=True), t[2]) for r in rooms for t in r.get("steps", [])
             if (t[0], t[1]) == (x, y) and (entry is None or t[2] == entry)]
    cells = {}
    for r in rooms:
        for t in r.get("triggers", []):
            cells.setdefault((r["name"], t[6]), set()).add((t[1], t[2]))
    hits.sort(key=lambda h: len(cells[h[0]["name"], int(h[1][1:])]))
    always = [h for h in hits if False not in seed.met(h[0]["name"], int(h[1][1:]))]
    hits = always + steps + [h for h in hits if h not in always]
    holds = [h for h in hits if any(e == event for _c, e in (seed.pkg["entries"].get(str(h[2])) or {}).get("cases", []))]
    first = (holds or hits or [None])[0]
    if first and first[1][0] == "e" and first not in always:
        r, t, entry = first
        rest = [h[1][1:] for h in holds or hits if h[1][0] == "e" and h[1] != t and (h[0]["name"], h[2]) == (r["name"], entry)]
        first = (r, "/".join([t, *dict.fromkeys(rest)]), entry)
    return first


def shown(seed, m, entry, cell=None):
    """["+N" | "-N"]: the show flags that put an NPC of SNES map m on its cell and take the others of that cell off
    (the router gives a cell's action to the first NPC shown there). A step trigger's entry: the ones that take the NPCs
    off its cell, or nobody could step there."""
    npcs = seed.pkg["maps"].get(str(m), {}).get("npcs", [])
    me = next((n for n in npcs if n[3] == entry), None)
    if not me:
        return sorted({f"-{n[4]}" for n in npcs if cell and (n[1], n[2]) == tuple(cell)})
    return [f"+{me[4]}"] + [f"-{n[4]}" for n in npcs if (n[1], n[2]) == (me[1], me[2]) and n[4] != me[4]]


def target_event(seed, ev, entry):
    """[the event of a trigger's case list worth playing]: the one that does the most (rewards, fights, warps, flags).
    A case list's first case is often only a line (a sealed weapon before its tablet): the finding is about the other.
    Not one a case before it always takes (that one asks for nothing this one doesn't): the list never gets there."""
    cases = (seed.pkg["entries"].get(str(entry)) or {}).get("cases", [])
    rows = [e for k, (conds, e) in enumerate(cases)
            if e and not any(all(c in (conds or []) for c in before or []) for before, _e in cases[:k])]

    def weight(e):
        fx = ev.effects(e)
        return (len(fx.rewards), len(fx.battles), len(fx.warps), len(fx.bits))
    return [max(rows, key=weight)] if rows else []


def conditions(seed, entry, events):
    """(["+N" | "-N"], facing or None): what a trigger's case list asks before it runs one of `events` (the SNES
    recorder calls the event itself; the game goes through the list). The flags of that case as it wants them, and
    for each case before it one flag the other way, so the list falls through to it."""
    def flags(conds):
        return [(c[0], bool(c[1])) for c in conds or [] if isinstance(c, list) and len(c) == 2 and isinstance(c[0], int)]
    cases = (seed.pkg["entries"].get(str(entry)) or {}).get("cases", [])
    for k, (conds, ev) in enumerate(cases):
        if ev not in events:
            continue
        want = dict(flags(conds))
        face = next((c[2][0] for c in conds or [] if isinstance(c, list) and c[:2] == ["facing", "=="] and c[2]), None)
        for before, _ev in cases[:k]:
            fl = flags(before)
            if len(fl) != len(before or []) or any(want.get(n, v) != v for n, v in fl):
                continue                    # it asks for more than flags, or one of its flags is already the other way
            free = [(n, v) for n, v in fl if n not in want]
            if free:
                want[free[0][0]] = not free[0][1]
        return [f"{'+' if v else '-'}{n}" for n, v in sorted(want.items())], face
    return [], None


def purse(seed, entry, events):
    """The gil the party needs for a trigger's case list to run one of `events`: enough for each "less than N gil" case
    before it to be passed over. 0: none is asked."""
    out, cases = 0, (seed.pkg["entries"].get(str(entry)) or {}).get("cases", [])
    for conds, ev in cases:
        if ev in events:
            return out
        less = [c[2][0] for c in conds or [] if isinstance(c, list) and c[:2] == ["gil", "<"] and c[2]]
        out = max(out, min(less, default=0))
    return 0


def cases(seed, findings, evidence, jobs=None):
    """[case] for a port's findings that have no valid evidence yet. A case: {"key", "content", "kind", "room",
    "map", "point", "snes_map", "target", "events", "near", "why"}; a finding can have two (two objects on a cell)."""
    ev = Events(seed)
    ids = seed.room_ids()
    jobs = jobs if jobs is not None else compare.jobs(seed)
    out = []

    def add(f, kind, room, snes_map, target, events=(), near=None, cell=None, entry=None, at=None):
        if room not in ids:
            return
        out.append({"key": f["key"], "content": content(f), "kind": kind, "room": room, "map": ids[room],
                    "point": _point(seed, room, _goal(seed, room, target)), "snes_map": -1 if snes_map is None else snes_map, "target": target,
                    "events": list(events), "near": near, "cell": cell, "at": at, "text": f["text"]})
        if entry is not None and events:
            out[-1]["set"], out[-1]["face"] = conditions(seed, entry, list(events))
            out[-1]["gil"] = purse(seed, entry, list(events))
            if kind == "routed":
                asked = {s[1:] for s in out[-1]["set"]}
                out[-1]["set"] = sorted(out[-1]["set"] + [s for s in shown(seed, snes_map, entry, at) if s[1:] not in asked])
    for f in findings:
        if f["severity"] not in ("high", "medium") or valid(evidence, f):
            continue
        d = f.get("detail") or {}
        kind = RULES.get(f["rule"]) if f["audit"] == "native" else "routed" if f["audit"] == "snes" and f["rule"] in SNES_RULES else None
        if kind == "live":
            add(f, "live", d["room"], d.get("snes_map") if d.get("owned") else None, f"e{d['entity']}", near=d.get("cell"))
        elif kind == "enter":
            add(f, "enter", d["room"], (d.get("snes_maps") or [None])[0], "enter")
        elif kind == "unfired":
            m, (x, y) = d["snes_map"], d["cell"]
            events = target_event(seed, ev, d["entry"]) or sorted(ev.entry_events(d["entry"]))[:1]
            objs = d.get("objects") or []
            for o in objs[:2]:
                add(f, "unfired", o["room"], m, f"e{o['entity']}", events, near=o["cell"], cell=[x, y], entry=d["entry"])
            rooms = seed.pkg["maps"].get(str(m), {}).get("rooms", [])
            if not objs and rooms:
                r = rooms[0]
                add(f, "look", r["name"], m, "enter", near=list(C.row_cell(r, x, y, anyway=True)))
        elif kind == "routed":
            e = d.get("event")
            at = d.get("at") or (jobs[e][:3] if e in jobs else None)     # (at: a trigger that was asked for by its cell)
            if at:
                m, x, y = at
                hit = _tied(seed, m, x, y, event=e)
                if hit:
                    add(f, "routed", hit[0]["name"], m, hit[1], [e], entry=hit[2], at=(x, y))
    for i, c in enumerate(out):
        c["id"] = f"c{i:04d}"
    return out


def start_cases(seed, plays, evidence=None, jobs=None):
    """[case] of the game's party module's plays [(event, Start)]: the event from the trigger that starts it, from that
    start state. evidence: a play it has the answer to is left out; a chain of plays stays whole or goes whole."""
    evidence, asked, out = evidence or {}, {}, []
    ev = Events(seed)
    for e, start in plays:
        if e not in asked:
            asked[e] = cases(seed, [finding("snes", "asked", f"event:{e}", "high", "", event=e)], {}, jobs)[:1]
        for base in asked[e]:
            mine = {c[1:] for c in base.get("set") or ()}
            sets = sorted((base.get("set") or []) + [f"{'+' if v else '-'}{b}" for b, v in start.bits.items() if str(b) not in mine])
            raw = json.dumps([VERSION, start.text(), sorted(start.bits.items()), [ev.bytes_of(x).hex() for x in sorted(ev.calls(e))]])
            out.append(dict(base, key=f"start/{start.name}/event:{e}", kind="start", set=sets, start=start.name, words=start.options(),
                            text=start.text(), keep=bool(start.after), after=list(start.after), down=list(start.down),
                            content=hashlib.sha256(raw.encode()).hexdigest()[:12]))
    known = {c["start"] for c in out if c["start"].startswith("chain") and (evidence.get(c["key"]) or {}).get("content") != c["content"]}
    return [c for c in out if c["start"] in known or (evidence.get(c["key"]) or {}).get("content") != c["content"]]


def start_bits(records, marker, events):
    """The flags the SNES run of a case's first recorded event started from (the marker's own bit cleared)."""
    for e in events:
        bits = (records.get(e) or {}).get("start_bits")
        if bits:
            b = bytearray.fromhex(bits)
            b[marker >> 3] &= ~(1 << (marker & 7)) & 0xFF
            return b.hex()
    return None


# --- the batch -------------------------------------------------------------------------------------------------------

START = ["titlesettle",
         "until host: hosting 90 check snesev host every 2",
         "newgame",
         r"until \[snesev\] start: New Game on map \d+ 120 check logfile",
         # the window that has the player name the hero, on a build that has one (a build without passes both)
         "until (naming: entered|unknown command) 120 check naming Butz every 2",
         "until (naming: closed|unknown command) 40 check naming every 2 repeat press action",
         "until done: 150 check snesev status every 2 repeat press action",
         r"until scene field; map \d+;(?!.*title window) 90 every 2 repeat press action",
         "sleep 3", "skipmsg on", "keepalive on", "kitshops off", "snesev walk base"]
FAIL = r"walk error|error: snesev|error: walk"


def batch(name, port_dir, dll, todo, bits, per_launch=150, saves=None, seconds=90):
    """A tools/test_batch.py batch: the port installed on the host build (the workshop's tools/ff5_port_check.py
    setup, which a remote machine's runner turns into its own install), a New Game, the cases. bits: {case id: hex}."""
    runs, k = [], 0
    while k < len(todo):
        # (a chain of plays stays in one launch, one longer than the limit too)
        ends = [n for n in range(k + 1, len(todo) + 1) if n == len(todo) or not todo[n].get("keep")]
        n = max((n for n in ends if n <= k + per_launch), default=ends[0])
        part, k = todo[k:n], n
        reqs = [{"id": "walk-start", "from": "the port's New Game, past its opening: the base every case starts from",
                 "steps": START, "pass": ["walk base: map"], "fail": r"Exception|\[Error", "keep_going": False}]
        for c in part:
            cmd = f"snesev walk start {c['id']} {c['map']} {c['point']} {c['snes_map']} {c['target']} secs={seconds}"
            if bits.get(c["id"]):
                cmd += f" bits={bits[c['id']]}"
            if c.get("set"):
                cmd += " set=" + ",".join(c["set"])
            if c.get("face") is not None:
                cmd += f" face={c['face']}"
            if c.get("gil"):
                cmd += f" gil={c['gil']}"
            for word in () if c.get("keep") else c.get("words") or ():
                cmd += " " + word
            if c.get("keep"):
                cmd += " keep"
            if c.get("near"):
                cmd += f" near={c['near'][0]},{c['near'][1]}"
            reqs.append({"id": c["id"], "from": f"{c['kind']}: {c['key']}",
                         "steps": [cmd, f"until walk (done|error) {c['id']} {seconds * 3 + 60} check snesev walk status every 0.5"],
                         "pass": [f"walk done {c['id']} "], "fail": FAIL})
        run = {"name": f"{name}-{len(runs) + 1}", "kind": "kit", "game": "ff5", "graphics": True, "reuse": False,
               "minutes": int(6 + len(part) * 0.35), "reqfile": "battleoptions_test.request",
               "setup": [["python", "tools/ff5_port_check.py", "setup", port_dir.replace("\\", "/"), dll.replace("\\", "/")]],
               "undo": [["python", "tools/ff5_port_check.py", "undo", port_dir.replace("\\", "/")]],
               "requests": reqs}
        if saves:
            run["set"] = {"savesandbox": saves.replace("\\", "/")}
        runs.append(run)
    return {"name": name, "mod": "none",
            "about": "generated by the port audit's walker (kit tools/audit/walker.py): edit the generator, not this file",
            "runs": runs}


# An error the remaster logs by itself in any scene a button is pressed in: its check for something to talk to asks the
# party's own scene figures for data they don't have. Nothing comes of it.
HARMLESS_ERROR = "FieldPlayerKeyController"


def _error(block):
    """"logged ..." for an error's lines in a log, or None (no error, or the one that means nothing)."""
    if not block or any(HARMLESS_ERROR in x for x in block):
        return None
    said = next((x for x in block if "Exception: " in x), block[0]).strip()
    where = next((x.strip() for x in block[1:] if x.lstrip().startswith("at ")), "")
    return "logged " + (said.split("] ", 1)[-1].split("Il2CppException: ")[-1][:110] + " " + where.split(" (")[0].split(" [0x")[0][:110]).strip().replace("; ", ", ")


def read_log(path):
    """{case id: [record lines]} from a run's log (the game's lines "[walk] walk done ID | line; line"), with the first
    error the game logged while the case ran ("logged ...": its words, and where it came from)."""
    out, error, block = {}, None, None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("["):
                error, block = error or _error(block), [line] if line.startswith("[Error") else None
            elif block is not None:
                block.append(line)
            if "[walk] walk " not in line:
                continue
            m = DONE.search(line.rstrip())
            if m:
                out[m.group(2)] = (["error " + m.group(3)] if m.group(1) == "error" else
                                   [x.strip() for x in m.group(3).split("; ") if x.strip()])
                if error:
                    out[m.group(2)].append(error)
                error = None
    return out


# --- verdicts --------------------------------------------------------------------------------------------------------

def game_shape(lines):
    """A game record as what it leaves, in compare.shape's terms, plus the remaster's own flags and how it started."""
    out = {"bits": {}, "map": None, "fights": 0, "items": {}, "got": [], "gil": 0, "party": [], "prflags": [],
           "stuck": None, "how": "", "scripts": [], "near": "", "seconds": 0.0, "here": None,
           "members": None, "cell": None, "down": set(), "up": set(), "placeless": [], "logged": None}
    for line in lines:
        p = line.split()
        if not p:
            continue
        if p[0] == "bit":
            out["bits"][int(p[1][1:], 16)] = 1 if p[1][0] == "+" else -1
        elif p[0] == "map":
            out["map"] = int(p[1])
        elif p[0] == "battle":
            out["fights"] += 1
        elif p[0] == "item":
            out["items"][int(p[1])] = int(p[2])
        elif p[0] in ("job", "spell", "ability", "taught") and p[1][0] == "+":
            # (taught: an ability by its content id, the kit's own list of those a reward gave)
            out["got"].append(("ability" if p[0] == "taught" else p[0], int(p[1][1:])))
        elif p[0] == "gil":
            out["gil"] = int(p[1])
        elif p[0] == "party":
            out["party"].append(p[1])
        elif p[0] in ("prflag", "chest"):
            out["prflags"].append(" ".join(p))
        elif p[0] in ("stuck", "error", "unsettled", "held"):
            out["stuck"] = out["stuck"] or line         # (held battle: a fight its own script holds, ended by force)
        elif p[0] in ("routed", "own", "absent", "hidden", "entered"):
            out["how"] = (out["how"] + ", " if out["how"] else "") + line
        elif p[0] == "script":
            out["scripts"].append(p[1])
        elif p[0] == "members":
            out["members"] = [int(v) for v in line.partition(" ")[2].split(",") if v]
        elif p[0] == "cell":
            out["cell"] = p[1]
        elif p[0] in ("down", "up"):
            out[p[0]].add(int(p[1]))
        elif p[0] == "placeless":
            out["placeless"].append(int(p[1]))
        elif p[0] == "logged":
            out["logged"] = line
        elif p[0] == "near":
            out["near"] = line
        elif p[0] == "here" and len(p) > 2:
            out["here"] = (int(p[1]), p[2] == "owned")
        elif p[0] == "seconds":
            out["seconds"] = float(p[1])
    return out


def _gave(g):
    """What a game record gave or took that a player would notice, as text ('' = nothing)."""
    out = []
    if g["items"]:
        out.append("items " + ", ".join(f"{c}x{n:+d}" for c, n in sorted(g["items"].items())))
    if g["gil"]:
        out.append(f"gil {g['gil']:+d}")
    if g["got"]:
        out.append(", ".join(f"{k} {n}" for k, n in g["got"]))
    if g["party"]:
        out.append("party " + " ".join(g["party"]))
    if g["fights"]:
        out.append(f"{g['fights']} fight(s)")
    if g["map"] is not None:
        out.append(f"ends on PR map {g['map']}")
    if g["stuck"]:
        out.append(g["stuck"])
    return "; ".join(out)


def _snes_maps(seed, pr_map):
    room = seed.rooms().get(pr_map)
    return {m for m, _row in seed.snes_maps_of().get(room, [])}


def read_bits(seed):
    """The flags any of the port's case lists goes by."""
    out = set()
    for row in seed.pkg["entries"].values():
        for conds, _ev in row.get("cases", []):
            for c in conds or []:
                if isinstance(c, list) and len(c) == 2 and isinstance(c[0], int):
                    out.add(c[0])
    return out


def rewards_of(seed, e):
    """[(kind, value)] the reward commands of an event (and of those it calls) name, from the port's slot table."""
    slots = {s["n"]: s for s in seed.report.get("slots", [])}
    rows = [slots[n] for n in Events(seed).effects(e).rewards if n in slots]
    return [(s["kind"], s["value"]) for s in rows if s["kind"]]


def through_door(seed, case, g):
    """Whether the game's party left through an SNES exit on the trigger's own cell: with a door there too (a PASS
    row), the exit takes the party once the event is over, and the SNES record ends with the event."""
    from snes_event_common import PASS
    m, at, here = str(case.get("snes_map")), case.get("at"), g["here"]
    return bool(at and here and here[0] in ((seed.pkg.get("exits") or {}).get(m) or ())
                and any(t[1:3] == list(at) and t[7:8] == [PASS]
                        for r in seed.pkg["maps"].get(m, {}).get("rooms", []) for t in r["triggers"]))


def against_snes(seed, g, rec, home, reads, rewards=(), case=None):
    """[difference] between a game record and an SNES record of one event. home: the SNES map the game played it on (the
    record can be of the same event on another map: its "map"). rewards: what the event's own commands give
    (rewards_of): with a fight, the two records also hold what each game's fight dropped and taught, so there the
    event's rewards are looked for in the game's record instead of the two compared whole. case: what the walker
    was asked (its flags and gil the SNES run may not have had, the trigger's cell; swaps: the event changes the party;
    chance: it goes by a draw, a monster in a chest or none; trades: it opens an inn or a shop)."""
    case = case or {}
    s = compare.shape(rec["trace"], False)
    if s["stuck"]:
        return None
    out = []
    held = "held" in (g["stuck"] or "")
    if g["stuck"] and not held:
        out.append(g["stuck"])
    if s["fights"] != g["fights"] and not case.get("chance"):
        out.append(f"the SNES fights {s['fights']} time(s), the game {g['fights']}")
    items = seed.pkg.get("items") or {}
    want = {int(items[str(i)]) for kind, i in s["got"] if kind == "item" and str(i) in items}
    # (a key item is a flag on the SNES and content in the remaster: the flags below compare it, not the bag)
    bag = {int(v) for v in items.values()}
    have = {c for c, n in g["items"].items() if n > 0 and (c in bag or not bag)}
    fought = s["fights"] or g["fights"]         # (what a fight drops and teaches isn't the event's)
    if fought or case.get("trades"):            # (nor what was bought in a shop)
        want = {int(items[str(v)]) for k, v in rewards if k == "item" and str(v) in items}
        have &= want
    if case.get("swaps"):           # (members who leave or join take their gear out of the count and bring it back)
        have &= want
    if want != have:
        out.append(f"the SNES gives content {sorted(want) or 'nothing'}, the game {sorted(have) or 'nothing'}")
    count = lambda rows, kind: sum(1 for k, _ in rows if k == kind)      # noqa: E731
    for kind in ("job", "spell", "ability"):
        a, b = count(s["got"], kind), count(g["got"], kind)
        if kind == "ability":           # the remaster keeps a spell as an ability too: one of each per spell learned
            b = max(0, b - count(g["got"], "spell"))
        if fought:
            a = count(rewards, kind)
            b = min(a, b)
        if a != b:
            out.append(f"the SNES gives {a} {kind}(s), the game {b}")
    paid = case.get("gil") and g["gil"] < s.get("gil", 0) < 0
    if not s["fights"] and not g["fights"] and s.get("gil", 0) != g["gil"] and not paid and not case.get("trades"):
        out.append(f"the SNES party's gil changes by {s.get('gil', 0)}, the game's by {g['gil']}")
    # the SNES names a map by the id it loads under (the package's loads_as)
    ids = {int(k): i for k, i in (seed.pkg.get("loads_as") or {}).items()}
    home, began = ids.get(home, home), rec.get("map", home)
    smap = None if s["map"] == ids.get(began, began) else s["map"]
    if smap is None and g["map"] is not None and not through_door(seed, case, g) and home not in _snes_maps(seed, g["map"]):
        out.append(f"the SNES stays on map {home}, the game ends on PR map {g['map']}")
    elif smap is not None and g["map"] is None:
        out.append(f"the SNES ends on map {smap}, the game stays in its room")
    elif smap is not None and smap not in _snes_maps(seed, g["map"]):
        out.append(f"the SNES ends on map {smap}, the game on PR map {g['map']} "
                   f"({seed.rooms().get(g['map'])}: SNES map(s) {sorted(_snes_maps(seed, g['map'])) or 'none'})")
    # the room is the right one, but it stands for several SNES maps: the game must be on the SNES's one, or the
    # triggers the player meets next are another map's (or nobody's)
    if smap is not None and g["here"] and g["map"] is not None and ids.get(g["here"][0], g["here"][0]) != smap \
            and smap in _snes_maps(seed, g["map"]):
        owned = set(seed.pkg.get("owned") or [])
        if (smap in owned) != g["here"][1] or smap in owned:
            out.append(f"the SNES ends on map {smap} ({'the mod runs its triggers' if smap in owned else 'not the mod’s'}), "
                       f"the game's room stands for map {g['here'][0]} "
                       f"({'the mod runs its triggers' if g['here'][1] else 'the remaster’s own objects'})")
    # (not the flags the game clears by itself with the party's next step or map: one record ends before it, one after)
    brief = {b for k in ("step_clears", "load_clears") for b in seed.dl.get(k) or ()}
    # (nor a flag the event leaves as it was when the game's began: set and cleared again, or set for the case)
    start = bytes.fromhex(rec.get("start_bits") or "")
    first = {n: bool(start[n >> 3] >> (n & 7) & 1) for n in s["bits"] if n >> 3 < len(start)}
    first.update((int(b[1:]), b[0] == "+") for b in case.get("set") or ())
    same = {n for n, d in s["bits"].items() if first.get(n) == (d > 0)}
    lost = sorted(n for n, d in s["bits"].items() if n in reads - brief - same and g["bits"].get(n) != d)
    if lost:
        out.append("flag(s) the port's triggers go by, changed on the SNES and not in the game: "
                   + ", ".join(f"{'+' if s['bits'][n] > 0 else '-'}{n:03X}" for n in lost[:10]))
    if held and (out or not (s["bits"] or rewards or smap is not None)):
        # (with something of the event's to see after the fight, and all of it seen, the fight's end was no matter)
        out.insert(0, g["stuck"] + " (ended by force, not won: what the event gives after the fight wasn't seen)")
    return out


def party_differs(g, rec, case, full=None):
    """[difference] in who is there at the end between a game record and an SNES record from the same start state. full:
    the game's record of the same event from the New Game's party: both leave the party on the same cell."""
    out = []
    if g["placeless"]:
        out.append("with the player and in no place of the party: " + ", ".join(map(str, g["placeless"])))
    if g["logged"]:
        out.append("the game " + g["logged"])
    if rec.get("party") is not None and g["members"] is not None and rec["party"] != g["members"]:
        out.append(f"the SNES party is {rec['party']} at the end, the game's {g['members']}")
    if rec.get("down") is not None and g["members"] is not None and not g["fights"]:
        down = sorted((set(case.get("down") or ()) | g["down"]) - g["up"] & set(g["members"]))
        if down != sorted(rec["down"]):
            out.append(f"knocked out at the end on the SNES: {rec['down'] or 'nobody'}, in the game: {down or 'nobody'}")
    if full and full["cell"] and g["cell"] and full["map"] == g["map"] and full["cell"] != g["cell"]:
        out.append(f"the party ends at {g['cell']}, from the New Game's party at {full['cell']}")
    return out


def unplayed(lines):
    """Whether the game never got to the case, held by what the case before left (a battle the walker couldn't end, a
    screen over the field): no record, the case is the next walk's."""
    return any(x.startswith(("error the game is held", "stuck on entering: no field map")) for x in lines)


def judge(seed, case, lines, records, reads, full=None):
    """("harmless" | "confirmed", why) for one case's record. full: party_differs'."""
    g = game_shape(lines)
    gave = _gave(g)
    how = g["how"] or "nothing said"
    if lines and lines[0].startswith("error"):
        return "confirmed", f"the walker failed: {lines[0]}"
    if case["kind"] in ("live", "enter"):
        if "routed" in how and not g["stuck"]:
            return "harmless", f"in the game the router gives it to the mod's event ({how})"
        if gave:
            return "confirmed", f"in the game ({how}{'; ' + ', '.join(g['scripts']) if g['scripts'] else ''}): {gave}"
        flags = f"; the remaster's flags {', '.join(g['prflags'][:4])}" if g["prflags"] else ""
        return "harmless", f"in the game ({how}) nothing is given, fought or left{flags}"
    if case["kind"] == "look":
        return "confirmed", f"in the game nothing answers on the cell ({g['near'] or 'no object list'})"
    if "routed" not in how:
        return "confirmed", f"in the game ({how}) no event of the mod's answered"
    best = None
    for e in case["events"]:
        rec = records.get(e)
        if not rec:
            continue
        home = case["snes_map"]
        ev = Events(seed)
        case = dict(case, swaps=bool(ev.effects(e).party), chance=ev.by_chance(e), trades=ev.trades(e))
        diffs = against_snes(seed, g, rec, home, reads, rewards_of(seed, e), case)
        if diffs is None:
            continue
        if case["kind"] == "start":
            diffs += party_differs(g, rec, case, full)
        if best is None or len(diffs) < len(best[1]):
            best = (e, diffs)
    if best is None:
        return "confirmed", f"no SNES record to set it against; in the game ({how}): {gave or 'nothing'}"
    e, diffs = best
    if not diffs:
        return "harmless", f"in the game ({how}) it leaves what the SNES event {e} leaves ({gave or 'nothing given'})"
    return "confirmed", f"in the game ({how}) against SNES event {e}: " + "; ".join(diffs)


# --- evidence --------------------------------------------------------------------------------------------------------

def load(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("walked", {})


def save(path, walked):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"about": "What the port audit's walker saw in the game, per finding (kit tools/audit/walker.py; "
                            "docs/port-audit.md). `content` is the finding's digest when it was walked: an entry "
                            "counts while the audit still words the finding the same.",
                   "walked": dict(sorted(walked.items()))}, f, indent=1, ensure_ascii=False)
        f.write("\n")


def valid(evidence, f):
    """The evidence for a finding as it is worded now, or None. Two ports can word one finding two ways (a legacy
    seed's events aren't the website's): an entry keeps the other wordings' evidence under "others"."""
    e = evidence.get(f["key"])
    c = content(f)
    if not e:
        return None
    return e if e.get("content") == c else next((o for o in e.get("others", []) if o.get("content") == c), None)


AT_THE_END = ("members ", "down ", "cell ", "map ", "stuck ")       # what a start state's evidence keeps of a good play


def record(evidence, done, port_name, tools):
    """Evidence from judged cases: [(case, lines, verdict, why)]. A finding with several cases is harmless when one of
    them is (one of the objects on the cell does the mod's event)."""
    by = {}
    for case, lines, verdict, why in done:
        by.setdefault(case["key"], []).append((case, lines, verdict, why))
    for key, rows in by.items():
        rows.sort(key=lambda r: r[2] != "harmless")
        case, lines, verdict, why = rows[0]
        new = {"verdict": verdict, "why": why, "kind": case["kind"], "content": case["content"],
               "seen": [x for x in lines if x.startswith(AT_THE_END)] if case["kind"] == "start" and verdict == "harmless" else
                       [x for x in lines if not x.startswith("seconds")][:14 if case["kind"] != "start" else None], "port": port_name,
               "tools": tools, "date": datetime.date.today().isoformat()}
        old = evidence.get(key)
        if old and old.get("content") != new["content"]:      # another port's wording of the finding: both stand
            rest = [{k: v for k, v in old.items() if k != "others"}] + old.get("others", [])
            new["others"] = [o for o in rest if o.get("content") != new["content"]][:3]
        elif old and old.get("others"):
            new["others"] = old["others"]
        evidence[key] = new
    return evidence


def after(path):
    """The gate's hook (Profile.after): a port's findings with the evidence applied."""
    def apply(port, findings):
        evidence = load(path)
        out, harmless = [], []
        for f in findings:
            e = valid(evidence, f) if f["severity"] in ("high", "medium") else None
            if not e:
                out.append(f)
            elif e["verdict"] == "harmless":
                harmless.append(f["key"])
            else:
                out.append(dict(f, severity="high", text=f"{f['text']} WALKED ({e['port']}, {e['date']}): {e['why']}",
                                detail=dict(f.get("detail") or {}, walked=e["seen"])))
        if harmless:
            out.append(finding("walker", "harmless", "all", "info",
                               f"{len(harmless)} candidate(s) the game showed harmless (data/audit/walker.json)",
                               keys=sorted(harmless)))
        return out
    return apply


# --- one command -----------------------------------------------------------------------------------------------------

@lru_cache(maxsize=None)
def host_dll(workshop, kit_plugin, out, target="battleoptions-ff5@main"):
    """The host build with this kit's sources (the workshop's kit.py build-all) -> the DLL's path."""
    r = subprocess.run([sys.executable, os.path.join(workshop, "tools", "kit.py"), "build-all", "--only", target,
                        "--kit-src", kit_plugin, "--out", out], cwd=workshop, capture_output=True, text=True)
    dll = os.path.join(out, target, "bin", "BattleOptions.PR.dll")
    if r.returncode or not os.path.exists(dll):
        raise SystemExit("walker: the host build failed:\n" + (r.stdout + r.stderr)[-1500:])
    return dll


def run_batch(workshop, path, machine, wait=180):
    """Run a batch on a test machine through the workshop's runner -> [run log paths] (from its report)."""
    logs = os.path.join(workshop, "build", "test_logs")
    before = set(os.listdir(logs)) if os.path.isdir(logs) else set()
    # --stale 2: a test game still up in this lane when this runner holds the machine is a walk that was stopped
    cmd = [sys.executable, os.path.join(workshop, "tools", "remote_batch.py"), "--machine", machine, "--no-reuse",
           "--wait", str(wait), "--stale", "2", path]
    r = subprocess.run(cmd, cwd=workshop, capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = (r.stdout + r.stderr)[-1200:]
    out = []
    with open(path, encoding="utf-8") as f:
        runs = [r["name"] for r in json.load(f)["runs"]]
    for f in sorted(set(os.listdir(logs)) - before):
        # this batch's own runs: other batches write their logs here while it waits its turn
        if f.endswith(".log") and any(f"_{r}@" in f or f"_{r}." in f for r in runs):
            out.append(os.path.join(logs, f))
    return out, tail


def asked_triggers(seed, triggers):
    """[finding] for triggers asked for by their place ((SNES map, x, y): any the router answers, through an object
    or by cell): each played from that trigger, against the SNES record of the event of its case list that does the
    most. Kept under "snes/asked/trigger:M:X,Y"."""
    ev = Events(seed)
    out = []
    for m, x, y in triggers:
        rows = [row for r in seed.pkg["maps"].get(str(m), {}).get("rooms", []) for row in answered(seed, r) if row[1:3] == (x, y)]
        for entry in sorted({row[3] for row in rows}):
            for e in (target_event(seed, ev, entry) or sorted(ev.entry_events(entry))[:1]):
                out.append(finding("snes", "asked", f"trigger:{m}:{x},{y}:{e}", "high",
                                   f"the trigger at ({x},{y}) of SNES map {m}, event {e}: played because it was asked for",
                                   event=e, at=[m, x, y]))
    return out


LIVE_KEY = re.compile(r"native/(?:live-reward|live-scene|ported-reward)/(?P<room>[^:]+):[^:]+:e(?P<entity>\d+)$")


def recheck_cases(seed, evidence, listed):
    """[case] for the remaster's own scripts the walker saw running (a confirmed native/live-* finding) and the audit no
    longer lists: the object started again, once per thing the package now says of it. Tied to a trigger: the event of
    its case list that does the most, set against the SNES's record. Cut, or tied to a trigger with no event at all (the
    mod emptied it): nothing may happen."""
    ev, ids, rows_of, out, seen = Events(seed), seed.room_ids(), {}, [], set()
    for m, d in seed.pkg["maps"].items():
        if int(m) in seed.owned:
            for r in d["rooms"]:
                rows_of.setdefault(r["name"], []).append((int(m), r))
    for key, e in sorted(evidence.items()):
        k = LIVE_KEY.match(key)
        if not k or e["verdict"] != "confirmed" or key in listed or k["room"] not in ids:
            continue
        room, entity = k["room"], int(k["entity"])
        near = next(([o["x"], o["y"]] for o in seed.room_objects(room) if o["props"].get("entity_id") == entity), None)

        def add(kind, m, events=(), entry=None):
            if (key, kind, tuple(events)) in seen:
                return
            seen.add((key, kind, tuple(events)))
            c = {"key": key, "content": "", "kind": kind, "room": room, "map": ids[room], "point": _point(seed, room),
                 "snes_map": m, "target": f"e{entity}", "events": list(events), "near": near, "cell": None, "text": key}
            if entry is not None:
                c["set"], c["face"] = conditions(seed, entry, list(events))
                c["set"] = sorted(set(c["set"]) | set(shown(seed, m, entry)))
            out.append(c)
        for m, r in rows_of.get(room, []):
            if entity in r.get("cut", ()):
                add("live", m)
            for t in r["triggers"]:
                if t[6] == entity:
                    played = target_event(seed, ev, t[3])
                    if played:
                        add("routed", m, played, t[3])
                    else:
                        add("live", m)
    return out


def left_alone(seed, evidence, listed):
    """{key: [SNES maps]} of the confirmed scripts of this port the audit no longer lists because their room stands
    only for maps the mod left as the original has them: there the remaster's own script is the port."""
    maps = seed.snes_maps_of()
    out = {}
    for key, e in evidence.items():
        k = LIVE_KEY.match(key)
        if k and e["verdict"] == "confirmed" and e.get("port") == seed.name and key not in listed:
            ms = [m for m, _r in maps.get(k["room"], [])]
            if ms and not set(ms) & set(seed.owned):
                out[key] = ms
    return out


def settle_rechecks(evidence, done):
    """The played rechecks put into the evidence: a script that no longer runs leaves it (the finding is gone from the
    audit and from the game), one that still does stays. An object the router gave to the mod's event is out too when
    that event then differs from the SNES's record: the difference is the event's, printed for whoever reads the walk,
    and no longer about the remaster's script.
    done: [(case, lines, verdict, why)] -> {key: [(verdict, why)]}."""
    def quiet(lines, verdict):
        how = game_shape(lines)["how"]
        return verdict == "harmless" or ("routed" in how and OWN not in how)
    out = {}
    for case, lines, verdict, _why in done:
        out[case["key"]] = out.get(case["key"], True) and quiet(lines, verdict)
    by = {}
    for case, _lines, verdict, why in done:
        by.setdefault(case["key"], []).append((verdict, why))
    for key, gone in out.items():
        if gone:
            evidence.pop(key, None)
    return by


def play_starts(profile, evidence_path, workshop, machine, image_of, cache, only=None, per_launch=150, dry=False,
                say=print, names=(), events=(), dll=None, logs=()):
    """The scenes that can depend on who is there, from the start states a player can arrive in (the profile's `party`
    module: party_ff5.plays), set against the SNES's records from the same states. names: only the start states whose
    name begins with one of these; events: only these scenes. only: ports by name, or port folders made before, played as
    they are (an older build's, to see a fault again) and kept out of the evidence. Kept as start/<state>/event:<N>.
    logs: the run logs of the same cases, played before: judged again, nothing is played."""
    done = []
    for port, given in _ports(profile, only):
        evidence = load(evidence_path)
        plays = [(e, s) for e, s in profile.party.plays(port)
                 if (not names or s.name.startswith(tuple(names))) and (not events or e in events or s.name.startswith("chain"))]
        jobs = compare.jobs(port)
        todo = start_cases(port, plays, {} if names or events else evidence, jobs)
        for i, c in enumerate(todo):
            c["id"] = f"c{i:04d}"
        if not todo:
            say(f"walker: {port.name}: no start state to walk")
            continue
        say(f"walker: {port.name}: {len(todo)} start(s): "
            + ", ".join(f"{k} {n}" for k, n in _count(re.split(r"[-\d]", c["start"])[0] for c in todo)))
        starts = {(s.name, e): s for e, s in plays}
        image = image_of(port)
        recs = profile.party.records(port, image, [(c["id"], c["events"][0], tuple(jobs[c["events"][0]][:3]), starts[c["start"], c["events"][0]],
                                                    [(b, tuple(jobs[b][:3])) for b in c["after"]]) for c in todo], cache, say=say) if image else {}
        marker = compare.snes.Rom(port, open(image, "rb").read()).marker if image else 0
        bits = {c["id"]: start_bits({c["events"][0]: recs.get(c["id"])}, marker, c["events"]) for c in todo if not c["keep"]}
        seen, tail, took, launches = _play(profile, port, workshop, machine, todo, bits, per_launch, dry, "-".join(["starts", *names]), dll, logs)
        if dry:
            continue
        evidence = load(evidence_path)      # (as it is now: another state's plays can have ended meanwhile)
        reads, full = read_bits(port), {} if given else {int(k.rpartition(":")[2]): game_shape(v["seen"]) for k, v in evidence.items()
                                                         if k.startswith("start/full/")}
        rows = []
        for c in todo:
            if c["id"] not in seen:
                continue
            if c["start"] == "full":
                full[c["events"][0]] = game_shape(seen[c["id"]])
            rec = recs.get(c["id"])
            rows.append((c, seen[c["id"]], *judge(port, c, seen[c["id"]], {c["events"][0]: rec} if rec else {}, reads,
                                                  full.get(c["events"][0]) if c["start"] != "full" and not c["keep"] else None)))
        if not given:
            save(evidence_path, record(evidence, rows, port.name, _tools(profile)))
        for c, lines, verdict, why in rows:
            if verdict != "harmless":
                say(f"walker: {port.name}: {c['key']} ({c['text']}): {why}\n    seen: " + "; ".join(lines))
        good = sum(1 for r in rows if r[2] == "harmless")
        say(f"walker: {port.name}: {len(rows)}/{len(todo)} start(s) answered in {took:.0f} s ({launches} launch(es)): "
            f"{good} as on the SNES, {len(rows) - good} not" + ("" if len(rows) == len(todo) else f"\n{tail}"))
        done += rows
    return done


def _count(names):
    out = {}
    for n in names:
        out[n] = out.get(n, 0) + 1
    return sorted(out.items())


def _tools(profile):
    from . import gate
    return gate.digest(profile.depends)


def _ports(profile, only):
    from . import gate
    made = [n for n in only or () if os.path.isdir(os.path.join(n, "port"))]
    for folder in made or gate.seeds(profile, only):
        yield profile.open(folder), folder in made


def _play(profile, port, workshop, machine, todo, bits, per_launch, dry, word="", dll=None, logs=()):
    """The cases played on the port -> ({case id: lines}, the runner's last words, seconds, launches). logs: read, instead."""
    import shutil
    import time
    if logs:
        return _seen(logs), "", 0, len(logs)
    work = os.path.join(profile.work, "walker")
    os.makedirs(work, exist_ok=True)
    # the port under the name its files carry (a Magicite folder's name is the port's), and a mark of this checkout:
    # another checkout's walk of the same port can be in the same machine's queue
    name = f"walk-{port.name}{'-' + word if word else ''}-{hashlib.sha256(os.path.abspath(work).lower().encode()).hexdigest()[:4]}"
    dest = os.path.join(work, "ports", port.name + ("-" + word if word else ""), profile.port_name)
    shutil.rmtree(os.path.dirname(dest), ignore_errors=True)
    shutil.copytree(port.port, dest)
    if not dry:
        dll = dll or host_dll(workshop, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "plugin", "PrKit"),
                       os.path.join(work, "dll"))
    doc = batch(name, dest, dll or "DLL", todo, bits, per_launch, saves=os.path.join(workshop, "build", "ff5_check", "saves"))
    path = os.path.join(work, name + ".json")
    with open(os.path.join(work, name + ".cases.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(todo, f, indent=1)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=1)
    if dry:
        return {}, "", 0, len(doc["runs"])
    t = time.time()
    logs, tail = run_batch(workshop, path, machine)
    return _seen(logs), tail, time.time() - t, len(doc["runs"])


def _seen(logs):
    seen = {}
    for log in logs:
        seen.update(read_log(log))
    return {k: v for k, v in seen.items() if not unplayed(v)}


def walk(profile, evidence_path, workshop, machine, image_of, cache, only=None, limit=None, per_launch=150, dry=False,
         say=print, events=(), triggers=(), recheck=False, dll=None):
    """Every port's unwalked candidates played, port by port (a later port only plays what the earlier ones didn't
    settle: most findings are the base's, the same in every seed). image_of(port) -> the port's SNES ROM or None.
    events: SNES events to play as well, finding or not (each from the trigger the SNES comparison starts it at), set
    against the SNES's record; what the game did is printed and kept under "snes/asked/event:N".
    recheck: only the confirmed scripts the audit no longer lists (recheck_cases), on every port asked for.
    dll: a host build made already (host_dll's), not built again."""
    from . import gate
    work = os.path.join(profile.work, "walker")
    os.makedirs(work, exist_ok=True)
    tools = gate.digest(profile.depends)
    stats = []
    for folder in gate.seeds(profile, only):
        port = profile.open(folder)
        evidence = load(evidence_path)
        found = []
        for a, fn in profile.audits.items():
            found += list(fn(port))
        jobs = compare.jobs(port)
        asked = [finding("snes", "asked", f"event:{e}", "high", f"event {e}: played because it was asked for", event=e)
                 for e in events]
        if recheck:
            listed = {f["key"] for f in found}
            alone = left_alone(port, evidence, listed)
            for key, ms in sorted(alone.items()):
                say(f"walker: {port.name}: {key}: its room stands for SNES map {', '.join(map(str, ms))}, which the mod "
                    f"left alone: the remaster's script is the port's")
                del evidence[key]
            if alone and not dry:
                save(evidence_path, evidence)
            todo = recheck_cases(port, evidence, listed)
            asked_again = {c["key"] for c in todo} | listed
            for key, e in sorted(evidence.items()):
                if LIVE_KEY.match(key) and e["verdict"] == "confirmed" and e.get("port") == port.name \
                        and key not in asked_again:
                    say(f"walker: {port.name}: {key}: neither listed by the audit nor playable again: nothing answers "
                        f"for it")
        else:
            todo = cases(port, found, evidence, jobs)
        if limit and len(todo) > limit:        # a sample across the kinds (a first try of a new setup)
            todo = todo[::len(todo) // limit][:limit]
        extra = cases(port, asked + asked_triggers(port, triggers), {}, jobs)
        for e in set(events) - {c["events"][0] for c in extra}:
            say(f"walker: {port.name}: event {e} can't be played: no PR object is tied to a trigger that starts it")
        todo += extra
        for i, c in enumerate(todo):
            c["id"] = f"c{i:04d}"
        if not todo:
            say(f"walker: {port.name}: nothing to walk")
            continue
        # the SNES records the cases are set against (the comparison's own, and any an unfired trigger adds)
        need = {e: jobs.get(e) or (c["snes_map"], *(c.get("cell") or [0, 0]), c["key"]) for c in todo for e in c["events"]}
        records, marker = {}, 0
        image = image_of(port) if need else None
        if need and image:
            records, marker = compare.snes_records(port, image, need, cache, say=say)
            for e, rec in records.items():
                rec["map"] = need[e][0]
        bits = {c["id"]: start_bits(records, marker, c["events"]) for c in todo if c["events"]}
        kinds = ", ".join(f"{k} {n}" for k, n in _count(c["kind"] for c in todo))
        say(f"walker: {port.name}: {len(todo)} case(s) ({kinds})")
        seen, tail, took, launches = _play(profile, port, workshop, machine, todo, bits, per_launch, dry, dll=dll)
        if dry:
            continue
        reads = read_bits(port)
        done = [(c, seen[c["id"]], *judge(port, c, seen[c["id"]], records, reads)) for c in todo if c["id"] in seen]
        again = [d for d in done if d[0]["content"] == ""]
        for key, rows in sorted(settle_rechecks(evidence, again).items()):
            for verdict, why in rows:
                say(f"walker: {port.name}: again: {key}: {verdict}: {why}")
        save(evidence_path, record(evidence, [d for d in done if d[0]["content"] != ""], port.name, tools))
        n = {v: sum(1 for d in done if d[2] == v) for v in ("harmless", "confirmed")}
        play = sum(game_shape(d[1])["seconds"] for d in done)
        say(f"walker: {port.name}: {len(done)}/{len(todo)} case(s) answered in {took:.0f} s ({play:.0f} s of cases, "
            f"{launches} launch(es)): {n['harmless']} harmless, {n['confirmed']} confirmed"
            + ("" if len(done) == len(todo) else f"\n{tail}"))
        for c, lines, verdict, why in done:
            if c["key"].startswith("snes/asked/"):
                say(f"walker: {port.name}: {c['key']}: {verdict}: {why}\n    seen: " + "; ".join(lines))
        stats.append({"port": port.name, "cases": len(todo), "answered": len(done), "seconds": round(took),
                      "launches": launches, **n})
    with open(os.path.join(work, "last.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(stats, f, indent=1)
    return stats
