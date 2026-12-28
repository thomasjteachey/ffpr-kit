"""The kit's own copy of FF V's battle arithmetic (plugin/PrKit/Ff5/SnesBlowFf5.cs), judged by the ROM's code.

    python -m romjudge.blow_ff5 [--rom ROM] [--each 60] [--seed 1] [--types 06,31]        (from tools/)

Fighters with random numbers, elements, creature types and states meet attacks of every type with random numbers of their own
(written over a scratch copy of the ROM's tables, and over what the fighters hold). The ROM plays each turn; before and after
every strike its memory is noted, and the C# is given the same fighters, the same attack and the same rolls: the nine numbers, the
miss and what stopped it, and every byte of both fighters have to come out alike.
"""
import argparse
import collections
import json
import os
import random
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))
import ff5snes as F5  # noqa: E402
from romjudge import ff5 as ROM  # noqa: E402
from romjudge.run import KIT_PR  # noqa: E402

ALL = (ROM.FIGHTER, ROM.FIGHTER_SIZE * 12)
STATE, STATE_AT = (0x79FC, 0x7C80 - 0x79FC), 0x79FC                  # the attack's record .. the battle's own counters
BEFORE = [ALL, (0x0000, 0x100), STATE, (ROM.HERE, 12), (ROM.GIL, 3)]
AFTER = [ALL, (0x0000, 0x100), (0x7B69, 18), (0x3ED8, 1)]
SPELLS = [*range(0x03, 0x1D), *range(0x24, 0x30), *range(0x3D, 0x43), 0x47, 0x49, *range(0x4B, 0x5B), 0x5C, 0x5D, 0x5F, 0x63, *range(0x6B, 0x6E), 0x6F, 0x70, 0x74]
WEAPONS = [*range(0x30, 0x3D), 0x64, 0x6E, 0x72, 0x73]
FLEEING = {"chicken_knife": 0x64, "brave_blade": 0x6E}
HELD = [0x06, 0x0D, 0x28, 0x49, 0x6C]                                  # spells' types that a weapon has
NATURAL = {ROM.WEAPON_BLOW: 0x01, ROM.SPECIALTY: 0x02}               # a monster's own blows, as the ROM has them
STATUS_ODDS = 0.10


def bits(rng, odds, allowed=0xFF):
    return sum(1 << b for b in range(8) if allowed >> b & 1 and rng.random() < odds)


def number(rng, kind):
    """A number an attack might carry: chances with and without the "always" bit, small and large"""
    return rng.choice([rng.randrange(256), rng.randrange(100), 1 << rng.randrange(8), 0x80 | rng.randrange(100), rng.randrange(12)]) if kind else rng.randrange(256)


def record(rng, kind, row):
    """A spell's 8 bytes of a type"""
    p = [number(rng, k) for k in (1, 1, 1)]
    if kind in (0x4B, 0x4C, 0x4D, 0x4E):
        p[0] = rng.randrange(1, 9)
    return bytes([rng.choice((0x10, 0x50, 0x18)), 1 << rng.randrange(8), 0, 0x80, kind, *p])


def weapon(rng, kind):
    p = [number(rng, 1), number(rng, 1), number(rng, 1)]
    return bytes([0x10, rng.choice((0x80, 0xC0)), 0, 0, 0, 0, 0, rng.choice((rng.randrange(256), rng.randrange(20, 130))), kind, *p])


