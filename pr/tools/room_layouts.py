"""A PR room's load script (sc_map_*.json) read without the game: which story layouts it puts on the field, and which
objects it leaves hidden, from what the story flags say. The same for every game; no room, flag or mod is named here.

The script picks the room's layouts (ev_*.json) with `SetEntities <layer>` behind `Branch` tests on story flags
(ScenarioFlag1-4, TreasureFlag1-4, map/area variables) and `BranchByCharacter` party tests, and hides objects with
puppet `Hide`s behind more tests.

  walk       every way through the script (Branch both ways on a value it doesn't know, SetFlag / ResetFlag / Calc
             tracked, Call/Return, Jump, Exit, SetPuppet entries that Hide/Show) with what each assumed
  endings    the states a script can leave the room in, some flags' values given
  Layouts    a port's side: which of a room's objects its player can meet

Branch semantics (tools/pr_script.py): Branch [index, value, target] [category, op, "imm"] jumps when
category[index] op value; BranchByCharacter [character, v, scope, target] jumps when the character is
present (v 0) / absent (v 1) in the party (scope 0) or among those recruited (scope 1). Map-local
variables start at 0 when a room loads (not settable from a test); story and treasure flags are 0/1.
"""

FLAG_CATS = tuple(f"{k}Flag{n}" for k in ("Scenario", "Treasure") for n in (1, 2, 3, 4))
RESET_AT_LOAD = ("MapLocalVariable", "ScriptLocalVariable")     # 0 when the room loads; a test can't preset them
OPS = {"＝": lambda a, b: a == b, "≦": lambda a, b: a <= b, "≧": lambda a, b: a >= b,
       "＞": lambda a, b: a > b, "＜": lambda a, b: a < b, "≠": lambda a, b: a != b}
VAR_DOMAIN = range(0, 256)
DEFAULT_LAYER = "entity_default"
MENU = "MessageSelection"       # a Select's answer: each menu a new choice (the harness's `answer`, not a flag)
MAX_CALL_DEPTH = 12


def _domain(cat):
    return (0, 1) if cat.startswith(FLAG_CATS) else VAR_DOMAIN


def operands(m):
    o = m.get("operands") or {}
    return o.get("iValues") or [], o.get("sValues") or []


def _main_entry(script):
    for s in script.get("Segments") or []:
        if s.get("Label") == "Main":
            return s["EntryPoint"], s["EntryPoint"] + s["Count"]
    return 0, len(script.get("Mnemonics") or [])


def _puppet_effect(ms, entry):
    """A puppet entry's effect on its entity's visibility: True hidden, False shown, None neither."""
    out = None
    for m in ms[entry:entry + 40]:
        mn = m.get("mnemonic")
        if mn == "Hide":
            out = True
        elif mn == "Show":
            out = False
        elif mn in ("Exit", "Return"):
            break
    return out


def _hide_guard(ms, pc):
    """A mod's "shown_<entity>" guard: Branch -> label after a Call into a segment that only hides
    entities. The entities it hides, or None when the branch is anything else."""
    iv, sv = operands(ms[pc])
    if len(iv) < 3 or iv[2] != pc + 2 or pc + 1 >= len(ms) or ms[pc + 1].get("mnemonic") != "Call":
        return None
    seg = operands(ms[pc + 1])[0][0]
    hidden = []
    for m in ms[seg:seg + 12]:
        mn = m.get("mnemonic")
        if mn == "SetPuppet":
            piv = operands(m)[0]
            if _puppet_effect(ms, piv[2]) is not True:
                return None
            hidden.append(piv[1])
        elif mn == "Return":
            return hidden or None
        elif mn not in ("Nop", "ExecPuppet"):
            return None
    return None


