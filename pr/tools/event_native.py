"""The PR's own scenes kept where a mod changed only a part of them (kit, FF VI).

A mod that rewrites one line of the opera ships the whole opera's event code. Translating that code in place of the PR's
scene loses what only the PR's scripts do: their own story flags, their split rooms, the staging the SNES can't express.
So a port asks this module first what really differs, and by that:

    keep      only staging differs (songs, tints, poses, waits): the PR's scene plays as it is
    edit      a few steps differ: the PR's scene plays, with the mod's steps put in where the mod has them
    replace   the mod rewrote the scene: its translation plays, and lost() says which of the PR's story steps it drops

How it works:
  * Comparison: both ROMs' code for one event, walked side by side from the same trigger. Calls are followed in place and
    gotos taken, so code the mod only moved compares equal. What is left are hunks: the mod's commands on one side,
    vanilla's on the other, between two commands both have.
  * Finder: vanilla's commands with one counterpart in the PR's scripts (a line, a gift, a story flag, a battle, a warp).
    A hunk goes in next to the nearest one of its own run of commands.
  * Plan: what to do with a scene. Natives.apply() puts it into the PR's scripts (pr_script's way: a jump out to a block at
    the end and back, so no instruction moves), which ship under their own names. A battle or a warp in the mod's steps
    gets a continuation that goes on in the middle of the PR's scene.
  * steps() / lost(): the story steps a script and the scripts it leads to take, and those a replacement no longer does.

`base` is the ROM the mod was made from (vanilla, or the Japanese original of a mod built on it). The caller's translator
supplies the mod's text, items and parties, as for any other event.
"""
import collections
import copy
import itertools
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import event_translate as T  # noqa: E402
import pr_script as S  # noqa: E402
import snes_events as E  # noqa: E402

RUN_LIMIT = 6000            # commands followed in one straight run
CALL_DEPTH = 8
STAGING_CLASSES = frozenset(("wait", "screen", "sound", "camera"))
# an object's looks and movements, the case word and the loop marks: nothing by themselves
STAGING = frozenset(("obj", "obj_show", "obj_hide", "obj_create", "obj_delete", "obj_wait", "obj_graphics", "obj_palette",
                     "obj_pass_on", "obj_pass_off", "obj_touch_on", "obj_touch_off", "obj_vehicle", "objs_refresh",
                     "player_control", "party_formation", "party_leader", "party_set", "portrait", "dialog_close",
                     "dialog_keywait", "tiles_refresh", "nop", "repeat", "repeat_end", "return", "end", "party_restore",
                     "case_party", "case_created", "case_recruited", "case_available", "case_leader", "case_parties",
                     "case_active_party"))
TOO_LITTLE_GIL = 0x1BE      # set by a payment the party can't make; the PR's RemoveGil sets a map variable when it can
PAID = "test", "MapLocalVariable", 0
WORLD_BIT = 0xA4            # set in the World of Ruin
CASE_WORD = range(0x1A0, 0x1B0)     # what the case commands ask, and the switch after them reads
NATIVE = "native"           # a jump to a place in the middle of a PR script, until every edit of it is in
STORY_FLAGS = ("ScenarioFlag", "TreasureFlag")
UNSEEN = {"bg": 0, "mapflags": 0x800}   # arguments the PR has no use for: a battle's background, a warp's "show its name"
# the PR's SysCalls a story goes on by; the others are staging, sound or the machine's own
STORY_CALLS = (T.JOIN, T.LEAVE, T.NAMING, T.RESERVE, "パーティ編成", "全員の装備を外す", "控えメンバーの装備を外す")
# The emperor's banquet: the SNES rewards a score of 50, 67, 77 and 90 or more, and so say the PR script's own comments,
# but its tests leave at the number itself too (Branch jumps on "≦"): one point more was needed for each.
ONE_OFF = {"sc_e_0506": {9: 50, 14: 67, 19: 77, 26: 90}}


class CannotPlace(Exception):
    """A difference that has no place in the PR's scripts: the scene is replaced instead."""


# --- the two ROMs side by side ---------------------------------------------------------------------
Step = collections.namedtuple("Step", "ins stack")
# mod, base: the commands [Step] only one side has; run: vanilla's Run they are in, `at` the place in it; after: the mod's
# Step both go on with, or None; map: the SNES map the mod's commands run on
Hunk = collections.namedtuple("Hunk", "mod base run at after map")
# vanilla's commands [Step] in a row; came: (the Step that leads here, which of its ways, that Step's Run and place in it),
# or None at the trigger
Run = collections.namedtuple("Run", "steps came")


def settled(pr_map):
    """{event bit: its value} what a PR room settles by itself: the PR has one room for each world."""
    worlds = T.pr_worlds().get(pr_map, ())
    return {WORLD_BIT: "WoR" in worlds} if len(worlds) == 1 else {}


def decided(ins, known):
    """Whether a test on event bits passes, by the known bits: True, False or None."""
    if not known or not 0xC0 <= ins.op <= 0xCF:
        return None
    ways = [None if b not in known else known[b] == v for b, v in ins.args["bits"]]
    every = ins.op >= 0xC8
    return (not every) if (not every) in ways else None if None in ways else every


def returns_to(prog, stack):
    """A stack of return addresses without those where the code only returns again."""
    return tuple(r for r in stack if getattr(prog.code.get((r, "field")), "name", "") != "return")


def songs(prog, entry, known=None):
    """{((event bit, its value), ...): the song an event leaves playing or None}, for each way through it that the song
    depends on, up to a question or another map: which song a room's entrance event picks, and when. known: the bits'
    values that are settled already."""
    ahead, met = {}, {}

    def later(off):                     # (whether a song may still come from here on, the bits tested)
        if off not in ahead:
            scene = T.scene(prog, off)
            ahead[off] = (any(i.args.get("song") is not None for i in scene),
                          {b for i in scene if 0xC0 <= i.op <= 0xCF for b, _ in i.args["bits"]})
        return ahead[off]

    def way(off, stack, bits, song, left):
        """The rest of the event: {the tests its song depends on from here on: the song}."""
        while left:
            left -= 1
            ins = prog.code.get((off, "field"))
            if ins is None or not any(later(o)[0] for o in (off, *stack)) or ins.flow in ("end", "choice") or \
                    ins.name in ("map", "map_fade") or ins.name == "return" and not stack:
                break
            nxt = off + ins.size
            if ins.name == "return":
                nxt, stack = stack[-1], stack[:-1]
            elif ins.name == "call" and len(stack) < CALL_DEPTH:
                nxt, stack = ins.args["event"], (*stack, nxt)
            elif ins.flow == "cond":
                test = 0xC0 <= ins.op <= 0xCF
                passes = True if off in prog.dead else decided(ins, bits) if test else None
                if passes is None and test:
                    bits = {b: v for b, v in bits.items() if any(b in later(o)[1] for o in (off, *stack))}
                    key = off, stack, song, frozenset(bits.items())
                    if key not in met:
                        bit = next(b for b, _ in ins.args["bits"] if b not in bits)
                        no, yes = (way(off, stack, {**bits, bit: v}, song, left) for v in (False, True))
                        met[key] = no if no == yes else {((bit, v), *k): x for v, part in ((False, no), (True, yes))
                                                         for k, x in part.items()}
                    return met[key]
                nxt = ins.targets[0][1] if passes else nxt
            elif ins.args.get("song") is not None:
                song = ins.args["song"]
            off = nxt
        return {(): song}
    return way(entry, (), dict(known or {}), None, RUN_LIMIT)


def room_songs(prog, base, entry, base_entry, song, base_song, known=None):
    """[({event bit: its value}, vanilla's song, the mod's)] of a room: its entrance events' choice, else the song of its map
    (song, base_song). entry, base_entry: the entrance events, or None."""
    known, out = dict(known or {}), []
    for bits, mine in (songs(prog, entry, known) if entry is not None else {(): None}).items():
        state = {**known, **dict(bits)}
        for more, theirs in (songs(base, base_entry, state) if base_entry is not None else {(): None}).items():
            out.append(({**dict(bits), **dict(more)}, base_song if theirs is None else theirs, song if mine is None else mine))
    return out


def decisions(ways):
    """([(bit, value, result)], the result otherwise): [({bit: value}, result)] as a list of single tests, the first that
    passes decides; None when single tests don't tell the results apart."""
    out, left = [], list(ways)
    while len({r for _, r in left}) > 1:
        for bit, value in sorted({t for bits, _ in left for t in bits.items()}):
            there = [(bits, r) for bits, r in left if bits.get(bit, value) == value]
            if len({r for _, r in there}) == 1:
                out.append((bit, value, there[0][1]))
                left = [(bits, r) for bits, r in left if bits.get(bit) != value]
                break
        else:
            return None
    return out, left[0][1] if left else None


def flatten(prog, off, stack=(), mode="field", taken=None, known=None, whole=()):
    """The commands run in a row from `off`: calls followed in place, gotos taken, conditionals not taken, up to a choice.
    taken: {a test's or choice's address: which of its ways to go}. The tests the `known` bits decide and the one for a
    lost battle (the PR's battles make it) are left out; a call of a routine in `whole` is one command. -> [Step]."""
    out, seen, lost_check = [], set(), types.SimpleNamespace(prog=prog)
    while (off, stack) not in seen and len(out) < RUN_LIMIT:
        seen.add((off, stack))
        ins = prog.code.get((off, mode)) or prog.code.get((off, "field"))
        if ins is None:
            break
        nxt = off + ins.size
        if ins.name == "call" and T.Translator.game_over_check(lost_check, ins.args["event"]):
            off = nxt
            continue
        if ins.name == "call" and nxt not in stack and len(stack) < CALL_DEPTH and ins.args["event"] not in whole:
            off, stack = ins.args["event"], returns_to(prog, (*stack, nxt))
            continue
        if ins.name == "return" and stack:
            off, stack = stack[-1], stack[:-1]
            continue
        passes = True if off in prog.dead and ins.flow == "cond" else decided(ins, known)
        if passes is not None:
            off = ins.targets[0][1] if passes else nxt
            continue
        out.append(Step(ins, stack))
        if taken and off in taken:
            off = ins.targets[taken[off]][1]
            continue
        if ins.flow in ("end", "choice") or off in prog.map_ends:
            break
        off, mode = nxt, ins.next_mode if ins.next_mode in ("field", "vehicle") else mode
    return out