def fighter(rng, own, party):
    """A fighter's bytes with numbers of its own"""
    f = bytearray(own)
    A = ROM.AT
    level = rng.choice((rng.randrange(1, 100), rng.randrange(1, 100), 99))
    f[A["level"]] = level
    for n in ("strength", "agility", "vitality", "magic"):
        f[A[n]] = rng.choice((rng.randrange(1, 100), rng.randrange(0, 256)))
    for n in ("evade", "defense", "mevade", "mdef"):
        f[A[n]] = rng.choice((0, rng.randrange(0, 100), rng.randrange(0, 256)))
    most = rng.choice((rng.randrange(1, 9999), rng.randrange(1, 60000)))
    for n, v in (("max_hp", most), ("hp", rng.randrange(1, most + 1)), ("max_mp", 9999), ("mp", rng.choice((rng.randrange(1, 100), rng.randrange(1, 9999))))):
        f[A[n]:A[n] + 2] = struct.pack("<H", v)
    f[A["status1"]] = bits(rng, STATUS_ODDS, 0x3F)
    f[A["status2"]] = bits(rng, STATUS_ODDS)
    f[A["status3"]] = bits(rng, STATUS_ODDS, 0x7D)
    f[A["status4"]] = bits(rng, STATUS_ODDS, 0x3A)
    for n, allowed in (("always1", 0x3D), ("always2", 0xFC), ("always3", 0x6D), ("always4", 0x18)):
        f[A[n]] = bits(rng, 0.03, allowed)
    for n in ("absorb", "block", "immune", "half", "weak", "raises"):
        f[A[n]] = bits(rng, 0.12)
    f[0x35:0x38] = bytes(bits(rng, 0.12) for _ in range(3))                            # proof against states
    f[0x38] = bits(rng, 0.10, 0xC0)
    f[0x39] = bits(rng, 0.12, 0xF7)
    f[A["passives1"]], f[A["passives2"]] = bits(rng, 0.12, 0x40), bits(rng, 0.25, 0x70)
    f[0x00] = f[0x00] & 0x7F | bits(rng, 0.3, 0x80)
    f[A["kind"]] = bits(rng, 0.13)
    f[0x64] = bits(rng, 0.12)                                                          # what it cannot avoid
    f[A["attack"]], f[A["attack2"]], f[A["multiplier"]] = rng.randrange(256), rng.randrange(256), rng.randrange(1, 60)
    f[0x74:0x79] = bytes(rng.choice((0, 0, 0, rng.randrange(60))) for _ in range(5))   # what songs gave
    if rng.random() < 0.4:                                                             # a magic sword
        k = rng.randrange(3)
        f[0x50 + k] = bits(rng, 0.3)
        f[0x53 + k] = bits(rng, 0.15, 0x7D) if k < 2 else rng.choice((0x80, 0x40, 0x20, 0))
    f[0x6E] = rng.choice((0, 0x80, 1, 2, 4, 8, 0x10, 0x20, 0x40, rng.randrange(256)))
    f[0x1E] = rng.choice((0, 0, 0, 0, 0x80, 0x40))                                     # defending, guarding
    if party:
        f[0x11], f[0x12] = rng.choice((0, 0, 0x81)), rng.choice((0, 0, 0x81))
        f[0x13], f[0x14] = rng.choice((0, 9)), rng.choice((0, 0, 9))
    return bytes(f)


