"""The SNES's own record of a seed's events: the original game, in the windowless emulator, running one event.

The ROM is the mod's own (a randomizer's: its base with the seed written in; the audit's caller makes the image). For
one event a scratch copy gets another new-game event, in free space:

    the mod's own new-game event      (the seed's start: jobs, bits, the party)
    load the map, at a cell           (E0)
    set the marker bit, wait          the start state is read here
    call the event                    (CD)
    clear the marker bit, wait        the end

The emulator (the kit's snes_harness.Snes) plays it from power-on: Start and A through the title and the name screen,
A through every line, a fight won by leaving the monsters no HP. Every frame the work RAM is read, and what changed
between the marker's set and its clear is the record:

    bit +N / bit -N     an event or NPC flag ($0A14 on; the VM's bit numbers)
    item I +N           the party's items afterwards against before ($0640 ids, $0740 counts)
    job / spell / ability +N   a job opened ($0840), a spell known ($0950), an ability learned by anyone ($08F7)
    gil +N              the party's gil ($0947)
    map M X Y           the map and cell afterwards, when either changed ($0AD6, $0AD8)
    battle F            a fight started (the NMI's jump at $1F00 goes to bank C1), against formation F ($04F0)
    stuck               the event had not returned after the frame budget

Nothing here knows the port: tools/audit/compare.py sets this record beside the port's VM's.
"""
import hashlib
import json
import os
import tempfile

from .events import _kit

FLAGS, FLAG_BYTES = 0x0A14, 192          # event flags then NPC flags
GIL = 0x0947
MAP, CELL = 0x0AD6, 0x0AD8
DATA = (0x0500, 0x0A14)                  # the party's data
FORMATION = 0x04F0
NMI_BANK, BATTLE_BANK = 0x1F03, 0xC1       # the NMI's jump (JML at $1F00): bank C1 while a fight is on
MONSTER_HP = [0x2000 + 0x80 * s + 6 for s in range(4, 12)]
BOOT_FRAMES = 1300
BUDGET = 60 * 90                         # frames an event may take


class Rom:
    """A port's SNES ROM image (the mod's, with the seed written in: the caller's) and what a job's scratch copy
    needs of it."""

    def __init__(self, seed, image):
        EV = _kit()
        self.EV = EV
        self.seed = seed
        self.rom = bytearray(image)
        self.ptr = EV.hirom(EV.TABLES["eventScriptPtrs"]) + 3 * EV.NEW_GAME_EVENT
        self.intro = self._script(self._event_at(EV.NEW_GAME_EVENT))
        self.free = self._free(len(self.intro) + 64)
        self.marker = self._marker()

    def _event_at(self, e):
        table = self.EV.hirom(self.EV.TABLES["eventScriptPtrs"])
        return self.EV.hirom(int.from_bytes(self.rom[table + 3 * e:table + 3 * e + 3], "little"))

    def _script(self, at, depth=0):
        """The event's bytes at a ROM offset as one run: the events it calls written in, its end left off, and the
        name screen dropped (a menu the recorder would have to work; the party keeps its default name)."""
        out = bytearray()
        skip = {int(k, 16) for k, v in self.seed.dl["ops"].items() if v["name"] == "name_menu"}
        for pos, op, n in self.EV.walk(self.rom, at, self.seed.dl):
            if not n or op == 0xFF:
                break
            if op == 0xCD and depth < 4:
                out += self._script(self._event_at(self.rom[pos + 1] | self.rom[pos + 2] << 8), depth + 1)
            elif op not in skip:
                out += self.rom[pos:pos + n]
        return bytes(out)

    def _free(self, need):
        """A run of fill bytes long enough, from the ROM's end backwards -> its offset."""
        rom = self.rom
        for fill in (0xFF, 0x00):
            i = len(rom)
            while i > 0x300000:
                j = i
                while j > 0 and rom[j - 1] == fill and i - j < need + 32:
                    j -= 1
                if i - j >= need + 32:
                    return j + 16
                i = j - 1
        raise RuntimeError("no free space in the ROM for the scratch event")

    def _marker(self):
        """An event flag (256-511) no event of the seed and no trigger's condition names."""
        from .events import Events
        used = Events(self.seed).all_bits()
        for b in range(511, 255, -1):
            if b not in used:
                return b
        raise RuntimeError("no free event flag for the marker")

    def scratch(self, event, m, x, y):
        """The ROM for one job: the new-game event replaced as the module's text says."""
        hi = self.marker - 256
        script = (self.intro + bytes((0xE0, m & 0xFF, m >> 8, (x & 0x3F) | 0x80, y & 0x3F, 0))
                  + bytes((0xA4, hi, 0x71, 0xCD, event & 0xFF, event >> 8, 0xA5, hi, 0x71, 0xFF)))
        assert len(script) <= len(self.intro) + 64
        rom = bytearray(self.rom)
        rom[self.free:self.free + len(script)] = script
        addr = 0xC00000 + self.free
        rom[self.ptr:self.ptr + 3] = addr.to_bytes(3, "little")
        return rom


def _bits(game):
    return bytes(game.rd(FLAGS + i) for i in range(FLAG_BYTES))


def _has(bits, n):
    return bool(bits[n >> 3] & (1 << (n & 7)))


