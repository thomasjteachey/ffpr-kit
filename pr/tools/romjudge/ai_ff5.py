"""FF V's monster scripts judged by the ROM's own code: random battles in the ROM's memory, one turn or one reaction of a
monster in each (C2/25D3, C2/3C10), and the kit's dialect (PrKit/Ff5/SnesAiFf5.cs, fed by tools/ff5_ai.py) in the same battle.

    python -m romjudge.ai_ff5 [ROM] [--each N] [--seed N] [--monster M ...] [--keep FILE]     (from tools/)

A turn: the set of conditions it takes, where its script goes on, the variables and event flags it leaves, and each attack
with its targets. Both roll their own dice, so each side runs a battle many times: every attack and target the ROM picks
must be one of the dialect's, and one the dialect picks often must be one of the ROM's. A reaction: the set it takes.
The dialect runs in the kit's offline test program (plugin/PrKit.Tests, `snesai FILE`): it needs the game's interop files.
"""
import argparse
import json
import os
import random
import struct
import subprocess
import sys
import tempfile

import ff5_ai as FA
import ff5snes as F5

from . import ff5 as J
from .run import Job, locate

PLACES = {"ai turn": 0x0225D3, "ai reaction": 0x023C10}
FORMATIONS = 512
# the ROM's memory (src/battle/battle_ram.inc of the disassembly)
VISIBLE, MAGIC, MAGIC_AT, VARS, ACTIVE_SET, CHECKED_SET, MET, OFFSET = 0x4048, 0x41DE, 0x425E, 0x4363, 0x4687, 0x4690, 0x4694, 0x4696
REACTION_FLAGS, REACTING, AI, AI_SIZE, FLAGS, REACTING_TYPE = 0x4753, 0x4755, 0x4759, 1620, 0x7C84, 0x7C56
FORCED = 0x7C2A
SET_BYTES = 64                               # a set's actions in MonsterAI
KEEP = [(0, 0x100), (0x2000, 0x600), (0x3EC0, 0x940), (AI, AI_SIZE * 8), (0x7A00, 0x400)]    # what a battle's start leaves that a turn reads
ROW, WOMAN = 0x80, 0x08
HIT = 0x46                                   # Reaction1Command, Magic, Item, Element, Category, Targets, Damage
BERSERK, CONFUSED = (1, 0x08), (1, 0x10)
RUNS = 16                                    # dice sequences a battle is run with

TESTS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "plugin", "PrKit.Tests")


def statuses():
    """[(byte, bit)] the dialect knows, by FA.STATUS."""
    return [tuple(int(x) for x in k.split(".")) for k in FA.STATUS if k != "jump"]


def fights(game):
    """{formation: (its members (-1 none), the slots shown)} of the battles that have a monster."""
    return {f.id: ([-1 if m is None else m for m in f.monsters], f.props["visible"]) for f in game.formations() if f.shown}


def step_starts(actions):
    """The places in a set's actions a turn can begin at."""
    out, at = [0], 0
    acts = actions + b"\xff" * 8
    while True:
        while acts[at] == 0xFD and acts[at + 1] >= 0xF0 and acts[at + 1] != 0xF7:
            at += 4
        if acts[at] in (0xFE, 0xFF):
            return out
        if acts[at] != 0xFD:
            at += 1
        elif acts[at + 1] == 0xF7:
            at += 4 + max(1, acts[at + 2])
            if acts[at - 1] in (0xFE, 0xFF):
                return out
        else:
            at += 4
        if acts[at] in (0xFE, 0xFF) or at >= SET_BYTES:
            return out
        out.append(at)


