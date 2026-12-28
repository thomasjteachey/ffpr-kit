"""The remaster's battle arithmetic against the ROM's, question by question: FF V (docs/ff5-battle-rules.md).

    python -m romjudge.calc_ff5 batch PORT --rom ROM --dll DLL OUT.json     (from tools/)
    python -m romjudge.calc_ff5 read LOG --rom ROM [--all] [--save FILE]

batch  a run for the workshop's runner: a party of the port's weapons before a few of its monsters, and the harness's `calc`
       (Ff5/HarnessCalc.cs) asking the game what every spell, every kind of weapon and a few states would do, many times each.
read   that run's log: the ROM is asked the same with the same fighters, and what isn't alike is listed, by attack type.
"""
import argparse
import collections
import dataclasses
import functools
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))
import ff5_ai  # noqa: E402
import ff5_ai_batch as BATCH  # noqa: E402
import ff5_battle  # noqa: E402
import ff5_idmap as M5  # noqa: E402
from audit.walker import REQFILE  # noqa: E402
import ff5snes as F5  # noqa: E402
from romjudge import ff5 as ROM  # noqa: E402

FREELANCER, MONK, SAMURAI, EMPTY = 1, 3, 15, 59          # the remaster's jobs, and its row of an empty hand
GUARD_OFF, TANGO = 402, 554               # PR abilities: Off-Guard (type 51), a dance that only gives a state
TIMES = 48
# the conditions put on both fighters, two in each battle
STATES = (410, 19, 412, 401, 402, 9, 34, 14)          # Berserk, Protect, Shell, Mini, Toad, Blind, Zombie, Image
# the remaster's commands that strike with a weapon -> the ROM's: Fight, Focus and Jump (what they do when their wait is over), Mug,
# Aim, Rapid Fire
STRIKES = {1: 0x05, 8: 0x07, 9: 0x4E, 13: 0x0C, 14: 0x4F, 23: 0x16, 24: 0x17}
CREATURES = {"undead": 0x01, "toad": 0x02, "creature": 0x04, "avian": 0x08, "dragon": 0x10, "heavy": 0x20, "desert": 0x40, "human": 0x80}


def load(rom):
    with open(rom, "rb") as f:
        return F5.Game(f.read())


def weapons(game, idm, extra=()):
    """[SNES weapon]: one of every attack type somebody can hold (the plainest), then `extra`"""
    by = {}
    for it in game.items():
        if it.kind == "weapon" and idm.item(it.id) and it.props["atk_type"] and it.props["equip_type"] is not None:
            key = it.props["atk_type"]
            if key not in by or 0 < it.props["power"] < 120 and by[key].props["power"] == 0:
                by[key] = it
    return [by[k].id for k in sorted(by)] + [x for x in extra]


def places(game, dialect):
    """[(PR party, SNES monster, why)] for a first monster that is plain, undead, heavy, weak and proof against elements"""
    mons = {m.id: m.props for m in game.monsters()}
    single = {}
    for p, (members, shown) in dialect["formations"].items():
        first = next((m for k, m in enumerate(members) if m >= 0 and shown >> (7 - k) & 1), None)
        if first is not None and len({m for m in members if m >= 0}) == 1 and first < 256:
            single.setdefault(first, int(p))
    wants = [("plain", lambda m: not m["creature_type"] and not m["element_weak"] and not m["element_absorb"] and not m["element_immune"] and m["defense"] >= 5 and m["mdefense"] >= 5 and m["evade"] >= 5),
             ("undead", lambda m: m["creature_type"] & 0x01 and m["defense"] >= 5),
             ("heavy", lambda m: m["creature_type"] & 0x20 and m["mdefense"] >= 5),
             ("weak", lambda m: m["element_weak"] and m["element_absorb"] and not m["creature_type"] & 0x21),
             ("a magician", lambda m: m["magic"] >= 10 and m["mevade"] >= 10 and not m["creature_type"] & 0x21)]
    out = []
    for why, ok in wants:
        m = max((m for m in single if ok(mons[m]) and mons[m]["hp"] < 30000), key=lambda m: (min(mons[m]["level"], 40), mons[m]["hp"]), default=None)
        if m is not None:
            out.append((single[m], m, why))
    return out


