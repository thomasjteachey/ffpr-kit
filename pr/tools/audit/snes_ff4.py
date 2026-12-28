"""The SNES's own record of an FF IV mod's events: the original game, in the windowless emulator, running one event.

What snes_ff5.py is for FF V. The ROM is the mod's own. FF IV's events call no other event, and the code that runs one takes
its number, so a job's scratch ROM gives the new game another event 10 (NEW_GAME), written over events far from the job's:

    wait                              the flags, the party and the gil are put in the RAM here
    load the map, at a cell           (FE)
    wait                              the start state is read here
    the job's event, byte for byte    (its jumps are relative)

Played with the player's hands off as far as it goes: A through every line. What the player would do is written over the
code that asks (STUBS): a yes/no window and the item window give the job's answer at once and count that they asked; a
fight is over, won, as it starts; a shop and the naming window close at once. So a record never waits for a menu, and what
is left of the event is its own.

A record's lines: bit +N / bit -N (flags 0-255 the events', 256 on the people's), item N ±K, spell L+N (a list learns), gil ±N,
status SLOT B (the status byte a member ends with, when it changed), hp SLOT / mp SLOT (full or not), song N (the last it
started), battle F (formation F started), map M X Y, stuck. The state it leaves (left.KINDS) is read from the RAM kept
(WINDOWS). Nothing here knows the port: compare.py sets this beside the port's VM's run.
"""
import base64
import ctypes
import hashlib
import json
import os
import tempfile
import zlib

from .events import Events, Play, _kit      # noqa: F401  (Play: compare.py takes it from here)

GAME = "ff4"
CECILS = 1, 11                      # his two numbers: the dark knight, the paladin
NEW_GAME = 0x10
EVENT_BITS, NPC_BITS = 32, 64                       # bytes of the events' flags, then of the people's: numbers 0 and 256 on
MAP_TYPE, MAP, CELL = 0x1700, 0x1702, 0x1706        # 3: a room, else the world; the room's number with $1701's bit above
WORLDS = 507                                        # the package's numbers for the worlds: 507 the overworld, then the others
ITEMS = (0x1440, 48)
SPELLS = (0x1560, 13, 24)
GIL = 0x16A0
PARTY, SLOTS, SLOT = 0x1000, 5, 0x40                # a member's record: who (low 5 bits), +3 the statuses, +7 HP, +9 most, +B MP, +D most
VEHICLES = {1: 0x170F, 2: 0x1712, 3: 0x1718, 4: 0x171C, 5: 0x1720, 6: 0x1724, 7: 0x1728}    # shown, x, y, (world)
FLIES = (3, 4, 5, 6)                                # those that get to other worlds: their record has one byte more, which
RIDING = 0x1704
BRIGHT, TINT, HIDDEN, CONTROL = 0x0680, 0x0681, 0x06D3, 0x06D5         # (the field's direct page is $0600)
COMMAND, POINTER = 0x0A16, 0x09D3
PEOPLE, PEOPLE_AT, PERSON, SHOWN = 0x08FE, 0x08FF, 15, 12      # how many a room has; a person's record, and its byte "drawn"
WINDOWS = ((0x0680, 0x80), (0x08F0, 0xE0), (0x1000, 0x7F0))
TELLS_ITEMS = True                      # its events give items, gil and spells by commands of their own
# what the scratch ROM's stubs read and count, in RAM the game leaves alone
ANSWER, ASKED, ITEM, ITEM_ASKED, ENDED = 0x1FFF0, 0x1FFF1, 0x1FFF2, 0x1FFF3, 0x1FFF4
BOOT_FRAMES = 300                       # the title comes up
BUDGET = 60 * 60 * 20                   # frames an event may take
STILL, CINEMATIC = 60 * 90, 60 * 600    # frames one command may take, and an FD (the prologue, the ending's pictures)
SETTLE = 90
STEP = 17                               # frames a step takes, and one
VERSION, FINISHED = 2, 1
WAIT = 0xE9
SONGS = (0xFA, 0xEA)
STAFF = 0x2C                            # FD's operand: the credits (nothing comes back from it)