def questions(game, rng, each, types):
    """A scratch ROM's (spells laid down, [(Attack, over: {address: bytes})])"""
    todo, rows = [], {}
    kinds = [t for t in SPELLS if t in types for _ in range(max(1, each // 20))]
    rng.shuffle(kinds)
    free = [i for i in range(256) if i not in NATURAL]
    for i, t in zip(free, kinds):
        rows[i] = record(rng, t, i)
    by_type = collections.defaultdict(list)
    for i, r in rows.items():
        by_type[r[4]].append(i)
    A, U = ROM.Attack, ROM.Unit
    party, monster = U(level=30, worn=ROM.NOTHING_WORN), U(monster=1)
    for t in sorted(types):
        for _ in range(each):
            by, on = rng.choice((party, monster)), rng.choice((party, monster))
            if t in WEAPONS:
                todo.append((A(party, on, command=ROM.FIGHT), weapon(rng, t)))
            elif t in HELD and rng.random() < 0.3:
                todo.append((A(party, on, command=ROM.FIGHT), weapon(rng, t)))
            elif t == 0x45:
                todo.append((A(party, on, command=ROM.THROW, spell=rng.randrange(2, 0x6C)), None))
            elif t == 0x46:
                todo.append((A(party, on, command=ROM.GIL_TOSS, gil=rng.choice((rng.randrange(3000), rng.randrange(1 << 23)))), None))
            elif t in (1, 2):
                todo.append((A(monster, on, spell=ROM.WEAPON_BLOW + t - 1), None))
            elif by_type[t]:
                todo.append((A(by, on, spell=rng.choice(by_type[t]), targets=rng.choice((1, 1, 2, 3))), None))
    return rows, todo


def cases(game, rng, each, types):
    rows, todo = questions(game, rng, each, types)
    data = bytearray(game.data)
    for i, r in rows.items():
        at = game.tables["attacks"] + 8 * i
        data[at:at + 8] = r
    game._load([u for a, _g in todo for u in (a.by, a.on)])
    parts, jobs = {}, []
    for a, gear in todo:
        job, _on = game._job(a, rng.randrange(256), parts)
        job.say = rng.randrange(100)
        by = job.ram[0x47][0]
        for i in range(12):
            u = a.by if i == by else a.on
            own = game._fighter(u)[0]
            if (i < ROM.PARTY) == (u.worn is not None):
                job.ram[ROM.FIGHTER + ROM.FIGHTER_SIZE * i] = fighter(rng, own, i < ROM.PARTY)
        me = ROM.FIGHTER + ROM.FIGHTER_SIZE * by
        f = bytearray(job.ram[me])                                       # (the order it was given stays)
        for at in list(job.ram):
            if me < at < me + ROM.FIGHTER_SIZE:
                order = bytes(job.ram.pop(at))
                f[at - me:at - me + len(order)] = order
        job.ram[me] = bytes(f)
        if gear:
            job.ram[ROM.GEAR + ROM.GEAR_SIZE * by + 60] = gear           # what the right hand holds
            f[0x13] = 9
            job.ram[me] = bytes(f)
        escapes = rng.choice((0, 0, rng.randrange(256)))
        job.ram[ROM.FLED] = bytes([escapes])
        jobs.append(job)
    got = game._run(jobs, data, hits=False, capture={game._code("blow"): BEFORE, game._code("struck"): AFTER}, parts=[p for _, p in parts.values()])
    out, errors = [], collections.Counter()
    mine = {FLEEING[weapon]: n for weapon, n in F5.escapes_counted(data).items() if n != "?"}         # (a mod's own count)
    power = lambda item: data[game.tables["weapons"] + 12 * item + 7]  # noqa: E731
    for (a, _g), job, r in zip(todo, jobs, got):
        if r.error:
            errors[r.error] += 1
        before = None
        for c in r.captured:
            if len(c) == len(BEFORE):
                before = c
                continue
            if before is None:
                continue
            units, zero, state, here, gil = before
            now, zero2, words, lasts = c
            before = None
            by, on = zero[0x47], zero[0x48]
            multi = state[0x7B2C - STATE_AT]
            info = state[12 * multi:12 * multi + 12]
            hit = lambda k: units[128 * k:128 * k + 128].hex()  # noqa: E731
            aim = struct.unpack_from("<H", state, 0x7AFC - STATE_AT + 2 * multi)[0]
            aim = aim & 0xF0 or (aim & 0x0F) << 4 | aim >> 12
            out.append({"by": by, "on": on, "a": hit(by), "t": hit(on), "first": hit(0), "type": state[0x7B2D - STATE_AT + multi], "info": info.hex(), "p": list(zero[0x57:0x5A]),
                        "targets": bin(aim).count("1"), "escapes": mine.get(state[0x7B2D - STATE_AT + multi] & 0x7F, state[0x7C75 - STATE_AT]), "gil": int.from_bytes(gil, "little"), "hp": struct.unpack_from("<H", state, 0x7C64 - STATE_AT)[0],
                        "thrown": power(units[128 * by + 0x5A]), "void": state[0x7BE6 - STATE_AT] >> 6 & 1, "here": int(here[on] > 0),
                        "back": int(on < 4 or not state[0x7C0A - STATE_AT] & 0x80 >> on - 4), "wall": int(any(state[0x7C1E - STATE_AT:0x7C20 - STATE_AT])),
                        "die": job.random[0], "say": job.say,
                        "a2": now[128 * by:128 * by + 128].hex(), "t2": now[128 * on:128 * on + 128].hex(), "words": list(struct.unpack("<9H", words)),
                        "missed": zero2[0x56], "stopped": max(zero2[0x5A:0x5F]), "crit": zero2[0x5F], "died": zero2[0x61], "lasts": lasts[0],
                        "chance": [zero2[0x4E], zero2[0x4F]]})
    return out, errors


def judge(found):
    tests = os.path.join(KIT_PR, "plugin", "PrKit.Tests")
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "blows.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(found))
        r = subprocess.run(["dotnet", "run", "-c", "Release", "--project", tests, "--", "snesblow", path], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def main(argv=None):
    ap = argparse.ArgumentParser(prog="romjudge.blow_ff5", description=__doc__.split("\n")[0])
    ap.add_argument("--rom"); ap.add_argument("--each", type=int, default=60); ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--types"); ap.add_argument("--save")
    a = ap.parse_args(argv)
    game = ROM.Game(a.rom) if a.rom else ROM.Game(ROM.plain_rom(), "the plain ROM")
    every = {1, 2, 0x45, 0x46, *SPELLS, *WEAPONS}
    types = {int(t, 16) for t in a.types.split(",")} if a.types else every
    found, errors = cases(game, random.Random(a.seed), a.each, types)
    seen = collections.Counter(c["type"] & 0x7F for c in found)
    if a.save:
        with open(a.save, "w", encoding="utf-8") as f:
            json.dump(found, f)
    print(f"{len(found)} strikes of {len(seen)} attack types; types never struck: {[f'{t:02X}' for t in sorted(types - set(seen))]}; {dict(errors)}")
    code, text = judge(found)
    print(text.strip()[-9000:])
    return code


if __name__ == "__main__":
    sys.exit(main())
