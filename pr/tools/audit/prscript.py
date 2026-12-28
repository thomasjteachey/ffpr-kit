"""The remaster's field scripts read without the game: what a script can do from a given story state.

A script (sc_*.json) is a list of commands ("Mnemonics") with labels; jumps name a command's index. Read here:
  Branch [flag, value, target] ("ScenarioFlagN", "=", "imm")   a story flag's test: one way when the flag's value is
                                                               known, both ways when it isn't; any other variable both
  BranchBy... [..]                    every operand that is a labelled command's index is a way it can go
  Jump [target], Call [target] ... Return, SetPuppet [slot, entity, target]   (an actor's own routine)
  ChangeScript "name"                 runs another script too (a scene sets its room up with the room's own);
                                      Encount / EncountBoss / SetTimer / ChangeMap name the script that runs afterwards,
                                      and ChangeMap ends this one
  Exit                                the end
Everything else is an effect, kept as (command, integer operands, text operands). The walk is over-approximate on
purpose: it follows every way a script can go that the flags don't rule out, so "can't" is a sure answer and "can" may
need the story state it doesn't model (party, items, the player's choice).

    python -m audit.prscript weights ff5 [extract]      (from tools/) -> data/ff5_script_weights.json: {script: "reward" | "scene"},
                                              every script of the game's that a port may have to keep from starting
"""
import os
from functools import lru_cache

from .model import SERIAL

FLAG_PREFIX = "ScenarioFlag"
# s[0]: a script that runs later (after the fight, the timer, the map change)
FOLLOWS = {"Encount", "EncountBoss", "SetTimer", "SetEventSkipMode", "ChangeMap"}
EQUALS = ("＝", "=", "==")
DIFFERS = ("≠", "!=", "<>")

# what an effect is, for the audits: the commands that change what the player has or where the story is
PROGRESS = {"GetItem", "RemoveItem", "SetVehicle", "LoseVehicle", "Encount", "EncountBoss", "SetFlag", "ResetFlag",
            "ChangeMap", "UseItem", "AddCondition", "RemoveGil", "OrganizePartySlot", "ChangePartySlot", "GoToTitle"}
# ... that change what the player has, who is in the party or what they must fight: never right twice
HEAVY = {"GetItem", "RemoveItem", "SetVehicle", "LoseVehicle", "Encount", "EncountBoss", "UseItem", "AddCondition",
         "RemoveGil", "AddGil", "OrganizePartySlot", "ChangePartySlot", "GoToTitle"}
LINES = {"Msg", "MsgFunfare", "Select"}
SCENE = LINES | {"Move", "MoveTo", "FadeOut", "FadeIn", "PlayAnim", "CueAnim", "Shake", "Flash", "ColorFade", "Lerp",
                 "HidePlayer", "ScreenEffect", "PlaySE"}
JOB, JOIN, LEAVE = "ジョブ開放", "パーティ加入", "パーティ離脱"
# ... or by name (FF IV: "カイン加入", "エンタープライズ入手", "メテオを習得"): someone joins or leaves, a ship or a spell is got
JOINS, LEAVES, GETS = "加入", "離脱", ("入手", "習得")


def flag_of(name):
    """"ScenarioFlag2" -> segment 1 (the port's native_flags rows count segments from 0), or None."""
    if name.startswith(FLAG_PREFIX) and name[len(FLAG_PREFIX):].isdigit():
        return int(name[len(FLAG_PREFIX):]) - 1
    return None