def _address(at):
    """A ROM offset as the SNES addresses it (LoROM)."""
    return at // 0x8000 << 16 | at % 0x8000 | 0x8000


def _word(b, a):
    return b[a] | b[a + 1] << 8


class Rom:
    """A port's SNES ROM image and what a job's scratch copy needs of it."""

    def __init__(self, seed, image):
        EV = _kit(GAME)
        self.rom = bytes(image)
        self.events = list(seed.events)
        self.code = seed.code
        self.marker = None                  # (compare.py: no flag is used as a marker here)
        reader = EV.Rom(self.rom, self.rom)
        self.pointers = EV.lorom(EV.TABLES["eventScript"][0])
        self.base_at = EV.lorom(_script_base(self.rom))
        self.table = _commands(EV, self.rom)
        self.lengths = {e: _length(EV, seed, e) for e in range(len(self.events))}
        # (a mod may have moved the flags: F2 and F4 set them)
        self.flags = tuple(_flags(self.rom, self.table[op]) for op in (0xF2, 0xF4))
        self.asks = {e: [(pos - self.events[e], seed.code[pos + 1]) for pos, op, n in EV.walk(seed.code, self.events[e], seed.dl)
                         if n and op == 0xF7] for e in range(len(self.events))}
        del reader

    def pieces(self):
        """What a worker process makes its Base of (it has no port)."""
        return self.pointers, self.base_at, self.table, self.events, self.lengths, self.flags, self.asks

    def base(self):
        return Base(self.rom, *self.pieces())


def _script_base(rom):
    """Where the event code reads the scripts from (LDA long,X beside CMP #$FF, after ExecEvent's start)."""
    at = rom.find(bytes.fromhex("a9018d150aaed309bf"), 0, 0x8000)
    if at < 0:
        raise RuntimeError("the ROM's event code isn't the game's own: the recorder can't read it")
    return int.from_bytes(rom[at + 9:at + 12], "little")


def _commands(EV, rom):
    """{command: its handler's place in the ROM} (all in bank 0)."""
    at = rom.find(EV.DISPATCH, 0, 0x8000) + len(EV.DISPATCH)
    table = _word(rom, at) & 0x7FFF
    return {0xD0 + k: _word(rom, table + 2 * k) & 0x7FFF for k in range(48)}


def _flags(rom, handler):
    """Where the flags are that a command sets (JSR next byte / JSR set: ... ORA $xxxx,X / STA $xxxx,X, or their long forms)."""
    at = _word(rom, handler + 4) & 0x7FFF
    for k in range(at, at + 40):
        for load, store, n in ((0x1D, 0x9D, 3), (0x1F, 0x9F, 4)):
            if rom[k] == load and rom[k + n] == store and rom[k + 1:k + n] == rom[k + n + 1:k + 2 * n]:
                return _word(rom, k + 1)
    raise RuntimeError("the ROM's flag commands aren't the game's own: the recorder can't tell where the flags are")


def _length(EV, seed, e):
    """How long event e is, to where the last of its ways ends (its own next events' start at most)."""
    start = seed.events[e]
    cmds = [(pos, n) for pos, _op, n in EV.walk(seed.code, start, seed.dl) if n]
    return max((pos + n for pos, n in cmds), default=start + 1) - start