def real(thrown, idm, undead=False):
    """The steps of a fight in which everybody does everything once: what the game itself asks for each, and what it does with
    the answers (the fighters' HP and states after every act; everybody has full HP again before the next)."""
    fire, cure, drain, sleep, flare, life, doom = (idm.spell(s) for s in (0x24, 0x12, 0x2D, 0x28, 0x33, 0x19, 0x34))
    potion, phoenix, elixir = "item:2", "item:4", "item:14"
    if undead:
        hp = 4000
        acts = [("p0", 1, 0, "e0"), ("p1", 1, 0, "e0"), ("p2", 3, cure, "e0"), ("p2", 3, drain, "e0"), ("p0", 2, potion, "e0"), ("p1", 3, GUARD_OFF, "e0"),
                ("p1", 3, GUARD_OFF, "alle"), ("p1", 3, TANGO, "e0"), ("p2", 3, doom, "e0"), ("p2", 3, life, "e0"), ("p0", 2, phoenix, "e0"), ("p0", 2, elixir, "e0")]
    else:
        hp = 60000
        acts = [("p0", 1, 0, "e0"), ("p3", 1, 0, "e0"), ("p1", 9, 0, "e0"), ("p2", 14, 0, "e0"), ("p3", 13, 0, "e0"), ("p3", 23, 0, "e0"), ("p0", 24, 0, "e0"),
                ("p0", 8, 0, "alle"), ("p3", 19, 0, "e0"), ("p0", 3, drain, "e0"), ("p1", 3, fire, "alle"), ("p1", 3, sleep, "e0"), ("p1", 3, TANGO, "e0"), ("p2", 3, flare, "e0"),
                ("p2", 3, cure, "allp"), ("p0", 2, potion, "p1"), ("p0", 18, f"item:{thrown}", "e0"), ("p1", 3, GUARD_OFF, "e0"), ("e0", 1, 381, "p0"), ("e0", 1, 524, "p1"),
                ("p0", 20, 0, "alle")]
    out = [f"fixture give {thrown} 5 2 9 4 9 14 9", "fixture gil 99999"]
    for by, command, what, on in acts:
        out += [f"unithp e0 {hp} 900", "unithp p1 1000 300", f"act {by} {command} {what} {on} turn", "sleep 6" if command in (9, 14) else "sleep 4", "calc units"]
    return out


