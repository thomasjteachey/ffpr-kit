"""FF V for the ROM judge: a battle in the ROM's own memory, one action in it, what it did.

    game = Game(rom_path)                      # the plain game or a hack of it
    game.attacks([Attack(spell=0x24, by=Unit(level=50, magic=15), on=Unit(mdef=5))])
      -> [Outcome]      .damage (low, high), .heal, .strikes, .hit; .runs: everything each die did

The fighters are made by the ROM: its start-up (C2/4CE0) loads the party from the save data, puts on what it wears and
reads the monsters' records, so a weapon's bonus or a monster's element is whatever the ROM's code makes of it. Then one
fighter takes a turn (C2/48BD) with the command and target written where the menu or a monster's script puts them. Every
attack hits: the two hit rolls (C2/7E12, C2/7E23) answer yes, and the chances they would have rolled are in the Outcome.
A roll "from X to A" is as far along as the run's die (0 the lowest, 255 the highest); a roll of a hundred (criticals, a
weapon's spell, a parry) is the attack's own `percent`: 99 for none of them, 0 for all.

The places are the plain game's (PLACES), found in each ROM by their code (run.locate), and what the code there names is read
from it: the tables, the pictures' and the sound's programs.
"""
import os
import struct
import tempfile
from collections import namedtuple
from dataclasses import dataclass

import ff5snes as F5

from .run import Job, Rom, locate, place

PLACES = {                                   # {what: the plain game's place in the ROM}
    "start": 0x024CE0, "started": 0x025872,  # a battle begins; its main loop: everything is loaded
    "turn": 0x0248BD,                        # a fighter's turn ($47: who)
    "blow": 0x0264B2,                        # before each strike: its fighters and its numbers are in place
    "struck": 0x02654D,                      # after each strike: the damage and healing about to be taken
    "random": 0x02007C, "percent": 0x0202A2,  # a number from X to A; one from 0 to 99
    "hit": 0x027E12, "hit physical": 0x027E23,   # the hit rolls: they only count misses
    "pictures": 0x020069, "sound": 0x020074,     # JSL to the battle's pictures (bank C1), to the sound program (bank C4)
    "attacks": 0x025CFA, "abilities": 0x025D18, "weapons": 0x029AA9, "items": 0x0205A5, "battles": 0x024D27,   # LDA table,X
    "monsters": 0x024D63,                    # LDA #bank; STA $14; LDY #address: the monsters' table
}
LDA_LONG, JUMPS, HOOK = 0xBF, (0x5C, 0x22), 0x60     # LDA table,X; JML and JSL; how far into a hack's own code its read is looked for
READS = {"pictures": 0x22, "sound": 0x22, "monsters": 0xA9,
         **dict.fromkeys(("attacks", "abilities", "weapons", "items", "battles"), LDA_LONG)}
DICE = (0, 255)                              # both ends of every roll
NEVER, ALWAYS = 99, 0                        # Attack.percent: a chance of n% happens when the roll is under n

SIZES = {"attacks": 8, "abilities": 8, "weapons": 12, "items": 8, "battles": 16, "monsters": 32}
ARMOR = 0x80                                 # the first armor id: weapons and armor are one table
MONSTERS, BOSSES = 384, 0x100
FISTS, NOTHING_WORN = 1, (1, 0, 0x80, 0x80, 0x80, 0x80)      # worn: right hand, left hand, head, body, accessory, shield
PARTY, SLOTS = 4, 8                          # fighters 0-3 are the party, 4-11 the monsters
FREELANCER, PLAIN, BOSS_BATTLE = 21, 0x01, 0x20

FIGHT, MAGIC, ITEM, THROW, GIL_TOSS, LANDING = 0x05, 0x2C, 0x02, 0x11, 0x13, 0x4F       # commands
WEAPON_BLOW, SPECIALTY = 0x80, 0x81          # a monster's Fight and its named blow, among the attacks