class Cases:
    def __init__(self, path, seed):
        self.judge = J.Game(path)
        self.at = {k: 0xC00000 | v for k, v in locate(J.plain_rom(), self.judge.data, PLACES, self.judge.name).items()}
        with open(J.F5.vanilla_rom_path(), "rb") as f:
            plain = F5.Game(f.read())
        self.game = F5.Game(bytes(self.judge.data), plain.rl)
        self.monsters = {m.id: m for m in self.game.monsters()}
        self.scripts = {m.id: FA.script(self.game.data, m.ai_offset) for m in self.monsters.values()}
        self.rng = random.Random(seed)
        self.known = statuses()

    def battles(self, formations):
        """{formation: [(address, bytes)]}: the ROM's start of each battle."""
        party = [("party", J.NOTHING_WORN, 40, 40, 40, 40, 40)] * J.PARTY
        jobs = [Job(self.judge._code("start"), self.judge._save(f, party), KEEP, p=0x20, stop=(self.judge._code("started"),), steps=3000000,
                    random=[(k * 73 + 40) % 256 for k in range(256)]) for f in formations]
        got = self.judge._run(jobs)
        bad = [f for f, a in zip(formations, got) if a.error]
        if bad:
            raise RuntimeError(f"battles that don't start: {bad[:5]}: {got[formations.index(bad[0])].error}")
        return {f: {at: raw for (at, _n), raw in zip(KEEP, a.read)} for f, a in zip(formations, got)}

    # --- one battle ------------------------------------------------------------------------------------------------
    def fighter(self, base, k, monster, asked):
        """A fighter's changes: (its 128 bytes, what the dialect sees of it). asked: the HP a script asks about."""
        r = self.rng
        f = bytearray(base[0x2000][J.FIGHTER_SIZE * k:J.FIGHTER_SIZE * (k + 1)])
        most = r.choice((struct.unpack_from("<H", f, 8)[0] or 100, 1000, 30000)) if monster else 5000
        hp = r.choice([most, most, most // 2, most // 2 + 1, max(1, most // 8), 1] + [max(1, min(most, a + d)) for a in asked for d in (-1, 0)])
        have = [[0, 0, 0, 0], []]
        for b in range(4):                      # nothing the monster starts with or its gear gives, but what is written here
            f[0x1A + b] = f[0x70 + b] = 0
        f[0x1E] = 0
        dead = r.random() < 0.2
        for byte, bit in self.known:
            if (byte, bit) in ((0, 7), (3, 5), (3, 7)) or r.random() > 0.06:
                continue
            have[0][byte] |= 1 << bit
        jump = r.random() < 0.08
        if dead:
            hp, have[0][0], jump = 0, have[0][0] | 0x80, False
        elif hp * 8 <= most:
            have[0][3] |= 2
        struct.pack_into("<HH", f, 6, hp, most)
        f[0x1A:0x1E] = bytes(have[0])
        f[0x1E] = 0x10 if jump else 0
        return f, {"hp": hp, "max": most, "status": have[0], "jump": jump, "alive": not dead and not have[0][0] & 0xC0}

    def case(self, m, formation, base, reaction):
        r = self.rng
        members, shown = self._f[formation]
        turns, reacts = self.scripts[m]
        sets = reacts if reaction else turns
        conds = [c for s in sets for c in FA.conditions(s[0])]
        asked = [c[2] | c[3] << 8 for c in conds if c[0] == 2]
        slot = r.choice([k for k in range(8) if members[k] == m and shown >> (7 - k) & 1])
        fighters, there, seen, visible = bytearray(base[0x2000]), [0] * 12, [], 0
        people = r.sample(range(5), 4)
        for k in range(12):
            if k >= 4 and not shown >> (11 - k) & 1:
                continue
            f, u = self.fighter(base, k, k >= 4, asked)
            if k == 4 + slot:                   # it can act: awake, whole, standing (unless it reacts to its fall)
                falls = reaction and r.random() < 0.4
                u["status"] = [0x80 if falls else 0, r.choice((0, 0, 0, 0, 0, 0, 0, 0, 0x08, 0x10)) if not reaction else 0,
                               u["status"][2] & 0x3F, 0]
                u["hp"] = 0 if falls else u["hp"] or u["max"]
                u["jump"], u["alive"] = False, not falls
                if u["hp"] and u["hp"] * 8 <= u["max"]:
                    u["status"][3] |= 2
                struct.pack_into("<HH", f, 6, u["hp"], u["max"])
                f[0x1A:0x1F] = bytes(u["status"]) + b"\0"
            if k < 4:
                person, back = people[k], r.random() < 0.5
                f[0] = person | (ROW if back else 0) | (WOMAN if person in (1, 3, 4) else 0)
                u.update(person=person, back=back, slot=k)
                there[k] = int(u["alive"])
            else:
                u.update(slot=k - 4, monster=members[k - 4])
                f[0] = f[0] & 0x7F
                if u["alive"] or k == 4 + slot:         # (one that falls is still there while it reacts)
                    there[k], visible = 1, visible | 0x80 >> k - 4
            fighters[J.FIGHTER_SIZE * k:J.FIGHTER_SIZE * (k + 1)] = f
            seen.append(u)
        if r.random() < 0.3:                    # a battle in which it is alone comes up often enough
            for u in seen:
                if "monster" in u and u["slot"] != slot:
                    k = 4 + u["slot"]
                    u.update(hp=0, status=[0x80, 0, 0, 0], jump=False, alive=False)
                    there[k], visible = 0, visible & ~(0x80 >> u["slot"])
                    struct.pack_into("<H", fighters, J.FIGHTER_SIZE * k + 6, 0)
                    fighters[J.FIGHTER_SIZE * k + 0x1A:J.FIGHTER_SIZE * k + 0x1F] = b"\x80\0\0\0\0"
        variables = [0, 0, 0, 0]
        flags = [0] * 16
        for c in conds:
            if c[0] == 3 and c[2] < 4 and r.random() < 0.5:
                variables[c[2]] = c[3]
            if c[0] == 0x0D and c[2] < 16 and r.random() < 0.5:
                flags[c[2]] |= c[3]
        flags[3] = r.randrange(16) << 4 if r.random() < 0.5 else 0
        out = {"monster": m, "formation": formation, "self": slot, "units": seen, "vars": variables, "flags": flags, "reaction": reaction}
        me = J.FIGHTER_SIZE * (4 + slot)
        ram = {}
        if reaction:
            ask = [c for c in conds if c[0] in (6, 7, 8, 9, 0x11)]
            c = r.choice(ask) if ask and r.random() < 0.8 else (0, 0, 0, 0)
            hit = {"command": c[2] if c[0] in (6, 7) and c[2] != 7 else 0x2B if c[0] in (8, 0x11) or r.random() < 0.3 else 0x04,
                   "attack": c[2] if c[0] == 8 else r.choice((0x48, 0x56, 0x57)) if c[0] == 0x11 else 0xFF,
                   "item": c[2] if c[0] == 9 else 0xFF, "elements": c[3] if c[0] == 6 and r.random() < 0.8 else r.choice((0, 1, 0x40)),
                   "damaged": r.random() < 0.5}
            fighters[me + HIT:me + HIT + 7] = bytes([hit["command"], hit["attack"], hit["item"], hit["elements"], 0, 0x08, int(hit["damaged"])])
            out["hit"] = hit
            ram.update({REACTING: [slot], REACTION_FLAGS: [0], REACTING_TYPE: [1], 0x47: [4 + slot], 0x32: struct.pack("<H", me)})
        else:
            k = r.randrange(len(turns))
            out["set"], out["at"] = k, r.choice(step_starts(turns[k][1]))
            ram.update({0x47: [4 + slot], 0x32: struct.pack("<H", me), ACTIVE_SET + slot: [k],
                        OFFSET + 2 * slot: struct.pack("<H", SET_BYTES * k + out["at"])})
        ram.update({0x2000: bytes(fighters), J.HERE: there, VISIBLE: [visible], VARS: variables, FLAGS: flags, FORCED: [0] * 16})
        return out, ram

    def make(self, wanted, each):
        """[case with the ROM's answers]"""
        self._f = fights(self.game)
        homes = {}
        for f, (members, shown) in self._f.items():
            for k, m in enumerate(members):
                if m >= 0 and shown >> (7 - k) & 1:
                    homes.setdefault(m, []).append(f)
        plan = []
        for m in wanted:
            if m not in homes:
                continue
            turns, reacts = self.scripts[m]
            plan += [(m, self.rng.choice(homes[m]), False) for _ in range(each)]
            if reacts:
                plan += [(m, self.rng.choice(homes[m]), True) for _ in range(each * 2)]
        base = self.battles(sorted({f for _m, f, _r in plan}))
        parts, where = [], {}
        for f, regions in base.items():
            where[f] = len(parts)
            parts.append(regions)
        self.judge._load([J.Unit()])
        cases, jobs = [], []
        reads = [(ACTIVE_SET, 8), (OFFSET, 16), (VARS, 4), (FLAGS, 16), (MAGIC, 128), (MAGIC_AT, 256), (CHECKED_SET, 1), (MET, 1)]
        for m, f, reaction in plan:
            c, ram = self.case(m, f, base[f], reaction)
            cases.append(c)
            for _ in range(1 if reaction else RUNS):
                jobs.append(Job(self.at["ai reaction" if reaction else "ai turn"], ram, reads, p=0x20, parts=(where[f],), steps=200000,
                                random=[self.rng.randrange(256) for _ in range(131)]))
        got = iter(self.judge._run(jobs, parts=parts))
        for c in cases:
            s = c["self"]
            runs = []
            for _ in range(1 if c["reaction"] else RUNS):
                a = next(got)
                if a.error:
                    runs.append({"error": a.error})
                    continue
                active, offset, variables, flags, magic, at, checked, met = a.read
                if c["reaction"]:
                    runs.append({"set": checked[0] if met[0] else -1})
                    continue
                k = active[s]
                acts = []
                for n in range(16):
                    x = magic[16 * s + n]
                    if x == 0xFF:
                        break
                    acts.append([x, at[32 * s + 2 * n], at[32 * s + 2 * n + 1]])
                runs.append({"set": k, "next": struct.unpack_from("<H", offset, 2 * s)[0] - SET_BYTES * k, "vars": list(variables),
                             "flags": list(flags), "acts": acts})
            c["rom"] = runs
        return cases


def ask(cases, scripts, controls, aims, path=None, held=()):
    """What the dialect says of the cases: the lines of the test program's answer. held: monsters the PR keeps at their
    last point (ff5_ai.HELD)."""
    elements = {str(1 << b): 1 << b for b in range(8)}
    dialect = {"script": 255, "nothing": 608, "fight": 1000 + 0x80, "charmed_fight": 1000 + 0x80,
               "monsters": {str(m + 1): m for m in scripts}, "run": [m + 1 for m in scripts],
               "scripts": {str(m): {"t": [[c.hex(), a.hex()] for c, a in t], "r": [[c.hex(), a.hex()] for c, a in r]} for m, (t, r) in scripts.items()},
               "control": controls, "attacks": {str(a): 1000 + a for a in range(256)}, "aim": aims,
               "special": {str(m): [1000 + 0x81] * 2 for m in scripts}, "own": {}, "stage": {}, "forms": {}, "adds": {}, "leaves": [], "held": [m + 1 for m in held],
               "lines": {}, "formations": {str(k): v for k, v in cases[1].items()}, "status": FA.STATUS, "elements": elements,
               "people": {str(p + 1): p for p in range(5)}, "hits": {str(a): a for a in range(256)}, "items": {str(i): i for i in range(256)}, "commands": {}}
    fd, name = tempfile.mkstemp(suffix=".json") if path is None else (None, path)
    if fd is not None:
        os.close(fd)
    try:
        with open(name, "w", encoding="utf-8") as f:
            json.dump({"dialect": dialect, "cases": cases[0]}, f)
        r = subprocess.run(["dotnet", "run", "-c", "Release", "--project", TESTS, "--", "snesai", name], capture_output=True, text=True, encoding="utf-8")
        return r.returncode, (r.stdout + r.stderr).strip()
    finally:
        if path is None:
            os.unlink(name)


def run(path=None, each=4, seed=1, monsters=None, keep=None, held=False):
    """(0 when the dialect does as the ROM, its report). held: only the battles in which a monster reacts to its fall, and
    the dialect sees it at its last point, where the PR keeps some"""
    c = Cases(path or F5.vanilla_rom_path(), seed)
    wanted = monsters or sorted(m for m, (t, r) in c.scripts.items() if m not in FA.KEPT and not FA.overrun(t + r))
    cases = c.make(wanted, each)
    if held:
        cases = [x for x in cases if x["reaction"] and x["rom"][0].get("set", -1) >= 0 and _stand(x)]
        if not cases:
            return 1, "no battle in which one reacts to its fall"
    controls = {str(m): list(x.control) for m, x in c.monsters.items()}
    aims = {str(s.id): s.props[F5.MAGIC_INFO[0]] for s in c.game.spells()}
    return ask((cases, c._f), {m: c.scripts[m] for m in c.scripts}, controls, aims, keep, wanted if held else ())


def _stand(case):
    """The monster that reacts to its fall in this battle, put at its last point; False when it hasn't fallen"""
    me = next(u for u in case["units"] if "monster" in u and u["slot"] == case["self"])
    if me["alive"]:
        return False
    me.update(hp=1, alive=True, status=[0, *me["status"][1:]])
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom", nargs="?")
    ap.add_argument("--each", type=int, default=4, help="battles a monster (twice as many reactions)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--monster", type=int, nargs="+")
    ap.add_argument("--keep", help="write the battles here")
    a = ap.parse_args(argv)
    code, text = run(a.rom, a.each, a.seed, a.monster, a.keep)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
