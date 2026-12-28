"""The SNES's own record of a seed's events: the original game, in the windowless emulator, running one event.

The ROM is the mod's own (a randomizer's: its base with the seed written in; the audit's caller makes the image). For
one event a scratch copy gets another new-game event, in free space:

    the mod's own new-game event      (the seed's start: jobs, bits, the party)
    load the map, at a cell           (E0)
    set the marker bit, wait          the start state is read here
    call the event                    (CD)
    clear the marker bit, wait        the end

An inn's "no" (and "yes" without the gil) ends every event that runs at once, the scratch one too, with its last line never
reached. So the scratch copy also clears the marker where the game's own code ends an event (END).

The emulator (the kit's snes_harness.Snes) plays it from power-on: Start and A through the title and the name screen,
A through every line, a fight won by leaving the monsters no HP. What the game waits for is given (Play: one way to play an
event): each question its answer, a shop is left at once, the name screen gets the name the mod asks for, or keeps the one
that is there. A random draw (F1) is what the play says. Every frame the work RAM is read, and what changed between the
marker's set and its clear is the record:

    bit +N / bit -N     an event or NPC flag ($0A14 on; the VM's bit numbers)
    item I +N           the party's items afterwards against before ($0640 ids, $0740 counts)
    job / spell / ability +N   a job opened ($0840), a spell known ($0950), an ability learned by anyone ($08F7)
    gil +N              the party's gil ($0947)
    map M X Y           the map and cell afterwards, when either changed ($0AD6, $0AD8)
    battle F            a fight started (the NMI's jump at $1F00 goes to bank C1, at a battle command), against formation F ($04F0)
    over                the game itself is over there (OVER: the credits, a game over): nothing after it is played
    stuck               the event had not returned after the frame budget, or stood still for STILL frames ("stopped" says where)

"asked" is the answers given, in order: a record's play can name fewer than the event asked for (the rest are the first).

Beside the lines a record keeps the RAM that says how the game was left (WINDOWS: who is in the party, the vehicles, the
timer, who is shown, the screen's light), raw, as the event starts, as it returns and SETTLE frames later with no button
pressed: state() reads it, and a later reading needs no new recording.

The title and the seed's own start are played once a ROM (Boot): the core's state is kept just before the new-game event
starts, and every event's scratch ROM goes on from it. The button presses and frames are the same as in a run from
power-on, so are the records.

Nothing here knows the port: tools/audit/compare.py sets this record beside the port's VM's.
"""
import base64
import ctypes
import hashlib
import json
import os
import tempfile
import zlib

from .events import Events, Play, _kit      # noqa: F401  (Play: compare.py takes it from here)

FLAGS, FLAG_BYTES = 0x0A14, 192          # event flags then NPC flags
GIL = 0x0947
MAP, CELL = 0x0AD6, 0x0AD8
DATA = (0x0500, 0x0A14)                  # the party's data
FORMATION = 0x04F0
NMI_BANK, BATTLE_BANK = 0x1F03, 0xC1       # the NMI's jump (JML at $1F00): bank C1 while a fight is on
MONSTER_HP = [0x2000 + 0x80 * s + 6 for s in range(4, 12)]
BOOT_FRAMES = 1300
BUDGET = 60 * 60 * 30                    # frames an event may take (the ending: 16 minutes to its credits)
STILL = 60 * 150                         # frames one command may take (the longest wait is 64 s): longer, and it waits for good
SETTLE = 90                              # frames after the event's end, no button pressed: a fade it left running is over
PAGE = 0x0B00                            # the field code's direct page: its $45 is $0B45
EVENT_PC = PAGE + 0xD6                   # the running event's address, 3 bytes
# a record's layout and the recorder's reach, compare.py names the files by it (1: no windows). 3 answers, works the menus
# and waits the longest scene out; what 2 finished it finished the same way, with the first answer to everything
VERSION, FINISHED = 3, 2
MENU_BANK, MENU = 0xC2, 0x0134           # the NMI's bank while a menu is open, and which menu an event asked for
SHOP_MENU, NAME_MENU = 2, 5
QUESTION = 0x1697                        # a yes/no line: bit 7 while it waits for the player, then 0 yes, 1 no
ASK, INN = 0xF0, 0xAD                    # the commands with a question
FIGHTS = (0xBD, 0xE2)                    # the commands with a fight
RANDOM = (0xC0C292, bytes.fromhex("202b4f"))        # F1's handler: JSR for a random byte
END = (0xC0A31C, bytes.fromhex("a553f038"))         # where the game ends an event: LDA $53 / BEQ
# the RAM a record keeps of the start and the end: (address, bytes)
WINDOWS = ((PAGE + 0x40, 0xA0),          # the field's own: the picture's registers, the party shown, the event pointer
           (0x0500, 0x140),              # the party's four slots
           (0x0AD4, 0x30),               # the map, the vehicles, the timer
           (0x1477, 0x280),              # the map's 32 objects
           (0x1690, 0x20))               # the mask over the picture


