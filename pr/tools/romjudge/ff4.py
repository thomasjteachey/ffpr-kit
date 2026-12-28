"""FF IV for the ROM judge: a battle in the ROM's own memory, one act in it, what it did.

    game = Game(rom_path)                      # vanilla (US 1.1) or any hack that kept the battle's entry points
    game.acts([Act(0x1D, by=Unit(actor=3, wisdom=40), on=Unit(mdef=(2, 30, 10)), targets=3)])
      -> [Outcome(numbers=(220, 330), hits=(107, 11), evades=(30, 2), ...)]

The battle is made by the ROM: its own start (03/808A) loads five characters from the save data and a formation's
monsters, so whatever a hack keeps in battle memory is there; then the fighters get the asked numbers. The act is the
ROM's own (03/AD67) with the command and the attack written where the menu or a monster's script puts them.

The dice: the game asks for "a number from X to A" (03/8379: a spell's extra damage, which one is hit) and for "one of
99" (03/858B: does this hit land, does this chance come up). The first is answered low, in the middle and high, the
second with 0, so every hit lands and every one that can be evaded is (or none of either: `lucky=False`). How many
hits there were and what each one's chance was is read where the ROM counts them (03/C997), first the attacker's (`hits`)
and then the target's evasion (`evades`).

The places are vanilla's (PLACES); a ROM whose code isn't vanilla's there is refused, not judged wrongly. A hack changes
what the code around them does, and that runs as it is.
"""
import os
import struct
from collections import namedtuple
from dataclasses import dataclass

import ff4snes as S

from .run import Job, Rom

PLACES = {                                   # {what: where vanilla has it (bank 03)}
    "start": 0x03808A, "started": 0x0385D9,  # the battle's start; its loop: everything is loaded
    "act": 0x03AD67,                         # a fighter's act ($D2: who)
    "hits": 0x03C997,                        # how many of $38FB hits land at $38FA of 99: the attacker's, then the target's
    "damage": 0x03CA7E,                      # the numbers go to the HP: $34D4, a word for each fighter
    "roll": 0x038379, "percent": 0x03858B,   # a number from X to A; one of 0..98
    "pictures": 0x038085, "song": 0x038229,  # JSL to what waits for the screen, and for the sound chip
}
WINDOW = 24                                  # how much code a place is known by
WAITS = (0x028006, 0x048004)                 # more of the pictures' and the sound's entries, which others call (JSL)
ODDS, NEVER = 99, 0xFF                       # a chance is one of so many; the number no chance comes up at
DICE = (0, 128, 255)                         # a roll's lowest, middle and highest
AGAIN = 200                                  # how often the die is dealt after the numbers of `first`

PARTY, MONSTERS = 5, 8                       # the fighters: five characters, then the monsters
FIGHTERS, FIGHTER = 0x2000, 0x80             # each one's numbers in battle
ABSENT = 0x3540                              # a byte each: nobody there
SHOWN, LANDED = 0x34D4, 0x3551                # the numbers; how many hits landed
SCRIPTS, SCRIPT = 0x3659, 0x3C
SAVED, SAVED_SIZE = 0x1000, 0x40             # a character in the save data
BATTLE = 0x1800
FIGHT, ITEM, MAGIC = 0x00, 0x01, 0x02        # commands ($2051); a monster's are C0 higher
HEALS, MARKED, AMOUNT = 0x8000, 0x4000, 0x3FFF      # of a number: it heals; a miss, or MP
KILLED, UNDEAD, BOSS = 0x80, 0x80, 0x80                    # of $2003, $2040 and $2070
TOAD, FOCUSED = 5, 19                        # of the states
FIRST_WISDOM = 0x19                          # attacks below it count the caster's will, the others wisdom


@dataclass(frozen=True)
class Unit:
    level: int = 50
    strength: int = 40
    agility: int = 40
    vitality: int = 40
    wisdom: int = 40
    will: int = 40
    hp: int = 3000
    max_hp: int = 9000
    mp: int = 900
    max_mp: int = 990
    attack: tuple = (1, 99, 0)       # times, rate, base
    defense: tuple = (0, 0, 0)
    mdef: tuple = (0, 0, 0)
    weak: int = 0                    # element bits (1 fire .. 20 air; 80: very weak, immune; 40: absorbs)
    strong: int = 0
    immune: int = 0
    kinds: int = 0                   # creature bits (80 undead)
    boss: bool = False
    states: tuple = ()               # status bits: 0..31 of $2003-$2006
    back: bool = False
    first: bool = False              # stands first on its side, which counts a quarter more hits
    actor: int = None                # a character (its slot in the party); None: a monster
    more: tuple = ()                 # ((place in its $80 bytes, value)..): anything else

    blind = property(lambda u: 1 in u.states)
    undead = property(lambda u: bool(u.kinds & UNDEAD))
    small = property(lambda u: bool({TOAD, FOCUSED} & set(u.states)))       # evades no magic