def record(rom, event, m, x, y, budget=BUDGET, noise=frozenset(), log=None):
    """One event's record on the SNES -> {"start_bits": hex, "trace": [...], "frames": n}."""
    _kit()
    from snes_harness import Snes
    with tempfile.NamedTemporaryFile(suffix=".sfc", delete=False) as f:
        f.write(rom.scratch(event, m, x, y))
        path = f.name
    game = Snes(path)
    trace, start_bits, frames = [], None, 0
    try:
        game.run(BOOT_FRAMES)
        marker = rom.marker
        # to the marker: Start and A through the title, the name screen and the new-game event's lines. Power-on RAM
        # can hold the marker bit already: it counts once it has been seen clear (the new game's own reset).
        clear = False
        for i in range(600):
            on = _has(_bits(game), marker)
            if clear and on:
                break
            clear = clear or not on
            game.press("start" if i % 2 == 0 else "a")
            game.run(2)
            game.release()
            game.run(18)
        else:
            return {"trace": ["no start"], "frames": 0, "start_bits": None}
        bits = _bits(game)
        start_bits = bits.hex()
        where = (game.rd16(MAP) & 0x3FF, game.rd(CELL), game.rd(CELL + 1))
        data = bytes(game.rd(a) for a in range(*DATA))
        probe = {a: game.rd(a) for a in (log or ())}
        fought = False
        while frames < budget:
            press = (frames // 6) % 2 == 0
            if press:
                game.press("a")
            game.run(1)
            game.release()
            frames += 1
            now = _bits(game)
            if now != bits:
                for n in range(FLAG_BYTES * 8):
                    if n != marker and _has(now, n) != _has(bits, n):
                        trace.append(f"bit {'+' if _has(now, n) else '-'}{n:03X}")
                bits = now
                if not _has(now, marker):
                    break
            for a in probe:
                v = game.rd(a)
                if v != probe[a]:
                    trace.append(f"probe f{frames} {a:04X} {probe[a]:02X}->{v:02X}")
                    probe[a] = v
            fighting = game.rd(NMI_BANK) == BATTLE_BANK
            if fighting and not fought:
                trace.append(f"battle {game.rd16(FORMATION)}")
            fought = fighting
            if fighting and frames % 20 == 0:        # a fight: the monsters have no HP left, the party attacks
                for a in MONSTER_HP:
                    if game.rd(a) | game.rd(a + 1):
                        game.wr(a, 0)
                        game.wr(a + 1, 0)
        else:
            trace.append("stuck")
        d2 = bytes(game.rd(a) for a in range(*DATA))
        trace += gains(data, d2)
        w2 = (game.rd16(MAP) & 0x3FF, game.rd(CELL), game.rd(CELL + 1))
        if w2 != where:
            trace.append(f"map {w2[0]} {w2[1]} {w2[2]}")
    finally:
        game.close()
        os.unlink(path)
    return {"start_bits": start_bits, "trace": trace, "frames": frames}


# the party's data ($0500-$0A13) a reward lands in; the rest (HP, EXP, the clock) a fight or a frame changes too
ITEM_IDS, ITEM_COUNTS, ITEMS = 0x0640, 0x0740, 256
JOBS = (0x0840, 3)
ABILITIES = (0x08F7, 0x14, 4)            # a character's learned abilities: 0x14 bytes each
SPELLS = (0x0950, 0x20)


def _set_bits(data, at, n):
    """The numbers of the bits set in n bytes from RAM address `at` (first bit = a byte's top bit)."""
    o = at - DATA[0]
    return {i * 8 + k for i in range(n) for k in range(8) if data[o + i] & (0x80 >> k)}


def _items(data):
    out = {}
    for i in range(ITEMS):
        item, n = data[ITEM_IDS - DATA[0] + i], data[ITEM_COUNTS - DATA[0] + i]
        if item and n:
            out[item] = out.get(item, 0) + n
    return out


def gains(before, after):
    """What the party has after that it hadn't before, as record lines."""
    out = []
    a, b = _items(before), _items(after)
    for item in sorted(set(a) | set(b)):
        if a.get(item, 0) != b.get(item, 0):
            out.append(f"item {item} {b.get(item, 0) - a.get(item, 0):+d}")
    for name, (at, n) in (("job", JOBS), ("spell", SPELLS)):
        for k in sorted(_set_bits(after, at, n) ^ _set_bits(before, at, n)):
            out.append(f"{name} {'+' if k in _set_bits(after, at, n) else '-'}{k}")
    at, size, count = ABILITIES
    was = set().union(*(_set_bits(before, at + size * c, size) for c in range(count)))
    now = set().union(*(_set_bits(after, at + size * c, size) for c in range(count)))
    out += [f"ability {'+' if k in now else '-'}{k}" for k in sorted(was ^ now)]
    g1 = int.from_bytes(before[GIL - DATA[0]:GIL - DATA[0] + 3], "little")
    g2 = int.from_bytes(after[GIL - DATA[0]:GIL - DATA[0] + 3], "little")
    if g1 != g2:
        out.append(f"gil {g2 - g1:+d}")
    return out


def event_key(seed, event, m):
    """What a record is kept under: the bytes of the event and of every event it calls, the map, the seed's base
    (the seed record's "base", when a mod has several), the reward each of its reward commands gives in this seed and
    the formations its fights are (the tables are the seed's, not the event's). So a seed costs the emulator only for events no seed before it
    had the same."""
    from .events import Events
    ev = Events(seed)
    slots = {s["n"]: (s["kind"], s["value"]) for s in seed.report.get("slots", [])}
    gives = sorted(str(slots.get(ev.arg(c, "slot"))) for e in ev.calls(event) for c in ev.cmds(e) if c.op == ev.reward_op)
    packs = seed.pkg.get("packs") or {}
    fights = [packs.get(str(b)) for b in ev.effects(event).battles]
    h = hashlib.sha256(json.dumps([seed.info.get("base"), m, gives] + ([fights] if fights else [])).encode())
    for e in sorted(ev.calls(event)):
        h.update(ev.bytes_of(e))
    return h.hexdigest()[:20]
