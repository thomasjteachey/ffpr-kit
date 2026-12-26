"""Who is there: FF V's scenes that can depend on the party, the parties a player can bring to them, and the SNES's side of
such a start (docs/port-audit.md, "Start states").

The walker's cases start from a New Game's party, all four and well. A scene that moves, shows, hides, adds or removes a
character by name can go another way with another party, so those scenes are played from the others too. Everything here
is read from the port's package: a scene is on the list for what its commands do, not for what the story says of it.

Characters are named by the remaster's status ids (1 Bartz, 2 Lenna, 3 Galuf, 4 Faris, 5 Krile). The SNES keeps the party
as four records, one of them Galuf's and Krile's together (the event command B7 turns his into hers), 0x50 bytes each:
the first byte has the character in bits 0-2 and "not with the party" in bit 6.
"""
import hashlib
import json
import os
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache

from .events import Events, answered

BARTZ, LENNA, GALUF, FARIS, KRILE = 1, 2, 3, 4, 5
NAMES = {BARTZ: "Bartz", LENNA: "Lenna", GALUF: "Galuf", FARIS: "Faris", KRILE: "Krile"}
FULL = (BARTZ, LENNA, GALUF, FARIS)             # a New Game's, in the order both games keep them
SNES_CHAR = {BARTZ: 0, LENNA: 1, GALUF: 2, FARIS: 3, KRILE: 4}
STATUS_OF = {v: k for k, v in SNES_CHAR.items()}
RECORDS = (0x0500, 0x0550, 0x05A0, 0x05F0)      # the four records: who, and with the party or not
WOUNDS = 0x1A                                   # in a record: the lasting statuses
ABSENT, WHO, KNOCKED_OUT = 0x40, 0x07, 0x80
JOIN, LEAVE, STATUS_SET = 0xB7, 0x80, 0xBB

# The Fork Tower: the party splits at its gate and nothing lets a part of it out again (no Exit, no warp item; the gate's own
# cell asks whether to give up and brings everybody back)
TOWER = range(393, 414)

# commands that ask or change something of one character, by their dialect names
OF_ONE = ("hp", "mp", "status_set", "status_remove", "status_toggle", "char_data", "who_acts", "name_menu")


class Start:
    """How a player arrives: who is there (in order), who of them is knocked out, who walks for them, the flags that
    party goes with ({bit: 0|1}: what the scene that made it leaves), and the scenes played right before with nothing put
    back between ((): from the base state)."""

    def __init__(self, name, party=FULL, down=(), leader=None, bits=None, after=()):
        self.name, self.party, self.down, self.leader = name, tuple(party), tuple(down), leader
        self.bits, self.after = dict(bits or {}), tuple(after)

    def options(self):
        """The walker's words for it (snesev walk start ... party= down= leader=)."""
        out = ["party=" + ",".join(map(str, self.party))]
        if self.down:
            out.append("down=" + ",".join(map(str, self.down)))
        if self.leader:
            out.append(f"leader={self.leader}")
        return out

    def snes(self):
        """The event commands that bring a New Game's party there on the SNES. (Who walks for the party is no part of
        the SNES's record of it, and the order of the records never changes.)"""
        out = bytearray()
        if KRILE in self.party:
            out += bytes((JOIN, 0x08 | SNES_CHAR[KRILE]))
        here = {GALUF if c == KRILE else c for c in self.party}
        for c in FULL:
            if c not in here:
                out += bytes((JOIN, LEAVE | SNES_CHAR[KRILE if c == GALUF and KRILE in self.party else c]))
        for c in self.down:
            out += bytes((STATUS_SET, SNES_CHAR[c], KNOCKED_OUT))
        return bytes(out)

    def text(self):
        out = ", ".join(NAMES[c] for c in self.party)
        if self.down:
            out += "; knocked out: " + ", ".join(NAMES[c] for c in self.down)
        if self.leader:
            out += f"; {NAMES[self.leader]} walks for the party"
        if self.after:
            out += "; straight from event " + ", ".join(map(str, self.after))
        return out


# --- the scenes ------------------------------------------------------------------------------------------------------

def _figures(seed, m, room=None):
    """{SNES object: status id} the package gives a character's figure on SNES map m."""
    d = seed.pkg["maps"].get(str(m), {})
    rows = [d] + [r for r in d.get("rooms", []) if room is None or r["name"] == room]
    out = {}
    for r in rows:
        for k, v in (r.get("entities") or {}).items():
            if -1000 < v < 0:
                out[int(k, 16)] = -v
    return out


