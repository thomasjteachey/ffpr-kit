"""An FF V mod's monster AI for the kit's SNES AI host (PrKit/Ai SnesAiPort + PrKit/Ff5 SnesAiFf5): the mod's own
monster scripts, run the way the SNES runs them, under the SNES combat rules (CombatRules; docs/ff5-monster-ai.md).

    .venv/Scripts/python tools/ff5_ai.py MOD.sfc [--out FILE]    # which monsters run, which keep the PR's script and why
    .venv/Scripts/python tools/ff5_ai.py learn                   # data/ff5_ai.json from the PR's own AI scripts (dev time)

port_ff5.py calls `port(...)`: snes_ai.json beside the port's other files, and one shim AI script. No monster's row
points at the shim: the host swaps the script when a battle loads it, and only under the SNES rules, so under the PR's
rules every monster runs the script it always did.

The remaster's FF V scripts are close copies of the SNES's. What differs is how a fight is staged: where a SNES script
shows other members of its formation (action F2), the PR casts an ability of its own that changes the monster's form,
adds monsters or changes the party. STAGE names those abilities, SPECIAL the attacks that mean one monster's own
ability, LINES the PR's words for a battle line. A monster whose script needs something these lack keeps the PR's own.
"""
import argparse
import collections
import csv
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff5snes as F5  # noqa: E402

DATA = os.path.join(os.path.dirname(HERE), "data", "ff5_ai.json")
AI_PATH = "Assets/GameAssets/Serial/Res/Battle/MonsterAI"
# the shim takes the place of a script asset no monster of the PR's uses: an added key isn't in the asset catalog
SHIM_ID, SHIM_NAME = 255, "sc_ai_255_BigBoss"
NOTHING, FIGHT, CHARMED_FIGHT, TRIGGER = 608, 381, 721, 632
SETS, CONDITIONS, ACTIONS = 10, 17, 64      # the sets a monster has room for, of turns and of reactions; a set's bytes
END, STOP, OP = 0xFE, 0xFF, 0xFD
SPECIALTY, SHOW, TARGET, SAY, GROUP, DEAD = 0x81, 0xF2, 0xF3, 0xF6, 0xF7, 0x0F