class Base:
    """A ROM image and where its scratch event goes."""

    def __init__(self, rom, pointers, base_at, table, events, lengths, flags, asks):
        self.rom, self.pointers, self.base_at, self.table, self.events, self.lengths = rom, pointers, base_at, table, events, lengths
        self.flags, self.asks = flags, asks
        self.boot = None
        # one place for every job but those it would be written over, which get the other
        end = max(events) + max(lengths[e] for e in range(len(events)) if events[e] == max(events))
        big = max(lengths.values()) + 32
        self.places = (max(events[NEW_GAME] + lengths[NEW_GAME], 0x400), max(0x400, end - big - 0x100))

    def place(self, event):
        """Where the scratch script goes: not over the job's own bytes (they are copied before anything is written over)."""
        return self.places[0]

    def script(self, event, m, x, y):
        """[wait][the map][wait] and the event; (its bytes, the offset of the second wait, of the event)."""
        world = m >= WORLDS
        code = self.rom[self.base_at + self.events[event]:self.base_at + self.events[event] + self.lengths[event]] \
            if event is not None else b""
        load = bytes((0xFE, 0xFB + m - WORLDS if world else m & 0xFF, x if world else x & 0x3F | 0x80, y,
                      0 if world else (m >> 8) << 7))
        head = bytes((WAIT, 2)) + load + bytes((WAIT, 2))
        return head + code + b"\xFF", 2 + len(load), len(head)

    def scratch(self, event, m, x, y):
        rom = bytearray(self.rom)
        script, _wait, _own = self.script(event, m, x, y)
        at = self.place(event)
        rom[self.base_at + at:self.base_at + at + len(script)] = script
        # the end of an event, counted: at the FF, before the game goes back to the field
        end, stub = self.end_at(), self.base_at + at + len(script)
        back = bytes(rom[end:end + 5])
        rom[stub:stub + 13] = b"\xAF" + (0x7E0000 + ENDED).to_bytes(3, "little") + b"\x1A\x8F" + \
            (0x7E0000 + ENDED).to_bytes(3, "little") + b"\xAD\x03\x17\x64"
        rom[stub + 13:stub + 15] = b"\x3D\x6B"
        assert back == b"\xAD\x03\x17\x64\x3D"
        rom[end:end + 5] = b"\x22" + _address(stub).to_bytes(3, "little") + b"\xEA"
        rom[self.pointers + 2 * NEW_GAME:self.pointers + 2 * NEW_GAME + 2] = at.to_bytes(2, "little")
        for place, code in self.stubs():
            rom[place:place + len(code)] = code
        return rom

    def scene_fight(self, which):
        """The formation an FD command's code begins a fight with (LDA #n / STA $1800), or None."""
        fd = self.table[0xFD]
        table = _word(self.rom, self.rom.index(b"\xBD", fd) + 1) & 0x7FFF
        at = _word(self.rom, table + 2 * which) & 0x7FFF
        return self.rom[at + 1] if self.rom[at] == 0xA9 and self.rom[at + 2:at + 5] == b"\x8D\x00\x18" else None

    def end_at(self):
        """Where ExecEvent goes once the script's next byte is FF (LDA $1703 / STZ $3D)."""
        at = self.rom.find(bytes.fromhex("c9ffd01dad0317643d"), 0, 0x8000)
        if at < 0:
            raise RuntimeError("the ROM's event code isn't the game's own: the recorder can't see an event end")
        return at + 4

    def stubs(self):
        """[(place, code)]: what stands for the player and for what goes on outside the event."""
        r, t = self.rom, self.table
        long = lambda a: (0x7E0000 + a).to_bytes(3, "little")                    # noqa: E731
        count = lambda a: b"\xAF" + long(a) + b"\x1A\x8F" + long(a)              # noqa: E731  (LDA / INC / STA)
        ask, item, fight = r[t[0xF8]:t[0xF8] + 40], r[t[0xF7]:t[0xF7] + 40], r[t[0xEC]:t[0xEC] + 110]
        if ask[11] != 0x20 or item[3] != 0x20 or (at := fight.find(b"\xA5\xE4\xF0\x03\x20")) < 3 or fight[at - 3] != 0x20:
            raise RuntimeError("the ROM's yes/no, item or battle command isn't the game's own: the recorder can't stand in")
        out = [(_word(ask, 12) & 0x7FFF, b"\xAF" + long(ANSWER) + b"\x85\xDB" + count(ASKED) + b"\x60"),
               (_word(item, 4) & 0x7FFF, b"\xAF" + long(ITEM) + b"\x8D\xFB\x08" + count(ITEM_ASKED) + b"\x60"),
               (_word(fight, at - 2) & 0x7FFF, b"\x60")]
        for op in (0xD9, 0xED, 0xD4):                                            # the menus: their JSL left out
            code = r[t[op]:t[op] + 32]
            k = code.find(b"\x22")
            if k >= 0:
                out.append((t[op] + k, b"\xEA" * 4))
        return out