TELLS_ITEMS = False                      # what an event gives is its reward command's: compared by the slot
SPARE = 96                               # bytes behind the new game's event for the job's own commands and _ends


def _patch(rom, place, new):
    """New bytes over the code at place (address, what stands there), which has to be the game's own."""
    at, old = place[0] & 0x3FFFFF, place[1]
    if rom[at:at + len(old)] != old:
        raise RuntimeError(f"the ROM's code at {place[0]:06X} isn't the game's own: the recorder can't be put there")
    rom[at:at + len(new)] = new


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
        self.free = self._free(len(self.intro) + SPARE)
        self.marker = self._marker()
        self.name = self._name()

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

    def _name(self):
        """(the RAM of the name the mod's own command compares, the letters it wants), or None: no such command."""
        import ff5_mod_code as MC
        code = next((int(k, 16) for k, v in self.seed.dl["ops"].items() if v["name"] == "name_check"), None)
        asked = code is not None and MC.name_asked(bytes(self.rom), code)
        if not asked:
            return None
        at = self.EV.hirom(asked["text"])
        return asked["ram"], bytes(self.rom[at:at + asked["letters"]])

    def pieces(self):
        """What a worker process makes its Base of beside the ROM (it has no port)."""
        return self.ptr, self.intro, self.free, self.marker, self.name

    def base(self):
        return Base(bytes(self.rom), *self.pieces())

    def scratch(self, event, m, x, y):
        return self.base().scratch(event, m, x, y)


class Base:
    """A ROM image and where its scratch event goes."""

    def __init__(self, rom, ptr, intro, free, marker, name=None):
        self.rom, self.ptr, self.intro, self.free, self.marker, self.name = rom, ptr, intro, free, marker, name
        self.boot = None                 # boot(): (the core's state, the step it was taken at)

    def scratch(self, event, m, x, y):
        """The ROM for one job: the new-game event replaced as the module's text says. No event (None): it ends with the
        marker set."""
        hi = self.marker - 256
        script = (self.intro + bytes((0xE0, m & 0xFF, m >> 8, (x & 0x3F) | 0x80, y & 0x3F, 0)) + bytes((0xA4, hi, 0x71))
                  + (b"" if event is None else bytes((0xCD, event & 0xFF, event >> 8, 0xA5, hi, 0x71))) + b"\xFF")
        at, end = self.free + len(script) + 8, self._ends()       # (8: a start's own scratch event has a wait more)
        assert at + len(end) <= self.free + len(self.intro) + SPARE
        rom = bytearray(self.rom)
        rom[self.free:self.free + len(script)] = script
        rom[at:at + len(end)] = end
        addr = 0xC00000 + self.free
        rom[self.ptr:self.ptr + 3] = addr.to_bytes(3, "little")
        _patch(rom, END, b"\x5C" + (0xC00000 + at).to_bytes(3, "little"))
        return rom

    def _ends(self):
        """The code run where the game ends an event: the marker cleared, then on as the game does."""
        ram = (0x7E0000 + FLAGS + (self.marker >> 3)).to_bytes(3, "little")
        go = lambda a: b"\x5C" + a.to_bytes(3, "little")                        # noqa: E731  (JML)
        clear = b"\xAF" + ram + bytes((0x29, ~(1 << (self.marker & 7)) & 0xFF)) + b"\x8F" + ram
        code, old = END
        return clear + old[:2] + b"\xF0\x04" + go(code + 4) + go(code + 4 + old[3])

    def own_event(self, pc):
        """Whether the running event's address lies in the scratch event."""
        return 0xC00000 + self.free <= pc < 0xC00000 + self.free + len(self.intro) + SPARE


