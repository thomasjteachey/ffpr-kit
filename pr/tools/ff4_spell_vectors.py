"""Ask an FF IV ROM's own battle code what its spells, attacks, casts and items do, for the tests of PrKit/Ff4/SnesSpellRules.cs
(kit tool). The Python side of the same rules (ff4_spells.py) is held against the answers on the way: none is written that it
doesn't give too.

    python tools/ff4_spell_vectors.py <rom.sfc> <out.txt> [--count 400] [--seed 1]

The ROM judge (romjudge/ff4.py) makes the acts, with made-up fighters and dice. One line an act, all numbers but the first and
the last, which can be "-" (nothing was shown):

    does power hit flags tries hits | by: hero blind first wisdom will hp mp attack | on: hero blind small undead boss absorbs
    times rate defence halves hp max mp vitality | targets limit | dice .. | number

does: ff4_spells.DOES; flags: 1 will, 2 least, 4 boss, 8 whole, 16 called, 32 fills, 64 full. The dice are 0-98: a chance comes up
under its rate, a number from a to b is as far along as n of 255. The ROM also rolls the hits of an item and a cast, and how many
a character evades of another's, and forgets them; those dice aren't here.
"""
import argparse
import os
import random
import sys
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ff4_spells as SP  # noqa: E402
import ff4snes as S  # noqa: E402
import snes_disasm  # noqa: E402
from ff4_battle_rows import SURE  # noqa: E402
from ff4_fight_vectors import limit_of  # noqa: E402
from romjudge.attacks_ff4 import EVERY, HP, ITSELF, SEVERAL, Judge  # noqa: E402
from romjudge.ff4 import FOCUSED, ODDS, TOAD, UNDEAD, Act, Unit  # noqa: E402

FLAGS = ("will", "least", "boss", "whole", "called", "fills", "full")
ASURA = range(0x5A, 0x5D)                                               # one of three, drawn
LEVELS = {(2, False): {}, (4, False): {"weak": EVERY}, (8, False): {"weak": EVERY | 0x80}, (1, False): {"strong": EVERY},
          (2, True): {"strong": EVERY | 0x40}, (0, False): {"immune": EVERY | 0x80}}
BLIND, DEAD = 1, 7
DICE = 300
CALLS, SYLPH = 0x1C, 0x1A


def rules(game, sure=SURE):
    """[(rule, elements of it, Act's words)] of the ROM's attacks and items."""
    exceptions, out = game.layout.exceptions(), []
    for s in game.spells():
        r = SP.rule(s.props, s.id, None, any(s.id in x for x in sure), exceptions)
        if r["does"] and s.id not in ASURA and s.props["target"] != ITSELF:
            out.append((r, s.props, dict(attack=s.id)))
    for i in game.items():
        if i.use and SP.rule(i.use)["does"] and i.use["target"] != ITSELF:
            out.append((SP.rule(i.use), i.use, dict(command=1, attack=i.id)))
    return out


def level_of(props, level):
    """What the target does with an attack: nothing where it has no element."""
    return level if props["effect"] in ELEMENTAL and props["element"] else (2, False)


ELEMENTAL = (0x00, 0x01, 0x14, 0x1E)                                           # the others' "element" is the status they leave


def acts(rng, found, count, calls):
    for _ in range(count):
        r, props, words = rng.choice(found)
        ours = "command" in words or rng.random() < 0.5
        if r.get("called") and ours:
            slot = words["attack"]
            words = {"attack": slot - (calls and calls + 2 * (slot > ASURA[0]))}        # Asura's three are one on the list
        elif props["effect"] == SYLPH:                     # by no character: the other way round
            continue
        theirs = rng.random() < (0.3 if ours else 0.7) and not (ours and r.get("called"))
        level = rng.choice(list(LEVELS)) if rng.random() < 0.5 else (2, False)
        undead = not theirs and rng.random() < 0.2 and not (level[1] and props["effect"])      # (one that absorbs is hurt by some)
        some = lambda *of: tuple(s for s in of if rng.random() < 0.15)      # noqa: E731
        by = Unit(actor=rng.randint(1, 4) if ours else None, first=rng.random() < 0.2, states=some(BLIND), hp=rng.randint(1, 9999),
                  mp=rng.randint(100, 300), attack=(1, 99, rng.randint(0, 255)), **{k: rng.randint(1, 99) for k in ("wisdom", "will")})
        on = Unit(actor=rng.randint(1, 4) if theirs else None, states=some(BLIND, TOAD, FOCUSED), hp=rng.randint(1, 9999), max_hp=9999,
                  mp=rng.randint(0, 200), vitality=rng.randint(1, 99), kinds=UNDEAD if undead else 0,
                  boss=not theirs and rng.random() < 0.2, mdef=(rng.randint(0, 12), rng.randint(0, 99), rng.choice((0, 10, 60, 255))), **LEVELS[level])
        if r["does"] == SP.LIFE:
            on = replace(on, hp=0, states=(*on.states, DEAD))
        targets = rng.randint(1, 3) if props["target"] in SEVERAL else 1
        yield r, level_of(props, level), Act(by=by, on=on, targets=targets, **words), [rng.randrange(ODDS) for _ in range(DICE)]