def _bits(base, ram):
    a, b = base.flags
    return bytes(ram[a:a + EVENT_BITS]) + bytes(ram[b:b + NPC_BITS])


def _set(base, game, n, on):
    a = base.flags[n >= 256] + (n if n < 256 else n - 256) // 8
    v = game.rd(a)
    game.wr(a, v | 1 << (n & 7) if on else v & ~(1 << (n & 7)) & 0xFF)


def _open(rom):
    _kit(GAME)
    from snes_harness import Snes
    with tempfile.NamedTemporaryFile(suffix=".sfc", delete=False) as f:
        f.write(rom)
        path = f.name
    try:
        return Snes(path)
    finally:
        os.unlink(path)


def _to_event(game, base, first=0, keep=None):
    """Start and A through the title until the new game's event runs its first wait -> whether it does. keep(step): called
    before each step while it hasn't started."""
    at = base.place(None)
    for i in range(first, 400):
        if game.rd(COMMAND) == WAIT and at < game.rd16(POINTER) <= at + 2:
            return True
        if keep:
            keep(i)
        for n in range(20):
            game.press("a" if i % 2 else "start") if n < 3 else game.release()
            game.run(1)
            if game.rd(COMMAND) == WAIT and at < game.rd16(POINTER) <= at + 2:
                game.release()
                return True
    return False


def boot(base):
    """Play the title once: base.boot holds the core's state from before the new game starts (every scratch ROM runs the
    same code up to there), for record()."""
    game = _open(base.scratch(0, 0, 0, 0))
    lib = game.lib
    lib.retro_serialize_size.restype = ctypes.c_size_t
    size = lib.retro_serialize_size()

    def keep(step):
        buf = ctypes.create_string_buffer(size)
        if not lib.retro_serialize(buf, ctypes.c_size_t(size)):
            raise RuntimeError("the core refused to save its state")
        kept.append((buf.raw, step))
    kept = []
    try:
        game.run(BOOT_FRAMES)
        base.boot = kept[-2] if _to_event(game, base, keep=keep) and len(kept) > 1 else None
    finally:
        game.close()


def windows(ram):
    return base64.b85encode(zlib.compress(b"".join(bytes(ram[a:a + n]) for a, n in WINDOWS), 9)).decode()


def window(text):
    """{address: byte} of a record's kept RAM."""
    raw, out, k = zlib.decompress(base64.b85decode(text)), {}, 0
    for a, n in WINDOWS:
        out.update(zip(range(a, a + n), raw[k:k + n]))
        k += n
    return out


def over(seed):
    """{place in the package's code}: the commands the game is over with (the credits)."""
    ev = Events(seed)
    return {c.pos for e in range(len(seed.events)) for c in ev.cmds(e) if c.op == 0xFD and c.args and c.args[0] == STAFF}


def where(ram):
    kind = ram[MAP_TYPE]
    return (WORLDS + kind if kind < 3 else ram[MAP] | (ram[MAP + -1] & 1) << 8, ram[CELL], ram[CELL + 1])