def walk(script, goal_layer=None, goal_entity=None, fixed=None, limit=400, max_states=60000, fails=False, guards=True):
    """Ways from the Main entry to the script's end that add `goal_layer` (None: any) and leave
    `goal_entity` not hidden (None: any). Each: {"flags": {(cat, index): value}, "party": {character:
    present}} with what the way assumed (values the script set itself aren't in it). `fixed` values
    are taken as known instead of forked on. fails=True: every way to the end, each with "ok", the "layers"
    it added and the entities it left "hidden", and None when there were more than `limit` (or the walk
    stopped early). guards=False: a guard that hides another entity than the goal is followed like any
    branch (endings: every entity's own answer)."""
    ms = script.get("Mnemonics") or []
    start, end = _main_entry(script)
    fixed = dict(fixed or {})
    found, seen = [], set()
    # a state: pc, call stack, known values, assumptions, party assumptions, layers added, entity -> hidden
    stack = [(start, (), dict(fixed), {}, {}, frozenset(), ())]
    states = 0
    while stack and len(found) < limit and states < max_states:
        pc, calls, known, assumed, party, layers, hidden = stack.pop()
        while True:
            states += 1
            done = pc < 0 or pc >= len(ms) or (pc >= end and not calls)
            if not done:
                key = (pc, calls, tuple(sorted(known.items())), tuple(sorted(party.items())), layers, hidden)
                if key in seen:
                    break
                seen.add(key)
                m = ms[pc]
                mn = m.get("mnemonic")
                iv, sv = operands(m)
                if mn == "Exit" and not calls:
                    done = True
            if done:
                hid = dict(hidden)
                ok = (goal_layer in (None, DEFAULT_LAYER) or goal_layer in layers) and not hid.get(goal_entity, False)
                if ok or fails:
                    found.append({"flags": {k: _pick(k[0], v) for k, v in assumed.items()}, "party": dict(party), "ok": ok,
                                  "layers": layers, "hidden": frozenset(e for e, h in hid.items() if h)})
                break
            if mn in ("Exit", "Return"):
                if not calls:
                    break
                pc, calls = calls[-1], calls[:-1]
                continue
            if mn == "Jump":
                pc = iv[0]
                continue
            if mn == "Call":
                if len(calls) >= MAX_CALL_DEPTH:
                    break           # a call loop (a script calling itself): not a way to the end
                calls, pc = calls + (pc + 1,), iv[0]
                continue
            if mn == "SetEntities" and sv:
                layers = layers | {sv[0]}
            elif mn == "SetPuppet" and len(iv) > 2:
                eff = _puppet_effect(ms, iv[2])
                if eff is not None:
                    hidden = tuple(sorted({**dict(hidden), iv[1]: eff}.items()))
            elif mn in ("SetFlag", "ResetFlag") and sv and iv:
                known = {**known, (sv[0], iv[0]): 1 if mn == "SetFlag" else 0}
            elif mn == "Calc" and len(sv) > 2 and sv[1] == "←" and sv[2] == "imm":
                known = {**known, (sv[0], iv[0]): iv[1] if len(iv) > 1 else 0}   # [index, value] [cat, "←", imm]
            elif mn == "SetRandomValue" and sv:
                known = {k: v for k, v in known.items() if k[0] != sv[0]}
            elif mn in ("Select", "MsgYesNo"):
                # each menu is a new choice: what an earlier one's answer was says nothing about this one's
                known = {k: v for k, v in known.items() if k[0] != MENU}
                assumed = {k: v for k, v in assumed.items() if k[0] != MENU}
            elif mn == "Branch" and len(sv) > 2 and sv[2] == "imm" and sv[1] in OPS and len(iv) > 2:
                cat, idx, val, tgt = sv[0], iv[0], iv[1], iv[2]
                test, k = OPS[sv[1]], (sv[0], iv[0])
                if k not in known and cat.startswith(RESET_AT_LOAD):
                    known = {**known, k: 0}
                cur = known.get(k)
                if isinstance(cur, int):
                    pc = tgt if test(cur, val) else pc + 1
                    continue
                guard = _hide_guard(ms, pc) if guards else None
                if guard is not None and goal_entity not in guard:
                    pc = tgt            # hides someone else: no effect on the way, no assumption
                    continue
                left = [v for v in _domain(cat) if cur is None or v not in cur[1]]   # values still possible
                if sv[1] == "＝":
                    # equal: that value; not equal: still open but for the values ruled out so far (a menu's
                    # Branch chain 0, 1, 2, then "else" is choice 3, not one representative value per side)
                    rest = [v for v in left if v != val]
                    ways = []
                    if rest:
                        ne = rest[0] if len(rest) == 1 else ("ne", frozenset((cur[1] if cur else frozenset()) | {val}))
                        ways.append((pc + 1, ne))
                    if val in left:
                        ways.append((tgt, val))
                else:
                    ways = [(to, vals[0]) for vals, to in (([v for v in left if not test(v, val)], pc + 1),
                                                          ([v for v in left if test(v, val)], tgt)) if vals]
                for to, v in ways:
                    stack.append((to, calls, {**known, k: v}, {**assumed, k: v}, party, layers, hidden))
                break
            elif mn == "BranchByCharacter" and len(iv) > 3:
                char, v, tgt = iv[0], iv[1], iv[3]
                if char in party:
                    pc = tgt if party[char] == (v == 0) else pc + 1
                    continue
                for present in (False, True):
                    stack.append((tgt if present == (v == 0) else pc + 1, calls, known, assumed,
                                  {**party, char: present}, layers, hidden))
                break
            pc += 1
    if fails and (stack or states >= max_states):
        return None
    return found