def _moved(ev, c):
    """The SNES object a command moves, shows or hides by its number, or None."""
    row = ev.dl.get("operand_actions") or {}
    return c.op - row["first"] + row.get("obj_add", 0) if row and row["first"] <= c.op <= row["last"] else None


@lru_cache(maxsize=4)
def starters(seed):
    """{event: [(SNES map, kind, x, y, entry, conditions)]}: every trigger the router can start an event from."""
    out = defaultdict(list)
    for m, d in seed.pkg["maps"].items():
        if int(m) not in seed.owned:
            continue
        for r in d.get("rooms", []):
            for kind, x, y, entry in answered(seed, r):
                for conds, e in (seed.pkg["entries"].get(str(entry)) or {}).get("cases", []):
                    row = (int(m), kind, x, y, entry, conds)
                    if e and row not in out[e]:
                        out[e].append(row)
    return out


def touches(ev, e, figures):
    """[why] event e (with those it calls) can go by who is there: what it does to a named character. figures:
    _figures of the map it plays on."""
    out = defaultdict(set)
    for x in ev.calls(e):
        for c in ev.cmds(x):
            row = ev.ops.get(c.op) or {}
            name = row.get("name", "")
            if name == "party_change":
                b = ev.arg(c, "char")
                out["leaves" if b & LEAVE else "joins"].add(STATUS_OF.get(b & WHO))
            elif name in OF_ONE:
                who = ev.arg(c, "char")
                out[name].add(STATUS_OF.get(who) if who is not None else 0)
            elif _moved(ev, c) in figures:
                out["moves"].add(figures[_moved(ev, c)])
    return [f"{k} " + ", ".join(NAMES.get(w, "one of them") for w in sorted(v, key=lambda w: w or 0)) for k, v in sorted(out.items())]


def scenes(seed):
    """{event: {"why": [...], "at": [(SNES map, kind, x, y, entry, conditions)]}}: the events a trigger starts that can
    depend on who is there."""
    ev, out = Events(seed), {}
    for e, rows in sorted(starters(seed).items()):
        for row in rows:
            why = touches(ev, e, _figures(seed, row[0]))
            if why:
                s = out.setdefault(e, {"why": [], "at": []})
                s["at"].append(row)
                s["why"] += [w for w in why if w not in s["why"]]
    return out


# --- the parties -----------------------------------------------------------------------------------------------------

def command(records, b):
    """The four SNES records ((character, with the party) each) after party command `b`, as the ROM's own code has it."""
    c, out = b & WHO, list(records)
    at = next((i for i, (who, _here) in enumerate(out) if who == c or {who, c} == {2, 4}), None)
    if at is None:
        return tuple(out)
    who, _here = out[at]
    out[at] = (who, False) if b & LEAVE else (c if c == 4 else who, True)
    return tuple(out)


def members(records):
    """The status ids of those with the party, in the records' order."""
    return tuple(STATUS_OF[who] for who, here in records if here)


def _straight(ev, e, depth=0):
    """[Cmd] of event e with those of the events it calls in their place."""
    out = []
    for c in ev.cmds(e):
        out += _straight(ev, ev.arg(c, "event"), depth + 1) if ev.prim(c) == "call" and depth < 6 else [c]
    return out


def commands(ev, e):
    """[operand] of every party command event e runs."""
    return [ev.arg(c, "char") for c in _straight(ev, e) if (ev.ops.get(c.op) or {}).get("name") == "party_change"]


def _flags(conds):
    return {c[0]: int(bool(c[1])) for c in conds or [] if isinstance(c, list) and len(c) == 2 and isinstance(c[0], int)}


def _writes(ev, e):
    """{bit: 0|1} event e leaves, as far as a straight read tells."""
    return {ev.arg(c, "bit"): int(not ev.ops[c.op]["name"].endswith("clear")) for c in _straight(ev, e) if ev.prim(c) == "event_bit"}


def base_records(seed):
    """The four records past the seed's New Game event (with the option to start with Krile: she is there already)."""
    ev = Events(seed)
    rec = ((0, True), (1, False), (2, False), (3, False))
    for b in commands(ev, (seed.pkg.get("start") or {}).get("event") or 0):
        rec = command(rec, b)
    return rec