def record(rom, event, m, x, y, budget=BUDGET, answers=(), gil=None, draw=None, bits=(), log=None, shots=None):
    """One event's record on the SNES -> {"start_bits": hex, "trace": [...], "frames": n, "asked": [...], "ram": {"start", "end",
    "after"}}. bits: ((flag, 0 or 1), ...) the event starts with, over a new game's."""
    base = rom if isinstance(rom, Base) else rom.base()
    image = base.scratch(event, m, x, y)
    at = base.place(event)
    _script, second, own = base.script(event, m, x, y)
    code_at = base.base_at + at
    game = _open(image)
    trace, frames, ram, stopped, asked = [], 0, {}, None, []
    try:
        if base.boot:
            state, first = base.boot
            if not game.lib.retro_unserialize(ctypes.c_char_p(state), ctypes.c_size_t(len(state))):
                raise RuntimeError("the core refused the state kept before the new game's event")
            begun = _to_event(game, base, first)
        else:
            game.run(BOOT_FRAMES)
            begun = _to_event(game, base)
        if not begun:
            return {"trace": ["no start"], "frames": 0, "start_bits": None}
        for n, on in bits:
            _set(base, game, n, on)
        if gil is not None:
            for k in range(3):
                game.wr(GIL + k, gil >> 8 * k)
        for a in (ANSWER, ASKED, ITEM, ITEM_ASKED, ENDED):
            game.wr(a, 0)
        for _ in range(3000):               # the map loads
            if game.rd(COMMAND) == WAIT and game.rd16(POINTER) == at + second + 2:
                break
            game.run(1)
        else:
            return {"trace": ["no start"], "frames": 0, "start_bits": None}
        game.wr(BRIGHT, 0x0F)               # (as every event starts)
        game.wr(TINT, 0)
        game.wr(CONTROL, 1)                 # (off since the power came on: the first steps wouldn't be taken)
        now = _bits(base, game.ram)
        start_bits, was, last = now.hex(), now, None
        ram["start"] = windows(game.ram)
        here = where(game.ram)
        before = bytes(game.ram[0x1000:0x1800])
        still, fought = 0, None
        counts = [game.rd(ASKED), game.rd(ITEM_ASKED)]
        while True:
            pc = game.rd16(POINTER)
            op = game.rd(COMMAND)
            still = still + 1 if (pc, op) == last else 0
            last = (pc, op)
            if frames >= budget or still >= (CINEMATIC if op == 0xFD else STILL):
                trace.append("stuck")
                stopped = {"at": base.events[event] + pc - at - own, "op": op, "menu": None}      # (its own place: past the command)
                break
            k = len(asked)
            answer = answers[k] if k < len(answers) else 0
            game.wr(ANSWER, answer)
            # (the next item window's, which the command opens as it starts)
            game.wr(ITEM, 0xFF if answer else next((i for a, i in base.asks[event] if at + own + a + 2 >= pc), 0xFF))
            # (the credits wait for Start)
            game.press("start" if op == 0xFD and still > 3600 else "a") if frames // 4 % 2 else game.release()
            game.run(1)
            frames += 1
            if op == 0xFD and fought != pc and (pack := base.scene_fight(image[code_at + pc - at - 1])) is not None:
                fought = pc
                trace.append(f"battle {pack}")
            if op == 0xEC and fought != pc:
                fought = pc
                trace.append(f"battle {image[code_at + pc - at - 1] | (where(game.ram)[0] >= 256 and where(game.ram)[0] != WORLDS) << 8}")
            for i, a in enumerate((ASKED, ITEM_ASKED)):
                if game.rd(a) != counts[i]:
                    counts[i] = game.rd(a)
                    asked.append(answer)
            now = _bits(base, game.ram)
            if now != was:
                for n in range(len(now) * 8):
                    if (now[n >> 3] ^ was[n >> 3]) >> (n & 7) & 1:
                        trace.append(f"bit {'+' if now[n >> 3] >> (n & 7) & 1 else '-'}{n:03X}")
                was = now
            if op in SONGS and fought != pc:
                fought = pc
                trace.append(f"song {image[code_at + pc - at - 1]}")
            if log and frames % log == 0:
                trace.append(f"at {pc - at - own:X} {op:02X} f{frames}")
            if shots and frames % shots[0] == 0:
                game.screenshot(shots[1] % frames, 1)
            if game.rd(ENDED):
                break
        game.release()
        trace += gains(before, bytes(game.ram[0x1000:0x1800]))
        end = where(game.ram)
        if end != here:
            trace.append(f"map {end[0]} {end[1]} {end[2]}")
        ended = bytearray(game.ram)
        game.run(STEP)
        ended[CELL:CELL + 2] = game.ram[CELL:CELL + 2]        # (the event's last step may still be on its way)
        ram["end"] = windows(ended)
        game.run(SETTLE)
        ram["after"] = windows(game.ram)
    finally:
        game.close()
    out = {"start_bits": start_bits, "trace": trace, "frames": frames, "asked": asked, "ram": ram}
    return dict(out, stopped=stopped) if stopped else out