# attacks that are the same PR ability whoever makes them, where the id map (by name and power) has none or another:
# Fight (twice, alike in every byte), "nothing", the "no damage" attack a monster makes on itself to set off its own
# reaction, Escape, a monster healing itself whole, taking itself out of the fight, Jump (the row of its name, 485, shows
# the way up only, and nobody of the PR's uses it); 0: staging only, no ability of its own
ATTACKS = {0x80: FIGHT, 0xDE: FIGHT, 0xAA: NOTHING, 0xAC: TRIGGER, 0xA2: 415, 0xDF: 937, 0xA5: 926, 0xE8: 909, 0xEE: 0, 0xF1: 0}
# what else counts as having been hit by an attack: the PR's other rows of it
HIT_AS = {0xAC: (632, 633, 634, 635, 691), 0xD2: (191, 463, 669), 0x4D: (167, 182, 660)}
# {SNES monster: {attack, "r:attack" in a reaction, "t<set>:attack" in that set of turns: PR abilities, one after another}}
SPECIAL = {
    161: {"t4": {0xE7: (878,)}, "t": {0xE7: (879,)}},               # Bone Dragon: falls apart, stands up again
    166: {"t4": {0xE7: (880,)}, "t": {0xE7: (881,)}},               # Zombie Dragon
    173: {"r": {0xA5: ()}},                                         # Possess takes its caster with it
    212: {"t": {0xEF: (415,)}},                                     # Movers leave
    228: {"r": {0xA2: (1142, 1144, 415)}},                          # leaves instead of falling, all healed
    229: {"t": {0xA5: (715,)}},                                     # Golem walks off
    276: {"r": {0xB1: (1080,)}},                                    # Sol Cannon: its launchers go
    301: {"t": {0xAC: (691,)}, "r": {0xE7: (903,), 0xAA: (608, 926)}},     # Gilgamesh and Enkidu
    312: {"r": {0xA2: (1143, 1144, 415)}},
    316: {"r": {0xA9: ()}}, 317: {"r": {0xA9: ()}}, 318: {"r": {0xA9: ()}}, 319: {"r": {0xA9: ()}},   # in the form change
    320: {"r": {0xEF: (926,)}},                                     # Odin gives up
    333: {"t": {0xEF: (926,)}},                                     # Exdeath flees
    338: {"t": {0xAC: (691,)}},                                     # Iron Claw calls the others
    352: {"t": {0xD8: (910,), 0xE7: (903, 1006)}, "r": {0xE7: (903, 1007)}},       # Apanda shrinks from Ifrit
    347: {"r": {0xB1: (1081,)}}, 348: {"r": {0xB1: (1081,)}},       # the launchers go
}
HELD = 18       # monster_flag_group: no blow takes its last point, and its own script says when it goes
# {PR monster: {F2's two operands: [the PR abilities that do it, one of them at random as the SNES picks]}}: an entry is
# one ability or several in a row
STAGE = {
    44: {"830c": [709]}, 93: {"07fc": [791]}, 104: {"8210": [815]},
    141: {"4570": [845, 846, 847]}, 472: {"4570": [848, 849, 850]}, 473: {"4570": [845, 849, 851]}, 474: {"4570": [851, 852, 853]},
    **{k: {"0580": [857, 858, 859, 860]} for k in range(232, 241)},
    142: {"00e0": [1053, 1054, 1055, 1056, 1057, 1058]},
    **{k: {"00e0": [863, 864, 865, 866, 867, 868]} for k in (346, 347, 348)},
    150: {"8000": [890, 891]}, 475: {"8000": [892, 893]}, 476: {"8000": [894, 895]},
    213: {"051c": [991]}, 478: {"85e0": [994]},
    281: {"0540": [609]}, 282: {"0580": [610]}, 370: {"0240": [942]}, 284: {"0280": [944]},
    285: {"0540": [612]}, 286: {"0580": [611]}, 288: {"80c0": [613]},
    290: {"4560": [620, 621]}, 291: {"45a0": [619, 621]}, 292: {"45c0": [619, 620]},
    301: {"8240": [833]}, 302: {"8220": [834]}, 303: {"8210": [835]},
    319: {"80cc": [[1025, 1022]], "80d8": [[1025, 1023]], "80b4": [[1025, 1024]], "80fc": [[1025, 1027, 1028, 1029]]},
    325: {"80c0": [902]}, 332: {"0240": [[706, 1051]]}, 374: {"0280": [[707, 1052]]},
    340: {"49f0": [828, 829, 830]}, 341: {"4af0": [827, 829, 830]}, 342: {"4bf0": [827, 828, 830]}, 343: {"4cf0": [827, 828, 829]},
    345: {"80c0": [822]}, 362: {"0108": [819]}, 373: {"8740": [926]}, 377: {"8540": [639]}, 378: {"8560": [1082]},
}
# the PR's extra rows of one SNES monster, for a stage of its fight
COPIES = {472: 140, 473: 140, 474: 140, 475: 149, 476: 149, 478: 212, 510: 354, 184: 183, 185: 184,
          477: 345, 488: 345, 489: 345, 481: 179, 482: 179, 483: 179, 484: 179, 485: 179}
