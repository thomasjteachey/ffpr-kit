"""Cut a PR scene down to what it does: the same script without its show (kit tool, any Pixel Remaster event script).

  .venv/Scripts/python tools/pr_scene_cut.py NAME [--answer N]     # what a cut keeps and drops of a vanilla script

A mod that removes cutscenes (by a randomizer flag, or by hand) wants
the scene's effects without the scene: its story flags, variables, party changes, items and gil, entity layers,
battles, map changes, vehicles, music, recoveries and autosaves, and every SysCall, but none of its lines, menus,
walks, animations, waits, fades out, shakes, flashes or sounds. cut() does that in place, keeping every
instruction at its index: a dropped one becomes a plain Nop (an unlabelled Nop runs as nothing; a label stays where it
was), so every jump, branch and call target (instruction indices, tools/pr_script.py) stays valid and the script's
segments too.

Where the scene leaves the party and the people is part of what it does: a guard steps aside, one who joined is gone,
the party is sent back from a way that is still shut, or has jumped a gap. So a puppet keeps its place: its moves become
one SetPos to where they end (in cells of the room, or from where it stood), and it is hidden or shown as in the end. A
puppet that goes nowhere is dropped. Only a walk to a row or a column (MoveTo) that says nothing of the other stays a
walk, at a run.

Nobody is darkened (HideMob: all but the named ones turn black in 0.7 s) or brought back slowly (RestoreMob): without the
waits between them the darkening would end last, and the party's leader stayed a black shadow on every map after it.

A menu (Select) takes a given answer: the Select becomes a Nop and the MessageSelection branches right
after it become a Jump (the first whose comparison holds for that answer: ＝, ≠, ＜...) or Nops; when none holds the
script falls through, as the game does when no branch matches.

What stays a judgement for the mod: which scripts to cut (the scene's own scripts, not optional talk), and the answer
each menu takes. tests/test_pr_scene_cut.py checks the cut against the original in a small script model.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pr_script as S  # noqa: E402

EQ = "＝"
CMP = {"＝": lambda a, b: a == b, "≠": lambda a, b: a != b, "≧": lambda a, b: a >= b, "≦": lambda a, b: a <= b,
       "＞": lambda a, b: a > b, "＜": lambda a, b: a < b}   # Branch's comparisons (category value OP operand)

# the show: instructions a cut turns into Nops
SHOW = frozenset({
    "Msg", "MsgClose", "MsgFunfare", "Select",                                 # lines and menus
    "Wait",                                                                     # timing
    "SetPuppet", "ExecPuppet", "FinishPuppet",                                  # puppets (their places stay: places())
    "Move", "MoveTo", "LookAt", "SetPos", "PlayAnim", "CueAnim", "Lerp", "Route", "Orient",
    "RideVehicleNPC",                                                           # an NPC's ride (animation)
    "PlaySE", "StopSE", "SyncSE",                                               # sounds
    "Shake", "Flash", "ColorFade", "ScreenEffect", "FadeOut", "ShowMapTitle", "Blank", "Water",   # screen
    "HideMob",                                                                  # everybody but these turns into a shadow
})


def _nop(o):
    return S.op("Nop", label=o.get("label", ""), kind=o.get("type", 1))


STEP = ((0, -1), (1, 0), (0, 1), (-1, 0))               # Move's directions: up, right, down, left
PLACES = ("SetPos", "Lerp", "Route", "Move", "MoveTo")
FLOW = ("Jump", "Branch", "BranchByLeader", "BranchByCharacter", "BranchByNumOfMember", "BranchByPlayerDirection")
RUN = 2                                                 # its speed (the scenes' own runs)
ROOM, OWN = "room", "own"                               # what a puppet's place is counted from, else an entity's id


def _at(o):
    """An instruction's operands, the ones it leaves out as 0."""
    return (((o.get("operands") or {}).get("iValues") or []) + [0] * 8)[:8]


def _end(ms, entry, last=("Exit",)):
    """Where a stretch of instructions ends."""
    return next((k for k in range(entry + 1, len(ms)) if ms[k]["mnemonic"] in last), len(ms))


class _Place:
    """Where instructions bring a puppet: `x`, `y` in cells of the room, or from an entity's place (its own at first)."""

    def __init__(self, entity, steps):
        """entity: whose place it is (None: of several, whose own places nobody can name)."""
        self.entity, self.base, self.x, self.y, self.layer = entity, [OWN, OWN], 0, 0, 0
        for o in steps:
            self.take(o["mnemonic"], _at(o))

    def take(self, mn, v):
        if mn == "Move":
            self.x, self.y = self.x + STEP[v[0]][0] * v[1], self.y + STEP[v[0]][1] * v[1]
        elif mn == "MoveTo":                            # to a row or a column (on a layer), or an entity's and on from there
            self.base[v[0]] = v[2] if v[1] else ROOM
            to = v[3] if v[1] else v[2]
            self.x, self.y = (self.x, to) if v[0] else (to, self.y)
            self.layer = v[3] if v[3] and not v[1] else self.layer
        else:
            self.layer = v[2] or self.layer
            if mn == "SetPos" and v[3] == 1 and v[4] == self.entity:
                self.x, self.y = self.x + v[0], self.y + v[1]
            else:
                self.base = [v[4] if mn == "SetPos" and v[3] == 1 else ROOM] * 2
                self.x, self.y = v[:2]

    def op(self, pose, kind):
        """The SetPos to there, or None where one can't say it."""
        base, other = (self.entity if b == OWN else b for b in self.base)
        if base is None or base != other:
            return None
        return S.op("SetPos", i=[self.x, self.y, self.layer] + ([] if base == ROOM else [1, base]), s=[pose], kind=kind)