def said(r, level, act, dealt, limit):
    """(what the rules make of it, the dice they took)"""
    by, on, dice, took = act.by, act.on, list(dealt), []

    def count(chance, times, matters=True):
        now = [dice.pop(0) for _ in range(times)]
        took.extend(now if matters else ())
        return sum(n < chance for n in now)
    rate, times = SP.tries(r, by)
    if "hits" in r:
        landed = times
        count(0, by.wisdom // 4 + 1, False)
    else:
        landed = count(rate, times)
    friends = by.actor is not None and on.actor is not None
    evaded = count(0, SP.evades(r, replace(by, actor=None), on)[1], False) if friends else count(*SP.evades(r, by, on))
    number = SP.amount(r, by, on, act.targets, level, SP.left(r, on, landed, evaded), dice[0], limit)
    return number, took + dice[:1]


def line(r, level, act, dice, number, limit):
    by, on, n = act.by, act.on, int
    parts = ((r["does"], r["power"], r["hit"], sum(1 << i for i, f in enumerate(FLAGS) if r.get(f)), r.get("tries", 0), r.get("hits", 0)),
             (n(by.actor is not None), n(by.blind), n(by.first), by.wisdom, by.will, by.hp, by.mp, by.attack[2]),
             (n(on.actor is not None), n(on.blind), n(on.small), n(on.undead), n(on.boss), n(level[1]), *on.mdef, level[0], on.hp, on.max_hp, on.mp, on.vitality),
             (act.targets, limit), dice, ("-" if number is None else number,))
    return " | ".join(" ".join(map(str, p)) for p in parts)


def make(path, wanted, seed, calls=CALLS, sure=SURE):
    """(lines, [what the rules get wrong])"""
    judge = Judge(path, lambda name: {})
    limit = limit_of(snes_disasm.Rom(judge.game.data, "lorom"))
    tried = list(acts(random.Random(seed), rules(judge.snes, sure), wanted, calls))
    lines, wrong = [], []
    for (r, level, act, dealt), o in zip(tried, judge.game.rolls([t[2] for t in tried], [t[3] for t in tried])):
        number, dice = said(r, level, act, dealt, limit)
        got = o.numbers[0]
        if o.error or (number or 0) != (got or 0):
            wrong.append((r, act, number, got, o.error, o.hits, o.evades))
        else:
            lines.append(line(r, level, act, dice, number, limit))
    return lines, wrong


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("rom")
    ap.add_argument("out")
    ap.add_argument("--count", type=int, default=400)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--calls", type=lambda x: int(x, 16), default=CALLS, help="so much lower a creature's attack stands on a character's list (1C; 0 for a mod that has it there itself)")
    ap.add_argument("--sure", nargs="+", help="the attacks that always land one hit, as 5F-93 A0 A9-BF (the US game's)")
    o = ap.parse_args()
    sure = [range(int(a, 16), int(b or a, 16) + 1) for a, _, b in (x.partition("-") for x in o.sure)] if o.sure else SURE
    lines, wrong = make(o.rom, o.count, o.seed, o.calls, sure)
    for r, act, number, got, error, *rolled in wrong[:20]:
        print(f"wrong: {act.command}/{act.attack:02X} {r}: {number}, the ROM {error or got} {rolled}\n   by {act.by}\n   on {act.on} x{act.targets}")
    with open(o.out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print(f"{len(lines)} acts -> {o.out}, {len(wrong)} the rules have wrong")
    return bool(wrong)


if __name__ == "__main__":
    sys.exit(main())