# monsters that keep the PR's script under either rules, and why
KEPT = {
    179: "its way to the party is a row of its own for each step in the PR",
    183: "a dragon in disguise: the PR shows its true form when it is hit", 184: "a dragon in disguise: the PR shows its true form when it is hit",
    216: "the PR ends this meeting with a scene of its own", 367: "the PR plays this scene inside Necrophobe's fight",
    303: "what it swallows is the PR's own routine", 328: "which of its images is real is the PR's own routine",
    345: "its two stages are two battles in the PR", 360: "its images are the PR's own routine",
}
# conditions the PR's battle tells in another way: Sandworm's holes are one monster there, which falls at its last point
CONDS = {269: {b"\x02\x0b\x01\x00": b"\x02\x0d\x02\x00"}}
SPECIAL[269] = {"r": {0xED: (715,)}}
SPECIAL[270] = {"t": {0xAC: (691,)}}

_run = lambda first, keys: {first + i: ([k] if isinstance(k, str) else list(k)) for i, k in enumerate(keys)}  # noqa: E731
_pre = lambda p, *ends: [[p + x for x in e.split()] for e in ends]  # noqa: E731
# battle line -> the message keys that say it in the PR (none: the PR tells it elsewhere or not at all)
LINES = {
    0xE8: ["M244_01"], 0xE9: ["M244_02"], 0x05: ["M092_01"], 0x06: ["M092_02_01"], 0x07: ["M092_02_02"], 0x29: ["M142_01"],
    0x15: ["M166_01"], 0x5C: ["M215_01"], 0x2C: ["M022_01"], 0x2D: ["M022_02"], 0x60: ["M256_01"], 0x61: ["M256_02"],
    0x4B: ["M141_01_01"], 0x4C: ["M141_01_02"], 0x57: ["M153_01"], 0xD0: ["M041_01_01"], 0xD1: ["M041_01_02"],
    0x04: ["E0030_00_211_a_17"], 0x0A: ["E0033_00_232_b_01"], 0x49: ["E0285_00_173_b_01"], 0xDA: ["M197_01"],
    0x4A: ["M182_01"], 0x4F: ["M202_01"], 0x59: ["M026_01"], 0xC9: ["M026_02"], 0xCA: [], 0x5B: [], 0x5D: [],
    0x7A: ["E0156_00_551_b_01"], 0x7B: ["E0156_00_551_b_02"],
    0x4D: ["E0145_00_453_b_01_01"], 0x4E: ["E0145_00_453_b_01_02"],
    0x01: ["E0049_00_275_a_05"], 0x02: ["E0049_00_275_a_06"], 0x03: [],
    0x08: ["M205_01_01"], 0x09: ["M205_01_02"], 0x39: ["E0050_00_283_b_01_01"], 0x3A: ["E0050_00_283_b_01_02"],
    0x3B: ["E0050_00_283_b_01_03"], 0x3C: ["E0050_00_283_b_01_04"],
    **_run(0x6C, _pre("E0426_00_001_b_", "01_01", "01_02", "02_01", "02_02", "02_03", "03_01", "03_02")),
    0x14: ["E0048_03_095_b_06"], 0x0B: ["E0048_03_095_b_01"],
    **_run(0x0C, _pre("E0048_03_095_b_", "02", "03", "04", "05_01", "05_02", "05_03", "05_04", "05_05")),
    **_run(0x16, [f"M146_0{k}" for k in range(1, 8)]),
    0x73: ["E0086_00_316_b_01"], 0x78: ["E0088_00_322_b_03_01"],
    **_run(0x74, _pre("E0086_00_316_b_", "02_01", "02_02", "02_03", "02_04")),
    0x22: ["E0088_00_322_b_02_01"], 0x23: ["E0088_00_322_b_02_02"], 0x79: ["E0088_00_322_b_03_02", "E0088_00_322_b_03_03"],
    **_run(0x1E, _pre("E0088_00_322_b_", "01_01 01_02", "01_03", "01_04", "01_05")),
    **_run(0x24, _pre("E0110_00_347_b_", "01_01", "02_01", "", "03_01 03_02")),
    **_run(0xD2, _pre("E0110_00_347_b_", "04_01", "04_02", "04_03", "04_04")),
    **_run(0xB0, _pre("E0124_00_403_b_", "10", "11", "12_01", "12_02 12_03", "13_01", "13_02", "14", "07_01", "07_02",
                      "09_01", "09_02", "09_03")),
    0x58: ["E0124_00_403_b_15"],
    **_run(0x2E, _pre("E0116_00_494_b_", *(f"03_{k:02d}" for k in range(1, 11)))),
    **_run(0xBC, _pre("E0116_00_494_b_", "01_01", "01_02", "01_03", "01_04")),
    **_run(0xC0, _pre("E0116_00_494_b_", "02_01", "02_02", "02_03", "02_04", "02_05 02_06", "02_07", "02_08", "02_09", "02_10")),
    **_run(0x81, _pre("E0121_02_384_b_", "01", "02_01", "02_02")),
    **_run(0x62, _pre("E0121_02_384_b_", "03", "04_01", "04_02", "05_01 05_02", "05_03", "06_01", "06_02", "07_01", "07_02", "08")),
    **_run(0x3D, _pre("E0124_00_403_b_", "01_01", "01_02", "", "01_03 01_04 01_05", "02_01", "02_02", "03", "04", "05",
                      "06_01", "06_02 06_03", "06_04")),
    **{k: [] for k in range(0x50, 0x57)}, **{k: [] for k in range(0xD6, 0xDA)}, **{k: [] for k in range(0xE3, 0xE8)},
}
# SNES status bits ("byte.bit", CharStruct::Status1-4) and the jump -> Last.Defaine.ConditionType values
STATUS = {"0.0": 9, "0.1": 34, "0.2": 10, "0.3": 409, "0.4": 401, "0.5": 402, "0.6": 11, "0.7": 5,     # Blind ... UnableFight
          "1.0": 14, "1.1": 14, "1.2": 6, "1.3": 410, "1.4": 12, "1.5": 8, "1.6": 7, "1.7": 32,        # Blink ... Aging
          "2.0": 25, "2.2": 16, "2.3": 15, "2.4": 17, "2.5": 412, "2.6": 19, "2.7": 413,               # Regeneration ... Stop, Shell, Protect, Reflex
          "3.0": 416, "3.3": 407, "3.4": 404, "3.5": 515, "jump": 420}