def batch(port, rom, dll, name="cd-calc", rules="pr"):
    game, idm = load(rom), M5.load()
    with open(os.path.join(port, "snes_ai.json"), encoding="utf-8") as f:
        dialect = json.load(f)["dialect"]
    abilities = sorted(set(idm.spells.values()) if hasattr(idm, "spells") else {int(v) for v in json.load(open(os.path.join(M5.HERE, "..", "data", "ff5_idmap.json"), encoding="utf-8"))["spells"].values()})
    content = {v: k for k, v in content_of(idm).items()}
    held, spots = weapons(game, idm), places(game, dialect)
    print("weapons", held, "\nplaces", spots, "\nabilities", len(abilities))
    chunks = [abilities[i:i + 40] for i in range(0, len(abilities), 40)]
    say = lambda c: ",".join(map(str, c))  # noqa: E731
    start = [*BATCH.START[:12], "fixture level party 45", *BATCH.START[13:16], f"combat {rules}", "snesrules"]
    asks = [{"id": "start", "from": "the port's New Game", "steps": start, "keep_going": False, "pass": ["combat"], "fail": BATCH.FAIL}]
    begin = lambda p: [f"battle {p}", "until battle phase Play 60", "calc units"]  # noqa: E731
    for undead, hands in ((False, (5, 8, 7, 6)), (True, (4, 5, 7, 6))):
        p, _m, why = spots[undead]
        steps = [f"equip c{i + 1} {content[held[w]]} 1" for i, w in enumerate(hands)] + ["fixture heal", *begin(p), "calc log on"]
        asks.append({"id": f"real{undead:d}", "from": f"everybody's acts on {why}", "steps": [*steps, *real(content[held[5]], idm, undead), "calc log off", "snesrules", "endfight", *BATCH.BACK],
                     "pass": [r"\[calc\] hit"], "fail": BATCH.FAIL, "keep_going": True})
    # the jobs' own skills: a Monk's bare hands and Kick, a Samurai's caught swords
    p, _m, why = spots[0]
    asks.append({"id": "jobs", "from": f"a Monk and a Samurai on {why}", "steps": [
        f"fixture job 1 {MONK}", f"fixture job 2 {FREELANCER}", f"fixture job 2 {SAMURAI}", f"equip c1 {EMPTY} 1", f"equip c1 {EMPTY} 2", "fixture heal", *begin(p), "calc log on",
        f"calc p0 e0 {TIMES} r", f"calc p0 e0 {TIMES} r:8", f"calc e0 p1 {TIMES} 381", "act p0 1 0 e0 turn", "sleep 4", "calc units", "act p0 8 0 alle turn", "sleep 4", "calc units",
        "calc log off", "snesrules", "endfight", *BATCH.BACK, f"fixture job 1 {FREELANCER}", f"fixture job 2 {FREELANCER}"],
                 "pass": [r"calc: \d+ asked, 0 failed"], "fail": BATCH.FAIL, "keep_going": True})
    with open(os.path.join(port, "snes_battle.json"), encoding="utf-8") as f:
        items = sorted(map(int, json.load(f)["items"]))
    fours = [held[i:i + 4] for i in range(0, len(held), 4)]
    for n, four in enumerate(fours):
        p, _m, why = spots[0]
        steps = [f"equip c{i + 1} {content[w]} 1" for i, w in enumerate(four)] + ["fixture heal", *begin(p)]
        steps += [f"calc p{i} e0 {TIMES} r" for i in range(len(four))] + [f"calc p0 p1 {TIMES} r", f"calc e0 p0 {TIMES} 381"]
        steps += [f"calc p0 e0 {TIMES} r:{c}" for c in STRIKES if c != 1]
        for s in STATES[n * 2:n * 2 + 2]:
            for who in ("p0", "e0"):
                steps += [f"cond {who} +{s}", "sleep 0.5", "calc units", *(f"calc p{i} e0 {TIMES} r" for i in range(len(four))), f"calc e0 p0 {TIMES} 381", f"cond {who} -{s}"]
        asks.append({"id": f"blows{n}", "from": f"weapons {four} on {why}", "steps": [*steps, "snesrules", "endfight", *BATCH.BACK], "pass": [r"calc: \d+ asked, 0 failed"],
                     "fail": BATCH.FAIL, "keep_going": True})
    for n, (p, m, why) in enumerate(spots):
        steps = ["fixture heal", *begin(p)]
        for c in chunks:
            steps += [f"calc p0 e0 {TIMES} {say(c)}", *([f"calc p0 p1 {TIMES} {say(c)}", f"calc e0 p0 {TIMES} {say(c)}", f"calc p0 e0 {TIMES} {say(c)} 3"] if n == 0 else [])]
        steps += [f"calc p{i} e0 {TIMES} r" for i in range(4)] if n else [f"calc p0 {on} {TIMES} item:{c}" for c in items for on in ("p1", "e0")]
        asks.append({"id": f"spells{n}", "from": f"every spell on monster {m}: {why}", "steps": [*steps, "snesrules", "endfight", *BATCH.BACK], "pass": [r"calc: \d+ asked, 0 failed"],
                     "fail": BATCH.FAIL, "keep_going": True})
    port = os.path.abspath(port).replace("\\", "/")
    run = {"name": name, "kind": "kit", "game": "ff5", "graphics": False, "reuse": False, "minutes": 30, "reqfile": REQFILE,
           "setup": [["python", "tools/ff5_port_check.py", "setup", port, os.path.abspath(dll).replace("\\", "/")]],
           "undo": [["python", "tools/ff5_port_check.py", "undo", port]], "requests": asks}
    return {"name": name, "mod": "none", "about": "the remaster's battle arithmetic asked directly, for the ROM judge", "runs": [run]}