def _key(ins):
    """What makes two commands the same, wherever their code is."""
    if ins.name == "obj":
        return "obj", bytes(ins.raw)
    if ins.name == "call":
        return "call", ins.args["event"]
    if ins.name == "choice":
        return "choice", ins.args.get("n")
    if "dlg" in ins.args:           # without where its window stands
        return ins.name, E.dialog_key(ins)
    return ins.name, tuple((k, repr(v & ~UNSEEN[k] if UNSEEN.get(k) else v)) for k, v in ins.args.items()
                           if k not in ("event", "events", "targets", "cases") and UNSEEN.get(k) != 0)


def _weight(ins):
    """How much a match says: a line or a story command far more than a wait."""
    return 12 if "dlg" in ins.args else 3 if ins.name == "obj" else 1 if staging(ins) else 6


def staging(ins):
    """Only how a scene looks or sounds, unless its movement sets an event bit."""
    if ins.name == "obj":
        return not E.action_bits(ins.args.get("actions", ()))
    return ins.name in STAGING or ins.cls in STAGING_CLASSES


def _likeness(a, b):
    return sum(_weight(a[x].ins) for x, _ in _align(a, b) if not staging(a[x].ins))


_keys = {}      # id(Ins) -> (the Ins, which keeps its id its own, its _key)


def _key_of(ins):
    known = _keys.get(id(ins)) or _keys.setdefault(id(ins), (ins, _key(ins)))
    return known[1]


def _numbers(steps, ids):
    """A small number for each command, the same for the same command (_key); ids: {key: number}, filled here."""
    return [ids.setdefault(_key_of(s.ins), len(ids)) for s in steps]


def _most(a, told):
    """More than _likeness(a, b) can't be, whatever the order; told: {_key: how often} of b's commands but staging."""
    left, out = dict(told), 0
    for s in a:
        key = _key_of(s.ins)
        if left.get(key):
            left[key] -= 1
            out += _weight(s.ins)
    return out


def _align(a, b):
    """[(i, j)] the commands of runs a and b that match, in order: the heaviest common subsequence."""
    ids = {}
    ka, kb = _numbers(a, ids), _numbers(b, ids)
    least = min(len(ka), len(kb))
    lo = next((k for k in range(least) if ka[k] != kb[k]), least)
    hi = next((k for k in range(least - lo) if ka[-1 - k] != kb[-1 - k]), least - lo)
    ma, mb = ka[lo:len(ka) - hi], kb[lo:len(kb) - hi]
    places = collections.defaultdict(list)
    for y, key in enumerate(mb):
        places[key].append(y)
    best = [[0] * (len(mb) + 1)]                # best[x][y]: the weight ma[:x] and mb[:y] have in common
    for x, key in enumerate(ma):
        up = best[-1]
        if key not in places:
            best.append(up)
            continue
        row, w, most = up[:], _weight(a[lo + x].ins), 0
        for y, end in zip(places[key], [*places[key][1:], len(mb)]):
            most = max(most, up[y] + w)
            for z in range(y + 1, end + 1):
                if up[z] >= most:               # (a row never falls: nothing more to raise before the next match)
                    break
                row[z] = most
        best.append(row)
    x, y, mid = len(ma), len(mb), []
    while x and y:
        if best[x][y] == best[x - 1][y]:
            x -= 1
        elif best[x][y] == best[x][y - 1]:
            y -= 1
        else:
            x, y = x - 1, y - 1
            mid.append((lo + x, lo + y))
    return [(k, k) for k in range(lo)] + mid[::-1] + [(len(ka) - k, len(kb) - k) for k in range(hi, 0, -1)]


class Comparison:
    """One event of a mod against vanilla's event for the same trigger."""

    def __init__(self, prog, base, entry, base_entry, snes_map=None, mode="field", known=None, whole=()):
        """known: settled() of the PR room the scene is in; whole: routines whose difference isn't looked at."""
        self.known, self.whole = known or {}, whole
        self.prog, self.base, self.entry, self.base_entry, self.snes_map = prog, base, entry, base_entry, snes_map
        self.joins = {}             # the mod's (address, stack) -> vanilla's (Run, place), of the commands both have
        self.mods = {}              # vanilla's address -> the mod's Step and its map, of the same
        self.maps = {}              # the mod's address -> the SNES map it runs on
        self.hunks = []
        self.places = {}            # vanilla's address -> (its Run, place): the first run it was met in
        done, met = set(), set()
        todo = collections.deque([((entry, ()), (base_entry, ()), None, snes_map)])
        while todo:
            mod_at, base_at, came, here = todo.popleft()
            if (mod_at, base_at) in done:
                continue
            done.add((mod_at, base_at))
            if mod_at in self.joins:
                run, y = self.joins[mod_at]
                if (run.steps[y].ins.off, run.steps[y].stack) == base_at:
                    continue                # the very commands compared already
            b = flatten(base, *base_at, mode, known=self.known, whole=self.whole)
            a = self._path(mod_at, b, mode)
            run, on = Run(b, came), self._maps(a, here)
            for s, m in zip(a, on):
                self.maps.setdefault(s.ins.off, m)
            i = j = 0
            for x, y in [*_align(a, b), (len(a), len(b))]:
                for k in range(j, min(y + 1, len(b))):
                    self.places.setdefault(b[k].ins.off, (run, k))
                if x > i or y > j:
                    key = tuple(s.ins.off for s in a[i:x]), tuple(s.ins.off for s in b[j:y])
                    if key not in met:
                        met.add(key)
                        self.hunks.append(Hunk(a[i:x], b[j:y], run, j, a[x] if x < len(a) else None, on[i] if i < len(on) else here))
                        # the same test led elsewhere: its ways are compared too
                        for p, q in zip(range(i, x), range(j, y)):
                            if a[p].ins.targets and a[p].ins.name == b[q].ins.name and \
                                    a[p].ins.args.get("bits") == b[q].ins.args.get("bits"):
                                todo.extend(self._ways(a[p], run, q, on[p]))
                if x == len(a) or y == len(b):
                    break
                if (a[x].ins.off, a[x].stack) in self.joins:
                    break                   # both runs join one already compared
                self.joins[a[x].ins.off, a[x].stack] = run, y
                self.mods.setdefault(b[y].ins.off, (a[x], on[x]))
                todo.extend(self._ways(a[x], run, y, on[x]))
                i, j = x + 1, y + 1

    def _path(self, at, b, mode):
        """The mod's commands from `at`, along the ways of its new tests and questions that lead to what vanilla's run b
        does: a mod often puts `if not mine: vanilla's` in front of an event."""
        taken = {}
        a = flatten(self.prog, *at, mode, known=self.known, whole=self.whole)
        theirs, best = {(s.ins.name, s.ins.off) for s in b}, _likeness(a, b)
        told = collections.Counter(_key_of(s.ins) for s in b if not staging(s.ins))
        every = sum(_weight(s.ins) for s in b if not staging(s.ins))
        while best < every:
            top = None
            for s in a:
                if s.ins.flow in ("cond", "choice") and s.ins.off not in taken and (s.ins.name, s.ins.off) not in theirs:
                    for way in range(len(s.ins.targets)):
                        by = {**taken, s.ins.off: way}
                        other = flatten(self.prog, *at, mode, by, self.known, self.whole)
                        floor = top[0] if top else best
                        if _most(other, told) > floor and (like := _likeness(other, b)) > floor:
                            top = like, by, other
            if top is None:
                break
            best, taken, a = top
        return a

    @staticmethod
    def _maps(steps, here):
        out = []
        for s in steps:
            out.append(here)
            if s.ins.name in ("map", "map_fade"):
                here = s.ins.args["map"] if s.ins.args["map"] < E.PARENT_MAP else None
        return out

    def _ways(self, p, run, y, here):
        q = run.steps[y]
        if len(p.ins.targets) != len(q.ins.targets) or p.ins.args.get("event") in self.whole:
            return []
        return [((t1, p.stack), (t2, q.stack), (q, k, run, y), here)
                for k, ((_, t1), (_, t2)) in enumerate(zip(p.ins.targets, q.ins.targets))]


# --- the PR's scripts ------------------------------------------------------------------------------
def is_label(m):
    return m["mnemonic"] == "Nop" and bool(m["label"])


def successors(ms, at):
    """The instructions that can follow ms[at] in the script's own line (a puppet's code and a call beside it aren't)."""
    m = ms[at]
    iv, name = m["operands"]["iValues"], m["mnemonic"]
    if name in ("Exit", "Return"):
        return []
    ways = [iv[k] + 1 for k in T.JUMP_OPERANDS.get(name, ()) if isinstance(iv[k], int) and iv[k] >= 0]
    if name in ("Jump", "BranchByPlayerDirection"):
        return ways
    if name == "SetPuppet" or name == "Call" and iv[1]:
        ways = []
    return [at + 1, *ways]


def main_line(sc):
    """The indices of a script's instructions that its own line of execution reaches."""
    ms, seen, todo = sc["Mnemonics"], set(), [0]
    while todo:
        at = todo.pop()
        if at not in seen and 0 <= at < len(ms):
            seen.add(at)
            todo.extend(successors(ms, at))
    return seen


def names_in(m):
    """The scripts an instruction starts: a battle's or a warp's continuation, ChangeScript, a timer's, one named in a
    runtime command."""
    for v in m.get("operands", {}).get("sValues", ()):
        for word in str(v or "").split():
            if word.startswith("sc_"):
                yield word