def _bits(game):
    return bytes(game.ram[FLAGS:FLAGS + FLAG_BYTES])


def _has(bits, n):
    return bool(bits[n >> 3] & (1 << (n & 7)))


def _open(rom):
    """The emulator on a ROM image."""
    _kit()
    from snes_harness import Snes
    with tempfile.NamedTemporaryFile(suffix=".sfc", delete=False) as f:
        f.write(rom)
        path = f.name
    try:
        return Snes(path)
    finally:
        os.unlink(path)


def _to_marker(game, base, first=0, clear=False, keep=None):
    """Start and A through the title, the name screen and the new-game event's lines, from step `first`, until the marker
    is set -> whether it was. Power-on RAM can hold the marker bit already: it counts once it has been seen clear (the new
    game's own reset). keep(step): called before each step while the marker is clear and the scratch event hasn't
    started."""
    for i in range(first, 600):
        on = _has(_bits(game), base.marker)
        if clear and on:
            return True
        clear = clear or not on
        if keep and clear and not base.own_event(game.rd16(EVENT_PC) | game.rd(EVENT_PC + 2) << 16):
            keep(i)
        game.press("start" if i % 2 == 0 else "a")
        game.run(2)
        game.release()
        game.run(18)
    return False


def boot(base):
    """Play the title and the new game's start once: base.boot holds the core's state just before the new-game event
    (which every scratch ROM has at one address) starts, for record()."""
    game = _open(base.scratch(None, 0, 0, 0))
    lib = game.lib
    lib.retro_serialize_size.restype = ctypes.c_size_t
    size = lib.retro_serialize_size()

    def keep(step):
        buf = ctypes.create_string_buffer(size)
        if not lib.retro_serialize(buf, ctypes.c_size_t(size)):
            raise RuntimeError("the core refused to save its state")
        base.boot = (buf.raw, step)
    try:
        game.run(BOOT_FRAMES)
        if not _to_marker(game, base, keep=keep) or not base.boot:
            base.boot = None                 # (every record then starts from power-on)
    finally:
        game.close()


def windows(ram):
    """The RAM of WINDOWS as one string (window() reads it back)."""
    return base64.b85encode(zlib.compress(b"".join(bytes(ram[a:a + n]) for a, n in WINDOWS), 9)).decode()


def window(text):
    """{address: byte} of a record's kept RAM."""
    raw, out, k = zlib.decompress(base64.b85decode(text)), {}, 0
    for a, n in WINDOWS:
        out.update(zip(range(a, a + n), raw[k:k + n]))
        k += n
    return out


def over(seed):
    """{place in the package's code}: the commands where the game itself is over (the credits, a game over)."""
    ev = Events(seed)
    wanted = {(0xB6, ev.EV.CREDITS), (0xBF, 0)}
    return {c.pos for e in range(1, len(seed.events)) for c in ev.cmds(e) if c.args and (c.op, c.args[0]) in wanted}