FIELD, FIELD_SIZE = 0x0500, 0x50             # the party's save data
ENCOUNTER, TERRAIN, GIL, SETTINGS, ESCAPES = 0x04F0, 0x04F2, 0x0947, 0x0970, 0x09B5
FIGHTER, FIGHTER_SIZE = 0x2000, 0x80         # a fighter in battle
GEAR, GEAR_SIZE = 0x4049, 84                 # what each of the party wears, 7 records of 12 bytes
HERE, IDS, SCRIPTS = 0x3EC2, 0x4020, 0x4367  # who is in the battle; the monsters' ids; what they were about to show (100 each)
QUEUE, QUEUE_AT = 0x41DE, 0x425E             # the attacks a monster's script chose (16), the targets of each (2 bytes)
FLED = 0x7C75                                # the battle's own count of escapes
STRUCK = [(0x0048, 1), (0x0056, 1), (0x7B69, 18)]                # the target; missed; the nine numbers
CHANCE = [(0x004E, 2)]                       # the chance to hit, the chance to evade
WORDS = ("base", "own loss", "damage", "own heal", "heal", "own mp heal", "mp heal", "own mp loss", "mp damage")
NO_NUMBER, MISSED = 0x8000, 0x4000

# a fighter's bytes: name -> offset
AT = {"level": 0x02, "hp": 0x06, "max_hp": 0x08, "mp": 0x0A, "max_mp": 0x0C, "status1": 0x1A, "status2": 0x1B, "status3": 0x1C,
      "status4": 0x1D, "passives1": 0x20, "passives2": 0x21, "raises": 0x22, "strength": 0x28, "agility": 0x29, "vitality": 0x2A,
      "magic": 0x2B, "evade": 0x2C, "defense": 0x2D, "mevade": 0x2E, "mdef": 0x2F, "absorb": 0x30, "block": 0x31, "immune": 0x32,
      "half": 0x33, "weak": 0x34, "attack": 0x44, "attack2": 0x45, "multiplier": 0x62, "kind": 0x65, "always1": 0x70,
      "always2": 0x71, "always3": 0x72, "always4": 0x73}
WIDE = {"hp", "max_hp", "mp", "max_mp"}
ACTION, COMMAND, AT_MONSTERS, AT_PARTY, CHOSEN = 0x56, 0x57, 0x58, 0x59, 0x5A
AN_ITEM, IN_HAND, A_SPELL, ANOTHER = 0x40, 0x10, 0x20, 0x80     # ACTION (IN_HAND: with AN_ITEM, the weapon of the right hand)
STATES = {"back": (0x00, 0x80), "undead": (0x65, 0x01), "berserk": (0x1B, 0x08), "shell": (0x1C, 0x20), "armor": (0x1C, 0x40),
          "mini": (0x1A, 0x10), "toad": (0x1A, 0x20), "poison": (0x1A, 0x04), "critical": (0x1D, 0x02), "defend": (0x1E, 0x80),
          "two hands": (0x21, 0x20), "brawl": (0x21, 0x40)}
# what a turn may leave changed in a fighter: named in Run.changes
WATCHED = {n: AT[n] for n in ("level", "status1", "status2", "status3", "status4", "raises", "strength", "agility", "vitality", "magic",
                              "evade", "defense", "mevade", "mdef", "absorb", "block", "immune", "half", "weak", "attack", "multiplier",
                              "kind", "always1", "always2", "always3", "always4")}

Strike = namedtuple("Strike", "target missed words")         # words: {name of WORDS: number} without the ones that aren't there
Run = namedtuple("Run", "strikes hit changes error")         # changes: {("by" | "on", what): (before, after)}