def step(m):
    """The story step an instruction is, or None: a flag, a gift, a battle, a warp, a member who joins or leaves..."""
    o, name = m["operands"], m["mnemonic"]
    iv, sv = o["iValues"], [str(v or "") for v in o["sValues"]]
    if name in ("SetFlag", "ResetFlag") and sv[0].startswith(STORY_FLAGS):
        return name, sv[0], iv[0]
    if name == "GetItem" and iv[0] == 1:
        return "GetGil", iv[1]
    if name in ("GetItem", "RemoveItem"):
        return name, iv[0]
    if name in ("Encount", "EncountBoss"):
        return "Encount", iv[0]
    if name == "ChangeMap":
        return name, iv[0]
    if name == "SetTimer":
        return name, sv[0]
    if name == "SysCall" and sv[0].startswith(STORY_CALLS):
        return name, sv[0].split(" ")[0]
    return None


def steps(name, load):
    """{story step: the script it is in}, over the scripts `name` leads to. load(name) -> script or None."""
    out, seen, todo = {}, set(), [name]
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        sc = load(n)
        if sc is None:
            continue
        for at in sorted(main_line(sc)):
            m = sc["Mnemonics"][at]
            s = step(m)
            if s:
                out.setdefault(s, n)
            todo.extend(names_in(m))
    return out


def vanilla_script(name):
    """A PR script by name, or None."""
    return S.load(name) if name in S.index() else None


def room_of(name):
    """The PR room a script is in."""
    return os.path.basename(os.path.dirname(S.path(name)))


# --- where a command of vanilla's is in the PR's scripts ------------------------------------------
# beside instruction `at` of a script: after it, or before. way: (the label a question's answer or a test's way starts at,
# that test or None), where the Spot is the start of that way and nothing else's
Spot = collections.namedtuple("Spot", "script at after way", defaults=(None,))


def marks_of(m):
    """What tells an instruction apart, in the terms Finder.marks gives vanilla's commands."""
    o, name = m["operands"], m["mnemonic"]
    iv, sv = o["iValues"], [str(v or "") for v in o["sValues"]]
    if name == "Msg":
        return "line", sv[0]
    if name in ("SetFlag", "ResetFlag"):
        return "flag", sv[0], iv[0], name == "SetFlag"
    if name == "GetItem":
        return ("gil", iv[1]) if iv[0] == 1 else ("item", iv[0])
    if name == "RemoveItem":
        return "taken", iv[0]
    if name in ("Encount", "EncountBoss"):
        return "battle", iv[0]
    if name == "ChangeMap":
        return "map", iv[0]
    if name == "SetTimer":
        return "timer", round(o["rValues"][0] * 60)
    if name == "Branch" and sv[0].startswith((*STORY_FLAGS, PAID[1])):
        return "test", sv[0], iv[0]
    if name == "RemoveGil":
        return "pay",
    if name == "SysCall":
        return "call", sv[0]
    if name == "PlayBGM":
        return "song", iv[0]
    return None


class Scene:
    """The PR scripts one scene is made of: the trigger's and those it leads to, with what each instruction is."""

    def __init__(self, first, limit=60):
        self.first, self.scripts, self.marks = first, {}, collections.defaultdict(list)
        todo = collections.deque([first] if first else [])
        while todo and len(self.scripts) < limit:
            name = todo.popleft()
            sc = None if name in self.scripts or name.startswith("sc_map_") else vanilla_script(name)
            if sc is None:
                continue
            self.scripts[name] = sc
            for at in sorted(main_line(sc)):
                m = sc["Mnemonics"][at]
                mark = marks_of(m)
                if mark:
                    self.marks[mark].append((name, at))
                todo.extend(names_in(m))

    def ops(self, script):
        return self.scripts[script]["Mnemonics"]

    def start(self, script, at=0):
        """The Spot before the first instruction from `at` on that is no label."""
        ms = self.ops(script)
        while is_label(ms[at]):
            at += 1
        return Spot(script, at, False)

    def way(self, script, at, test=None):
        """The Spot where the way of a question or a test starts."""
        return self.start(script, at)._replace(way=(at, test) if is_label(self.ops(script)[at]) else None)