@dataclass(frozen=True)
class Act:
    attack: int
    by: Unit
    on: Unit
    targets: int = 1                 # how many it is aimed at, all like `on`
    command: int = MAGIC
    itself: bool = False             # aimed at who does it
    ram: tuple = ()                  # ((address, bytes)..): more memory, over everything
    first: tuple = ()                # what the first questions for "a number from X to A" get before the die: which attack a call brings


Change = namedtuple("Change", "hp mp gained lost")       # what an act did to someone past the numbers; statuses as 32 bits


@dataclass
class Outcome:
    numbers: tuple = ()              # for each die: what the first target lost (below zero: healed; None: no number)
    own: tuple = ()                  # the same for who did it
    mp: bool = False                 # they are MP
    hits: tuple = None               # (chance of 99, count) of the attacker's hits, None when nothing was rolled
    base: int = 0                    # how many are left to evade: an item's and a cast's number is set, whatever the roll was
    evades: tuple = None             # and of the target's
    struck: int = 0                  # how many of those aimed at got a number
    gains: tuple = ()                # for each die: the statuses the first target got
    target: Change = None            # on the middle die
    caster: Change = None
    error: str = None


def locate(data, name="the ROM"):
    """PLACES, once a ROM's code there is vanilla's (a hack's jump inside the first bytes too)."""
    with open(S.vanilla_rom_path(), "rb") as f:
        plain = f.read()
    plain = plain[0x200:] if len(plain) % 0x8000 == 0x200 else plain
    for what, at in PLACES.items():
        f = at >> 16
        f = f * 0x8000 + (at & 0x7FFF)
        want, have = plain[f:f + WINDOW], data[f:f + WINDOW]
        if sum(a == b for a, b in zip(want, have)) < WINDOW * 3 // 4:
            raise ValueError(f"{name}: no code like vanilla's at {at >> 16:02X}/{at & 0xFFFF:04X} ({what}): this hack rewrote a place "
                             "the judge starts from")
    return dict(PLACES)