def startable(seed):
    """{event}: those a trigger can start in some order of play: the flags its case asks for can stand, by the events
    that write them, and an NPC's own switch can be on."""
    ev, st = Events(seed), starters(seed)
    init = seed.pkg.get("init_bits")
    raw = bytes.fromhex(init["hex"]) if init else b""
    on = {init["first"] + 8 * i + b for i, v in enumerate(raw) for b in range(8) if v >> b & 1}
    begun = _writes(ev, (seed.pkg.get("start") or {}).get("event") or 0)
    on = (on | {b for b, v in begun.items() if v}) - {b for b, v in begun.items() if not v}
    kept_on = set(on)               # (never cleared so far)
    switch = defaultdict(set)
    for m, d in seed.pkg["maps"].items():
        for n in d.get("npcs", []):
            switch[int(m), n[1], n[2], n[3]].add(n[4])
    out, before = set(), -1
    while len(out) + len(on) - len(kept_on) != before:
        before = len(out) + len(on) - len(kept_on)
        for e, rows in st.items():
            for m, kind, x, y, entry, conds in rows:
                if any(isinstance(c, list) and c and c[0] == "never" for c in conds or []):
                    continue
                if kind == "npc" and switch[m, x, y, entry] and not switch[m, x, y, entry] & on:
                    continue
                if all(b in on if v else b not in kept_on for b, v in _flags(conds).items()):
                    out.add(e)
                    for b, v in ev.effects(e).bits:
                        if v:
                            on.add(b)
                        else:
                            kept_on.discard(b)
                    break
    return out


def parties(seed):
    """[(party, in the tower, path)] and [(event, path before it)]: every party the seed's own party scenes can make of a
    New Game's, by the shortest way there, and every such scene with every party it can meet. A scene counts when the
    flags of its trigger can stand after the scenes before it; a flag only other scenes write is taken as open (the
    order of a seed's checks is)."""
    ev, st, can = Events(seed), starters(seed), startable(seed)
    acts = []
    for e, rows in sorted(st.items()):
        ops = commands(ev, e)
        if ops and e in can and not ending(ev, e):
            ways, here = {w in TOWER for w in ev.effects(e).warps if w is not None}, {r[0] in TOWER for r in rows} == {True}
            # (a scene of the tower's leaves the party in there unless it takes it out, any other leaves it where it is
            # unless it takes it in)
            acts.append((e, [_flags(r[5]) for r in rows], ops, _writes(ev, e), here, False not in ways if here else True in ways))
    ours = {b for a in acts for b in a[3]}
    begun = (base_records(seed), False, frozenset())
    way, meets, todo = {begun: ()}, {}, [begun]
    while todo:
        nxt = []
        for state in todo:
            rec, tower, bits = state
            for e, conds, ops, writes, in_tower, to_tower in acts:
                if tower and not in_tower or not any(all((b in bits) == bool(v) for b, v in c.items() if b in ours) for c in conds):
                    continue
                meets.setdefault((e, members(rec)), way[state])
                for b in ops:
                    rec = command(rec, b)
                now = (rec, to_tower or tower and not in_tower, frozenset(bits - {b for b, v in writes.items() if not v} | {b for b, v in writes.items() if v}))
                rec = state[0]
                if now not in way:
                    way[now] = way[state] + (e,)
                    nxt.append(now)
        todo = nxt
    made = {}
    for (rec, tower, bits), path in sorted(way.items(), key=lambda kv: len(kv[1])):
        made.setdefault((members(rec), tower), path)
    return [(p, tower, path) for (p, tower), path in made.items()], [(e, p, path) for (e, p), path in sorted(meets.items())]


# --- what the walker plays -------------------------------------------------------------------------------------------