def content_of(_idm=None):
    """{PR content id: SNES item}"""
    with open(os.path.join(os.path.dirname(os.path.abspath(M5.__file__)), "..", "data", "ff5_idmap.json"), encoding="utf-8") as f:
        d = json.load(f)
    out = {}
    for snes, (kind, row) in d["items"].items():
        c = d["content"].get(f"{kind}:{row}")
        if c:
            out[int(c)] = int(snes)
    return out


def questions(path):
    """[(the fighters as they stood, question)] of a log"""
    units, out = {}, []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            at = line.find("[calc] {")
            if at < 0:
                continue
            q = json.JSONDecoder().raw_decode(line, at + 7)[0]      # (a failed step repeats the line it stopped at)
            if "unit" in q:
                units = {**units, q["unit"]: q}
            elif "got" in q:
                out.append((units, q))
    return out


# --- the ROM's side ------------------------------------------------------------------------------------------------------
# attack types that aren't about a hit or a number, or that the calculator isn't asked about: Ff5/SnesRulesFf5.cs leaves them to the
# remaster, and so there is nothing to compare
LEFT = {0x00, 0x03, 0x04, 0x05, 0x19, 0x1A, *range(0x1C, 0x24), 0x26, 0x27, 0x2C, 0x40, 0x43, 0x44, 0x48, 0x4F, 0x55, 0x57, *range(0x59, 0x5F), *range(0x60, 0x64),
        *range(0x65, 0x6C), 0x70, 0x71, 0x74, 0x7F}
MISS, ZERO = 2, 3
WORD = {0: "damage", 1: "damage", 4: "heal", 5: "mp damage", 6: "mp heal", 10: "damage", 11: "damage"}      # HitType -> the ROM's word
TURNED = {"damage": "heal", "heal": "damage", "mp damage": "mp heal", "mp heal": "mp damage"}              # ... of a number below 0
PARTY_EXACT = {"level": "level", "hp": "hp", "max_hp": "max_hp", "mp": "mp", "strength": "strength", "agility": "agility", "vitality": "vitality", "magic": "magic",
               "defense": "defense", "evade": "evade", "mdef": "mdef", "mevade": "mevade"}
MONSTER_EXACT = {k: v for k, v in PARTY_EXACT.items() if k not in ("strength", "agility", "vitality")} | {"attack": "attack"}
NOT_HELD = 0x80
GRASP, CAUGHT = 0x40, {0x01, 0x02}                                            # Shirahadori's bit, and the types it catches one in four of
DEAD, WILD = 5, {34, 410, 12}                                                # conditions: the zombie, the berserk and the confused
OWN_DICE = {0x09, 0x3C}                                                      # types whose lowest and highest number isn't on the judge's two dice


def status_bytes(conditions):
    """{name of AT: byte} of the PR's conditions"""
    out = collections.Counter()
    for bit, c in ff5_ai.STATUS.items():
        if bit[1:2] == "." and c in conditions and bit != "1.0":         # (two images: the second bit)
            out[f"status{int(bit[0]) + 1}"] |= 1 << int(bit[2])
    return dict(out)