class Finder:
    """Vanilla's commands -> their instructions in a Scene."""

    def __init__(self, base, scene):
        self.base, self.scene, self._one, self._marks, self._marked = base, scene, {}, {}, {}
        self.by_place = {}          # vanilla's address -> [(script, index)] a command only its place in the scene tells
        self.ways = {}              # (the address of a test or choice, which of its ways) -> the Run there

    def learn(self, runs):
        """Ties the lines and battles no mark finds to the PR's that no command claims, where a stretch between two known
        ones (or from the way in to the end of a script) has as many of both."""
        self.ways = {(run.came[0].ins.off, run.came[1]): run for run in runs if run.came}

        def kinds(ins):
            return "Msg" if ins.cls == "dialog" and "dlg" in ins.args else "Encount" if ins.name.startswith("battle") and "pack" in ins.args else None
        known = {}
        for run in runs:
            for s in run.steps:
                if kinds(s.ins):
                    known[s.ins.off] = s.ins
        for run in runs:
            self._repeats([s.ins for s in run.steps if kinds(s.ins) == "Msg"], known)
        both = False                # whether a battle is a landmark for the lines around it, and the other way round
        while True:                 # what one round ties can be the landmark of the next
            had, claimed = len(self.by_place), {p for ins in known.values() for p in self.found(ins)}
            for run in runs:
                here = self._here(run)
                for kind in ("Msg", "Encount"):
                    row, gap, before = [s.ins for s in here if kinds(s.ins) and (both or kinds(s.ins) == kind)], [], None
                    for ins in [*row, None]:
                        place = self.one(ins) if ins else None
                        if ins and not self.found(ins):
                            if kinds(ins) == kind:
                                gap.append(ins)
                            continue
                        if gap:
                            self._pair(gap, kind, before, place, run, claimed)
                        gap, before = [], place or before
            if len(self.by_place) == had:
                if both:
                    return
                both = True

    def _repeats(self, lines, known):
        """A line one run says several times ("..."), as often as the PR's script does: each in its turn."""
        told = collections.defaultdict(list)
        for ins in lines:
            if len(self.marks(ins)) == 1:
                told[self.marks(ins)[0]].append(ins)
        for mark, row in told.items():
            places = self.scene.marks.get(mark, ())
            if len(places) == len(row) == len({i.off for i in row}) > 1 and len({s for s, _ in places}) == 1 and \
                    {i.off for i in row} == {off for off, i in known.items() if mark in self.marks(i)}:
                for ins, place in zip(row, sorted(places, key=lambda p: p[1])):
                    self.by_place.setdefault(ins.off, [place])
                    self._one.pop(ins.off, None)

    def _pair(self, gap, kind, before, after, run, claimed):
        if before:
            script, first = before[1][0], before[1][1] + 1
        else:
            spot = self.way_in(run)
            if spot is None:
                return
            script, first = spot.script, spot.at
        if after and after[0][0] != script:
            after = None
        sides = {}                  # the tests the run goes past, and where the PR's scene does
        for s in run.steps:
            tested = self.tested(s.ins)
            if tested and tested[0] == script:
                sides[tested[1]] = [self._side(*tested)[False]]
        ms, seen, todo = self.scene.ops(script), set(), [first]
        while todo:                 # the instructions from there on, up to the next known one or a question's answers
            at = todo.pop()
            if at not in seen and at < len(ms) and not (after and at == after[0][1]) and ms[at]["mnemonic"] != "Select":
                seen.add(at)
                todo.extend(sides.get(at) or successors(ms, at))
        free = [at for at in sorted(seen) if ms[at]["mnemonic"].startswith(kind) and (script, at) not in claimed]
        if len(free) == len({i.off for i in gap}):
            for ins, at in zip(gap, free):
                self.by_place.setdefault(ins.off, [(script, at)])
                self._one.pop(ins.off, None)

    def marks(self, ins):
        """What the PR's instruction for a command of vanilla's looks like: [mark], or [] when nothing tells it."""
        if ins.off not in self._marks:
            self._marks[ins.off] = self._marks_of(ins)
        return self._marks[ins.off]

    def parties(self, ins):
        """The PR's parties for the two formations of vanilla's pack a battle names."""
        import idmap
        rom = types.SimpleNamespace(rom=self.base.rom)
        return [idmap.party(T.Translator.pack_formation(rom, ins.args["pack"], which)) for which in (0, 1)]

    def _marks_of(self, ins):
        import idmap
        a, n = ins.args, ins.name
        if ins.cls == "dialog" and "dlg" in a:
            return [("line", k) for k in T.dialog_keys().get(E.dialog_key(ins), ()) if "_c_" not in k]
        if n in ("bit_set", "bit_clear"):
            tie = T.maps()["flags"].get(a["bit"][0])
            return [("flag", tie[0], tie[1], a["bit"][1])] if tie else []
        if n == "item_add":
            with idmap.vanilla_items():
                return [("item", idmap.item_content(a["item"]))]
        if n == "item_remove":
            with idmap.vanilla_items():
                return [("taken", idmap.item_content(a["item"]))]
        if n in ("esper_add", "esper_remove"):
            return [("item" if n == "esper_add" else "taken", idmap.esper_content(a["esper"] - 0x36))]
        if n == "gil_add":
            return [("gil", a["gil"])]
        if n in ("battle", "battle_nogameover"):
            return [("battle", self.parties(ins)[0])]
        if n in ("map", "map_fade"):
            learned = T.maps()["arrivals"].get((a["map"], a["x"], a["y"]))
            return [("map", learned[0])] if learned else []
        if n == "timer_start":
            return [("timer", a["frames"])]
        if n == "party_char" and a["char"] < len(T.PR_NAMES):
            return [("call", (T.JOIN if a["party"] else T.LEAVE) + T.PR_NAMES[a["char"]])]
        if n == "name_menu" and a["char"] < len(T.PR_NAMES):
            return [("call", T.NAMING + T.PR_NAMES[a["char"]])]
        if n in ("song", "song_volume", "song_fade_in"):
            tie = T.maps()["bgm"].get(a["song"] & 0x7F if n == "song" else a["song"])
            return [("song", tie)] if tie else []
        if n == "gil_remove":
            return [("pay",)]
        if 0xC0 <= ins.op <= 0xCF and len(a["bits"]) == 1:
            return [t[0] for t in self.tests(ins) if t]
        return []

    def found(self, ins):
        """Every place of a command: [(script, index)], in the scene's order."""
        if ins.off in self.by_place:
            return self.by_place[ins.off]
        if ins.off not in self._marked:
            order = list(self.scene.scripts)
            self._marked[ins.off] = sorted({p for mark in self.marks(ins) for p in self.scene.marks.get(mark, ())},
                                           key=lambda p: (order.index(p[0]), p[1]))
        return self._marked[ins.off]

    def one(self, ins):
        """(first, last) instruction of a command that is in one place of the scene, or None. A line's turns count as
        one place."""
        if ins.off not in self._one:
            places, marks = self.found(ins), self.marks(ins)
            alone = ins.off in self.by_place or places and len({s for s, _ in places}) == 1 and all(len(self.scene.marks.get(m, ())) < 2 for m in marks)
            self._one[ins.off] = (places[0], places[-1]) if alone else None
        return self._one[ins.off]

    def beside(self, run, at, size=0):
        """The Spot between commands at - 1 and at + size of vanilla's run: beside the nearest one the PR has once."""
        before = next(((at - 1 - k, self.one(run.steps[k].ins)) for k in range(at - 1, -1, -1) if self.one(run.steps[k].ins)), None)
        after = next(((k - at - size, self.one(run.steps[k].ins)) for k in range(at + size, len(run.steps))
                      if self.one(run.steps[k].ins)), None)
        start = None if before else self.way_in(run)
        if start and (after is None or at <= after[0]):
            return start
        if after and (before is None or after[0] <= before[0]):
            script, first = after[1][0]
            return Spot(script, first, False)
        if before is None:
            raise CannotPlace("no command near it has one place in the PR's scene")
        return self.behind(before[1])

    def behind(self, place):
        """The Spot after a command's instructions."""
        script, last = place[1]
        m = self.scene.ops(script)[last]
        if m["mnemonic"] in ("Encount", "EncountBoss", "ChangeMap"):      # what follows is in the script it starts
            following = next((n for n in names_in(m) if n in self.scene.scripts), None)
            if following is None:
                raise CannotPlace(f"{script}[{last}] {m['mnemonic']} starts no script of the scene")
            return self.scene.start(following)
        return Spot(script, last, True)

    def landing(self, run, at, material):
        """The Spot where vanilla's command run.steps[at] is in the PR's scene, past staging only, or CannotPlace."""
        for s in run.steps[at:]:
            place = self.one(s.ins)
            if place:
                return Spot(*place[0], False)
            if material(s):
                break
        if at and self.one(run.steps[at - 1].ins):
            return self.behind(self.one(run.steps[at - 1].ins))
        raise CannotPlace(f"{E.fmt(run.steps[at].ins.off)} has no place in the PR's scene")

    def way_in(self, run):
        """The Spot where a run starts: the trigger's script, or the way of the test or choice that leads to it. None:
        nothing tells."""
        if run.came is None:
            return self.scene.start(self.scene.first) if self.scene.first else None
        q, way, parent, k = run.came
        if q.ins.flow == "choice":
            to = self.answers(q.ins, parent, k).get(way)
            return to and self.scene.way(*to)
        tested = self.tested(q.ins)
        if tested:
            return self.scene.way(tested[0], self._side(*tested)[way == 0], tested[1])
        other = self.ways.get((q.ins.off, 1 - way)) or Run(parent.steps[k + 1:], None)
        if q.ins.flow == "cond" and self._absent(other) and not self._absent(run):
            before = next((self.one(s.ins) for s in reversed(parent.steps[:k]) if self.one(s.ins)), None)
            return self.behind(before) if before else self.way_in(parent)     # the PR's room settles the test
        return None

    def _side(self, script, at, value):
        """{a test passes: where the PR's scene goes on}."""
        o = self.scene.ops(script)[at]["operands"]
        jumps = (o["sValues"][1] == T.EQ) == (o["iValues"][1] == int(value))
        return {jumps: o["iValues"][2], not jumps: at + 1}

    def _absent(self, run):
        """Whether a run has commands the PR would tell, and the scene has none of them, nor of its questions' answers."""
        told, todo, seen = False, [run] if run else [], set()
        while todo:
            for ins in (s.ins for s in todo.pop().steps):
                if self.marks(ins):
                    told = True
                    if self.found(ins) or self.tested(ins):
                        return False
                for way in [(ins.off, w) for w in range(len(ins.targets))] if ins.flow == "choice" else ():
                    if way in self.ways and way not in seen:
                        seen.add(way)
                        todo.append(self.ways[way])
        return told

    def _here(self, run):
        """A run's steps as far as the PR's scene goes that way: up to the test that the PR's room settles the other way."""
        for k, s in enumerate(run.steps):
            way = self.ways.get((s.ins.off, 0)) if s.ins.flow == "cond" and not self.tested(s.ins) else None
            if way and not self._absent(way) and self._absent(Run(run.steps[k + 1:], None)):
                return run.steps[:k]
        return run.steps

    def answers(self, choice, run, k):
        """{which of a choice's ways: (script, index) of that answer in the PR's scene}: by what each of them does, for
        the PR has its own order of answers. {}: nothing tells."""
        line = next((self.one(s.ins) for s in reversed(run.steps[:k]) if s.ins.cls == "dialog" and "dlg" in s.ins.args), None)
        if line is None:
            return {}
        script, at = line[1]
        ms, starts, last = self.scene.ops(script), [], None
        for n, m in enumerate(ms[at + 1:at + 12], at + 1):
            if m["mnemonic"] == "Msg" and starts:       # the next question has its own answers
                break
            if m["mnemonic"] == "Branch" and m["operands"]["sValues"][0] == "MessageSelection":
                starts.append(m["operands"]["iValues"][2])
                last = n
        if len(starts) == len(choice.targets) - 1:
            starts.append(last + 1)
        if len(starts) != len(choice.targets):
            return {}
        reach = [self.reach(script, x) for x in starts]
        ways = [self.ways.get((choice.off, w)) for w in range(len(starts))]

        def like(w, x):
            if ways[w] is None:
                return 0
            does = [s.ins for s in ways[w].steps if not staging(s.ins)]
            own = reach[x] - set().union(*(r for y, r in enumerate(reach) if y != x))
            nothing = all(self.scene.ops(s)[n]["mnemonic"] in ("Nop", "Exit") for s, n in reach[x])
            return 5 * (not does and nothing) + sum(bool(own & set(self.found(i))) for i in does)
        order = sorted(((sum(like(w, x) for w, x in enumerate(p)), p) for p in itertools.permutations(range(len(starts)))), reverse=True)
        if order[0][0] == 0 or order[0][0] == order[1][0]:
            return {}
        return {w: (script, starts[x]) for w, x in enumerate(order[0][1])}

    def reach(self, script, at):
        """{(script, index)} what the PR's scene can go through from an instruction on."""
        seen, todo = set(), [(script, at)]
        while todo:
            here = todo.pop()
            if here in seen or here[1] >= len(self.scene.ops(here[0])):
                continue
            seen.add(here)
            ms = self.scene.ops(here[0])
            todo.extend((here[0], n) for n in successors(ms, here[1]))
            todo.extend((n, 0) for n in names_in(ms[here[1]]) if n in self.scene.scripts)
        return seen

    def tests(self, ins):
        """[(mark, value)] for one of vanilla's tests on event bits: the PR's test of each bit that has one, and the
        PR's value of the way the command names. None among them: a bit the PR has nothing for."""
        out = []
        for b, v in ins.args["bits"] if 0xC0 <= ins.op <= 0xCF else ():
            tie = T.maps()["flags"].get(b)
            out.append((("test", *tie), v) if tie else (PAID, not v) if b == TOO_LITTLE_GIL else None)
        return out

    def tested(self, ins):
        """(script, index, value): the PR's test for one of vanilla's, and the value that passes it. None: the PR's scene
        has none."""
        for t in self.tests(ins):
            places = self.scene.marks.get(t[0], ()) if t else ()
            if len(places) == 1:
                return *places[0], t[1]
        return None


# --- what to do with a scene ------------------------------------------------------------------------
SWAPS = {"item_add": "GetItem", "esper_add": "GetItem", "gil_add": "GetItem", "battle": "Encount",
         "battle_nogameover": "Encount", "bit_set": "SetFlag", "bit_clear": "ResetFlag"}