# ---- the SNES scripts -------------------------------------------------------------------------------------------------
def script(data, at):
    """A monster's script as the SNES copies it at a battle's start (CopyAI): (turns, reactions), each a list of up to
    ten (conditions, actions), the bytes with the terminator the copy ends at. The copy looks for the terminators alone,
    so a byte of an operand can be one."""
    def upto(*ends):
        nonlocal at
        b = at
        while data[at] not in ends:
            at += 1
        at += 1
        return bytes(data[b:at])
    turns, reacts = [], []
    while len(turns) < SETS:
        conds, acts = upto(END), upto(END, STOP)
        turns.append((conds, acts))
        if acts[-1] == STOP:
            break
    while len(reacts) < SETS:
        conds = upto(END, STOP)
        if conds[-1] == STOP:
            break
        acts = upto(END, STOP)
        reacts.append((conds, acts))
        if acts[-1] == STOP:
            break
    return _held(turns), _held(reacts)


def _held(sets):
    """The sets as the battle's memory holds them: each one's actions have ACTIONS bytes, and what is longer runs into the
    next one's, which then overwrites it (only a mod's script does)."""
    if all(len(a) <= ACTIONS for _c, a in sets):
        return sets
    memory = bytearray(ACTIONS * SETS)
    for k, (_c, a) in enumerate(sets):
        memory[ACTIONS * k:ACTIONS * k + len(a)] = a
    out = []
    for k, (c, _a) in enumerate(sets):
        at = ACTIONS * k
        end = next((x for x in range(at, len(memory)) if memory[x] in (END, STOP)), len(memory) - 1)
        out.append((c, bytes(memory[at:end + 1])))
    return out


