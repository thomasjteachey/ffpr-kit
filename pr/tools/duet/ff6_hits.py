"""FF VI: how often each attack takes on real monsters, by the ROM's own battle code and by the port's.

The SNES side runs the ROM (romjudge.ff6) with its hit roll as it is and dice thrown `TRIES` times: the attack took when it
dealt something or left a status. A throw that isn't among the missed targets ($3A5A) and did neither says nothing (Escape, or
Dispel on a monster with nothing to lose: the remaster calls that a miss), so an attack that mostly ends like that isn't compared. The port side
is the harness's `skillhits`: the game's own check asked a hundred times in a battle with the same monster, nothing applied.

The two are samples, so only a gap that chance doesn't explain is a difference (`apart`)."""
import math
import random
import re
import struct

import idmap as M
from romjudge.ff6 import FORMATION_COUNT, Attack, Game, Unit

TRIES = 128
RECORDS = 0x046AC0                       # the attacks, 14 bytes each
MISSED, STATUS = 0x3A5A, (0x3EE4, 0x3EF8)
ATTACKS = [*range(0, 54), *range(81, 85), *range(85, 93), *range(93, 101), *range(131, 163), *range(163, 238)]
LINE = re.compile(r"skillhits (\d+): (.*)$")
ONE = re.compile(r"monster (\d+) (\d+)/(\d+)")


def monsters(game, parties, few=3):
    """Ordinary monsters both games meet among their own kind only, as unlike as can be in level and evasion: [(monster, SNES
    formation, the port's battle)]. parties: ids.parties()."""
    seen, alone = {}, {}
    for party, inside in parties.items():
        if len(set(inside)) == 1:
            alone.setdefault(inside[0], party)
    formations = {}
    for f in reversed(range(FORMATION_COUNT)):
        inside = set(game._monsters_of(f))
        if len(inside) == 1:
            formations[inside.pop()] = f
    for m in range(384):
        r = game._record(m)
        if any(r[0x14:0x17]) or r[0x13] & 4 or r[8] | r[9] << 8 < 40:          # (immune to something or to KO; a prop)
            continue
        if m in formations and M.monster(m) in alone:
            seen.setdefault((r[4], r[3], r[0x10]), (m, formations[m], alone[M.monster(m)]))                         # magic evade, evade, level
    ranks = sorted(seen)
    return [seen[ranks[k * (len(ranks) - 1) // max(few - 1, 1)]] for k in range(min(few, len(ranks)))]


def rom_rates(rom_path, fights, caster, attacks=ATTACKS, tries=TRIES, seed=1):
    """{(attack, monster): (share that took, {status bits left: share})}. caster: a Unit with an actor."""
    game = Game(rom_path)
    with open(rom_path, "rb") as f:
        data = f.read()
    attacks = [a for a in attacks if any(data[RECORDS + 14 * a:RECORDS + 14 * a + 9])]                   # (a blank record is no attack)
    game.rom.stubs = {k: v for k, v in game.rom.stubs.items() if v != "clc"}          # (the hit roll is the question)
    dice, out = random.Random(seed), {}
    for monster, formation, _ in fights:
        key = (caster.actor, 0xFF, formation)
        game._start([key])
        ram = game._battles[key]
        at = next(i for i in range(8, 20, 2) if ram[0x3AA0 + i] & 1)
        own = {a: list(ram[a + at:a + at + n]) for a, n in ((0x3B18, 1), (0x3B2C, 1), (0x3B40, 2), (0x3BB8, 2), (0x3BCC, 2), (0x3BE0, 2),
                                                            (0x3BF4, 2), (0x3C1C, 2), (0x3C08, 2), (0x3C30, 2), (0x3EE4, 2), (0x3EF8, 2))}
        game.rom.ram = {0: ram}
        jobs = []
        for a in attacks:
            for _ in range(tries):
                job, _ = game._job(Attack(a, caster, Unit()), 0, key)
                for where, v in own.items():
                    job.ram[where + at] = v                       # (the monster as its record makes it)
                job.random = [dice.randrange(256) for _ in range(24)]
                job.read = [(STATUS[0] + at, 2), (STATUS[1] + at, 2), (MISSED, 2)]
                jobs.append(job)
        answers = iter(game.rom.run(jobs, capture={a: [(0x33D0, 40)] for a in game._run_at("struck")}))
        was = bytes(own[STATUS[0]] + own[STATUS[1]])
        for a in attacks:
            took, left, fine = 0, {}, 0
            for _ in range(tries):
                r = next(answers)
                if r.error:
                    continue
                now = r.read[0] + r.read[1]
                dealt = any(struct.unpack_from("<H", c[0], at + side)[0] != 0xFFFF for c in r.captured for side in (0, 20))
                missed = r.read[2][1] >> (at - 8) // 2 & 1
                if not (dealt or now != was or missed):
                    continue
                fine += 1
                took += dealt or now != was
                for k in range(32):
                    if (now[k // 8] ^ was[k // 8]) >> k % 8 & 1:
                        left[k] = left.get(k, 0) + 1
            # (a pure kill on somebody protected from it: the ROM calls that a miss, the remaster a hit that does nothing)
            kill = data[RECORDS + 14 * a + 2] & 2 and not data[RECORDS + 14 * a + 6]
            if fine > tries // 2 and not (kill and not took):
                out[a, monster] = took / fine, {k: v / fine for k, v in left.items()}
    game.rom.ram = {}
    return out


def steps(fights, attacks=ATTACKS):
    """The batch steps that ask the port: from the field, a battle with each monster."""
    out = []
    ids = [M.spell(a) for a in attacks if M.spell(a) is not None]
    for _, _, party in fights:
        out += [f"encount {party}", "until in battle 60 check state every 1", "sleep 4"]
        out += [f"skillhits {i} 100" for i in ids]
        out += ["endfight", r"until scene field.*field state Player 60 check state every 1 repeat press action"]
    return out


def read(path):
    """{(PR ability, PR monster): (hits, tries)}"""
    out = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = LINE.search(line)
            if m:
                for monster, hits, tries in ONE.findall(m.group(2)):
                    out[int(m.group(1)), int(monster)] = int(hits), int(tries)
    return out


def apart(p, n, q, m):
    """Whether two shares (of n and of m tries) are further apart than chance makes them."""
    mid = (p * n + q * m) / (n + m)
    return abs(p - q) > 0.03 + 4 * math.sqrt(max(mid * (1 - mid), 0.002) * (1 / n + 1 / m))


def differences(rates, port, tries=TRIES):
    """[(attack, monster, SNES share, port share)]"""
    out = []
    for (a, monster), (p, _) in rates.items():
        got = port.get((M.spell(a), M.monster(monster)))
        if got and got[1] and apart(p, tries, got[0] / got[1], got[1]):
            out.append((a, monster, round(p, 2), round(got[0] / got[1], 2)))
    return out