class Hands:
    """The player's: which button is down each frame, by what the game shows. asked: the answers given so far."""
    NAME_KEYS = {30: "right", 40: "right", 50: "a"}         # the name screen's "End", from where its cursor starts
    NAME_AT = 25                                            # (the screen is up, no key pressed yet)

    def __init__(self, base, rom, answers):
        self.base, self.rom, self.answers, self.asked = base, rom, answers, []
        self.waits, self.menu = False, 0

    def _answer(self):
        k = len(self.asked)
        self.asked.append(self.answers[k] if k < len(self.answers) else 0)
        return self.asked[-1]

    def button(self, game, frame, op):
        """The button to hold for the next frame, or None. op: the command that runs."""
        menu = game.rd(NMI_BANK) == MENU_BANK and game.rd(MENU)
        self.menu = self.menu + 1 if menu else 0
        if menu == NAME_MENU:
            if self.menu == self.NAME_AT and self.base.name and self._answer() == 0:
                at, letters = self.base.name
                for k, c in enumerate(letters):
                    game.wr(at + k, c)
            return next((b for f, b in self.NAME_KEYS.items() if f <= self.menu % 60 < f + 4), None)
        waits = not menu and op in (ASK, INN) and bool(game.rd(QUESTION) & 0x80)
        if waits and not self.waits:
            self._answer()
        self.waits = waits
        if (frame // 6) % 2:
            return None
        return "b" if menu == SHOP_MENU or waits and self.asked[-1] else "a"


def record(rom, event, m, x, y, budget=BUDGET, log=None, answers=(), gil=None, draw=None):
    """One event's record on the SNES -> {"start_bits": hex, "trace": [...], "frames": n, "asked": [...], "ram": {"start",
    "end", "after"}}. rom: a Rom, or its Base (a worker's); answers, gil, draw: Play's."""
    base = rom if isinstance(rom, Base) else rom.base()
    image = base.scratch(event, m, x, y)
    if draw is not None:
        _patch(image, RANDOM, bytes((0xA9, draw, 0xEA)))            # LDA #draw / NOP
    final = {(0xB6, _kit().CREDITS), (0xBF, 0)}
    game = _open(image)
    trace, start_bits, frames, ram, stopped = [], None, 0, {}, None
    hands = Hands(base, image, answers)
    try:
        if base.boot:
            state, first = base.boot
            if not game.lib.retro_unserialize(ctypes.c_char_p(state), ctypes.c_size_t(len(state))):
                raise RuntimeError("the core refused the state kept before the new game's event")
            begun = _to_marker(game, base, first, clear=True)
        else:
            game.run(BOOT_FRAMES)
            begun = _to_marker(game, base)
        if not begun:
            return {"trace": ["no start"], "frames": 0, "start_bits": None}
        marker = base.marker
        if gil is not None:
            for k in range(3):
                game.wr(GIL + k, gil >> 8 * k)
        bits = _bits(game)
        start_bits = bits.hex()
        ram["start"] = windows(game.ram)
        where = (game.rd16(MAP) & 0x3FF, game.rd(CELL), game.rd(CELL + 1))
        data = bytes(game.ram[DATA[0]:DATA[1]])
        probe = {a: game.rd(a) for a in (log or ())}
        fought, last, still = False, None, 0
        while True:
            pc = game.rd16(EVENT_PC) | game.rd(EVENT_PC + 2) << 16
            op, arg = image[pc & 0x3FFFFF], image[(pc & 0x3FFFFF) + 1]
            still = still + 1 if (pc, fought) == last else 0
            last = (pc, fought)
            if (op, arg) in final:
                trace.append("over")
                break
            if frames >= budget or still >= STILL:
                trace.append("stuck")
                stopped = {"at": pc, "op": op, "menu": game.rd(MENU) if game.rd(NMI_BANK) == MENU_BANK else None}
                break
            if (press := hands.button(game, frames, op)):
                game.press(press)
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
            fighting = game.rd(NMI_BANK) == BATTLE_BANK and op in FIGHTS       # (the bank draws a scene of its own too)
            if fighting and not fought:
                trace.append(f"battle {game.rd16(FORMATION)}")
            fought = fighting
            if fighting and frames % 20 == 0:        # a fight: the monsters have no HP left, the party attacks
                for a in MONSTER_HP:
                    if game.rd(a) | game.rd(a + 1):
                        game.wr(a, 0)
                        game.wr(a + 1, 0)
        trace += gains(data, bytes(game.ram[DATA[0]:DATA[1]]))
        w2 = (game.rd16(MAP) & 0x3FF, game.rd(CELL), game.rd(CELL + 1))
        if w2 != where:
            trace.append(f"map {w2[0]} {w2[1]} {w2[2]}")
        ram["end"] = windows(game.ram)
        game.run(SETTLE)
        ram["after"] = windows(game.ram)
    finally:
        game.close()
    out = {"start_bits": start_bits, "trace": trace, "frames": frames, "asked": hands.asked, "ram": ram}
    return dict(out, stopped=stopped) if stopped else out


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


# --- how the event left the game (left.py) --------------------------------------------------------------------------

RIDING, VEHICLES, TIMER = 0x0ADC, 0x0ADD, 0x0AFB
OBJECT_SHOWN, OBJECT = 0x1485, 20        # object k's flags: bit 0 drawn
PERMITS, WARP_SPELL = 3, 2               # a map's properties, byte 3: bit 1 the menu's field magic (C2/BCB3)
TIMER_SHOWN = 2                          # the timer's kind ($0AFB): 1 counts unseen (D1), 2 on screen (D7)


def settled_dark(w):
    """Whether the picture is black once the fade that runs is over. $43 is the fade's speed (low 5 bits), with bit 7 on
    the way out; $45's high digit the brightness as it stands."""
    speed, light = w[PAGE + 0x43], w[PAGE + 0x45] >> 4
    return bool(speed & 0x80) if speed & 0x1F else light == 0


def settled_tint(w):
    """Whether a colour stays added to the picture or taken from it (B8, B9): $46 how much of it there is, $44 the
    change's speed, with bit 7 while it grows."""
    speed, amount = w[PAGE + 0x44], w[PAGE + 0x46]
    return bool(speed & 0x80) if speed & 0x7F else amount != 0


def state(text, slots=None):
    """What a record's kept RAM (rec["ram"]["end"]) says of left.KINDS. slots: the map's NPC slots (default: all 32)."""
    w = window(text)
    word = lambda a: w[a] | w[a + 1] << 8                      # noqa: E731
    vehicles = {}
    for v in range(1, 7):
        at = VEHICLES + 4 * (v - 1)
        if v != w[RIDING] and not w[at + 1] & 0x80:      # (the airship's bit is its height's too: clear while it climbs)
            vehicles[v] = (w[at] >> 5, w[at + 2], w[at + 3])
    return {"map": word(MAP) & 0x3FF, "cell": (w[CELL], w[CELL + 1]),
            "party": frozenset(w[0x500 + 0x50 * k] & 7 for k in range(4) if not w[0x500 + 0x50 * k] & 0x40),
            "riding": w[RIDING], "vehicles": vehicles,
            "timer": (word(TIMER + 3), w[TIMER] == TIMER_SHOWN, word(TIMER + 1)) if w[TIMER] else (),
            "hidden": not w[PAGE + 0xBD] & 1,
            "people": {k: bool(w[OBJECT_SHOWN + OBJECT * k] & 1) for k in (range(32) if slots is None else slots)},
            "dark": settled_dark(w), "tint": settled_tint(w)}


class Facts:
    """What the PR commands of an FF V port do to a state of left.KINDS, by the port's own writer (ff5_events)."""
    CHARACTERS = ("Bartz", "Lenna", "Galuf", "Faris", "Krile")
    RIDES = ("on foot", "the chocobo", "the black chocobo", "the hiryuu", "the submarine", "the ship", "the airship")

    def __init__(self, seed, image=None):
        """image: the seed's SNES ROM (its maps' permissions), or None."""
        EV = _kit()
        self.EV, self.seed, self.events, self.image = EV, seed, Events(seed), image
        self.row = {t: v for v, rows in EV.VEHICLE_ROWS.items() for t in rows}
        self.board = {name: self.row[t] for t, name in EV.BOARD.items()}
        self.worlds = {}                 # PR map id: (the world map it is, dx, dy)
        for m in range(EV.WORLDS):
            for r in (seed.pkg["maps"].get(str(m)) or {}).get("rooms", [])[:1]:
                self.worlds[r["id"]] = (m, r["dx"], r["dy"])
        self.at = {a: e for e, a in enumerate(seed.events) if a is not None}
        self.time_up = {name: e for e, name in EV.TIME_UP.items()}

    def timer_scripts(self):
        """{event: script}: the timer events this port leaves to a script of the remaster's own."""
        names = {o["operands"]["sValues"][0] for row in (self.seed.pkg.get("pr_ops") or {}).values() for o in row.get("ops") or ()
                 if o["mnemonic"] == "SetTimer"}
        return {self.time_up[n]: n for n in names if n in self.time_up}

    def by_script(self, name):
        """What stands for the VM's run of such an event: the script, as far as it can be read. The game is over ("over") when
        that is how its copy in every room of the port's ends."""
        rooms = {r["name"] for m in self.seed.owned for r in (self.seed.pkg["maps"].get(str(m)) or {}).get("rooms", [])}
        docs = {r: self.seed.json_file(*self.seed.room_rel(r), f"{name}.json") for r in sorted(rooms)}
        on = [r for r, doc in docs.items() if doc and not any(self.EV.GAME_OVER in m["operands"]["sValues"] for m in doc["Mnemonics"])]
        return {"trace": [f"script {name} in {r}" for r in on] or ["over"], "error": None, "running": False, "acts": None}

    def is_party(self, obj):
        return obj == self.EV.PARTY

    def slots(self, m):
        """The NPC slots of an SNES map that have an object in its PR room: the ones the port can show or hide."""
        d = self.seed.pkg["maps"].get(str(m)) or {}
        return {int(k, 16) for r in d.get("rooms", []) for k, e in r.get("entities", {}).items() if e > 0} & \
               {n[0] for n in d.get("npcs", [])}

    def rides(self, m):
        """Whether a vehicle is ridden on SNES map m: a world map, or a room that is flown through. In any other the party
        walks and is drawn on foot, whatever $0ADC says."""
        return m < self.EV.WORLDS or m in {room for _v, room in self.EV.VEHICLE_ROOMS}

    def outside(self, m):
        return m < self.EV.WORLDS

    def spell(self, m):
        """Whether the Warp spell works on SNES map m: (on the SNES: its properties' permissions, which the field hands to
        the menu, C0/00F5; in the port: its rooms' own row of the remaster's map table)."""
        rooms, table = (self.seed.pkg["maps"].get(str(m)) or {}).get("rooms", []), self.seed.table("map", game=True)
        return bool(self.image and self.image[self.EV.hirom(self.EV.MAP_PROPS) + self.EV.MAP_PROPS_SIZE * m + PERMITS] & WARP_SPELL), \
            any(int((table.get(r["id"]) or {}).get("moving_availability") or 0) for r in rooms)

    def lights(self, e):
        """Whether event e, or one it calls, fades the picture in."""
        return any(self.events.prim(c) == "fade" and "in" in self.seed.dl["ops"][f"{c.op:02X}"]["name"]
                   for x in self.events.calls(e) for c in self.events.cmds(x))

    def goes_on(self, m, x, y):
        """The events a step trigger on a cell of map m can start: a scene that lands there is carried on by them."""
        d = self.seed.pkg["maps"].get(str(m)) or {}
        return sorted({e for t in d.get("tiles", []) if t[:2] == [x, y] for e in self.events.entry_events(t[2])})

    def left_out_picture(self):
        """Why the port draws no tint (the dialect's reason for its tint commands), or None."""
        return next((row["limit"] for row in self.seed.dl["ops"].values() if row.get("prim") == "tint" and row.get("limit")), None)

    def people(self, m, shown):
        return {k: k in shown for k in self.slots(m)}

    def op(self, st, name, i, s, r):
        if name == "SysCall":
            call = s[0] if s else ""
            if (member := self.EV.party_call(call)) is not None:
                st["party"] = self.EV.party_after(st["party"], member)
            elif call in self.board:
                st["riding"] = self.board[call]
                st["vehicles"].pop(st["riding"], None)
            elif call == self.EV.ALIGHT:
                st["riding"] = 0
            elif call.startswith("KIT:timer_start"):
                _c, _n, frames, shown, script = call.split()
                st["timer"] = (self.at.get(int(script.partition(":")[2])), bool(int(shown)), int(frames))
            elif call.startswith("KIT:timer_reset"):
                st["timer"] = ()
        elif name == "SetVehicle":
            v, (m, dx, dy) = self.row.get(i[0]), self.worlds.get(i[1], (None, 0, 0))
            st["vehicles"][v] = (m, i[2] - dx, i[3] - dy)
        elif name == "LoseVehicle":
            st["vehicles"].pop(self.row.get(i[0]), None)
        elif name == "FinishTimer":
            st["timer"] = ()
        elif name == "SetTimer":
            st["timer"] = (self.time_up.get(s[0]), True, round(r[0] * self.EV.FRAME_RATE))

    # --- in words ---

    def held(self, kind, what):
        """What an event left (lasting.held), in words."""
        if kind == "party":
            return f"{', '.join(self.CHARACTERS[c] for c in sorted(what))} out of the party"
        if kind == "vehicles":
            return f"{', '.join(self.RIDES[v] for v in sorted(what))} on no map, the party on foot"
        return self.timer(what) if kind == "timer" else {"hidden": "the party undrawn", "dark": "the picture black"}[kind]

    def person(self, m, slot):
        n = next((n for n in (self.seed.pkg["maps"].get(str(m)) or {}).get("npcs", []) if n[0] == slot), None)
        return f"NPC {slot}" + (f" at ({n[1]},{n[2]})" if n else "")

    def timer(self, t):
        return f"a {'shown' if t[1] else 'hidden'} timer for event {t[0]}" if t else "no timer"

    def _vehicles(self, a, b):
        say = lambda at: f"on world map {at[0]} at ({at[1]},{at[2]})" if at else "on no map"       # noqa: E731
        return "; ".join(f"{self.RIDES[v]}: {say(a.get(v))} on the SNES, {say(b.get(v))} in the port"
                         for v in sorted(set(a) | set(b)) if a.get(v) != b.get(v))

    def differ(self, kind, a, b):
        names = lambda p: ", ".join(self.CHARACTERS[c] for c in sorted(p)) or "nobody"              # noqa: E731
        if kind == "party":
            return f"the party is {names(a)} on the SNES, {names(b)} in the port"
        if kind == "riding":
            return f"the party is {'on ' * (a > 0)}{self.RIDES[a]} on the SNES, {'on ' * (b > 0)}{self.RIDES[b]} in the port"
        if kind == "vehicles":
            return self._vehicles(a, b)
        words = {"hidden": ("the party is not drawn", "the party is drawn"), "dark": ("the picture is left black", "the picture is lit"),
                 "tint": ("a colour stays over the picture", "the picture has its own colours")}[kind]
        return f"on the SNES {words[not a]}, in the port {words[not b]}"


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
    if any(e != event and ev.calls(e) == ev.calls(event) for e in ev.calls(event)):
        h.update(ev.bytes_of(event))        # (two that start each other hold the same events: which of them it is)
    return h.hexdigest()[:20]