def overrun(sets):
    """True when a set's conditions are more than its place holds: no script of the game's, or one meant to run, has that
    many; a mod wrote something else over it."""
    return any(len(c) > CONDITIONS for c, _a in sets)


def conditions(raw):
    out, k = [], 0
    while k < len(raw) and raw[k] not in (0, END):
        out.append((raw[k:k + 4] + b"\0\0\0")[:4])
        k += 4
    return out


def commands(acts):
    """The commands of a set's actions, [(what, operands)]: an attack ("attack", (n,)), a choice of three ("one of",
    (a, b, c)), an FD command (its byte, (p1, p2))."""
    out, k = [], 0
    acts += b"\xff\xff\xff"          # an operand can be the byte the copy ended at
    while acts[k] not in (END, STOP):
        if acts[k] != OP:
            out.append(("attack", (acts[k],)))
            k += 1
            continue
        op, p = acts[k + 1], tuple(acts[k + 2:k + 4])
        out.append((op, p) if op >= 0xF0 else ("one of", (op, *p)))
        k += 4
        if k >= len(acts):
            break
    return out


def attacks(cmds):
    for op, p in cmds:
        if op in ("attack", "one of"):
            yield from p


# ---- the PR's side ------------------------------------------------------------------------------------------------------
def load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def shim(message=""):
    """The one PR script every SNES-run monster gets: a row for its turn, one for a hit, one for its fall, each naming
    the idle act (what happens if the host stands aside). The shape of the game's own scripts (sc_ai_145_Sekhmet), and
    of those that speak (sc_ai_334_Gilgamesh): ExecMsg shows an act's lines, and without it SyncAI never waits after an
    act that has some, so the script runs in circles and the game stands still."""
    exit_row = 10
    rows = [("Nop", None, None), ("SyncAI", [exit_row], None), ("ExecMsg", [2, 0], [3]), ("StartTable", [0], None), ("Act", [NOTHING], [100.0]),
            ("CounterAct", [NOTHING], [100.0]), ("FinalAttackAct", [NOTHING], [100.0]), ("EndTable", None, None),
            ("JumpBattleAI", [0], None), ("Nop", None, None), ("Exit", None, None)]
    assert rows[exit_row][0] == "Exit"
    mn = []
    for k, (name, iv, rv) in enumerate(rows):
        row = {"label": f"{k:04d}", "mnemonic": name}
        ops = {**({"iValues": iv} if iv is not None else {}), **({"rValues": rv} if rv is not None else {})}
        if ops:
            row["operands"] = ops
        row["comment"] = ""
        mn.append(row)
    return {"Name": "BattleAI-monster-template", "Title": {"main": "SNES AI (kit host)"}, "EntryPoint": 0, "Count": 1, "Mnemonics": mn}


class Ties:
    """How one mod's scripts reach the PR's abilities."""
    def __init__(self, game, idm, learned):
        self.game, self.idm = game, idm
        self.special = {int(k): v for k, v in learned["special"].items()}
        self.by_bytes = learned["special_like"]
        self.all = {**{int(k): v for k, v in idm.spells.items()}, **ATTACKS}

    def specialty(self, m, vanilla):
        """[the PR ability of a monster's own attack, the one it uses when confused]: its own, or another's whose attack
        does the same when the mod changed what it does or the PR's script never used it."""
        own = self.special.get(m.id)
        if own and (vanilla is None or m.special == vanilla.special):
            return own
        return self.by_bytes.get(bytes(m.special).hex()) or own

    def ability(self, m, part, k, attack):
        """The PR abilities an attack is in a set of a monster's script, or None."""
        sp = SPECIAL.get(m.id, {})
        for where in (f"{part}{k}", part):
            if attack in sp.get(where, {}):
                return list(sp[where][attack])
        if attack == SPECIALTY:
            return None         # the package's "special"
        a = self.all.get(attack)
        return None if a is None else [a] if a else []