class Game:
    def __init__(self, path, battle=0):
        self.path, self.battle = path, battle
        with open(path, "rb") as f:
            self.data = f.read()
        if len(self.data) % 0x8000 == 0x200:
            self.data = self.data[0x200:]
        self.at = locate(self.data, os.path.basename(path))
        waits = {self._called(self.at[w]) for w in ("pictures", "song")} | set(WAITS)
        self.rom, self.rolled = (
            Rom(path, "lorom", stubs={**dict.fromkeys(waits, "rtsl"), self.at["roll"]: "span", self.at["percent"]: percent})
            for percent in ("say", "rng"))
        self._base = None

    def _called(self, at):
        """The routine the first JSL from `at` on calls."""
        f = (at >> 16) * 0x8000 + (at & 0x7FFF)
        i = self.data.index(0x22, f, f + 8)
        return int.from_bytes(self.data[i + 1:i + 4], "little") & 0x7FFFFF

    def base(self):
        """The memory of a battle just begun: five characters with nothing worn, the formation's first monster eight times."""
        if self._base is None:
            party = b"".join(self._saved(i) for i in range(PARTY))
            ram = {SAVED: party, BATTLE: struct.pack("<HB", self.battle, 0), 0x16A8: b"\0", 0x16AC: b"\3"}
            a = self.rom.run([Job(self.at["start"], ram, [(0, 0x20000)], p=0x20, stop=(self.at["started"],), steps=4000000)])[0]
            if a.error:
                raise RuntimeError(f"{os.path.basename(self.path)}: its battle doesn't start: {a.error}")
            m = bytearray(a.read[0])
            one = m[FIGHTERS + PARTY * FIGHTER:FIGHTERS + (PARTY + 1) * FIGHTER]
            for i in range(PARTY, PARTY + MONSTERS):
                m[FIGHTERS + i * FIGHTER:FIGHTERS + (i + 1) * FIGHTER] = one
            m[ABSENT:ABSENT + PARTY + MONSTERS] = bytes(PARTY + MONSTERS)
            self._base = bytes(m)
        return self._base

    @staticmethod
    def _saved(slot):
        c = bytearray(SAVED_SIZE)
        c[0], c[1], c[2] = slot + 1 | 0x40, slot, 50
        struct.pack_into("<HHHH", c, 7, 3000, 9000, 900, 990)
        c[0x0F:0x19] = bytes([40] * 10)
        c[0x3B] = 0x10
        return bytes(c)

    def _fighter(self, slot, u):
        """The bytes of one fighter: what the battle's start left, with u's numbers."""
        at = FIGHTERS + slot * FIGHTER
        b = bytearray(self.base()[at:at + FIGHTER])
        b[1] = b[1] & 0x7F | (0x80 if u.back else 0)
        b[2] = u.level
        b[3:7] = sum(1 << s for s in u.states).to_bytes(4, "little")
        struct.pack_into("<HHHH", b, 7, u.hp, u.max_hp, u.mp, u.max_mp)
        b[0x14:0x19] = bytes([u.strength, u.agility, u.vitality, u.wisdom, u.will])
        b[0x19:0x1E] = bytes([0, 0, *u.attack])
        b[0x20:0x2F] = bytes([u.weak, u.weak if u.weak & 0x80 else 0, *u.mdef, u.strong, u.immune, 0, *u.defense, 0, 0, 0, 0])
        b[0x40] = u.kinds
        b[0x70] = b[0x70] & 0x7F | (BOSS if u.boss else 0)
        for k, v in u.more:
            b[k] = v
        return b

    def _job(self, a, die):
        ours, theirs = a.by.actor is not None, a.on.actor is not None
        by = (0 if a.by.first else a.by.actor or 1) if ours else PARTY + (0 if a.by.first else 1)
        if a.itself:
            on = [by]
        else:
            side = range(PARTY) if theirs else range(PARTY, PARTY + MONSTERS)
            on = [i for i in side if i != by][:a.targets]
        units = {i: (a.on, i) for i in on} | {by: (a.by, by)}
        ram = {FIGHTERS + i * FIGHTER: self._fighter(i, u) for u, i in units.values()}
        b = ram[FIGHTERS + by * FIGHTER]
        mask = lambda first: sum(0x80 >> i - first for i in on if first <= i < first + 8)      # noqa: E731
        b[0x50:0x55] = bytes([0, a.command if ours else 0xC0 + a.command, a.attack, 0 if on[0] < PARTY else mask(PARTY), mask(0) if on[0] < PARTY else 0])
        ram[0xD2] = [by]
        if not ours:                          # a monster's act is the script its AI wrote: the command, the attack, the end
            ram[SCRIPTS + SCRIPT * (by - PARTY)] = [0xC0 + a.command, a.attack, 0xFF]
        ram.update({at: bytes(v) for at, v in a.ram})
        return Job(self.at["act"], ram, [(FIGHTERS, FIGHTER * (PARTY + MONSTERS))], random=[*a.first, *[die] * (AGAIN if a.first else 1)], p=0x20, steps=400000), by, on

    def acts(self, acts, dice=DICE, lucky=True):
        """Each act's Outcome. lucky: every chance comes up, those of the target's evasion too; else none does."""
        acts = list(acts)
        jobs = [(i, die, *self._job(a, die)) for i, a in enumerate(acts) for die in dice]
        for _, _, job, *_ in jobs:
            job.say = 0 if lucky else NEVER
        return self._outcomes(self.rom, acts, jobs, dice[len(dice) // 2])

    def rolls(self, acts, dealt):
        """Each act's Outcome with numbers of its own (0-98) dealt one after another: a chance comes up under its rate, and a number
        from X to A is as far along as n of 255."""
        acts, jobs = list(acts), []
        for i, (a, numbers) in enumerate(zip(acts, dealt)):
            job, by, on = self._job(a, 0)
            job.random = numbers
            jobs.append((i, None, job, by, on))
        return self._outcomes(self.rolled, acts, jobs, None)

    def _outcomes(self, rom, acts, jobs, middle):
        rom.ram = {0: self.base()}
        answers = rom.run([j for *_, j, _, _ in jobs], capture={
            self.at["hits"]: [(0x38FA, 2), (LANDED, 1)], self.at["damage"]: [(SHOWN, 2 * (PARTY + MONSTERS))]})
        rom.ram = {}
        out = [Outcome() for _ in acts]
        for (i, die, job, by, on), r in zip(jobs, answers):
            self._read(out[i], job, by, on, r, die == middle)
        return out

    @staticmethod
    def _read(out, job, by, on, r, middle):
        out.error = out.error or r.error
        rolls = [c for c in r.captured if len(c) == 2]
        shown = [struct.unpack(f"<{PARTY + MONSTERS}H", c[0]) for c in r.captured if len(c) == 1]
        words = shown[0] if shown else (0,) * (PARTY + MONSTERS)
        after = r.read[0]

        def change(slot):
            start, end = bytes(job.ram[FIGHTERS + slot * FIGHTER]), after[slot * FIGHTER:(slot + 1) * FIGHTER]
            hp, _, mp = struct.unpack_from("<HHH", start, 7)
            hp2, _, mp2 = struct.unpack_from("<HHH", end, 7)
            was, now = (int.from_bytes(b[3:7], "little") for b in (start, end))
            return Change(hp2 - hp, mp2 - mp, now & ~was, was & ~now)
        target, caster = change(on[0]), change(by)

        def number(word):
            return None if not word or word == MARKED else (word & AMOUNT) * (-1 if word & HEALS else 1)
        got = number(words[on[0]])
        if got is None and target.hp and not target.gained & KILLED:
            got = -target.hp                      # some routines write the HP themselves and show no number
        out.numbers += (got,)
        out.own += (number(words[by]) if by not in on else None,)
        out.gains += (target.gained,)
        if not middle:
            return
        out.mp = bool(words[on[0]] & MARKED and words[on[0]] & AMOUNT)
        if rolls:
            out.hits = tuple(rolls[0][0])
        if len(rolls) > 1:
            out.evades, out.base = tuple(rolls[1][0]), rolls[1][1][0]
        out.struck = sum(number(words[i]) is not None for i in on)
        out.target, out.caster = target, caster