def plays(seed):
    """[(event, Start)]: what `walk --starts` plays, in this order (a Start with `after` goes on from the play
    before it):

      full     every scene of `scenes` that a trigger can start, from the New Game's party: what the others are held to
      krile    the same with Krile where Galuf was
      trio     the same with Faris asleep at Tule's inn, Bartz knocked out and Lenna walking for the party
      tower    the Fork Tower's scenes, each with the parties its gate can have made
      chain    the party scenes one after another with nothing put back between, from a New Game to each party a seed can
               have and on to the scene that brings everybody back
    """
    ev, can, found, st = Events(seed), startable(seed), scenes(seed), starters(seed)
    made, meets = parties(seed)
    acts = {e for e, _p, _way in meets}
    todo = [e for e in sorted(set(found) | tower_scenes(seed)) if e in can and not ending(ev, e)]
    in_tower = {e for e in todo if {r[0] in TOWER for r in st[e]} == {True}}
    before = {(e, p): way for e, p, way in meets}
    begun = members(base_records(seed))
    out = [(e, Start("full", begun)) for e in todo]

    asked = {b for a in acts for r in st[a] for b in _flags(r[5])}

    def flags(way):
        bits = {}
        for e in way:
            bits.update(_writes(ev, e))
        return {b: v for b, v in bits.items() if b in asked}
    free = {p: way for p, tower, way in made if not tower}
    for name, want in (("krile", lambda p: KRILE in p and len(p) == 4), ("trio", lambda p: GALUF in p and len(p) == 3)):
        for party in [p for p in free if want(p) and p != begun]:
            down, leader = ((BARTZ,), LENNA) if name == "trio" else ((), None)
            for e in todo:
                if e in acts and (e, party) not in before:
                    continue                    # (that party can't meet it: its own flags say no)
                out.append((e, Start(name, party, down, leader, flags(free[party]))))
    split = [(p, way) for p, tower, way in made if tower]
    # (what changes the party is played from every party it can meet; the tower's other scenes from one, two and three)
    alone = {min((p for p, _w in split if len(p) == n), default=None) for n in (1, 2, 3)} | {(KRILE,)}
    for party, way in split:
        for e in sorted(in_tower):
            if (e, party) not in before if e in acts else party not in alone:
                continue
            out.append((e, Start("tower-" + "".join(map(str, party)), party, bits=flags(before.get((e, party), way)))))
    # each party's own way there, and back to a full one: by the first scene that brings everybody back, and by each of
    # them from the party with the longest way
    def homes(tower):
        return [e for e in sorted(acts) if commands(ev, e) and all(not b & LEAVE for b in commands(ev, e))
                and (e in in_tower and set(ev.effects(e).warps) - set(TOWER) if tower else e not in in_tower and not ev.effects(e).warps)]
    far = max((way for _p, _t, way in made), key=len)
    ways = [way + (h,) for p, tower, way in made if way and len(p) < 4 for h in (homes(tower) if way == far else homes(tower)[:1])]
    done = set()
    for first in ((), *(w for p, w in free.items() if KRILE in p and len(p) == 4 and w)):
        for way in ways:
            full = first + tuple(e for e in way if e not in first)
            if len(full) > 1 and full not in done:
                done.add(full)
                name = f"chain{len(done)}" + ("-krile" if first else "")
                out += [(e, Start(name, begun, after=full[:i])) for i, e in enumerate(full)]
    return out


def ending(ev, e):
    """Whether event e, or one it calls, goes to the credits: its last fights, minutes of scenes and the title screen
    behind them are no case among others (played on its own, to the title: port-audit.md)."""
    return any((ev.ops.get(c.op) or {}).get("name") == "cutscene" and ev.arg(c, "cutscene") == ev.EV.CREDITS
               for x in ev.calls(e) for c in ev.cmds(x))


def tower_scenes(seed):
    """{event}: every event a trigger of the Fork Tower's maps starts: a part of the party walks in there alone."""
    return {e for e, rows in starters(seed).items() if any(r[0] in TOWER for r in rows)}


# --- the SNES side ---------------------------------------------------------------------------------------------------

_ROMS = {}
CALL, LOAD_MAP, WAIT = 0xCD, 0xE0, 0x71
LONGEST = 10800                 # frames: a scene's time to its end (the recorder's own 90 s are short for a few)


def _rom(folder, vanilla, image):
    from . import snes_ff5 as snes
    from .model import Port

    class Rom(snes.Rom):
        """The recorder's ROM with a start state's commands behind the New Game's, and a wait behind the event: what its
        last commands change (most party commands are) is written before the marker says it ended."""
        lead = b""

        def scratch(self, event, m, x, y):
            self.intro, plain = self.intro + self.lead, self.intro
            self.free = self._free(len(self.intro) + 64)
            try:
                rom = super().scratch(event, m, x, y)
            finally:
                self.intro = plain
            end = self.free + len(plain) + len(self.lead) + 12       # (the map's load, the marker's set, a wait, the call)
            assert rom[end - 3] == CALL and rom[end] == 0xA5
            rom[end + 1:end + 5] = rom[end:end + 4]
            rom[end] = WAIT
            return rom

    with open(image, "rb") as f:
        return Rom(Port(folder, vanilla), f.read())