class Result:
    def __init__(self):
        self.effects = set()      # (command, ints, texts)
        self.reads = set()        # (segment, index) of the story flags tested
        self.scripts = set()      # the scripts walked
        self.missing = set()      # scripts named but not found
        self.layers = set()       # the story layers (ev_*.json) it puts on the field (SetEntities)
        self.ported = set()       # the scripts walked that the port wrote (its own edit of the remaster's)

    def names(self):
        return {e[0] for e in self.effects}

    def of(self, *names):
        return sorted(e for e in self.effects if e[0] in names)

    def syscalls(self, prefix=""):
        return sorted(e[2][0] for e in self.effects if e[0] == "SysCall" and e[2] and e[2][0].startswith(prefix))

    def party(self):
        """The game's own calls that change who is in the party, or give it a job, a ship or a spell."""
        return [c for c in self.syscalls() if c.startswith((JOB, JOIN, LEAVE)) or c.endswith((JOINS, LEAVES, *GETS))]

    def sets(self):
        """{(segment, index): {values}} of the story flags it can set or clear."""
        out = {}
        for name, ints, texts in self.effects:
            if name in ("SetFlag", "ResetFlag") and texts and flag_of(texts[0]) is not None and ints:
                out.setdefault((flag_of(texts[0]), ints[0]), set()).add(int(name == "SetFlag"))
        return out

    def summary(self):
        """What a person needs to know it does, shortest first."""
        out = []
        gets = self.of("GetItem")
        if gets:
            out.append("gives content " + ", ".join(f"{e[1][0]}x{e[1][1]}" for e in gets[:4]))
        for starts, ends, word in ((JOB, GETS, "opens a job" if self.syscalls(JOB) else "gives a ship or a spell"),
                                   (JOIN, JOINS, "adds a character"), (LEAVE, LEAVES, "removes a character")):
            if any(c.startswith(starts) or c.endswith(ends) for c in self.syscalls()):
                out.append(word)
        kit = [s for s in self.syscalls("KIT:")]
        if kit:
            out.append("kit call " + "; ".join(kit[:3]))
        fights = self.of("Encount", "EncountBoss")
        if fights:
            out.append("starts battle " + ", ".join(str(e[1][0]) for e in fights[:4]))
        if self.of("SetVehicle", "LoseVehicle"):
            out.append("moves a vehicle")
        warps = self.of("ChangeMap")
        if warps:
            out.append("warps to PR map " + ", ".join(str(e[1][0]) for e in warps[:4]))
        sets = self.sets()
        if sets:
            out.append(f"sets {len(sets)} story flag(s)")
        lines = self.of(*LINES)
        if lines:
            out.append(f"{len(lines)} line(s)")
        return "; ".join(out) or ("a scene with no line" if self.names() & SCENE else "nothing a player sees")

    def progress(self):
        return bool(self.names() & PROGRESS or self.party() or self.syscalls("KIT:"))

    def shows(self):
        return bool(self.names() & SCENE)

    def heavy(self):
        return bool(self.names() & HEAVY or self.party() or self.syscalls("KIT:"))

    def lines(self):
        return len(self.of(*LINES))


SCENE_LINES = 4       # lines: from here a script that sets story flags is a scene, not a remark


def weight(r):
    """What a script would do to a player who meets it by surprise: "reward" (it gives or takes something, changes the
    party or starts a fight), "scene" (it plays a scene and marks it seen), "remark" (a line or a flag), or None (a
    door, a switch's animation, nothing). r: a Result, or None."""
    if r is None or not (r.progress() or r.shows()):
        return None
    if r.heavy():
        return "reward"
    if r.lines() >= SCENE_LINES and r.sets():
        return "scene"
    return "remark" if r.lines() or r.sets() else None


# commands of a script that only shows the room change: objects hide, slide or play an animation, flags remember it
SHOWS = {"Nop", "Wait", "PlaySE", "StopSE", "Shake", "CueAnim", "PlayAnim", "ExecPuppet", "Hide", "Show", "Calc", "Lerp", "LookAt",
         "SetPos", "SetFlag", "ResetFlag", "ColorFade", "Flash", "FadeIn", "FadeOut", "ChangeScript", "Encount"}


def _moves_party(ms):
    """Whether a script's commands walk the player's own figure (or one the script doesn't name), not only the room's
    objects: a puppet block (SetPuppet [slot, entity, first command]) of a party entity (below 0), or no block."""
    blocks = {i[2]: i[1] for m in ms if m.get("mnemonic") == "SetPuppet" and len(i := (m["operands"].get("iValues") or [])) > 2}
    for at, m in enumerate(ms):
        if m.get("mnemonic") in ("Move", "MoveTo"):
            first = max((b for b in blocks if b <= at), default=None)
            if first is None or blocks[first] <= 0:
                return True
    return False