def passives(u, game, idm):
    """The two bytes of skills of a party member: the job's own and the listed ones"""
    skills = ff5_battle.skills(game)
    mine = [j["passives"] for j in game.jobs() if idm.job(j["id"]) == u["job"]] + [bytes.fromhex(skills[str(s)]) for s in u["skills"] if str(s) in skills]
    return [functools.reduce(int.__or__, (m[i] for m in mine), 0) for i in (0, 1)]


def rom_unit(u, game, idm, content):
    """The judge's Unit of a `calc units` line."""
    exact = {n: min(u[k], 0xFFFF if n in ROM.WIDE else 0xFF) for k, n in (PARTY_EXACT if u["unit"][0] == "p" else MONSTER_EXACT).items() if k in u}
    states = {**dict.fromkeys(("status1", "status2", "status3"), 0), **status_bytes(u["conditions"])}
    exact.update(states)
    if u["unit"][0] == "p":
        exact["passives1"], exact["passives2"] = passives(u, game, idm)
    if u["unit"][0] == "e":
        return ROM.Unit(monster=MONSTERS(idm)[u["id"]], exact=tuple(exact.items()))
    held = {int(slot): content.get(c, 0) for slot, c in u["worn"].items()}
    hands = [held.get(1), held.get(2)]
    shield = next((h for h in hands if h and h > NOT_HELD), NOT_HELD)              # (what is armor in a hand)
    right, left = (NOT_HELD if not h or h > NOT_HELD else h for h in hands)
    if right == left == NOT_HELD:
        right = ROM.FISTS
    return ROM.Unit(level=u["level"], worn=(right, left, *(held.get(k, NOT_HELD) for k in (3, 4, 5)), shield), states=("back",) if u["back"] else (),
                    exact=tuple(exact.items()))


@functools.lru_cache(None)
def MONSTERS(_idm):
    out = {}
    for snes in range(384):
        out.setdefault(_idm.monster(snes), snes)
    return out


def said(answer, undead=False):
    """(hit or not, {the ROM's word: number}, the conditions) of one of the harness's answers; hit is None for what isn't one. The
    remaster turns a cure around by itself on the undead, and says a blow down to a number of HP as a hit that shows nothing."""
    m = re.match(r"(-?\d+):(-?\d+)(?:/(\d+):(-?\d+))?(.*?)((?: \+\d+(?:\+\d+)*)?)$", answer)
    if not m:
        return None, {}, ()
    kind, words = int(m[1]), {}
    for k, v in ((kind, int(m[2])), (int(m[3] or -1), int(m[4] or 0))):
        word = WORD.get(k)
        if word and (v or k in (0, 1)):
            word = "damage" if k == 4 and undead else word
            words[TURNED[word] if v < 0 else word] = abs(v)
    return kind not in (MISS, ZERO), words if kind not in (MISS, ZERO) else {}, tuple(int(x) for x in m[6].split("+")[1:])


def compare(path, rom):
    """[(units, question, attack, Outcome without the chances, with them)] of a log against a ROM"""
    game, plain, idm, content = ROM.Game(rom), load(rom), M5.load(), content_of()
    spell_of = dict(ff5_battle.PHOENIX)
    for s in range(256):
        spell_of.setdefault(idm.spell(s), s)
    asked, attacks = [], []
    for units, q in questions(path):
        what = q["what"]
        by, on = (rom_unit(units[q[k]], plain, idm, content) for k in ("by", "on"))
        if what == "l" or any(k.startswith("error") or k == "none" for k in q["got"]):
            continue                                                       # (none: the remaster's own calculator threw)
        if any(DEAD in units[q[k]]["conditions"] for k in ("by", "on")) or what == "381" and WILD & set(units[q["by"]]["conditions"]):
            continue                                                       # (nobody aims at the dead; a monster out of its mind picks its own target in the ROM)
        if what.startswith("item:"):
            a = ROM.Attack(by, on, spell=content[int(what[5:])], command=ROM.ITEM)
        elif what[0] == "r" or int(what) == 381:
            a = ROM.Attack(by, on, command=STRIKES[int(what[2:] or 1)] if what[0] == "r" else ROM.FIGHT)
        elif int(what) in spell_of:
            a = ROM.Attack(by, on, spell=spell_of[int(what)], targets=min(q["sum"], 3))
        else:
            continue
        asked.append((units, q))
        attacks += [a, dataclasses.replace(a, percent=ROM.ALWAYS)]
    got = game.attacks(attacks)
    return [(u, q, attacks[2 * i], got[2 * i], got[2 * i + 1]) for i, (u, q) in enumerate(asked)]