class Plan:
    """What a port does with one scene: `how` is keep, edit or replace (`why`). `swaps`: the instructions that change where
    they stand, `gone`: those that go, `adds`: (Hunk, Spot), the mod's own steps."""

    def __init__(self, comparison, script, translator, pr_map=None, same=()):
        """script: the PR script the trigger runs, or None (the PR has none there: "keep" says the mod changed only
        staging); translator(name, snes_map, pr_map) -> the mod's Translator; pr_map: the trigger's room; same: commands
        (their SNES addresses) whose difference means nothing to the PR's scene."""
        self.comparison, self.script, self.translator, self.same = comparison, script, translator, same
        pr_map = pr_map or room_of(script)
        self.scene = Scene(script)
        self.finder = Finder(comparison.base, self.scene)
        self.finder.learn(self._runs())
        self.swaps, self.gone, self.adds, self.left_out, self.how, self.why = [], [], [], [], "keep", ""
        self.own = set()                # the PR scripts with an edit another event of the same SNES code doesn't bring
        self.probe = translator("probe", comparison.snes_map, pr_map)
        self.base_probe = T.Translator(comparison.base.rom, "probe", comparison.snes_map, prog=comparison.base, pr_map=pr_map)
        self.twins = twins(comparison, self.scene)
        self.regrouped = self._regrouped()
        if self._foreign():             # (a mod's own event put before vanilla's goes before whatever the PR has there)
            self.how = "keep" if comparison.entry == comparison.base_entry else "replace"
            self.why = "the PR's scene is another event's"
            return
        try:
            for h in comparison.hunks:
                self._hunk(h)
            self._parties()
        except CannotPlace as e:
            self.how, self.why = "replace", str(e)
            return
        if self.swaps or self.gone or self.adds:
            self.how = "edit"

    def _runs(self):
        return list({id(run): run for run, _ in self.comparison.places.values()}.values())

    def _foreign(self):
        """Whether the PR's scene is of another event than vanilla's: its lines are, and it has no command of this one."""
        ties, told = T._json(T.DIALOG_MAP), self._runs()
        if self.idle():
            return any(step(m) or m["mnemonic"] == "Msg" for s in self.scene.scripts for m in self.scene.ops(s))
        return any(m[0] == "line" and m[1] in ties for m in self.scene.marks) and \
            any(self.finder.marks(s.ins) for run in told for s in run.steps) and \
            not any(self.finder.found(s.ins) or self.finder.tested(s.ins) for run in told for s in run.steps)

    def idle(self):
        """Whether vanilla's event does nothing: what the PR has at its place belongs to another one."""
        return all(staging(s.ins) for run in self._runs() for s in run.steps)

    def _parties(self):
        """The battles both events have, against the enemies the mod's formation of that number holds. One that only stages a
        scene (Translator.battle_scene) has none: the PR's own battle stages it."""
        for run, k in self.comparison.joins.values():
            q = run.steps[k].ins
            if q.name in ("battle", "battle_nogameover") and self.finder.found(q):
                now, was = self.probe.battle_parties(q.args["pack"]), self.finder.parties(q)
                if now[0] is not None and set(now) != set(was) and \
                        not self.probe.battle_scene(self.probe.pack_formation(q.args["pack"])):
                    self.swaps.append(self._swap(q, q))

    def _regrouped(self):
        """Characters both events send to the same party in the end, by another order of commands."""
        last = [{}, {}]
        for h in self.comparison.hunks:
            for side, commands in enumerate((h.mod, h.base)):
                for s in commands:
                    if s.ins.name == "party_char":
                        last[side][s.ins.args["char"]] = s.ins.args["party"]
        return {c for c in last[0] if last[1].get(c) == last[0][c]}

    def material(self, s, mine):
        """Whether a command (Step) does more than staging. `mine`: it is the mod's."""
        ins = s.ins
        if ins.off in self.same:
            return False
        if ins.name == "party_char" and ins.args["char"] in self.regrouped:
            return False
        bits = [ins.args["bit"][0]] if ins.name in ("bit_set", "bit_clear") else \
            [b for b, _ in E.action_bits(ins.args.get("actions", ()))] if ins.name == "obj" else None
        if bits is not None:
            return any(self._bit_matters(b, s, mine) for b in bits)
        if staging(ins):
            return False
        if ins.name in ("battle_bit_set", "battle_bit_clear") or ins.cls == "map" and ins.name not in ("map", "map_fade"):
            return mine and self._does(ins)
        if ins.name.startswith("char_"):
            return self._does(ins) if mine else bool(self._made(ins))
        return True

    def _bit_matters(self, bit, s, mine):
        ins = s.ins
        if bit in CASE_WORD:
            return False
        if bit in T.SCRATCH:        # gone with the next room: only a test the same visit can reach counts
            prog = self.comparison.prog if mine else self.comparison.base
            ahead = [i for off in (ins.off, *s.stack) for i in T.scene(prog, off)]
            if any(bit in [b for b, _ in i.args.get("bits", ())] for i in ahead):
                return True
            if any(x.ins.cls == "map" and x.ins.name in ("map", "map_fade") for x in flatten(prog, ins.off, s.stack)):
                return False
            here = prog.maps_of.get(self.comparison.entry if mine else self.comparison.base_entry, set())
            return any(prog.maps_of.get(off, set()) & here for off in prog.bit_uses().get(bit, {}).get("test", ()))
        if mine:
            return self._does(ins)
        return bool(self.finder.marks(ins)) if ins.name != "obj" else bit in T.maps()["flags"]

    def _does(self, ins):
        """Whether the mod's translator makes something of a command that isn't staging or a stub."""
        ops, _ = self.probe.instr(ins, False, None)
        return any(m["mnemonic"] in ("SetFlag", "ResetFlag", "Calc", "SetPuppet", "CueAnim", "SysCall") and
                   not str(m["operands"]["sValues"][0]).startswith("SNES:") for m in ops)

    def _made(self, q):
        """Where the PR's scene has what the translator makes of a command of vanilla's: [(script, index)]."""
        ops, _ = self.base_probe.instr(q, False, None)
        return sorted({p for m in ops if marks_of(m) for p in self.scene.marks.get(marks_of(m), ())})

    def _elsewhere(self, run):
        """Whether the PR plays a run of vanilla's in another room's copy of the scene: it has nothing of what the run does,
        and it has another way through the event."""
        told = [s for s in run.steps if self.finder.marks(s.ins) and self.material(s, False)]
        return bool(told) and self.finder._absent(run) and \
            any(r is not run and any(self.finder.found(s.ins) for s in r.steps) for r in self._runs())

    def _hunk(self, h):
        if self._elsewhere(h.run) and not (h.run.came is None and h.at == 0 and not h.base):    # (in front of every way)
            self.left_out.append(h)
            return
        mine = [s.ins for k, s in enumerate(h.mod) if self.material(s, True) and not self._skip(h.mod, k, h.after)]
        theirs = [s.ins for k, s in enumerate(h.base) if self.material(s, False) and not self._skip(h.base, k, None)]
        # a flag the mod sets a moment later may as well be set where the PR sets it
        later = {_key(p) for p in mine if p.name in ("bit_set", "bit_clear")}
        theirs = [q for q in theirs if _key(q) not in later and not self._never_had(q)]
        # what the PR takes for the same thing: an item under the mod's new number
        for p, q in [(p, q) for p, q in zip(mine, theirs) if len(mine) == len(theirs) and self._same(p, q)]:
            mine.remove(p)
            theirs.remove(q)
        if not mine and not theirs:
            self.left_out.append(h)
            return
        if len(mine) == len(theirs) and all(self._swaps(p, q) for p, q in zip(mine, theirs)):
            timers = [q for q in theirs if q.name == "timer_start"]
            if any(self.finder.found(q) for q in timers):       # the PR runs the others in its own way
                mine, theirs = zip(*((p, q) for p, q in zip(mine, theirs) if q not in timers or self.finder.found(q)))
            for p, q in zip(mine, theirs):
                self.swaps.append(self._swap(p, q))
                if p.off != q.off:
                    self.own |= {script for script, _ in self.swaps[-1][0]}
            return
        for q in theirs:
            self.gone.extend(self._remove(q))
        if mine:
            self.adds.append(self._place(h))
        self.own |= {script for script, _, _ in self.gone} | {spot.script for _, spot in self.adds}

    def _never_had(self, q):
        """A gift of vanilla's that the PR's scene doesn't make: the mod's instead of it is one more."""
        return q.name in ("item_add", "gil_add") and bool(self.finder.marks(q)) and not self.finder.found(q)

    def _same(self, p, q):
        """Whether two gifts are the same one to the PR."""
        if p.name != q.name or p.name not in ("item_add", "item_remove"):
            return False
        mine, theirs = self.probe.instr(p, False, None)[0], self.base_probe.instr(q, False, None)[0]
        return [step(m) for m in mine] == [step(m) for m in theirs] != []

    def _place(self, h):
        """(Hunk, Spot) for the mod's own steps."""
        try:
            return h, self.finder.beside(h.run, h.at, len(h.base))
        except CannotPlace:
            if not h.run.came or h.run.came[0].ins.flow == "choice" or self.finder.tested(h.run.came[0].ins):
                raise
            test, _, run, k = h.run.came            # the PR's scene leaves the test out: the mod's steps start with it
            first, snes_map = self.comparison.mods[test.ins.off]
            return self._place(Hunk([first, *h.mod], [], run, k, h.after, snes_map))

    @staticmethod
    def _skip(steps, k, after):
        """A test that only skips some of the commands right after it: they count, not the test."""
        ins = steps[k].ins
        return ins.flow == "cond" and k + 1 < len(steps) and steps[k + 1].ins.off == ins.off + ins.size and (ins.targets[0][1] in {s.ins.off for s in steps[k + 1:]} or
                                       after is not None and ins.targets[0][1] == after.ins.off)

    @staticmethod
    def _swaps(p, q):
        """Whether the mod's command takes the place of vanilla's: the same kind, another line, gift, enemy or time."""
        if p.cls == q.cls == "dialog" and "dlg" in p.args and "dlg" in q.args:
            return True
        return p.name == q.name and (p.name in SWAPS or p.name == "timer_start") or \
            {p.name, q.name} == {"battle", "battle_nogameover"}

    def _swap(self, p, q):
        """(places, kind, the mod's instruction) for one command that took another's place."""
        places = self.finder.found(q)
        if not places:
            raise CannotPlace(f"the PR's scene has no {q.name} of {E.fmt(q.off)}")
        if q.cls == "dialog":
            keys, options = self.probe.dialog(E.dialog_key(p))
            keys = [keys] if isinstance(keys, str) else keys
            if not keys:
                raise CannotPlace(f"no text for the line at {E.fmt(p.off)}")
            heads = [(s, at) for s, at in places if (s, at - 1) not in places]
            for s, at in heads:
                end = next(k for k in range(at, len(self.scene.ops(s))) if (s, k) not in places)
                after = self.scene.ops(s)[end]
                had = [v for v in after["operands"]["sValues"] if v] if after["mnemonic"] == "Select" else []
                if len(had) != len(options):
                    raise CannotPlace(f"{E.fmt(p.off)} asks for {len(options)} answers, {s}[{end}] for {len(had)}")
            return places, "line", (keys, options)
        if q.name == "timer_start":
            return places, "timer", p.args["frames"] / 60
        if len(places) > 1 and p is not q and q.name not in ("bit_set", "bit_clear") and self.finder.one(q) is None:
            raise CannotPlace(f"{q.name} of {E.fmt(q.off)} is in {len(places)} places")
        if SWAPS[q.name] == "Encount":
            parties = self.probe.battle_parties(p.args["pack"])
            if parties[0] is None:
                raise CannotPlace(f"no PR party for pack {p.args['pack']:02X}")
            return places, "battle", parties
        ops, _ = self.probe.instr(p, False, None)
        if len(ops) != 1:
            raise CannotPlace(f"{p.name} of {E.fmt(p.off)} is {len(ops)} instructions")
        return places, "whole", ops[0]

    def _remove(self, q):
        """[(script, index, where it goes on: None for the next one)], the PR's instructions for a command the mod took
        out."""
        if 0xC0 <= q.op <= 0xCF:                # a test that never passes any more
            tests, out = self.finder.tests(q), []
            for t in tests:
                places = self.scene.marks.get(t[0], ()) if t else ()
                if len(places) != 1:
                    raise CannotPlace(f"the mod took out {q.name} at {E.fmt(q.off)}")
                script, at = places[0]
                to = self.finder._side(script, at, t[1])[False]
                out.append((script, at, None if to == at + 1 else to))
            return out
        if q.cls == "dialog" and "dlg" in q.args or q.name in ("item_add", "item_remove", "esper_add", "esper_remove",
                                                               "gil_add", "gil_remove", "bit_set", "bit_clear"):
            place = self.finder.one(q)
            if place is None:
                raise CannotPlace(f"{q.name} of {E.fmt(q.off)}, which the mod took out, has no one place in the PR's scene")
            places = self.finder.found(q)
            script, last = places[-1]
            if q.cls == "dialog" and self.scene.ops(script)[last + 1]["mnemonic"] == "Select":
                raise CannotPlace(f"the mod took out the question at {E.fmt(q.off)}")
            return [(*p, None) for p in places]
        if q.name.startswith("char_"):
            return [(*p, None) for p in self._made(q)]
        raise CannotPlace(f"the mod took out {q.name} at {E.fmt(q.off)}")