def shows(scripts, name):
    """The remaster's side of an SNES event that changes a room's tiles (a wall opens, a switch turns): whether the
    script does nothing but show the room change, its fight apart. -> None (it does more, or changes nothing), else the
    script its fight goes on to ("" without a fight). The party must not move in it: the SNES event moves it."""
    r = scripts.run(name)
    if any(_moves_party(scripts.doc(n) or []) for n in r.scripts):
        return None
    if r.syscalls() or r.names() - SHOWS - {"Move", "MoveTo"} or not r.names() & {"CueAnim", "Hide"} or r.missing:
        return None
    after = {(m["operands"].get("sValues") or [""])[0] for m in scripts.doc(name) or [] if m.get("mnemonic") == "Encount"}
    return None if len(after) > 1 or after == {""} or (r.of("Encount") and not after) else next(iter(after), "")


DOOR = {"Nop", "Exit", "SetFlag", "ResetFlag", "ChangeMap", "Branch", "Jump", "PlaySE", "Wait", "FadeOut", "FadeIn",
        "Call", "Return", "SetPuppet", "ExecPuppet", "CueAnim", "Lerp"}      # (the last: the party climbs a rope to it)
PLACE_FLAGS = 1       # the segment of the story flags the remaster keeps a place's switches in (a wall that stands open)


def door(scripts, name):
    """[[[PR map, arrival point] it can lead to], [[segment, index, value]]] of a script that is a door and no more: it changes the map,
    and may set switches of the place first, which the room beyond is drawn from (a wall stands open for the party that
    comes back through it). None for any other. The switches of one that goes by the story aren't told: []."""
    ms = scripts.doc(name) or []
    ops = [m.get("mnemonic") for m in ms]
    if "ChangeMap" not in ops or set(ops) - DOOR:
        return None
    sets = [[flag_of(m["operands"]["sValues"][0]), m["operands"]["iValues"][0], int(m["mnemonic"] == "SetFlag")]
            for m in ms[:ops.index("ChangeMap")] if m["mnemonic"] in ("SetFlag", "ResetFlag")]
    return [sorted({tuple(m["operands"]["iValues"][:2]) for m in ms if m["mnemonic"] == "ChangeMap"}),
            [] if {"Branch", "Jump"} & set(ops) else [s for s in sets if s[0] == PLACE_FLAGS]]


class GameFiles:
    """The game's own files as Scripts reads a seed, no port laid over them."""

    def __init__(self, van):
        self.van, self.roots = van, []

    @staticmethod
    def is_ours(_path):
        return False


class Scripts:
    """The scripts of one seed (the port's files over the game's), found by name."""

    def __init__(self, seed):
        self.seed = seed
        self._index = None

    def _all(self):
        if self._index is None:
            idx = {}
            for root in [self.seed.van] + self.seed.roots:      # the port's last: it wins
                if not os.path.isdir(root):
                    continue
                for group in os.listdir(root):
                    if not group.startswith("map_"):
                        continue
                    base = os.path.join(root, group, *SERIAL, "Res", "Map")
                    for d, _dirs, files in os.walk(base):
                        for f in files:
                            if f.startswith("sc_") and f.endswith(".json"):
                                idx.setdefault(f[:-5], {})[os.path.relpath(d, base).replace("\\", "/")] = os.path.join(d, f)
            self._index = idx
        return self._index

    @lru_cache(maxsize=None)
    def path(self, name, room=None):
        """A script's file by name: the room's own copy first, then its place's, then any."""
        hits = self._all().get(name)
        if not hits:
            return None
        if room:
            place = "_".join(room.split("_")[:2])
            for key in (f"{place}/{room}", place):
                if key in hits:
                    return hits[key]
            near = sorted(k for k in hits if k.startswith(place + "/"))
            if near:
                return hits[near[0]]
        return hits[sorted(hits)[0]]

    def doc(self, name, room=None):
        """A script's commands by name, or None."""
        path = self.path(name, room)
        return self._load(path) if path else None

    def ported(self, name, room=None):
        """Whether the port wrote that script (a file of the port's folder, not the game's)."""
        path = self.path(name, room)
        return bool(path) and self.seed.is_ours(path)

    @staticmethod
    @lru_cache(maxsize=None)
    def _load(path):
        import json
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("Mnemonics") or []

    def run(self, name, flags=lambda seg, idx: None, room=None, into=None):
        """Everything script `name` can do from its Main, with the story flags as flags(segment, index) gives them
        (0, 1, or None for either). `into`: a Result to add to (several scripts as one)."""
        res = into or Result()
        todo = [(name, None)]
        seen = set()
        while todo:
            sname, at = todo.pop()
            ms = self.doc(sname, room)
            if ms is None:
                res.missing.add(sname)
                continue
            res.scripts.add(sname)
            if self.ported(sname, room):
                res.ported.add(sname)
            if at is None:
                at = next((i for i, m in enumerate(ms) if m.get("label") == "Main"), 0)
            labelled = {i for i, m in enumerate(ms) if m.get("label")}
            while 0 <= at < len(ms) and (sname, at) not in seen:
                seen.add((sname, at))
                m = ms[at]
                op = m.get("mnemonic") or ""
                o = m.get("operands") or {}
                ints = tuple(o.get("iValues") or ())
                texts = tuple(x for x in (o.get("sValues") or ()) if x)
                if op in ("Exit", "Return"):
                    break
                if op == "Jump":
                    at = ints[0] if ints else len(ms)
                    continue
                if op == "Branch":
                    seg = flag_of(texts[0]) if texts else None
                    target = ints[2] if len(ints) > 2 else None
                    taken = None
                    if seg is not None:
                        res.reads.add((seg, ints[0]))
                        v = flags(seg, ints[0])
                        if v is not None and len(texts) > 1 and texts[1] in EQUALS + DIFFERS:
                            taken = (v == ints[1]) == (texts[1] in EQUALS)
                    if target is not None and taken is not False:
                        todo.append((sname, target))
                    if taken is True:
                        break
                elif op.startswith("BranchBy"):
                    todo.extend((sname, t) for t in ints if t in labelled)
                elif op == "Call" and ints:
                    todo.append((sname, ints[0]))
                elif op == "SetPuppet":
                    if len(ints) > 2 and ints[2] in labelled:
                        todo.append((sname, ints[2]))
                elif op in ("ChangeScript", "ChangeScriptAtOnTrigger"):
                    res.effects.add((op, ints[:2], texts[:1]))
                    if texts:                      # the room's own script set up again, then this one goes on
                        todo.append((texts[0], None))
                else:
                    if op in FOLLOWS and texts:
                        todo.append((texts[0], None))
                    if op == "SetEntities":
                        res.layers.update(texts)
                    elif op and op != "Nop":
                        res.effects.add((op, ints[:5], texts[:2]))
                    if op == "ChangeMap":
                        break                      # the map changes: the script ends there
                at += 1
        return res


