"""The mod's numbers written into the monster AI scripts a port keeps.

A boss whose fight needs the game's own battle routine keeps the game's own AI script (port_ai: BossPolicy), and
with it every value of the unmodded game: the spells the mod replaced, the HP it changes its turns at, the turn
the mod took away (a boss that flees though the mod forbids it). Where the mod changed only values and kept the
script's shape, those values can be written into a copy of the game's script row by row:

  rewrite(doc, vanilla, modded, attack) -> (rows, notes)

vanilla/modded are (main, counter) op lists (snes_ai.script), attack(mod, a) the game's ability for SNES attack a
in either script. What couldn't be placed is in the notes: nothing is guessed.
"""
import copy
import difflib
from collections import Counter, OrderedDict

NOTHING = 0xFE
IDLE = 696                # the game's "do nothing" ability
MIN_SHAPE = 0.75          # below it the mod wrote a script of its own: its values have no rows here
CHECK_HP = 0x06
SELF = 0x36
TIMERS = (0x0B, 0x16)
# the first ability among a row's iValues (the ones before it are a timer, an element, a condition...)
ABILITY_AT = {"Act": 0, "LoopAct": 0, "CounterAct": 0, "FinalAttackAct": 0, "FirstAttackAct": 0,
              "FinalLoopAttackAct": 0, "FirstLoopAttackAct": 0, "CounterActAll": 0, "CounterPlayerAct": 0,
              "DamagedCounterAct": 0, "AllActForCounter": 0, "CounterActRandom": 0, "CounterActByHit": 0,
              "ActForConditionTargetOnTurn": 0, "TimerAttackAct": 1, "CounterActReceiveCommand": 1,
              "CounterActAttribute": 1, "CounterActAttributeMultiAbility": 1, "CounterActByAbility": 1,
              "CounterActByForAiTypeId": 1, "ActForTarget": 2, "IsConditionAct": 2, "CounterActAnyConditionTarget": 2}
BY_CHANCE = {"Act", "CounterAct", "CounterActAll", "CounterActRandom", "CounterActByHit", "CounterPlayerAct"}


def is_act(op):
    return op[0] in ("attack", "random")


def attacks(op):
    return tuple(op[1]) if op[0] == "random" else tuple(op[1][:1])


def shape(op):
    """What an op does, without its values: two scripts of one shape differ only in numbers."""
    if is_act(op):
        return "act"
    return f"if {op[1][0]}" if op[0] == "if" else op[0]


def aligned(a, b):
    """[(op of a or None, op of b or None)] and how alike the two shapes are (0..1), lines aside."""
    a, b = [x for x in a if x[0] != "message"], [x for x in b if x[0] != "message"]
    sm = difflib.SequenceMatcher(None, [shape(x) for x in a], [shape(x) for x in b], autojunk=False)
    out = []
    for tag, i, j, k, m in sm.get_opcodes():
        if tag == "equal":
            out += list(zip(a[i:j], b[k:m]))
        else:
            out += [(x, None) for x in a[i:j]] + [(None, x) for x in b[k:m]]
    return out, sm.ratio()


def _in_order(places, n):
    """The n-th use of a value (the last one again when the game's script uses it more often)."""
    return places[min(n, len(places) - 1)]