def hit_chance(o):
    """Of the ROM: the chance to hit less the chance to evade, None when it rolls none"""
    if not o.hit:
        return None
    to_hit, evade = o.hit
    return min(to_hit, 100) / 100 * (1 - min(evade, 99) / 100)


def differences(units, q, a, kind, never, always):
    """[(what, text)] where an answer of the game's isn't what the ROM does"""
    target = units[q["on"]]
    undead = 6 in target["races"] or 34 in target["conditions"]
    got = [(*said(k, undead), n) for k, n in q["got"].items()]
    times, out = sum(n for *_x, n in got), []
    if any(h is None for h, *_x in got):
        return [("error", str(q["got"]))]
    if never.error:
        return [("the ROM", never.error)]
    blow = q["what"][0] == "r" or q["what"] == "381"
    hits = sum(n for h, *_x, n in got if h)
    p = None if q["what"] == "r:13" and kind == 0x06 else hit_chance(never)           # (a spell's weapon rolls nothing: that is the theft's roll)
    miss = all(s.missed or not s.words for r in never.runs for s in r.strikes) and not any(k[1] not in ("mp",) for r in never.runs for k in r.changes)
    want = 0 if miss else 1 if p is None else p
    if kind in CAUGHT and a.on.exact and dict(a.on.exact).get("passives1", 0) & GRASP:
        want *= 0.75
    silent = miss and not any(s.missed for r in never.runs for s in r.strikes)          # (it struck and there was nothing to change: no miss)
    none = sum(n for k, n in q["got"].items() if k.startswith(f"{ZERO}:"))             # (a 0: a hit on the ROM, or nobody it could hurt)
    if not silent and all(abs(h / times - want) > 0.05 + 2.6 * math.sqrt(max(want * (1 - want), 0.01) / times) for h in (hits, hits + none)):
        out.append(("hits", f"{hits / times:.2f} of the time, the ROM {want:.2f}"))
    # (one of the two dice missed, so the other's number alone is known: no range)
    ranged = kind not in OWN_DICE and len({all(s.missed for s in r.strikes) for r in never.runs}) == 1
    spans = collections.defaultdict(list)
    for _h, words, _c, _n in got:
        for w, v in words.items():
            spans[w].append(v)
    if hits and want:
        for word in ("damage", "heal", "mp damage", "mp heal"):
            rom = [s for s in (never.span(word), always.span(word)) if s]
            # (HP put to a number is no word of the ROM's: it writes it)
            rom += [(b - x, b - x) for r in never.runs + always.runs for (who, k), (b, x) in r.changes.items() if who == "on" and k == "hp" and word == "damage" and x < b and not rom]
            rom += [(x - b, x - b) for r in never.runs + always.runs for (who, k), (b, x) in r.changes.items() if who == "on" and k == "hp" and word == "heal" and x > b and not rom]
            lo, hi = (min(s[0] for s in rom), max(s[1] for s in rom)) if rom else (0, 0)
            lo, hi = min(lo, 9999), min(hi, 9999)
            mine = [v for v in spans.get(word, ()) if v]
            if word == "heal" and mine and not hi and target["hp"] == target["max_hp"]:
                continue                                                       # (nothing to fill: the ROM changes nothing)
            if not mine and hi:
                out.append((word, f"none, the ROM {lo}-{hi}"))
            elif mine and not ranged and hi:
                continue
            elif mine and (min(mine) < lo or max(mine) > hi):
                out.append((word, f"{min(mine)}-{max(mine)}, the ROM {lo}-{hi}"))
            elif mine and hits >= 30 and hi > lo and (max(mine) - min(mine)) < 0.6 * (hi - lo):
                out.append((word, f"only {min(mine)}-{max(mine)}, the ROM {lo}-{hi}"))
        if blow:
            mine = {c for _h, _w, cs, _n in got for c in cs} - {5}
            rom = set()
            # (a strike more: the spell the weapon casts after a hit, which isn't the blow's)
            own = len(never.runs[0].strikes) == len(always.runs[0].strikes)
            for r in never.runs + (always.runs if own else ()):
                for (who, name), (before, after) in r.changes.items():
                    if who == "on" and name.startswith("status"):
                        rom |= {ff5_ai.STATUS.get(f"{int(name[-1]) - 1}.{b}", f"{name[-1]}.{b}") for b in range(8) if after & ~before & 1 << b}
            if mine != rom - {5}:
                out.append(("status", f"{sorted(mine)}, the ROM {sorted(rom - {5}, key=str)}"))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="romjudge.calc_ff5", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("batch")
    b.add_argument("port"); b.add_argument("out"); b.add_argument("--rom", required=True); b.add_argument("--dll", required=True)
    b.add_argument("--rules", choices=("pr", "snes"), default="pr"); b.add_argument("--name", default="cd-calc")
    r = sub.add_parser("read")
    r.add_argument("log"); r.add_argument("--rom", required=True); r.add_argument("--all", action="store_true"); r.add_argument("--save")
    a = ap.parse_args(argv)
    if a.cmd == "batch":
        doc = batch(a.port, a.rom, a.dll, a.name, a.rules)
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, indent=1)
        for q in doc["runs"][0]["requests"]:
            print(q["id"], "|", q["from"], "|", len(q["steps"]))
        return 0
    game = load(a.rom)
    names, items = {s.id: (s.name, s.props["atk_type"] & 0x7F) for s in game.spells()}, {i.id: i for i in game.items()}
    seen, rows = collections.Counter(), []
    for units, q, attack, never, always in compare(a.log, a.rom):
        if attack.spell is None and attack.by.worn:
            held = attack.by.worn[0] if attack.by.worn[0] != NOT_HELD else attack.by.worn[1]
            name, kind = f"{items[held].name} {q['what']}", items[held].props["atk_type"] & 0x7F
        else:
            name, kind = ("Fight", 1) if attack.command == ROM.FIGHT else (items[attack.spell].name, items[attack.spell].props.get("atk_type", 0) & 0x7F) if attack.command == ROM.ITEM else names[attack.spell]
        if kind in LEFT and q["what"][0] != "r":
            continue
        found = differences(units, q, attack, kind, never, always)
        seen[bool(found)] += 1
        states = lambda k: "+".join(map(str, units[q[k]]["conditions"]))  # noqa: E731
        who = " ".join(f"{q[k]}{'(' + states(k) + ')' if states(k) else ''}" for k in ("by", "on"))
        rows.append((kind, name, who, q["sum"], attack.spell, units[q["on"]]["id"] if q["on"][0] == "e" else 0, found, q["got"], hit_chance(never)))
    print(f"{seen[False]} questions of {sum(seen.values())} have the ROM's answer")
    for kind, name, who, n, spell, target, found, got, _p in sorted(rows, key=lambda r: (r[0], str(r[1]), r[2])):
        for what, text in found if not a.all else found or [("same", str(got))]:
            print(f"  type {kind:02X} {name} {who}{f' x{n}' if n > 1 else ''} on {target}: {what} {text}")
    if a.save:
        with open(a.save, "w", encoding="utf-8", newline="\n") as f:
            json.dump(rows, f, indent=0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