def endings(script, fixed):
    """{(layers added, entities hidden)}: every state the load script can leave the room in when the flags in
    `fixed` have those values, or None when there are too many ways to tell."""
    ways = walk(script, fixed=fixed, fails=True, guards=False)
    return None if ways is None else {(w["layers"], w["hidden"]) for w in ways}


class Layouts:
    """Which of a room's objects a port's player can meet. A port's story runs on its own state, so the remaster's
    story flags stay as a new game has them (0), but for the ones the port maps to that state (`native_flags`, a
    package's rows [segment, index, bit(, 1: always set)]); an object on a story layout that waits for any other
    flag never comes, and one the room's script hides without it never shows.
    objects(room) -> [(file, type, x, y, properties)]; script(room) -> the room's load script or None."""

    def __init__(self, objects, script, native_flags):
        self.objects, self.script = objects, script
        self.mapped = {(f"ScenarioFlag{r[0] + 1}", r[1]): 1 if len(r) > 3 and r[3] else None for r in native_flags or ()}
        self._rooms = {}

    def _room(self, room):
        """({entity id: {layer}}, the room's endings or None: anything goes)."""
        if room not in self._rooms:
            layers = {}
            for fn, _t, _x, _y, p in self.objects(room):
                if "entity_id" in p:
                    layers.setdefault(p["entity_id"], set()).add(fn.removesuffix(".json"))
            script = self.script(room)
            ends = {(frozenset(), frozenset())} if script is None else endings(script, self._fixed(script))
            self._rooms[room] = layers, ends
        return self._rooms[room]

    def _fixed(self, script):
        out = {}
        for m in script.get("Mnemonics") or []:
            iv, sv = operands(m)
            if m.get("mnemonic") == "Branch" and sv and iv and sv[0].startswith("ScenarioFlag"):
                v = self.mapped.get((sv[0], iv[0]), 0)
                if v is not None:
                    out[sv[0], iv[0]] = v
        return out

    def __call__(self, room, entity):
        """{True, False}: whether the object can be on the field, and whether it can be missing. An entity the room's
        files don't have (one the port adds) counts as there."""
        layers, ends = self._room(room)
        if entity not in layers:
            return {True}
        if ends is None:
            return {True, False}
        return {entity not in hidden and bool(layers[entity] & (added | {DEFAULT_LAYER})) for added, hidden in ends}


def _pick(cat, v):
    """An assumption's value: a number, or ("ne", ruled out) -> the smallest value left."""
    return v if isinstance(v, int) else next(x for x in _domain(cat) if x not in v[1])