def gains(a, b):
    """What the party has after that it hadn't before, as record lines. a, b: RAM $1000-$17FF."""
    at = lambda x: x - 0x1000                                                    # noqa: E731
    out = []

    def bag(ram):
        have = {}
        for k in range(ITEMS[1]):
            i, n = ram[at(ITEMS[0]) + 2 * k], ram[at(ITEMS[0]) + 2 * k + 1]
            if i and n:
                have[i] = have.get(i, 0) + n
        return have
    was, now = bag(a), bag(b)
    out += [f"item {i} {now.get(i, 0) - was.get(i, 0):+d}" for i in sorted(set(was) | set(now)) if was.get(i, 0) != now.get(i, 0)]
    first, lists, size = SPELLS
    for k in range(lists):
        s = at(first) + size * k
        out += [f"learn {k} {n}" for n in sorted(set(b[s:s + size]) - set(a[s:s + size]) - {0})]
    if (d := int.from_bytes(b[at(GIL):at(GIL) + 3], "little") - int.from_bytes(a[at(GIL):at(GIL) + 3], "little")):
        out.append(f"gil {d:+d}")
    return out


MEMBERS = {}                        # {a member's number: the PR character}, by the port's package (ff4_party reads it from the ROM)


def members(w):
    """The party's members, by the PR's characters (one of them can be several of the ROM's numbers: before and after they left)."""
    return frozenset(MEMBERS.get(k, k) for i in range(SLOTS) if (k := w[PARTY + SLOT * i] & 0x1F))


def state(text):
    """What a record's kept RAM says of left.KINDS. (The game has no timer.)"""
    w = window(text)
    place = {}
    for v, a in VEHICLES.items():
        rides = v == w[RIDING] and w[MAP_TYPE] < 3          # (in a room the byte keeps what the party came with)
        if w[a] and not rides and (w[a + 1] or w[a + 2]):   # (0, 0: one the record's story never put anywhere)
            place[v] = (WORLDS + (w[a + 3] if v in FLIES else 0), w[a + 1], w[a + 2])
    return {"map": where(w)[0], "cell": (w[CELL], w[CELL + 1]), "stands": (w[CELL], w[CELL + 1]), "party": members(w),
            "riding": w[RIDING] if w[MAP_TYPE] < 3 else 0, "vehicles": place, "timer": (), "hidden": bool(w[HIDDEN]),
            "people": {k: bool(w[PEOPLE_AT + PERSON * k + SHOWN]) for k in range(min(w[PEOPLE], 12))}, "dark": not w[BRIGHT] & 0x0F, "tint": bool(w[TINT])}