MARKS = {"SetFlag": lambda s: ("flag", s[1], s[2], True), "ResetFlag": lambda s: ("flag", s[1], s[2], False),
         "GetGil": lambda s: ("gil", s[1]), "GetItem": lambda s: ("item", s[1]), "RemoveItem": lambda s: ("taken", s[1]),
         "Encount": lambda s: ("battle", s[1]), "ChangeMap": lambda s: ("map", s[1]), "SysCall": lambda s: ("call", s[1])}


_readers = None


def readers(flag):
    """{PR script} that asks for a story flag (category, index)."""
    global _readers
    if _readers is None:
        _readers = collections.defaultdict(set)
        for name in S.index():
            for m in S.load(name)["Mnemonics"]:
                sv = m.get("operands", {}).get("sValues") or [""]
                if m["mnemonic"] == "Branch" and str(sv[0] or "").startswith(STORY_FLAGS):
                    _readers[sv[0], m["operands"]["iValues"][0]].add(name)
    return _readers[flag]


def twins(comparison, scene):
    """{(an NPC's show bit, its value): (the PR's instruction, flag category, index)}: the PR keeps some "it is gone" in a
    flag of its own, where vanilla clears the show bit. Tied where a scene has one such write, which the PR's doesn't make,
    and one such flag."""
    ties = T.maps()["flags"]
    tied = {tuple(v) for v in ties.values()}
    bits = {tuple(i.args["bit"]) for i in T.scene(comparison.base, comparison.base_entry) if i.name in ("bit_set", "bit_clear")
            and i.args["bit"][0] in E.NPC_BITS}
    bits = {(b, on) for b, on in bits if b not in ties or ("flag", *ties[b], on) not in scene.marks}
    flags = {k for name in scene.scripts for at in main_line(scene.scripts[name]) for k in [step(scene.ops(name)[at])]
             if k and k[0] in ("SetFlag", "ResetFlag") and k[1:] not in tied and readers(k[1:]) - set(scene.scripts)}
    return {bits.pop(): flags.pop()} if len(bits) == len(flags) == 1 else {}


def lost(plan, scripts, owned=()):
    """{story step: the PR script that has it} of a scene that its new form no longer takes, though the mod's event still
    does or the SNES event never had it (the PR's own). scripts: {name: script}, the new ones by the names they ship
    under, with the trigger's first; what they lead to and they lack is the PR's. owned: scripts left out (Natives').
    No loss are a PR flag that only this scene asks for, a reload of the room, and a gift or a battle the mod's event has
    under another number."""
    first = next(iter(scripts))
    new = steps(first, lambda n: scripts.get(n) or vanilla_script(n))
    tied = {tuple(v) for v in T.maps()["flags"].values()}
    rooms = {T.map_ids()[0].get(room_of(n)) for n in plan.scene.scripts}
    base = T.scene(plan.comparison.base, plan.comparison.base_entry)
    mod = {_key(i): i for i in T.scene(plan.comparison.prog, plan.comparison.entry)}
    out = {}
    for s, script in steps(plan.script, vanilla_script).items():
        if s in new or script in owned:
            continue
        mark = MARKS[s[0]](s) if s[0] in MARKS else None
        theirs = [i for i in base if mark and any(p in plan.scene.marks.get(mark, ()) for p in plan.finder.found(i))]
        if not theirs and (s[0] in ("SetFlag", "ResetFlag") and s[1:] not in tied and not readers(s[1:]) - set(plan.scene.scripts) or
                           s[0] == "ChangeMap" and s[1] in rooms):
            continue
        still = [mod[_key(i)] for i in theirs if _key(i) in mod]
        if theirs and all(s[0] in ("GetItem", "Encount") and
                          {step(m) for m in plan.probe.instr(i, False, None)[0]} & set(new) for i in still):
            continue
        out[s] = script
    return out


def joining(translator):
    """The translator class with two more hooks. `rejoin(ins, stack)` -> a jump back into the PR's own scene, or None (`inside`:
    the return addresses of the calls its first command is in); `twins`: the PR's own flags to set with an NPC's show bit
    (twins())."""
    class Joining(translator):
        rejoin, inside = None, ()       # rejoin(the state: a command, the return addresses of the calls it is in)
        twins = {}

        def _targets(self, entry, mode):
            return super()._targets(entry, mode) | {(off, mode) for off in self.inside}

        def instr(self, ins, sub, last):
            to, at, stack = None, ins, returns_to(self.prog, self.battle_returns)
            while self.rejoin and not sub and at:
                to = self.rejoin(at, stack)
                if to or at.name != "call" or self.game_over_check(at.args["event"]):
                    break
                stack = returns_to(self.prog, (*stack, at.off + at.size))
                at = self.prog.code.get((at.args["event"], "field"))
            if to:
                return [to], False
            ops, on = super().instr(ins, sub, last)
            twin = self.twins.get(tuple(ins.args["bit"])) if ins.name in ("bit_set", "bit_clear") else None
            return ([*ops, T.op(twin[0], i=[twin[2]], s=[twin[1]], comment="the PR's own flag for it")] if twin else ops), on
    return Joining