def weights(van):
    """({script name: "reward" | "scene"} of the game's own scripts (weight, from any story state), by name; the names
    among them that go by a story flag)."""
    sc = Scripts(GameFiles(van))
    runs = {n: sc.run(n) for n in sorted(sc._all())}
    out = {n: w for n, w in ((n, weight(r)) for n, r in runs.items()) if w in ("reward", "scene")}
    return out, [n for n in out if runs[n].reads]


def main(argv):
    import json
    from prkit import games
    if len(argv) not in (2, 3) or argv[0] != "weights":
        raise SystemExit(__doc__)
    path = os.path.join(os.path.dirname(__file__), "..", "..", "data", f"{argv[1]}_script_weights.json")
    van = argv[2] if len(argv) > 2 else games.get(argv[1]).vanilla
    scripts, by_flags = weights(van)
    if not scripts:
        raise SystemExit(f"no scripts in {van}: name the game's extract (weights {argv[1]} <folder>)")
    game = Scripts(GameFiles(van))
    walls = {n: a for n in sorted(game._all()) if (a := shows(game, n)) is not None}
    doors = {n: d for n in sorted(game._all()) if (d := door(game, n)) is not None}
    doc = {"_about": "What each of the remaster's own field scripts does to a player who meets it where a mod has its "
                     "own events: \"reward\" (gives or takes something, changes the party, starts a fight) or \"scene\" "
                     "(lines and story flags). Written by tools/audit/prscript.py; read by the porter (the package's "
                     "\"cut\"). \"by_flags\": the ones that go by a story flag, which no port sets as the remaster "
                     "does (NativeScripts.flag_driven). \"shows\": the ones that only show a change of the room (a "
                     "wall opens), with the script their fight goes on to (NativeScripts.room_changes). \"doors\": "
                     "the ones that are a door: the maps and arrival points, and the place's switches they set (NativeScripts.doors).",
           "scripts": scripts, "by_flags": by_flags, "shows": walls, "doors": doors}
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=0, ensure_ascii=False)
        f.write("\n")
    print(f"{len(doc['scripts'])} scripts -> {os.path.normpath(path)}")


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