@dataclass(frozen=True)
class Unit:
    """A fighter. Of the party when `worn` is given (NOTHING_WORN: bare fists), else a monster: the ROM's own `monster`, or a
    plain one. A number left None is the ROM's: what the gear gives, the monster's record; 30, 40, 0 and 9000 where it has none."""
    level: int = None
    strength: int = None
    agility: int = None
    vitality: int = None
    magic: int = None
    defense: int = None
    mdef: int = None
    hp: int = None
    max_hp: int = None
    mp: int = None
    worn: tuple = None
    monster: int = None
    attack: int = None       # a monster's own Attack and its multiplier
    multiplier: int = None
    weak: int = None         # elements, the ROM's bits (1 fire, 2 ice, 4 lightning, 8 poison, 16 holy, 32 earth, 64 wind, 128 water)
    half: int = None
    immune: int = None
    absorb: int = None
    kind: int = None         # creature types, the ROM's bits (1 undead .. 128 human)
    states: tuple = ()       # names of STATES
    exact: tuple = ()        # (name of AT, number): what the fighter has in the end, over everything above


@dataclass(frozen=True)
class Attack:
    by: Unit
    on: Unit = None          # None: itself
    spell: int = None        # an attack of the ROM's (a spell, a monster's attack, a summon), an item's or a thrown weapon's id
                             # (ITEM with none: the weapon in the right hand, used)
    command: int = MAGIC
    targets: int = 1
    percent: int = NEVER
    gil: int = 0
    escapes: int = 0


@dataclass
class Outcome:
    runs: tuple = ()         # a Run for each die

    def span(self, word):
        """(low, high) over the dice of the first strike's `word`; None: none has it."""
        v = [r.strikes[0].words[word] for r in self.runs if r.strikes and word in r.strikes[0].words]
        return (min(v), max(v)) if v else None

    @property
    def damage(self):
        return self.span("damage")

    @property
    def heal(self):
        return self.span("heal")

    @property
    def strikes(self):
        return max((len(r.strikes) for r in self.runs), default=0)

    @property
    def hit(self):
        """(the chance to hit, the chance to evade) of the first roll, None without one."""
        return next((r.hit for r in self.runs if r.hit), None)

    @property
    def error(self):
        return next((r.error for r in self.runs if r.error), None)


def plain_rom(path=None):
    with open(path or F5.vanilla_rom_path(), "rb") as f:
        return _headless(f.read())


def _headless(data):
    return data[0x200:] if len(data) % 0x8000 == 0x200 else data