class Natives:
    """The PR scripts a port changes in place, over all its events. `scripts`: {name: the changed script}; `after`: [(name,
    script, PR room)] the continuations their added battles and warps go on in; `edits`: what was done, for the report."""

    def __init__(self, owned=()):
        """owned: PR scripts whose difference the port puts in another way; edits of them are left out."""
        self.scripts, self.after, self.edits, self._done, self._n, self.owned = {}, [], [], {}, 0, frozenset(owned)
        self._said = {}                 # (script, index) -> what an edit made of that instruction

    def script(self, name):
        if name not in self.scripts:
            self.scripts[name] = copy.deepcopy(S.load(name))
            for at, number in ONE_OFF.get(name, {}).items():
                m = self.scripts[name]["Mnemonics"][at]
                if m["mnemonic"] != "Branch" or m["operands"]["iValues"][1] != number or "≦" not in m["operands"]["sValues"]:
                    raise ValueError(f"{name}[{at}]: not the test against {number} it was")
                m["operands"]["iValues"][1] = number - 1
        return self.scripts[name]

    def clash(self, plan):
        """An instruction this plan and an earlier one want to change in two ways: (script, index), or None."""
        return next((tuple(p) for places, kind, new in plan.swaps for p in places
                     if repr((kind, new)) != self._said.get(tuple(p), repr((kind, new)))), None)

    def apply(self, plan, layer=None):
        """Puts a plan's edits in. A difference another event of the same scene already brought is not put in twice."""
        for places, kind, new in plan.swaps:
            places = [p for p in places if p[0] not in self.owned]
            if places:
                self._swap(places, kind, new)
        for script, at, to in plan.gone:
            if script in self.owned:
                continue
            m = self.script(script)["Mnemonics"][at]
            if m["mnemonic"] not in ("Nop", "Jump"):
                m["comment"] = "not in the mod's scene: " + m["mnemonic"] + " " + str(m["operands"]["sValues"][0])
                m["mnemonic"] = "Nop"
                if to is not None:
                    m.update(mnemonic="Jump", operands=S.op("Jump", i=[to])["operands"])
                self.edits.append((script, at, "removed"))
        spots = {(tuple(s.ins.off for s in h.mod), spot): h for h, spot in plan.adds}
        todo = [(key, h) for key, h in spots.items() if key not in self._done and key[1].script not in self.owned]
        for (addresses, spot), _ in todo:
            name, had = f"mod_{addresses[0]:06X}", [n for (_, x), n in self._done.items() if x.script == spot.script]
            self._done[addresses, spot] = name if name not in had else f"{name}_{len(had)}"
        for (addresses, spot), h in todo[::-1]:         # two at one place: the last one put in runs first
            self._add(plan, h, spot, self._done[(addresses, spot)], layer)

    def _swap(self, places, kind, new):
        for n, (script, at) in enumerate(places):
            ms = self.script(script)["Mnemonics"]
            m = ms[at]
            o = m["operands"]
            if (script, at) in self._said:
                continue
            self._said[script, at] = repr((kind, new))
            if kind == "line":
                keys, options = new
                head = n == 0 or places[n - 1] != (script, at - 1)
                turn = 0 if head else turn + 1
                last = n + 1 == len(places) or places[n + 1] != (script, at + 1)
                if turn < len(keys):
                    o["sValues"][0] = keys[turn]
                else:
                    m["mnemonic"] = "Nop"
                    o["sValues"][0] = ""
                if last:
                    if options:
                        o2 = ms[at + 1]["operands"]
                        o2["sValues"][:len(options)] = options
                    more = [dict(copy.deepcopy(m), mnemonic="Msg", label="") for _ in keys[turn + 1:]]
                    for op_, key in zip(more, keys[turn + 1:]):
                        op_["operands"]["sValues"][0] = key
                    if more:
                        self._n += 1
                        S.append(self.script(script), f"mod_{self._n}", [dict(copy.deepcopy(m), label=""), *more, S.op("Jump", i=[at])])
                        ms[at] = S.op("Jump", i=[next(k for k, x in enumerate(ms) if x["label"] == f"mod_{self._n}")], label=m["label"])
                        m = ms[at]
            elif kind == "timer":
                o["rValues"][0] = new
            elif kind == "battle":
                if m["mnemonic"] == "EncountBoss":          # one party, then its field and song
                    o["iValues"][0] = new[0]
                else:
                    o["iValues"][:4] = (new + [0] * 4)[:4]
            else:
                m["mnemonic"], m["operands"] = new["mnemonic"], copy.deepcopy(new["operands"])
            m["comment"] = "the mod's " + kind
            self.edits.append((script, at, kind))

    def _add(self, plan, h, spot, name, layer):
        """One hunk's steps as a block of the PR's script, reached from its Spot and leading back there."""
        script = self.script(spot.script)
        ms, at = script["Mnemonics"], spot.at
        if spot.after and not is_label(ms[at + 1]):
            at, spot = at + 1, Spot(spot.script, at + 1, False)
        elif spot.after and ms[at]["mnemonic"] == "Jump":
            raise ValueError(f"{spot.script}[{at}]: two edits after one instruction")
        back = f"{name}_back"
        first = h.mod[0]
        comparison = plan.comparison

        def rejoin(ins, stack):
            if ins.off == first.ins.off:
                return None
            if h.after is not None and (ins.off, stack) == (h.after.ins.off, h.after.stack):
                return self.jump(spot.script, back)
            if ins.off == comparison.base_entry != comparison.entry:        # vanilla's whole event
                return self.jump(*self._landing(plan.scene.start(plan.script)))
            if (ins.off, stack) in comparison.joins and ins.flow != "end":
                run, k = comparison.joins[ins.off, stack]
                try:
                    return self.jump(*self._landing(plan.finder.landing(run, k, lambda s: plan.material(s, False))))
                except CannotPlace:
                    return None             # the mod's code goes on until the PR's scene has a place for it
            return None
        t = plan.translator(f"{spot.script}_{name}", h.map, room_of(spot.script))
        t.rejoin, t.inside = rejoin, first.stack
        if layer:
            t.layers = layer
        main = t.body(first.ins.off, first.ins.mode, False, returns=first.stack)
        ops = [*self._due(plan, h, spot), *main, T.op("Exit"), *(o for _, block in t.blocks for o in block)]
        moved = dict(copy.deepcopy(ms[at]), label="")
        if spot.after:
            ops = [moved, *ops, S.label(back), S.op("Jump", i=[at])]
        else:
            ops = [*ops, S.label(back), moved, S.op("Jump", i=[at])]
        self._locals(script, t, ops)
        start = S.append(script, name, ops)
        if spot.way:
            self._past(script, *spot.way, self._label(script, back), start)
        ms[at] = S.op("Jump", i=[start], label=ms[at]["label"], kind=ms[at].get("type", 1))
        ms[at]["comment"] = "the mod's steps of " + E.fmt(first.ins.off)
        self.after.extend((a, sc, room or room_of(spot.script)) for a, sc, room in t.after)
        self.edits.append((spot.script, at, "added " + E.fmt(first.ins.off)))

    @staticmethod
    def _due(plan, h, spot):
        """[SetFlag, ResetFlag] vanilla has done where the mod's steps come in and the PR's scene does only later: the mod's
        steps may lead out of the scene, or past them."""
        due, run, at, ahead = {}, h.run, h.at, plan.finder.reach(spot.script, spot.at)
        while True:
            for s in reversed(run.steps[:at]):
                if s.ins.name in ("bit_set", "bit_clear"):
                    places = plan.finder.found(s.ins)
                    for _, category, flag, on in plan.finder.marks(s.ins):
                        due.setdefault((category, flag), on if places and set(places) <= ahead else None)
            if run.came is None:
                break
            _, _, run, at = run.came
        return [T.op("SetFlag" if on else "ResetFlag", i=[flag], s=[category], comment="done by now on the SNES")
                for (category, flag), on in due.items() if on is not None]

    def _past(self, script, label, test, back, end):
        """The PR runs the ways of a question together where they end alike (the shop's thanks into the goodbye): what comes to
        `label` from another way goes on at `back`, past the mod's steps. end: where the instructions that were there end."""
        ms = script["Mnemonics"]
        asks = S.load(script["Name"])["Mnemonics"][test]["operands"] if test is not None else None

        def own(m):
            o = m["operands"]
            return o["sValues"][0] == "MessageSelection" if asks is None else (o["iValues"], o["sValues"]) == (asks["iValues"], asks["sValues"])
        for m in ms[:end]:
            iv = m["operands"]["iValues"]
            for k in T.JUMP_OPERANDS.get(m["mnemonic"], ()):
                if iv[k] == label and not own(m):
                    iv[k] = back
        above = ms[label - 1] if label else None
        if above and label in successors(ms, label - 1) and not own(above):
            block = S.append(script, script["Mnemonics"][back]["label"] + "_past", [dict(copy.deepcopy(above), label=""), S.op("Jump", i=[back])])
            ms[label - 1] = S.op("Jump", i=[block], label=above["label"], kind=above.get("type", 1))

    def _landing(self, spot):
        """(script, label) where the mod's steps join the PR's scene at a Spot that isn't their own."""
        script = self.script(spot.script)
        self._n += 1
        name, ms = f"mod_{self._n}_join", script["Mnemonics"]
        here = dict(copy.deepcopy(ms[spot.at]), label="")
        S.append(script, name, ([] if spot.after else [here]) + [S.op("Jump", i=[spot.at])])
        return spot.script, name

    @staticmethod
    def jump(script, label):
        o = T.op("Jump", comment=f"back to the PR's {script}")
        o["operands"]["iValues"][0] = (NATIVE, script, label)
        return o

    @staticmethod
    def _locals(script, t, ops):
        rolls = [o for o in ops if o["operands"]["iValues"][:1] == [T.RANDOM_LOCAL]]
        if t.extra_locals:
            raise ValueError(f"{script['Name']}: a PR script inside the mod's steps")
        had = {a["name"]: a for a in script.get("Animations") or []}
        if any(a["name"] in had and had[a["name"]] != a for a in t.extra_anims):
            raise ValueError(f"{script['Name']}: two animations of one name")
        script["Animations"] = [*(script.get("Animations") or []), *(a for a in t.extra_anims if a["name"] not in had)]
        if rolls:
            script.setdefault("ScriptLocal", []).append("SNES Random Roll")
            script.setdefault("ScriptLocalValue", []).append(0)
            for o in rolls:
                o["operands"]["iValues"][0] = len(script["ScriptLocal"]) - 1

    def all(self, first):
        """{name: script}, the changed scripts and their continuations, `first` in front (lost()'s)."""
        return {first: self.scripts.get(first) or vanilla_script(first), **self.scripts, **{a: sc for a, sc, _ in self.after}}

    def finish(self):
        """Ties the jumps into the PR's scripts, once every edit is in: inside a script its own place, from a
        continuation a copy of that script, which goes on there."""
        for name, sc in self.scripts.items():
            for m in sc["Mnemonics"]:
                to = self._pending(m)
                if to:
                    if to[1] != name:
                        raise ValueError(f"{name}: the mod's steps join {to[1]}")
                    m["operands"]["iValues"][0] = self._label(sc, to[2])
        for name, sc, _ in self.after:
            starts = {}
            for m in list(sc["Mnemonics"]):
                to = self._pending(m)
                if to:
                    if to[1] not in starts:
                        starts[to[1]] = self._embed(sc, self.scripts[to[1]])
                    m["operands"]["iValues"][0] = starts[to[1]] + self._label(self.scripts[to[1]], to[2])

    @staticmethod
    def _pending(m):
        iv = m["operands"]["iValues"]
        return iv[0] if iv and isinstance(iv[0], tuple) else None

    @staticmethod
    def _label(sc, label):
        return next(k for k, m in enumerate(sc["Mnemonics"]) if m["label"] == label)

    @staticmethod
    def _embed(sc, native):
        """A copy of a whole PR script at the end of another; -> where it starts."""
        base, ms = len(sc["Mnemonics"]), copy.deepcopy(native["Mnemonics"])
        for m in ms:
            iv = m["operands"]["iValues"]
            for k in T.JUMP_OPERANDS.get(m["mnemonic"], ()):
                iv[k] += base
            if m["label"]:
                m["label"] = "native_" + m["label"]
        own = [v for v in sc.get("ScriptLocal") or [] if v != "なし"]
        theirs = [v for v in native.get("ScriptLocal") or [] if v != "なし"]
        if own and theirs:
            raise ValueError(f"{sc['Name']}: two sets of script variables")
        if theirs:
            sc["ScriptLocal"], sc["ScriptLocalValue"] = list(native["ScriptLocal"]), list(native["ScriptLocalValue"])
        sc["Mnemonics"].extend(ms)
        sc["Segments"].extend({"Label": "native_" + g["Label"], "EntryPoint": g["EntryPoint"] + base, "Count": g["Count"]}
                              for g in native["Segments"])
        sc["Animations"] = [*(sc.get("Animations") or []), *(native.get("Animations") or [])]
        return base


