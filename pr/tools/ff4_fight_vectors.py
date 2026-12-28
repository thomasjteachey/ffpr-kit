"""Ask an FF IV ROM's own fight routine what its blows do, for the tests of PrKit/Ff4/SnesFightRules.cs (kit tool).

    python tools/ff4_fight_vectors.py <rom.sfc> <out.txt> [--count 400] [--seed 1]

The routine (03/C499 in the US Rev 1 ROM and the mods built on it) runs in snes_cpu with made-up fighters, its dice
(RandXA, 03/8379) handed out and written down. One line a blow, all numbers:

    attack hit mult crit bonus flags | defence evade dmult flags | element type limit | dice ... | landed evaded critical damage

flags: 1 blind, 2 back row, 4 first in the party, 8 berserk, 16 cursed, 32 small (toad, mini), 64 ignores rows,
128 jumping, 256 focused, 512 defending. The factors are in halves (SnesFightRules.Plain = 2).
"""
import argparse
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snes_cpu  # noqa: E402
import snes_disasm  # noqa: E402

FIGHT, RAND_XA, HITS_DONE = 0x03C499, 0x038379, 0x03C5FA + 0x03
APPLY = 0x03CA7E
BLIND, BACK, FIRST, BERSERK, CURSED, SMALL, NO_ROWS, JUMP, FOCUS, DEFEND = (1 << i for i in range(10))


def blow(rom, rng, a, t, element, kind):
    """(dice, landed, evaded, critical, damage) of one blow. a: attack hit mult crit bonus flags; t: defence evade dmult flags."""
    c = snes_cpu.Cpu(rom)
    c.log_reads = False
    r, c.db = c.ram, 0x7E
    attack, hit, mult, crit, bonus, af = a
    defence, evade, dmult, tf = t
    r[0xCD] = 0 if af & FIRST else 1                    # who hits: a party member
    r[0xCE] = 0x80 if tf & FIRST else 0x81              # whom: a monster
    r[0xA6], r[0xA7] = 0x00, 0x03                       # its record among the fighters ($2000 + $300)
    r[0x3601] = 0xFF

    def side(base, flags):
        r[base + 1] = (0x80 if flags & BACK else 0) | (0x20 if flags & NO_ROWS else 0)
        r[base + 3] = (2 if flags & BLIND else 0) | (0x20 if flags & SMALL else 0)
        r[base + 4] = (4 if flags & BERSERK else 0) | (0x80 if flags & CURSED else 0)
    side(0x2680, af)
    side(0x2700, tf)
    r[0x2685] = (2 if af & JUMP else 0) | (8 if af & FOCUS else 0)
    r[0x2705] = (0x10 if tf & DEFEND else 0) | (8 if tf & FOCUS else 0)
    r[0x2699], r[0x269A] = 1, 1                         # the attack's element and kind; what the target does with them
    for value, at in ((8, 0x2721), (4, 0x2720), (0, 0x2726), (1, 0x2725)):
        if element == value:
            r[at] = 1
    if kind == 8:
        r[0x2740] = 1
    r[0x269B], r[0x269C], r[0x269D] = mult, hit, attack
    r[0x26AD], r[0x26AE] = crit, bonus
    r[0x2728], r[0x2729], r[0x272A] = dmult, evade, defence
    r[0x2007], r[0x2008], r[0x2009], r[0x200A] = 0xFF, 0x3F, 0xFF, 0x3F

    dice, top = [], c.s
    c.pc, c.m8 = FIGHT, True
    c._index_width(False)
    c.push(0xFFFFFF, 3)
    landed = None
    for _ in range(60000):
        if c.pc == RAND_XA:
            lo, hi = c.x & 0xFF, c.a & 0xFF
            v = rng.randint(min(lo, hi), max(lo, hi))
            dice.append(v)
            c.a, c.m8 = v, True
            c._index_width(False)
            c.pc = c.pc & 0xFF0000 | (c.pull(2) + 1 & 0xFFFF)
            continue
        if c.pc == HITS_DONE:
            landed = (r[0x38F8], c.a & 0xFF)
        if c.pc == APPLY:
            break
        c.step()
    else:
        raise snes_cpu.Stuck("the fight routine didn't come to its damage")
    assert c.s < top
    at = (r[0xCE] & 0x7F) + 5
    word = r[0x34D4 + at * 2] | r[0x34D5 + at * 2] << 8
    hits = r[0x38FC]
    return dice, landed[0], landed[1], int(bool(r[0x34C7] & 4) and hits > 0), 0 if word & 0x4000 and not hits else word


def limit_of(rom):
    """The most one blow does: the CPX #imm the damage routine ends in (03/CA3B or behind a hook there)."""
    d = rom.data
    i = rom.offset(0x03CA3B)
    j = d.index(0xE0, i + 3)
    return d[j + 1] | d[j + 2] << 8


def make(rom, count, seed):
    rng = random.Random(seed)
    limit = limit_of(rom)
    for n in range(count):
        big = n % 4 == 0                                # one in four near the limits
        flags = [f for f in (BLIND, BACK, FIRST, BERSERK, CURSED, SMALL, NO_ROWS, JUMP, FOCUS) if rng.random() < 0.15]
        af = sum(flags)
        if af & JUMP:
            af &= ~NO_ROWS
        if af & BERSERK:
            af &= ~(FOCUS | JUMP)
        tf = sum(f for f in (BLIND, BACK, FIRST, CURSED, SMALL, FOCUS, DEFEND) if rng.random() < 0.15)
        a = (rng.randint(150, 255) if big else rng.randint(0, 200), rng.randint(20, 255), rng.randint(20, 99) if big else rng.randint(1, 16),
             rng.choice((0, 5, 33, 99)), rng.randint(0, 255), af)
        t = (rng.randint(0, 255 if n % 3 else 40), rng.randint(0, 99), rng.randint(0, 12), tf)
        element, kind = rng.choice((2, 2, 2, 8, 4, 1, 0)), rng.choice((2, 2, 8))
        yield a, t, element, kind, limit, blow(rom, rng, a, t, element, kind)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("rom")
    ap.add_argument("out")
    ap.add_argument("--count", type=int, default=400)
    ap.add_argument("--seed", type=int, default=1)
    o = ap.parse_args()
    with open(o.rom, "rb") as f:
        rom = snes_disasm.Rom(f.read(), "lorom")
    lines = []
    for a, t, element, kind, limit, (dice, *out) in make(rom, o.count, o.seed):
        lines.append(" | ".join(" ".join(map(str, p)) for p in (a, t, (element, kind, limit), dice, out)))
    with open(o.out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print(f"{len(lines)} blows -> {o.out}")


if __name__ == "__main__":
    main()