def places(ms, entry, entity, each=False):
    """What stays of a puppet's instructions, {index: instruction}: one SetPos to where they end, and whether it is hidden
    then. Where that can't be said, or with `each`, every step of them. None: they jump about."""
    span = range(entry + 1, _end(ms, entry))
    if any(ms[k]["mnemonic"] in FLOW for k in span):
        return None
    out = {k: S.op(ms[k]["mnemonic"], kind=ms[k]["type"]) for k in span if ms[k]["mnemonic"] in ("Hide", "Show")}
    out = {k: o for k, o in out.items() if each or k == max(out)}
    steps = [k for k in span if ms[k]["mnemonic"] in PLACES]
    if not steps:
        return out

    def there(which):
        last = ms[which[-1]]
        pose = last["operands"]["sValues"][0] if last["mnemonic"] == "SetPos" else ""
        return _Place(entity, [ms[k] for k in which]).op(pose, last["type"])

    op = None if each else there(steps)
    if op is None:
        out.update({k: there([k]) or _run(ms[k]) for k in steps})
    elif _at(op)[:5] != [0, 0, 0, 1, entity]:
        out[steps[-1]] = op
    return out


def _run(o):
    """A walk that stays, at a run and without its animation."""
    v = _at(o)
    v[{"Move": 2, "MoveTo": 4}[o["mnemonic"]]] = RUN
    return S.op(o["mnemonic"], i=v, kind=o["type"])


def _staged(ms):
    """{index: what stays there} of the puppets: the ones who end up elsewhere, and the ExecPuppets that send them. Each is
    waited for (what stays of them takes no time), so what ran meanwhile comes one after the other."""
    users = {}                                          # {where instructions end: {(where they begin, whose they are)}}
    for o in ms:
        if o["mnemonic"] == "SetPuppet":
            users.setdefault(_end(ms, _at(o)[2]), set()).add((_at(o)[2], _at(o)[1]))
    out, waiting = {}, False
    for k, o in enumerate(ms):
        if o["mnemonic"] == "SetPuppet":
            _, entity, entry = _at(o)[:3]
            same = users[_end(ms, entry)]
            stays = places(ms, entry, entity if len(same) == 1 else None, each=len({e for e, _ in same}) > 1)
            if stays:
                out.update(stays)
                out[k] = o
                waiting = True
        elif o["mnemonic"] == "ExecPuppet" and waiting:
            out[k] = S.op("ExecPuppet", label=o.get("label", ""), kind=o["type"])
            waiting = False
        elif o["mnemonic"] == "Call" and _at(o)[1] == 1:
            entry = _at(o)[0]
            end = _end(ms, entry, ("Return", "Exit", *FLOW))
            if end < len(ms) and ms[end]["mnemonic"] == "Return":
                out[k] = S.op("Call", i=[entry], label=o.get("label", ""), kind=o["type"])
    return out


def cut(sc, answer=0):
    """Cut a script in place (SHOW -> Nop but for where everybody ends up; menus answered `answer`). Returns how many
    instructions were cut."""
    ms = sc["Mnemonics"]
    n = 0
    stays = _staged(ms)
    for k, o in enumerate(ms):
        mn = o["mnemonic"]
        if k in stays:
            ms[k] = stays[k]
            continue
        if mn == "RestoreMob":                          # at once, as the maps' own scripts call it
            ms[k] = S.op(mn, label=o.get("label", ""), kind=o["type"])
        if mn not in SHOW:
            continue
        ms[k] = _nop(o)
        n += 1
        if mn != "Select":
            continue
        j = k + 1
        while j < len(ms) and ms[j]["mnemonic"] == "Branch" and ms[j]["operands"]["sValues"][0] == "MessageSelection":
            iv, sv = ms[j]["operands"]["iValues"], ms[j]["operands"]["sValues"]
            hit = sv[2] == "imm" and CMP.get(sv[1], lambda a, b: False)(answer, iv[1])
            ms[j] = S.op("Jump", i=[iv[2]], label=ms[j].get("label", "")) if hit else _nop(ms[j])
            j += 1
            if hit:
                break
    return n


def kept(sc):
    """The instructions a cut keeps that change something (not flow, not Nops): [(index, mnemonic)]."""
    flow = {"Nop", "Branch", "Jump", "Call", "Return", "Exit", "BranchByLeader", "BranchByCharacter",
            "BranchByNumOfMember", "BranchByPlayerDirection"}
    return [(k, o["mnemonic"]) for k, o in enumerate(sc["Mnemonics"]) if o["mnemonic"] not in SHOW | flow]


if __name__ == "__main__":
    import collections
    import copy
    args = sys.argv[1:]
    answer = 0
    if "--answer" in args:
        i = args.index("--answer")
        answer = int(args[i + 1])
        del args[i:i + 2]
    if not args:
        sys.exit(__doc__)
    for name in args:
        sc = S.load(name)
        c = copy.deepcopy(sc)
        n = cut(c, answer)
        dropped = collections.Counter(o["mnemonic"] for o in sc["Mnemonics"] if o["mnemonic"] in SHOW)
        print(f"{name}: {len(sc['Mnemonics'])} instructions, {n} cut ({', '.join(f'{k} {v}' for k, v in dropped.most_common())})")
        print("  kept: " + ", ".join(f"{k}:{m}" for k, m in kept(c)))