# --- a port's scenes ----------------------------------------------------------------------------------
_triggers = None


def triggers():
    """{PR script: {(PR map, entity layer, object id)}} the objects that start each script, directly or by the scripts it
    comes after."""
    global _triggers
    if _triggers is None:
        import csv
        import glob
        with open(os.path.join(S.P.MASTER, "script.csv"), encoding="utf-8-sig", newline="") as f:
            ids = {row["id"]: row["script_name"] for row in csv.DictReader(f)}
        own, after = collections.defaultdict(set), collections.defaultdict(set)
        for path in glob.glob(os.path.join(S.P.VANILLA, "map_*", "**", "e[vn]*_*.json"), recursive=True):
            for group in T._json(path).get("layers", ()):
                for o in group.get("objects") or ():
                    for q in o.get("properties", ()):
                        if q["name"] == "script_id" and str(q["value"]) in ids:
                            own[ids[str(q["value"])]].add((os.path.basename(os.path.dirname(path)), os.path.basename(path)[:-5], o["id"]))
        for name in S.index():
            for m in S.load(name)["Mnemonics"]:
                for n in names_in(m):
                    after[name].add(n)
        _triggers = collections.defaultdict(set)
        for name, objects in own.items():
            seen, todo = set(), [name]
            while todo:
                n = todo.pop()
                if n not in seen:
                    seen.add(n)
                    _triggers[n] |= objects
                    todo.extend(after.get(n, ()))
    return _triggers


def first_lines(prog, entry, known=lambda ins: True, mode="field"):
    """The lines an event can open with: the first `known` one on each of its ways."""
    out, seen, todo = [], set(), [(entry, ())]
    while todo:
        off, stack = todo.pop()
        ins = prog.code.get((off, mode))
        if ins is None or (off, stack) in seen or len(stack) > CALL_DEPTH:
            continue
        seen.add((off, stack))
        if ins.cls == "dialog" and "dlg" in ins.args and known(ins):
            out.append(ins)
        elif ins.name == "return" or ins.flow == "end":
            todo += [(stack[-1], stack[:-1])] if stack else []
        elif ins.name == "call":
            todo.append((ins.args["event"], (*stack, off + ins.size)))
        else:
            todo += [(to, stack) for kind, to in ins.targets if kind != "timer"]
            if ins.flow != "choice" and off not in prog.dead:
                todo.append((off + ins.size, stack))
    return out


_tells = {}


def tells(base, entry, script):
    """Whether a PR script is vanilla's event: it has one of the lines the event can open with (of those the PR has)."""
    key = id(base), entry, script
    if key not in _tells:
        finder = Finder(base, Scene(script, limit=1))
        _tells[key] = any(finder.found(i) for i in first_lines(base, entry, finder.marks))
    return _tells[key]


class Scenes:
    """What a port does with vanilla's scenes, trigger by trigger. `natives`: the PR scripts it changes; `rows`: each
    decision, for the report and the port's tests."""

    def __init__(self, prog, base, translator, owned=(), whole=(), same=()):
        """prog, base: the mod's and vanilla's Program; translator(name, SNES map, PR map, entity layer, whether the
        trigger takes the A button) -> the mod's Translator (of a joining() class); owned: Natives'; whole: the
        routines (SNES addresses) those scripts are for; same: Plan's."""
        self.prog, self.base, self.translator, self.owned, self.whole = prog, base, translator, owned, whole
        self.same = frozenset(same)
        self.natives, self.rows, self._plans, self.twins = Natives(owned), [], {}, {}
        self.how = None                 # what the last take() or native() came to

    def plan(self, entry, base_entry, script, snes_map, pr_map, layer, action=None):
        """(Plan, its own Natives with the edits in) for a trigger that ran PR script `script` for vanilla's event
        base_entry and runs the mod's `entry`."""
        key = entry, base_entry, script, snes_map, pr_map, layer, action
        if key not in self._plans:
            plan = Plan(Comparison(self.prog, self.base, entry, base_entry, snes_map, known=settled(pr_map), whole=self.whole), script,
                        lambda name, m, room: self.translator(name, m, room, layer, action), pr_map, self.same)
            for bit, flag in plan.twins.items():        # two flags for one bit: nothing tells which
                self.twins[bit] = flag if self.twins.get(bit, flag) == flag else None
            own = Natives(self.owned)
            if plan.how == "edit":
                try:
                    own.apply(plan, layer)
                    own.finish()
                    for name in own.scripts:
                        others = triggers()[name] - triggers()[script]
                        if tells(self.base, base_entry, name):      # the same event's in the room's other layers
                            others = {t for t in others if t[0] != pr_map or t[1] == layer}
                        if others and name in plan.own:     # (a change where the code stands is those events' too)
                            raise CannotPlace(f"{name} also plays for {sorted(others)[0]}")
                    missing = lost(plan, own.all(script), self.owned)
                    if missing:
                        raise CannotPlace("the PR's " + ", ".join(" ".join(map(str, k)) for k in missing) + " would be gone")
                    if not own.edits:
                        plan.how, plan.why = "keep", "its difference is put in another way"
                except (CannotPlace, ValueError) as e:
                    plan.how, plan.why = "replace", str(e)
            self._plans[key] = plan, own
        return self._plans[key]

    def take(self, entry, base_entry, script, *where):
        """The PR's script for a trigger that keeps its scene, with the mod's steps put in, or None: the mod's event is
        translated instead (rows say why). where: plan()'s SNES map, PR map, entity layer and button."""
        if not self._known(entry, base_entry):
            return None
        if entry != base_entry and any(i.off == base_entry for i in T.scene(self.prog, entry)):
            return None                     # the mod's own event, which goes on with vanilla's: native() is that part
        return self._take(entry, base_entry, script, *where)

    def _take(self, entry, base_entry, script, *where):
        plan, own = self.plan(entry, base_entry, script, *where)
        clash = self.natives.clash(plan) if plan.how == "edit" else None
        if clash:
            plan.how, plan.why = "replace", f"{clash[0]}[{clash[1]}] is another event's too, which changes it otherwise"
        if plan.how == "edit":
            self.natives.apply(plan, where[2])
        self._row(entry, base_entry, script, *where).update(
            {"how": plan.how, **({"why": plan.why} if plan.why else {}),
             **({"edits": [f"{s}[{at}] {what}" for s, at, what in own.edits]} if plan.how == "edit" else {})})
        self.how = plan.how
        return None if plan.how == "replace" else own.scripts.get(script) or S.load(script)

    def _known(self, entry, base_entry):
        return (entry, "field") in self.prog.code and (base_entry, "field") in self.base.code

    def foreign(self, entry, base_entry, script, *where):
        """Whether the PR's script at a trigger is another event's: vanilla's does nothing there."""
        return self._known(entry, base_entry) and self.plan(entry, base_entry, script, *where)[0].idle() and \
            self.plan(entry, base_entry, script, *where)[0].how == "replace"

    def unchanged(self, entry, base_entry, *where, songs=True):
        """Whether a mod's event is vanilla's but for staging: with no trigger of it in the PR's room, the PR starts that
        scene in another way (or not at all), and a new trigger would only play it twice. songs: another song is staging
        too (not for a room's entrance, which picks the room's)."""
        if not self._known(entry, base_entry):
            return False
        plan = self.plan(entry, base_entry, None, *where)[0]
        return plan.how == "keep" and (songs or not any(s.ins.cls == "sound" for h in plan.left_out for s in h.mod))

    def native(self, base_entry, script, *where):
        """The PR script a mod's event goes on with where it leads to vanilla's: with the mod's changes of that one."""
        if not self._known(base_entry, base_entry):
            return S.load(script)
        return self._take(base_entry, base_entry, script, *where) or S.load(script)

    def _row(self, entry, base_entry, script, *where):
        """The report's row for a trigger."""
        key = {"event": E.fmt(entry), "vanilla": E.fmt(base_entry), "script": script, "pr_map": where[1], "layer": where[2]}
        row = next((r for r in self.rows if key.items() <= r.items()), None)
        if row is None:
            row = key
            self.rows.append(row)
        return row

    def lost(self, entry, base_entry, script, where, scripts):
        """The PR's story steps the translation of a scene doesn't take: ["script: step"], into the trigger's row too. scripts:
        {name: script}, the trigger's first."""
        if not self._known(entry, base_entry):
            return []
        gone = lost(self.plan(entry, base_entry, script, *where)[0], scripts, self.owned)
        out = [f"{name}: " + " ".join(map(str, k)) for k, name in gone.items()]
        row = self._row(entry, base_entry, script, *where)
        row.setdefault("how", "wrapped")       # (the mod's own event, which goes on with vanilla's)
        if out:
            row["lost"] = out
        return out

    def finish(self):
        """[(script name, script, its PR room, or None: every room that has it)] to ship."""
        self.natives.finish()
        out = [(name, sc, None) for name, sc in self.natives.scripts.items()]
        return out + list({name: (name, sc, room) for name, sc, room in self.natives.after}.values())