def rewrite(doc, vanilla, modded, attack):
    notes, pairs = [], []
    for half, old, new in zip(("main", "counter"), vanilla, modded):
        if old == new:
            pairs.append([(x, x) for x in old])
            continue
        got, ratio = aligned(old, new)
        if ratio < MIN_SHAPE:
            notes.append(f"{half}: a script of the mod's own ({ratio:.2f} alike)")
            got = [(x, x) for x in old]
        pairs.append(got)
    both = pairs[0] + pairs[1]
    acts = [(x, y) for x, y in both if x and is_act(x) and (y is None or is_act(y))]

    # SNES attack -> the mod's, over the whole script (None: not always the same one)
    whole = {}
    for x, y in acts:
        if y and len(attacks(x)) == len(attacks(y)):
            for p, q in zip(attacks(x), attacks(y)):
                whole[p] = q if whole.get(p, q) == q else None
    known = {}                # the game's ability -> the SNES attacks it can stand for
    for x, _ in acts:
        for a in attacks(x):
            for i in attack(False, a):
                known.setdefault(i, set()).add(a)

    rows = copy.deepcopy(doc["Mnemonics"])
    used, drop, placed = Counter(), [], set()
    for n, m in enumerate(rows):
        at = ABILITY_AT.get(m["mnemonic"])
        if at is None:
            continue
        iv, rv = m["operands"]["iValues"], m["operands"]["rValues"]
        count = len([r for r in rv if r]) or len([x for x in iv[at:] if x])
        ids = iv[at:at + count]
        mine = {i for i in ids if i in known}
        if not mine:
            continue

        def covers(x):
            ours = {i for a in attacks(x) for i in attack(False, a)}
            return all(i in ours or i == IDLE for i in ids) and all(
                a == NOTHING or any(i in ids for i in attack(False, a)) for a in attacks(x))
        same = [k for k, (x, _) in enumerate(acts) if covers(x)]
        pair = None
        if same:
            # a row that occurs again is the next op of its kind; rows of one op share the first
            key = tuple(same)
            pair = acts[_in_order(same, used[key])]
            used[key] += 1
        if pair and pair[1] is None:
            drop.append(n)
            placed.add(id(pair[0]))
            continue
        here = {}
        if pair and len(attacks(pair[0])) == len(attacks(pair[1])):
            for p, q in zip(attacks(pair[0]), attacks(pair[1])):
                here.setdefault(p, []).append(q)
        elif pair and m["mnemonic"] in BY_CHANCE:
            here = None       # another number of choices: the mod's own, by chance
        if pair and m["mnemonic"] in BY_CHANCE and (here is None or any(len(set(v)) > 1 for v in here.values())):
            new = OrderedDict()
            for a in attacks(pair[1]):
                i = attack(True, a)[0]
                new[i] = new.get(i, 0) + 1
            total = sum(new.values())
            rates = [round(100 * w / total) for w in new.values()]
            rates[-1] += 100 - sum(rates)
            width = max(len(iv), len(rv))
            m["operands"]["iValues"] = (list(new) + [0] * width)[:max(width, len(new))]
            m["operands"]["rValues"] = ([float(r) for r in rates] + [0.0] * width)[:max(width, len(new))]
            placed.add(id(pair[0]))
            continue
        for k, i in enumerate(ids):
            if i not in known:
                continue
            to = {q for a in known[i] for q in (here or {}).get(a, ())}
            if len(to) != 1:
                to = {whole.get(a) for a in known[i]}
            if len(to) != 1 or None in to:
                if i in attack(True, 0xEE):
                    continue      # its plain attack: every op has one
                notes.append(f"row {n} {m['mnemonic']}: ability {i} stands for more than one of the mod's")
                continue
            a = next(iter(to))
            # an ability of the game's own for this attack stays when the mod kept the attack
            if a not in known[i]:
                iv[at + k] = attack(True, a)[0]
        if pair:
            placed.add(id(pair[0]))
    for x, y in acts:
        if (y is None or attacks(x) != attacks(y)) and id(x) not in placed:
            seen = [a for a in attacks(x) if a != NOTHING and any(i in _abilities(doc) for i in attack(False, a))]
            if not seen:
                notes.append(f"no row casts {list(attacks(x))}" + (f" (now {list(attacks(y))})" if y else ""))

    _values(rows, both, notes)
    for n in reversed(drop):
        _drop_turn(rows, n)
    for x, y in both:
        if x is None and y[0] not in ("message", "endif"):
            notes.append(f"added by the mod: {y[0]} {list(y[1])}")
        elif y is None and not is_act(x) and x[0] not in ("message", "endif", "wait", "target", "animate"):
            notes.append(f"taken out by the mod: {x[0]} {list(x[1])}")
    return rows, notes


def _abilities(doc):
    return {i for m in doc["Mnemonics"] if m["mnemonic"] in ABILITY_AT for i in m["operands"]["iValues"] if i}


def _values(rows, pairs, notes):
    """HP limits and timers: the k-th row with a vanilla value gets what the mod wrote at its k-th use."""
    hp, timers = {}, {}
    for x, y in pairs:
        if not x or not y or x[0] != "if" or y[0] != "if":
            continue
        if x[1][0] == CHECK_HP and x[1][1] == SELF:
            hp.setdefault(x[1][2] * 128, []).append(y[1][2] * 128)
        elif x[1][0] in TIMERS:
            timers.setdefault(x[1][1], []).append(y[1][1])
    for what, found in (("HP limit", hp), ("timer", timers)):
        met = Counter()
        for m in rows:
            o = m["operands"]
            if what == "HP limit" and m["mnemonic"] == "IsCheckHp" and o["iValues"][0] in found:
                v = o["iValues"][0]
                o["iValues"][0] = _in_order(found[v], met[v]) if len(set(found[v])) > 1 else found[v][0]
                met[v] += 1
            elif what == "timer" and m["mnemonic"] == "IsTimerJump" and o["rValues"] and o["rValues"][0] in found:
                v = int(o["rValues"][0])
                o["rValues"][0] = float(_in_order(found[v], met[v]))
                met[v] += 1
        notes += [f"no row has the {what} {v} (now {to[0]})" for v, to in found.items() if not met[v] and set(to) != {v}]


def _drop_turn(rows, n):
    """A turn the mod took out. Jumps count rows, so the ones after the turn stay where they are: the rest of its
    table moves up and an empty row, never reached, closes the gap after the table's own jump."""
    end = next(k for k in range(n, len(rows)) if rows[k]["mnemonic"] == "EndTable")
    last = end + 1 if end + 1 < len(rows) and rows[end + 1]["mnemonic"] == "JumpBattleAI" else None
    start = max(k for k in range(n) if rows[k]["mnemonic"] == "StartTable")
    turns = [k for k in range(start + 1, end) if rows[k]["mnemonic"] in ("Act", "LoopAct")]
    if last is None or any(m["label"] for m in rows[n:last + 1]) or turns == [n]:
        o = rows[n]["operands"]           # its table's only turn: an idle one
        o["iValues"] = [IDLE] + [0] * (len(o["iValues"]) - 1)
        if o["rValues"]:
            o["rValues"] = [100.0] + [0.0] * (len(o["rValues"]) - 1)
        return
    gap = copy.deepcopy(next(m for m in rows if m["mnemonic"] == "Nop"))
    gap["label"] = ""
    rows[n:last + 1] = rows[n + 1:last + 1] + [gap]