class Facts:
    """What the PR commands of an FF IV port do to a state of left.KINDS, by the port's own writer (ff4_events)."""
    KEEPS_PICTURE = True                # a map's load leaves a dark or tinted picture as it is
    RIDES = ("on foot", "the chocobo", "the black chocobo", "the hovercraft", "the airship", "the drilling airship",
             "the moon ship", "the ship at sea")

    def __init__(self, seed, image=None):
        EV = _kit(GAME)
        self.EV, self.seed, self.events, self.image = EV, seed, Events(seed), image
        MEMBERS.clear()
        MEMBERS.update({int(k): c for k, c in seed.pkg.get("members", {}).items()})
        import ff4_cinematics as pictures
        self.pictures = pictures
        rows = {row: v for v, row in pictures.RIDES.items()}
        self.row = {**rows, **{then: rows[first] for first, _bit, then in pictures.ROWS}, pictures.WHALE_MOON: rows[pictures.WHALE]}
        self.board = {call: self.row[row] for row, call in pictures.CALLS.items()}
        self.worlds = {rows[0][0]: (m, *rows[0][2:4]) for m, rows in EV.alignment().items() if m >= WORLDS and rows}

    def timer_scripts(self):
        return {}

    def is_party(self, obj):
        return obj == self.EV.PARTY

    def slots(self, m):
        """The NPC slots of an SNES map that have an object in its PR room: the ones the port can show or hide."""
        d = self.seed.pkg["maps"].get(str(m)) or {}
        return {int(k, 16) for r in d.get("rooms", []) for k, e in r.get("entities", {}).items() if e > 0} & \
               {n[0] for n in d.get("npcs", [])}

    def people(self, m, shown):
        return {k: k in shown for k in self.slots(m)}

    def rides(self, m):
        return m >= WORLDS

    outside = rides

    def lights(self, e):
        return any(self.events.prim(c) == "fade_toggle" for c in self.events.cmds(e))

    def goes_on(self, m, x, y):
        """The events a step trigger on a cell of map m can start."""
        d = self.seed.pkg["maps"].get(str(m)) or {}
        return sorted({e for t in d.get("tiles", []) if t[:2] == [x, y] for e in self.events.entry_events(t[2])})

    def left_out_picture(self):
        return None

    def op(self, st, name, i, s, r):
        call = s[0] if name == "SysCall" and s else ""
        word, *args = call.split() or [""]
        if word == "KIT:join":
            st["party"] |= {int(args[0])}
        elif word == "KIT:leave":
            st["party"] -= {int(args[0])}
        elif word == "KIT:form":            # one of the two Cecils is the other from now on
            two = {c for n, c in MEMBERS.items() if n in CECILS}
            st["party"] = st["party"] - two | ({int(args[0])} if args[1] == "fresh" else two - st["party"])
        if call in self.board:
            self.ride(st, self.board[call])
        elif call == self.pictures.OFF:
            st["riding"] = 0
        elif name == "SetVehicle":
            m, dx, dy = self.worlds.get(i[1], (None, 0, 0))
            st["vehicles"][self.row.get(i[0])] = (m, i[2] - dx, i[3] - dy)
        elif name == "LoseVehicle":
            st["vehicles"].pop(self.row.get(i[0]), None)

    def bit(self, st, n, on):
        """A story bit only the port has: the ship at the harbour is a figure of its worlds there."""
        if n == self.pictures.SHIP:
            st["vehicles"].pop(7, None)
            if on:
                st["vehicles"][7] = (WORLDS, *self.pictures.SHIP_AT)

    def ride(self, st, v):
        st["riding"] = v
        st["vehicles"].pop(v, None)

    def scene(self, st, script, lands):
        """A scene of the remaster's in an event: it leaves the party somewhere only by a vehicle (ff4_cinematics)."""
        if lands >= 0:
            st["map"] = lands
            if script.startswith(self.pictures.PREFIX + "whale"):
                self.ride(st, self.row[self.pictures.WHALE])
                st["stands"] = None

    # --- in words ---

    def person(self, m, slot):
        n = next((n for n in (self.seed.pkg["maps"].get(str(m)) or {}).get("npcs", []) if n[0] == slot), None)
        return f"NPC {slot}" + (f" at ({n[1]},{n[2]})" if n else "")

    def differ(self, kind, a, b):
        names = lambda p: ", ".join(map(str, sorted(p, key=str))) or "nobody"                       # noqa: E731
        if kind == "party":
            return f"the party is {names(a)} on the SNES, {names(b)} in the port"
        if kind == "riding":
            ride = lambda v: self.RIDES[v] if v < len(self.RIDES) else f"vehicle {v}"               # noqa: E731
            return f"the party is {ride(a)} on the SNES, {ride(b)} in the port"
        if kind == "vehicles":
            say = lambda at: f"at {at}" if at else "on no map"                                      # noqa: E731
            return "; ".join(f"{self.RIDES[v]}: {say(a.get(v))} on the SNES, {say(b.get(v))} in the port"
                             for v in sorted(set(a) | set(b)) if a.get(v) != b.get(v))
        words = {"hidden": ("the party is not drawn", "the party is drawn"), "dark": ("the picture is left black", "the picture is lit"),
                 "tint": ("a colour stays over the picture", "the picture has its own colours")}[kind]
        return f"on the SNES {words[not a]}, in the port {words[not b]}"


def event_key(seed, event, m):
    """What a record is kept under: the event's bytes and the map."""
    ev = Events(seed)
    h = hashlib.sha256(json.dumps([seed.info.get("base"), m]).encode())
    h.update(ev.bytes_of(event))
    return h.hexdigest()[:20]