def problems(ties, m, pids, turns, reacts, special, shown):
    """Why a monster's script can't run on the host, [] when it can; the attacks of its own meaning,
    {"<part><set>:<attack>": [abilities]}; and the attacks with no PR ability, which pass like "nothing" (no monster of
    the game itself uses one: a mod's bytes can). shown: the masks its battles start with."""
    why, own, lost = [], {}, set()
    for part, sets in (("t", turns), ("r", reacts)):
        for k, (conds, acts) in enumerate(sets):
            falls = DEAD in [c[0] for c in conditions(conds)]
            for c in conditions(conds):
                if c[0] == 0x0A or c[0] == 0x0B and c[2] != 0x1E or c[0] == 0x07 and c[3]:
                    why.append("asks what the host doesn't know (%s)" % bytes(c).hex())
            cmds = commands(acts)
            for op, p in cmds:
                if op == SHOW:
                    params = "%02x%02x" % p
                    if not any(params in STAGE.get(p, {}) for p in pids) and not falls and p[1] not in shown:
                        why.append(f"shows other monsters ({params})")
                elif op == 0xFA:
                    why.append("changes its own figures (FA)")
            for a in attacks(cmds):
                if a == SPECIALTY:
                    if not special:
                        lost.add(a)
                    continue
                got = ties.ability(m, part, k, a)
                if got is None:
                    lost.add(a)
                elif got != ([ties.all[a]] if ties.all.get(a) else []):
                    own[f"{part}{k}:{a}"] = got
    return sorted(set(why)), own, lost


def package(mod, van, idm, elements, people=None, items=None):
    """(snes_ai.json dict, {SNES monster: why it keeps the PR's script}, {SNES monster: attacks that do nothing}).
    mod, van: ff5snes.Game. elements: {PR attribute: SNES element bits}. people: {PR character status id: SNES character
    0-4}. items: {PR item id: SNES item}."""
    learned = load()
    ties = Ties(mod, idm, learned)
    monsters, vanilla = mod.monsters(), van.monsters()
    rows = collections.defaultdict(list)
    for m in monsters:
        pid = idm.monster(m.id)
        if pid is not None and pid not in COPIES:
            rows[m.id].append(pid)
    for pid, sid in COPIES.items():
        rows[sid].append(pid)
    scripts, special, own, run, kept, lost, control, mended = {}, {}, {}, [], {}, {}, {}, []
    shown = collections.defaultdict(set)
    for f in mod.formations():
        for x in f.shown:
            shown[x].add(f.props["visible"])
    for m, v in zip(monsters, vanilla):
        if not rows[m.id]:
            continue
        turns, reacts = script(mod.data, m.ai_offset)
        if overrun(turns + reacts):             # something else lies over it: the plain game's
            turns, reacts = script(van.data, v.ai_offset)
            mended.append(m.id)
        swap = CONDS.get(m.id, {})
        for old, new in swap.items():
            turns, reacts = ([(c.replace(old, new), a) for c, a in s] for s in (turns, reacts))
        sp = ties.specialty(m, v)
        why, mine, gone = problems(ties, m, rows[m.id], turns, reacts, sp, shown[m.id])
        if m.id in KEPT:
            why = [KEPT[m.id]]
        if why:
            kept[m.id] = "; ".join(why)
            continue
        if gone:
            lost[m.id] = sorted(gone)
        key = str(m.id)
        scripts[key] = {"t": [[c.hex(), a.hex()] for c, a in turns], "r": [[c.hex(), a.hex()] for c, a in reacts]}
        control[key] = list(m.control)
        if sp:
            special[key] = sp
        if mine:
            own[key] = mine
        run += rows[m.id]
    used = set()
    for s in scripts.values():
        for sets in s.values():
            for _c, a in sets:
                used |= set(attacks(commands(bytes.fromhex(a))))
    used |= {a for c in control.values() for a in c if a != 0xFF}
    aim = {str(s.id): s.props[F5.MAGIC_INFO[0]] for s in mod.spells() if s.id in used}
    hits = {}
    for a, ab in ties.all.items():
        if ab and a not in HIT_AS:
            hits.setdefault(str(ab), a)
    hits.update({str(ab): a for a, abs_ in HIT_AS.items() for ab in abs_})
    dialect = {
        "script": SHIM_ID, "nothing": NOTHING, "fight": FIGHT, "charmed_fight": CHARMED_FIGHT,
        "monsters": {str(p): s for s, ps in sorted(rows.items()) for p in ps},
        "run": sorted(run), "scripts": scripts, "control": control,
        "attacks": {str(a): ab for a, ab in sorted(ties.all.items()) if a in used}, "aim": aim,
        "special": special, "own": own,
        "stage": {str(p): {k: [x if isinstance(x, list) else [x] for x in v] for k, v in s.items()} for p, s in STAGE.items()},
        "forms": learned["forms"], "adds": learned["adds"], "leaves": learned["leaves"], "held": learned["held"],
        "lines": {str(k): v for k, v in sorted(LINES.items()) if v},
        "formations": formations(mod, idm),
        "status": STATUS, "elements": elements, "people": {str(k): v for k, v in (people or {}).items()},
        "hits": hits, "items": {str(k): v for k, v in (items or {}).items()}, "commands": learned["commands"],
    }
    return {"version": 1, "game": "ff5", "dialect": dialect, "mended": mended}, kept, lost