def _worker(args):
    from . import snes_ff5 as snes
    folder, vanilla, image, event, m, x, y, lead, path = args
    if folder not in _ROMS:
        _ROMS[folder] = _rom(folder, vanilla, image)
    rom = _ROMS[folder]
    rom.lead = lead
    rec = snes.record(rom, event, m, x, y, budget=LONGEST, log={a + k for a in RECORDS for k in (0, WOUNDS)})
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rec, f)
    return path


def _lead(ev, start, before):
    """The commands of a start on the SNES: the party's own, then the scenes before, each on its map. A scene with a
    fight in it stands there with its party and flag commands alone (nobody would win the fight for it)."""
    out = bytearray(start.snes())
    for e, (m, x, y) in before:
        if ev.effects(e).battles:
            out += b"".join(bytes((c.op,)) + c.args for c in _straight(ev, e)
                            if ev.prim(c) == "event_bit" or (ev.ops.get(c.op) or {}).get("name") == "party_change")
        else:
            out += bytes((LOAD_MAP, m & 0xFF, m >> 8, (x & 0x3F) | 0x80, y & 0x3F, 0, CALL, e & 0xFF, e >> 8))
    return bytes(out)


def records(seed, image, todo, cache, workers=None, say=print):
    """{key: SNES record} of [(key, event, (SNES map, x, y), Start, [(event before, its place)])], each with "party" (who
    is there at the end, in order), "down" (who of them is knocked out) beside the recorder's own lines. Kept in `cache`
    by the events' bytes and the start, as compare.snes_records keeps the plain ones."""
    from . import snes_ff5 as snes
    os.makedirs(cache, exist_ok=True)
    ev, jobs, paths = Events(seed), [], {}
    for key, e, (m, x, y), start, before in todo:
        lead = _lead(ev, start, before)
        raw = json.dumps([2, snes.event_key(seed, e, m), lead.hex(), [snes.event_key(seed, b, at[0]) for b, at in before]])
        paths[key] = os.path.join(cache, "start-" + hashlib.sha256(raw.encode()).hexdigest()[:20] + ".json")
        if not os.path.exists(paths[key]) and paths[key] not in [j[-1] for j in jobs]:
            jobs.append((seed.dir, seed.van, image, e, m, x, y, lead, paths[key]))
    if jobs:
        workers = workers or max(1, min(4, (os.cpu_count() or 4) // 2))
        say(f"snes: {len(jobs)} start(s) to record ({len(todo) - len(jobs)} kept), {workers} at a time")
        with ProcessPoolExecutor(max_workers=workers) as ex:
            list(ex.map(_worker, jobs))
    out = {}
    for key, e, (m, _x, _y), start, before in todo:
        with open(paths[key], encoding="utf-8") as f:
            rec = json.load(f)
        who = base_records(seed)
        at, ops = 0, start.snes()
        while at < len(ops):
            if ops[at] == JOIN:
                who = command(who, ops[at + 1])
            at += 2 if ops[at] == JOIN else 3
        for b, _at in before:
            for op in commands(ev, b):
                who = command(who, op)
        out[key] = dict(rec, map=m, event=e, **_party_of(rec["trace"], who, start.down))
    return out


def _party_of(trace, who, down):
    """{"party", "down"} at the end of a record: the start's, and what its probe lines changed."""
    who = [(ABSENT if not here else 0) | c for c, here in who]
    hurt = [KNOCKED_OUT if STATUS_OF.get(c & WHO) in down else 0 for c in who]
    for line in trace:
        p = line.split()
        if p[0] != "probe":
            continue
        at, now = int(p[2], 16), int(p[3].split("->")[1], 16)
        for i, a in enumerate(RECORDS):
            if at == a:
                who[i] = now
            elif at == a + WOUNDS:
                hurt[i] = now
    here = [i for i in range(4) if not who[i] & ABSENT]
    return {"party": [STATUS_OF[who[i] & WHO] for i in here],
            "down": [STATUS_OF[who[i] & WHO] for i in here if hurt[i] & KNOCKED_OUT]}