class Game:
    def __init__(self, rom, name=None, plain=None):
        """rom: a file, or its bytes (a scratch ROM). plain: the plain game's bytes, for the places' code."""
        if isinstance(rom, (bytes, bytearray)):
            self.data, self.name = bytearray(_headless(bytes(rom))), name or "the ROM"
        else:
            with open(rom, "rb") as f:
                self.data = bytearray(_headless(f.read()))
            self.name = name or os.path.basename(rom)
        self.at = locate(plain or plain_rom(), self.data, PLACES, self.name, whole=("pictures", "sound"))
        for what, code in READS.items():
            self.at[what] = self._followed(what, code)
        self.tables = {t: self._long(t) & 0x3FFFFF for t in ("attacks", "abilities", "weapons", "items", "battles")}
        m = self.at["monsters"]
        self.tables["monsters"] = (self.data[m + 1] << 16 | int.from_bytes(self.data[m + 5:m + 7], "little")) & 0x3FFFFF
        self._loaded, self._battle = {}, None

    def _followed(self, what, code):
        """Where the instruction a place names is: there, or, for a table, where a hack's jump there leads: the first such read."""
        at = self.at[what]
        if self.data[at] == code:
            return at
        if code == LDA_LONG and self.data[at] in JUMPS:
            to = int.from_bytes(self.data[at + 1:at + 4], "little") & 0x3FFFFF
            found = self.data.find(LDA_LONG, to, to + HOOK)
            if found >= 0:
                return found
        raise ValueError(f"{self.name}: {place(at)} ({what}) isn't the instruction the judge reads")

    def _long(self, what):
        return int.from_bytes(self.data[self.at[what] + 1:self.at[what] + 4], "little")

    def _code(self, what):
        return 0xC00000 | self.at[what]

    def record(self, table, i):
        """Row i of one of SIZES' tables, bytes."""
        at = self.tables[table] + SIZES[table] * i
        return bytes(self.data[at:at + SIZES[table]])

    def put(self, table, i, record):
        """Writes a row (a scratch ROM: the port's)."""
        at = self.tables[table] + SIZES[table] * i
        self.data[at:at + SIZES[table]] = record
        self._loaded, self._battle = {}, None

    def starts(self, units):
        """The bytes of each fighter as the ROM's start of a battle makes it."""
        units = list(units)
        self._load(units)
        return [self._fighter(u)[0] for u in units]

    # --- running ---------------------------------------------------------------------------------------------------
    def _run(self, jobs, data=None, hits=True, **how):
        """hits: every hit roll answers yes (else it is rolled, with the job's `say`)."""
        fd, path = tempfile.mkstemp(suffix=".sfc")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data or self.data)
            stubs = {self._long("pictures"): "rtsl", self._long("sound"): "rtsl", self._code("random"): "span", self._code("percent"): "say",
                     **({self._code("hit"): "rts", self._code("hit physical"): "rts"} if hits else {})}
            return Rom(path, "hirom", stubs=stubs, ram={0: self._battle} if self._battle else {}).run(jobs, **how)
        finally:
            os.unlink(path)

    def _load(self, units):
        """The party members and monsters the units need, as the ROM's battle start makes them: self._loaded."""
        wants = [w for w in dict.fromkeys(self._from(u) for u in units) if w not in self._loaded]
        if self._battle is None and not wants:
            wants = [self._from(Unit())]
        if not wants:
            return
        party, small, bosses = [w for w in wants if w[0] == "party"], [w for w in wants if w[0] == "monster" and w[1] < BOSSES], \
            [w for w in wants if w[0] == "monster" and w[1] >= BOSSES]
        by = lambda n, l: [l[i:i + n] for i in range(0, len(l), n)]      # noqa: E731,E741
        fights = by(SLOTS, small) + by(SLOTS, bosses)
        members = by(PARTY, party)
        n = max(len(fights), len(members))
        fights += [[]] * (n - len(fights))
        members += [[]] * (n - len(members))
        data, jobs = bytearray(self.data), []
        for i, (who, foes) in enumerate(zip(members, fights)):
            ids = [w[1] for w in foes] or [0]
            rec = bytearray(16)                                          # the i-th battle of a copy of the ROM
            rec[3], rec[15] = 0xFF << (SLOTS - len(ids)) & 0xFF, BOSS_BATTLE if ids[0] >= BOSSES else 0
            rec[4:12] = bytes([m & 0xFF for m in ids] + [0xFF] * (SLOTS - len(ids)))
            at = self.tables["battles"] + SIZES["battles"] * i
            data[at:at + 16] = rec
            jobs.append(Job(self._code("start"), self._save(i, who), [(0, 0x20000)], p=0x20, stop=(self._code("started"),), steps=3000000,
                            random=[(k * 73 + 40) % 256 for k in range(256)]))
        battle, self._battle = self._battle, None
        for who, foes, a in zip(members, fights, self._run(jobs, data)):
            if a.error:
                raise RuntimeError(f"{self.name}: its battle doesn't start: {a.error}")
            ram = a.read[0]
            for k, w in enumerate(who):
                self._loaded[w] = (ram[FIGHTER + FIGHTER_SIZE * k:FIGHTER + FIGHTER_SIZE * (k + 1)], ram[GEAR + GEAR_SIZE * k:GEAR + GEAR_SIZE * (k + 1)])
            for k, w in enumerate(foes):
                at = FIGHTER + FIGHTER_SIZE * (PARTY + k)
                self._loaded[w] = (ram[at:at + FIGHTER_SIZE], None)
            battle = battle or ram
        self._battle = battle

    @staticmethod
    def _from(u):
        """What the ROM has to load for a unit."""
        if u.worn is not None:
            return ("party", tuple(u.worn), *(30 if u.level is None else u.level,),
                    *(40 if v is None else v for v in (u.strength, u.agility, u.vitality, u.magic)))
        return "monster", u.monster if u.monster is not None else 0

    @staticmethod
    def _save(battle, who):
        """The save data a battle is loaded from: who (up to four of _from's) and freelancers with bare fists."""
        ram = {ENCOUNTER: struct.pack("<H", battle), TERRAIN: b"\0", SETTINGS: b"\0"}
        for i in range(PARTY):
            _, worn, level, *stats = who[i] if i < len(who) else ("party", NOTHING_WORN, 30, 40, 40, 40, 40)
            c = bytearray(FIELD_SIZE)
            c[0], c[1], c[2] = i, FREELANCER, level
            struct.pack_into("<HHHH", c, 6, 5000, 5000, 900, 900)
            right, left, head, body, accessory, shield = worn
            c[0x0E:0x15] = bytes([head, body, accessory, 0x80, shield, right, left])
            c[0x24:0x28] = bytes(stats)
            ram[FIELD + FIELD_SIZE * i] = bytes(c)
        return ram

    def _fighter(self, u):
        """(a unit's 128 bytes in battle, the records of what it wears)."""
        own, gear = self._loaded[self._from(u)]
        plain = u.worn is None and u.monster is None
        f = bytearray(FIGHTER_SIZE) if plain else bytearray(own)
        numbers = {n: getattr(u, n) for n in ("level", "magic", "defense", "mdef", "hp", "max_hp", "mp", "attack", "multiplier", "weak", "half",
                                              "immune", "absorb", "kind")}
        if plain:
            numbers.update({"strength": u.strength, "agility": u.agility, "vitality": u.vitality})
            for n, v in {"level": 30, "strength": 40, "agility": 40, "magic": 40, "hp": 9000, "max_hp": 9999, "mp": 900, "attack": 40,
                         "multiplier": 8}.items():
                numbers[n] = v if numbers[n] is None else numbers[n]
            f[AT["max_mp"]:AT["max_mp"] + 2] = struct.pack("<H", 9999)
            f[AT["vitality"]] = numbers["level"]                         # (a monster's is its level)
        if u.worn is not None:
            numbers["level"] = None
            numbers["magic"] = None                                      # (loaded with it: the gear's bonus is on it)
        for n, v in numbers.items():
            if v is not None:
                f[AT[n]:AT[n] + 2 if n in WIDE else AT[n] + 1] = struct.pack("<H", v) if n in WIDE else bytes([v])
        for s in u.states:
            at, bit = STATES[s]
            f[at] |= bit
        for n, v in u.exact:
            f[AT[n]:AT[n] + (2 if n in WIDE else 1)] = v.to_bytes(2 if n in WIDE else 1, "little")
        return bytes(f), gear

    def _side(self, u, monsters, parts):
        """The parts that make a whole side of units like u: fighters 0-3, or 4-11."""
        key = ("side", monsters, u)
        if key not in parts:
            f, gear = self._fighter(u)
            first, n = (PARTY, SLOTS) if monsters else (0, PARTY)
            ram = {FIGHTER + FIGHTER_SIZE * first: f * n}
            if monsters:
                ram[IDS] = struct.pack("<H", u.monster or 0) * SLOTS
            elif gear:
                ram[GEAR] = gear * n
            parts[key] = (len(parts), ram)
        return parts[key][0]

    def _one(self, u, at, parts):
        """The part that makes one fighter like u."""
        key = ("one", at, u)
        if key not in parts:
            f, gear = self._fighter(u)
            ram = {FIGHTER + FIGHTER_SIZE * at: f}
            if at >= PARTY:
                ram[IDS + 2 * (at - PARTY)] = struct.pack("<H", u.monster or 0)
            elif gear:
                ram[GEAR + GEAR_SIZE * at] = gear
            parts[key] = (len(parts), ram)
        return parts[key][0]

    def _job(self, a, die, parts):
        mine, on = a.by.worn is None, a.on or a.by
        theirs = on.worn is None
        by = PARTY if mine else 0
        laid = [self._side(on, theirs, parts), self._one(a.by, by, parts)]     # the target's whole side is like it: an attack may pick anyone
        if a.on is None:
            chosen = [by]
        else:
            first, n = (PARTY, SLOTS) if theirs else (0, PARTY)
            chosen = [i for i in range(first, first + n) if i != by][:a.targets]
        party = sum(0x80 >> i for i in chosen if i < PARTY)
        monsters = sum(0x80 >> i - PARTY for i in chosen if i >= PARTY)
        me = FIGHTER + FIGHTER_SIZE * by
        action = AN_ITEM if a.command in (ITEM, THROW) else A_SPELL if a.command == MAGIC else ANOTHER
        if a.command == ITEM and a.spell is None:
            action |= IN_HAND
        ram = {0x47: [by], HERE: [1] * (PARTY + SLOTS), me + ACTION: [action, a.command, monsters, party, a.spell or 0],
               GIL: struct.pack("<I", a.gil)[:3], ESCAPES: struct.pack("<H", a.escapes), FLED: struct.pack("<H", a.escapes)}
        if mine:
            ram.update({me + COMMAND: [MAGIC, monsters, party, 0], QUEUE: [a.spell if a.command == MAGIC else WEAPON_BLOW] + [0xFF] * 15,
                        QUEUE_AT: [party, monsters] + [0] * 30, SCRIPTS: [0xFF] * 100})
        reads = [(me, FIGHTER_SIZE), (FIGHTER + FIGHTER_SIZE * chosen[0], FIGHTER_SIZE)]
        return Job(self._code("turn"), ram, reads, p=0x20, random=[die], say=a.percent, parts=tuple(laid)), on

    def attacks(self, attacks, dice=DICE):
        """Each attack's Outcome over the dice."""
        attacks = list(attacks)
        self._load([u for a in attacks for u in (a.by, a.on) if u is not None])
        parts, jobs, about = {}, [], []
        for i, a in enumerate(attacks):
            for die in dice:
                job, on = self._job(a, die, parts)
                jobs.append(job)
                about.append((i, self._fighter(a.by)[0], self._fighter(on)[0]))
        rolls = [self._code("hit"), self._code("hit physical")]
        # (one address, one kind of captured list: a strike has three pieces of memory, a hit roll one)
        got = self._run(jobs, capture={self._code("struck"): STRUCK, **dict.fromkeys(rolls, CHANCE)}, parts=[p for _, p in parts.values()])
        out = [[] for _ in attacks]
        for (i, by, on), r in zip(about, got):
            out[i].append(self._what(by, on, r))
        return [Outcome(tuple(runs)) for runs in out]

    @staticmethod
    def _what(by, on, r):
        """A Run: what the captured strikes and the two fighters afterwards say."""
        strikes = []
        for c in r.captured:
            if len(c) == len(STRUCK):
                v = struct.unpack("<9H", c[2])
                strikes.append(Strike(c[0][0], bool(c[1][0]), {n: w for n, w in zip(WORDS, v) if not w & NO_NUMBER and not w & MISSED}))
        hit = next((tuple(c[0]) for c in r.captured if len(c) == 1), None)
        changes = {}
        for who, before, after in (("by", by, r.read[0]), ("on", on, r.read[1])):
            if after:
                changes.update({(who, n): (before[at], after[at]) for n, at in WATCHED.items() if before[at] != after[at]})
                for n in ("hp", "mp"):
                    b, a = (int.from_bytes(x[AT[n]:AT[n] + 2], "little") for x in (before, after))
                    if a != b:
                        changes[who, n] = (b, a)
        return Run(tuple(strikes), hit, changes, r.error)
