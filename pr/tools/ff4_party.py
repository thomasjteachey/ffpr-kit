"""Who is with the party in an FF IV ROM, for ff4_events.package (its commands E7 and E8 as PrKit/Ff4/PartyMembers.cs's script calls).

and who fights alone (its command EC: a table of battles, each with one number).

A member is a number (the low five bits of their record's first byte), one person under several: Kain is 2 the first time, 15 when he
comes back. Three tables of the ROM say who and what a number is:
  NAMES     number -> the name's number (menu/main.asm); a mod can give a number to somebody else (Ultima: 10, 12 and 20 are
            Palom, Porom and Edge coming back, vanilla's Tellah, Tellah and Kain)
  JOINS     number -> the record they start with, or with 80 the place that keeps who left (field/event.asm, EventCmd_e7)
  LEAVES    number -> the place they are kept in, or 80: nowhere (EventCmd_e8)
The remaster has one record for each character for good, so a place needs none; who starts with a record again starts anew.
"""
from collections import namedtuple

NAMES, JOINS, LEAVES = 0x018457, 0x00E69A, 0x00E71D
NUMBERS = 21                    # 1-21; a mod's number past vanilla's reads on in the code behind the table
KEPT = 0x80
FIGHTERS, FIGHTS = 0x00E509, 0x00E516       # who, and in which battle (EventCmd_ec); the last two battles are one row
FIGHT_CODE = 0x00E3A6, "ad0018d916e5d008ad0118d917e5f02ac8c8c01a00"        # LDA $1800 / CMP battles,Y ...: the table's reader
WITHOUT, NEW = 3, (0x0D, 0x0C)              # this number doesn't fight in its battles, all the others do; the records of the last row
CECIL = 0                       # his name's number: two records, the remaster's two characters
RYDIA_GROWN = 0x11, 0x0B        # the number that comes back as the class of a grown-up (EventCmd_e7 writes it)

Member = namedtuple("Member", "number name character job record place mode")


class Members:
    """rom: ff4snes.Game; characters: {record: character_status id}; jobs: {class: PR job}; gear: {character_status id: its start gear,
    content ids by slot}.
    rules (what a mod's own code does with members): "keeps": {number: "geared" or "kept"}: who starts with a record but has a place of
    their own for level and numbers, or for everything; "bag": {number: event bit}: whose gear goes into the bag once the bit is
    on; "grown": the event bit without which Rydia's second number is a child still; "proof": {"bank/address": the code there};
    "turn": the operand of FD that makes Cecil the other of his two."""

    def __init__(self, rom, characters, jobs, gear, rules=None):
        self.rom, self.gear, self.rules = rom, gear, rules or {}
        for at, code in self.rules.get("proof", {}).items():
            code = bytes.fromhex(code)
            if self.read(int(at.replace("/", ""), 16), len(code)) != code:
                raise ValueError(f"party members: {at} is not the code this was read from")
        records = rom.characters()
        numbers = rom.actor_ids()
        names, joins, leaves = (self.read(at, NUMBERS) for at in (NAMES, JOINS, LEAVES))
        first = {}              # name -> the records that carry it, by number
        for slot, n in enumerate(numbers):
            first.setdefault(names[n - 1], {})[n] = slot
        self.members, kept = {}, {}
        for n in range(1, NUMBERS + 1):
            name, join, leave = names[n - 1], joins[n - 1], leaves[n - 1]
            if name not in first:
                continue
            slot = first[name].get(n, min(first[name].values()))
            fresh = not join & KEPT
            if fresh and numbers[join] != n:
                raise ValueError(f"party members: {n:02X} starts with record {join}, {numbers[join]:02X}'s")
            job = jobs[records[slot]["props"]["class"]]
            if n == RYDIA_GROWN[0]:
                grown = jobs[RYDIA_GROWN[1]]
                bit = self.rules.get("grown")
                job = grown if bit is None else f"{job}/{bit:02X}:{grown}"
            mode = self.rules.get("keeps", {}).get(n, "fresh") if fresh else "kept"
            self.members[n] = Member(n, name, characters[slot], job, join if fresh else None, None if fresh else join & 0x7F, mode)
            if not leave & KEPT:
                kept.setdefault(leave, set()).add(name)
        for m in self.members.values():
            if m.place is not None and m.name not in kept.get(m.place, ()):
                raise ValueError(f"party members: {m.number:02X} comes back from place {m.place}, where nobody of that name was left")
        self.forms = sorted({m.character for m in self.members.values() if m.name == CECIL})

    def read(self, at, size):
        o = (at >> 16 & 0x7F) * 0x8000 + (at & 0x7FFF)
        return bytes(self.rom.data[o:o + size])

    def characters(self):
        """{number: character_status id}."""
        return {n: m.character for n, m in self.members.items()}

    def walkers(self):
        """{number: the characters who can walk for the party as it, the likeliest first} (ff4_events.package's walkers)."""
        return {n: [m.character] + sorted({o.character for o in self.members.values() if o.name == m.name} - {m.character}) for n, m in self.members.items()}

    def dress(self, m):
        return "" if m.mode == "kept" else " " + ",".join(str(c) for c in self.gear[m.character])

    def join(self, number):
        """The script call of E7 `number`: its text, None for a number nobody has."""
        m = self.members.get(number)
        if m is None:
            return None
        if len(self.forms) > 1 and m.name == CECIL:         # (the dark knight is one more character of the remaster's: they change places)
            return f"KIT:form {m.character} fresh{self.dress(m)}"
        return f"KIT:join {m.character} {m.job} {m.mode}{self.dress(m)}"

    def leave(self, number):
        """Of E8 `number`: "" when the join that follows does it all."""
        m = self.members.get(number)
        if m is None:
            return None
        if len(self.forms) > 1 and m.name == CECIL:
            return ""
        bit = self.rules.get("bag", {}).get(number)
        return f"KIT:leave {m.character}" + ("" if bit is None else f" bag {bit:02X}")

    def fights(self):
        """{battle: the script call before it} for the fights with a party of their own."""
        at, code = FIGHT_CODE
        if self.read(at, len(code) // 2).hex() != code:
            raise ValueError("party members: the fights of one character are read elsewhere in this ROM")
        who, table = self.read(FIGHTERS, 13), self.read(FIGHTS, 26)
        out = {}
        for k in range(13):
            battle = table[2 * k] | table[2 * k + 1] << 8
            if k > 10:                  # two new characters: the first with bare hands
                pair = [next(m for m in self.members.values() if m.record == r) for r in NEW]
                gear = "", ",".join(map(str, self.gear[pair[1].character]))
                out[battle] = "KIT:fighters new " + " ".join(f"{m.character}:{m.job}:{g}" for m, g in zip(pair, gear))
            elif who[k] == WITHOUT:
                out[battle] = f"KIT:fighters without {self.members[WITHOUT].character}"
            else:
                out[battle] = f"KIT:fighters only {self.members[who[k]].character}"
        return out

    def turn(self):
        """Cecil into whichever he isn't, with his level; each keeps his own gear."""
        return "KIT:form {} {} kept".format(*self.forms)