def formations(mod, idm):
    """{PR party: [the eight members (SNES monster, -1 for none), the slots shown at the start]}."""
    out = {}
    for f in mod.formations():
        p = idm.party(f.id)
        if p is not None and str(p) not in out:
            out[str(p)] = [[-1 if m is None else m for m in f.monsters], f.props["visible"]]
    return out


def port(mod, van, idm, mm, elements, people=None, items=None, log=print):
    """The AI step of port_ff5, before the Magicite folder is written: the shim script. Returns (the snes_ai.json dict,
    {SNES monster: why it keeps the PR's script}, {SNES monster: attacks that do nothing})."""
    pkg, kept, lost = package(mod, van, idm, elements, people, items)
    mm.asset("monster_ai", f"{AI_PATH}/{SHIM_NAME}.json",
             json.dumps(shim(), ensure_ascii=False, separators=(",", ":")), key=SHIM_NAME)   # compact, as the game's
    d = pkg["dialect"]
    log(f"monster AI: {len(d['scripts'])} monsters run the mod's SNES scripts under the SNES rules; {len(kept)} keep the PR's")
    return pkg, kept, lost


# ---- dev time: what the PR's own scripts and tables say ----------------------------------------------------------------
def learn(root=None):
    """data/ff5_ai.json from the PR's extracted data: {"special": {SNES monster: [its own attack's ability, the one of
    its confusion branch]}, "special_like": {the attack's two SNES bytes: the same}, "forms": {ability: PR monster it
    turns its user into}, "adds": {ability: [[PR monster, place]]}, "leaves": abilities that send the others away,
    "held": the PR monsters a blow leaves with their last point (monster flag HELD), "commands": {ability: SNES command}}."""
    import ff5_idmap as M5
    root = root or os.path.join(os.path.dirname(HERE), "games", "ff5", "vanilla")
    master = os.path.join(root, "master", "Assets", "GameAssets", "Serial", "Data", "Master")

    def table(n):
        with open(os.path.join(master, n + ".csv"), encoding="utf-8") as f:
            return {int(r["id"]): r for r in csv.DictReader(f)}
    ability, monster, scripts = table("ability"), table("monster"), table("monster_ai_script")
    functions = table("function_group")
    files = {os.path.basename(p)[:-5]: p for p in glob.glob(os.path.join(root, "monster_ai", *AI_PATH.split("/"), "*.json"))}
    idm = M5.load()
    with open(F5.vanilla_rom_path(), "rb") as f:
        van = F5.Game(f.read())
    special, like = {}, {}
    for m in van.monsters():
        pid = idm.monster(m.id)
        name = scripts.get(int(monster[pid]["script_id"]), {}).get("script_name") if pid in monster else None
        if name not in files:
            continue
        with open(files[name], encoding="utf-8") as f:
            rows = json.load(f)["Mnemonics"]
        mine = []
        for x in rows:
            if "Act" in x["mnemonic"] and not x["mnemonic"].startswith("Is"):
                mine += [v for v in (x.get("operands") or {}).get("iValues") or [] if v not in mine and v in ability
                         and ability[v]["type_id"] == "3" and ability[v]["process_prog"] == "MONSTER2"]
        if mine:
            special[m.id] = [min(mine), max(mine)]
            like.setdefault(bytes(m.special).hex(), collections.Counter())[min(mine), max(mine)] += 1
    forms, adds, leaves = {}, {}, []
    for a, r in ability.items():
        if r["type_id"] not in ("34", "35"):
            continue
        g = functions.get(int(r["battle_function_group_id"]), {})
        fs = [[int(g[f"function{k}_id"]), int(g[f"function{k}_value1"]), int(g[f"function{k}_value2"])] for k in (1, 2, 3)
              if g and int(g[f"function{k}_id"])]
        for f, x, y in fs:
            if f in (72, 73):
                forms[str(a)] = x
            elif f == 20:
                adds.setdefault(str(a), []).append([x, y])
            elif f == 16 and r["battle_renge_id"] == "17":
                leaves.append(a)
    with open(os.path.join(master, "monster_flag_group.csv"), encoding="utf-8") as f:
        flags = {r["group_id"] for r in csv.DictReader(f) if int(r["monster_flag_id"]) == HELD}
    held = sorted(m for m, r in monster.items() if r["monster_flag_group_id"] in flags)
    commands_ = {}
    for a, r in ability.items():
        g = functions.get(int(r["battle_function_group_id"]), {})
        kinds = {int(g[f"function{k}_id"]) for k in (1, 2, 3)} if g else set()
        if r["type_id"] in ("1", "2", "501", "504", "9"):
            commands_[str(a)] = 0x2B      # magic of any kind
        elif 52 in kinds:
            commands_[str(a)] = 0x0A      # Steal
    commands_.update({"1": 0x04, "1089": 0x16, "14": 0x0D})      # Fight, Rapid Fire, Lance
    return {"_doc": "tools/ff5_ai.py learn: what FF V PR's own monster scripts and tables say (ff5_ai.py's docstring)",
            "special": {str(k): v for k, v in sorted(special.items())},
            "special_like": {k: list(c.most_common(1)[0][0]) for k, c in sorted(like.items())},
            "forms": forms, "adds": adds, "leaves": leaves, "held": held, "commands": commands_}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if a.rom == "learn":
        got = learn()
        with open(DATA, "w", encoding="utf-8", newline="\n") as f:
            f.write("{\n" + ",\n".join(f" {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in got.items()) + "\n}\n")
        print({k: len(v) for k, v in got.items()})
        return
    import ff5_idmap as M5
    van = F5.Game.load()
    with open(a.rom, "rb") as f:
        mod = F5.Game(f.read(), van.rl)
    pkg, kept, lost = package(mod, van, M5.load(), {})
    names = {m.id: m.name for m in van.monsters()}
    print(f"[ff5_ai] {len(pkg['dialect']['scripts'])} monsters run the mod's SNES scripts, {len(kept)} keep the PR's:")
    for k, w in sorted(kept.items()):
        print(f"  {k} {names.get(k, '')}: {w}")
    for k, w in sorted(lost.items()):
        print(f"  {k} {names.get(k, '')}: no PR ability for {', '.join(f'{x:02X}' for x in w)}")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(pkg, f)


if __name__ == "__main__":
    main()
