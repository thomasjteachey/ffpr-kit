"""FF VI for the duet's SNES half: vanilla or any hack that kept the field engine's memory.

Addresses are the US game's work RAM (everything8215's ff6 disassembly, notes/field-ram.txt, world-ram.txt, battle-ram.txt).
The party walks by the rules of CheckPlayerMove (C0/4E16): levels, bridges, directional edges and the diagonal stairs.
"""
import collections
import functools
import heapq
import math
import os
import re
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import snes_maps as SM  # noqa: E402

from .route import bets, buys, does  # noqa: E402
from .scout import Standing  # noqa: E402
from .snes import Failed, Player  # noqa: E402

ROAM = re.compile(r"roam(\d+)([ec])([\d,/e]+)$")
DRIVER = "ff6.18"                 # raise it when the driver plays a stop another way: every tape is made again
NO_EVENT = 0xCA0000
WORLDS = 3
PARTY_OBJECTS = 0x0799          # which object each party character / NPC is: pointers of $29-byte records at $0867
OBJECT, STRIDE, FIRST_NPC = 0x0867, 0x29, 16
UP, RIGHT, DOWN, LEFT = range(4)
KEY = ("up", "right", "down", "left")
STEP = ((0, -1), (1, 0), (0, 1), (-1, 0))
FROM = ("below", "left", "above", "right")   # where the party stands that looks that way
EDGE = (8, 1, 4, 2)             # tile property byte 2: the bit that lets one leave upwards, right, down, left
WALL, COUNTER = 0xF7, 7
ASIDE = {"if", "bit_set", "bit_clear", "obj_create", "obj_delete", "obj_show", "obj_hide", "objs_refresh", "player_control", "nop"}
WHOSE, CASES = (0xDE, 0xE2, 0xE4), frozenset(range(0x1A0, 0x1B0))   # "is ... in the party", "... its leader", "which party": the bits they answer in
ROOM = {*range(0x1F0, 0x200)}                                 # what a scene remembers while the party is in the room (both guards have spoken)
TRANSIENT = {*range(0x1A0, 0x1D0), *ROOM}                     # the engine's own too: who is here, the way one looks, the vehicle, a scene's answers
STORY = {"battle", "battle_nogameover", "map", "map_fade", "esper_add", "item_add", "party_menu", "party_char", "party_set", "name_menu"}
FIELD, WORLD, BATTLE, MENU = "field", "world", "battle", "menu"


class Ff6(Player):
    def __init__(self, rom_path, tables=SM.US):
        super().__init__(rom_path)
        with open(rom_path, "rb") as f:
            self.rom = f.read()
        self.tables = tables
        self._said = self._fight = self._song = self._spoken = None
        self.speech = self.speeches()
        self.fighting, self.stood, self.clocks, self.loses = 0, {}, [], False
        self.hunting = False                    # whether a random battle is what it wants
        self.guests = ()                        # who else may turn up after a fight on the Veldt, and is fed
        self.acted = 0                          # when the party last had something to do in the battle
        self.bait = False                       # whether the party lets a battle's monsters have their way first (the Zone Eater's)
        self.buys = []                          # what it buys in a shop
        self.bets = None                        # what it bets at the Coliseum, and who fights for it
        self.does = None                        # what the party does in a stop's battles, instead of its Fights
        self.loose = self.through = False       # whether somebody may walk into the party; whether people are no walls
        self.wanted = []                        # the parties for the party menus to come

    # --- which program runs -----------------------------------------------------------------------------------------
    CART = 0xA94D

    def mode(self):
        """The interrupt the running program installed ($1500: JML) names it."""
        s = self.snes
        if s.rd(0x1503) == 0xEE and s.rd16(0x1501) == self.CART:      # (a ride of the world's program, with fights on the way)
            return "mine cart"
        return {0xC0: FIELD, 0xEE: WORLD, 0xC1: BATTLE, 0xC2: BATTLE, 0xC3: MENU}.get(s.rd(0x1503), hex(s.rd(0x1503)))

    def event(self):
        s = self.snes
        return s.rd(0xE5) | s.rd(0xE6) << 8 | s.rd(0xE7) << 16

    def busy(self):
        s, mode = self.snes, self.mode()
        if mode != FIELD:
            if mode == WORLD:
                return self.world_busy()
            return "a battle" if mode == BATTLE else f"the {mode}"
        if s.rd(0x84) or s.rd(0x59) or s.rd(0x56):
            return "a map, a menu or a battle that loads"
        aside = self.cell() in self.asides(self.map())
        if self.event() != NO_EVENT and not aside:
            return "an event"
        if s.rd(0xBA) or s.rd(0xD3):
            return "a message"
        if s.rd(0x4C) < 0xF0:
            return "a fade"
        me = s.rd16(0x0803)
        if (s.rd(me + 0x087C) & 15 != 2 or s.rd(0x1EB9) & 0x80) and not aside:
            return "a scene (the party isn't the player's)"
        if s.rd(me + 0x087E) or s.rd(me + 0x0869) or s.rd(me + 0x086A) & 15 or s.rd(me + 0x086C) or s.rd(me + 0x086D) & 15:
            return "a step"
        return None

    def world_busy(self):
        s = self.snes
        if s.rd(0xE7) & 1:
            return "a world event"
        if s.rd(0x19) or s.rd(0x23) < 15:
            return "a fade"
        if s.rd(0xDF) or s.rd(0xE1) or s.rd16(0xE3) or s.rd16(0xE5):
            return "a step" if s.rd(0x20) == 3 or not s.rd(0x20) else None
        return None

    def riding(self):
        """What the party rides on the world map: 0 nothing, 1 an airship, 2 a chocobo."""
        kind = self.snes.rd(0x20)
        return kind if self.mode() == WORLD and kind in (1, 2) else 0

    def cell(self):
        s = self.snes
        if self.mode() != WORLD:
            return s.rd(0xAF), s.rd(0xB0)
        if self.riding():
            return s.rd16(0x34) >> 4 & 255, s.rd16(0x38) >> 4 & 255
        return s.rd(0xE0), s.rd(0xE2)

    def map(self):
        return self.snes.rd16(0x1F64) & 0x1FF

    # --- the picture ------------------------------------------------------------------------------------------------
    def bits(self, at, n):
        s = self.snes
        return {i * 8 + b for i in range(n) for v in (s.rd(at + i),) if v for b in range(8) if v >> b & 1}

    def party(self):
        """The characters of the party on the field, in their order."""
        s = self.snes
        now = s.rd(0x1A6D) & 7
        return [i for _, i in sorted((s.rd(0x1850 + i) >> 3 & 3, i) for i in range(16)
                                     if s.rd(0x1850 + i) & 7 == now and s.rd(0x1850 + i) & 0x40)]

    def parties(self):
        """The numbers of the parties the player can switch between."""
        s = self.snes
        return sorted({n for i in range(16) for n in (s.rd(0x1850 + i) & 7,) if n and s.rd(0x1850 + i) & 0x40}) if s.rd(0x1EB9) & 0x40 else []

    def character(self, i):
        s, p = self.snes, 0x1600 + 37 * i
        return {"actor": s.rd(p), "level": s.rd(p + 8), "hp": s.rd16(p + 9), "max_hp": s.rd16(p + 11) & 0x3FFF, "mp": s.rd16(p + 13),
                "max_mp": s.rd16(p + 15) & 0x3FFF, "exp": s.rd16(p + 17) | s.rd(p + 19) << 16,
                "commands": [s.rd(p + 22 + k) for k in range(4)],
                "vigor": s.rd(p + 26), "speed": s.rd(p + 27), "stamina": s.rd(p + 28), "magic": s.rd(p + 29), "esper": s.rd(p + 30),
                "gear": [s.rd(p + 31 + k) for k in range(6)],
                "spells": {k: v for k in range(54) for v in (s.rd(0x1A6E + 54 * i + k),) if v} if i < 12 else {}}

    def picture(self):
        s = self.snes
        items = collections.Counter()
        for k in range(256):
            if s.rd(0x1869 + k) != 0xFF and s.rd(0x1969 + k):
                items[s.rd(0x1869 + k)] += s.rd(0x1969 + k)
        return {"map": self.map(), "cell": self.cell(), "flags": self.bits(0x1E80, 0xDC) - TRANSIENT, "chests": self.bits(0x1E40, 0x40),
                "gil": s.rd16(0x1860) | s.rd(0x1862) << 16, "items": dict(items), "espers": self.bits(0x1A69, 4),
                "party": self.party(), "characters": {i: self.character(i) for i in range(16) if s.rd(0x1600 + 37 * i) != 0xFF
                                                      and s.rd(0x1850 + i)}}

    # --- what happens meanwhile -------------------------------------------------------------------------------------
    CAST = 4                                    # frames between two looks at who is on the stage

    def look(self):
        """Who of the characters a scene shows beside the party's leader, and how far each walks."""
        s = self.snes
        if s.frame % self.CAST or self.event() == NO_EVENT or s.rd(0x4C) < 0x80:
            return
        leader, pc = s.rd16(0x0803) // STRIDE, self.event()
        # (a walk's own steps are data in the scene's script, just behind where it is: whoever goes his own way there, or flies
        # about in a loop since the room's start, reads them elsewhere)
        for who, p in [("leader", leader * STRIDE), *((n, (FIRST_NPC + n) * STRIDE) for n in range(32))]:
            at = self.object(who if who != "leader" else f"p{leader}")
            if at is None or s.rd(0x087C + p) & 15 != 1 or abs((s.rd16(0x0883 + p) | s.rd(0x0885 + p) << 16) - pc) > 0x300:
                continue
            one = self.crowd.setdefault(who, [0, at])
            step = abs(at[0] - one[1][0]) + abs(at[1] - one[1][1])
            one[0], one[1] = one[0] + (step if step <= 2 else 0), at
        for i in range(16):
            at = self.object(f"p{i}") if i != leader else None
            if at is None:
                continue
            one = self.cast.setdefault(i, [0, 0, at, at])
            step = abs(at[0] - one[3][0]) + abs(at[1] - one[3][1])
            one[0] += self.CAST
            one[1] += step if step <= 2 else 0                  # (further at once: put there)
            one[3] = at

    def watch(self):
        s, mode = self.snes, self.mode()
        if mode == FIELD:
            self.look()
            said = s.rd16(0xD0) if (s.rd(0xBA) == 1 or s.rd(0x0564)) and s.rd(0x0568) & 1 else None
            if said is not None and said != self._said:
                self.note("text", said & 0x1FFF)
            self._said = said
        if (mode == BATTLE) != (self._fight is not None):
            if mode == BATTLE:
                self._fight, self.fighting, self.stood = True, 0, {}
                self.clocks = [self.snes.rd16(0x1189 + 6 * k) for k in range(4)]
            else:
                self._fight = None
                if self.fighting < 240:
                    self.who_fights()
                self.note("battle over")
                self.loses = False
        if mode == BATTLE:
            now = s.rd16(0x88D7) | s.rd(0x88D9) << 16
            if now != self._spoken and now in self.speech:
                self.note("speech", *self.speech[now])
            self._spoken = now
            self.fighting += 1
            for k, left in enumerate(self.clocks):               # (a scene's clock waits: these fights take longer than a player's)
                self.snes.wr(0x1189 + 6 * k, left & 255), self.snes.wr(0x118A + 6 * k, left >> 8)
            if self.fighting == 240:
                self.who_fights()
        # (what the sound program was last told to play. $1F80 is the room's or the event's: no water, no wind)
        song = s.rd(0x1305) if s.rd(0x1304) in (0x10, 0x14) else self._song
        if song != self._song and mode == FIELD:
            if self._song is not None:
                self.note("song", song)
            self._song = song

    def who_fights(self):
        s = self.snes
        self.note("battle", s.rd16(0x3ED4), [s.rd16(0x2001 + 2 * k) for k in range(6)])

    def speeches(self):
        """{where a battle's line starts: ("scene" or "monster", its number)}: those of the battle events, those of the
        monsters' own scripts. The battle keeps the line it writes in $88D7."""
        import battle_text as B
        out = {}
        for kind, at in (("monster", B.table(types.SimpleNamespace(data=self.rom))), ("scene", B.SCENE_LINES)):
            for n in reversed(range(256 if at else 0)):
                line = at & 0xFF0000 | self.rom[at + 2 * n] | self.rom[at + 2 * n + 1] << 8
                if self.rom[line]:
                    out[line | 0xC00000] = (kind, n)
        return out

    GAME_OVER = 0xCCE566                        # the event that runs when a battle is lost

    # --- a busy game ------------------------------------------------------------------------------------------------
    asking, told = None, False                  # the choice on the screen: (options, cursor); answered

    def reroll(self, n):
        # (the field draws from a table, and only a draw moves the place in it: waiting in a room where nobody walks changes nothing)
        self.snes.wr(0x1F6D, self.snes.rd(0x1F6D) + n)

    def tend(self):
        s, mode, tick = self.snes, self.mode(), self.snes.frame % 8
        if mode == BATTLE:
            return self.fight(tick)
        if mode == MENU:
            return self.menu()
        if mode == FIELD and self.event() - self.GAME_OVER in range(8):
            raise Failed("the party lost: Game Over")
        most = s.rd(0x056F)
        asked = mode == FIELD and most and s.rd(0xD3)
        if self.asking and not asked:                           # a choice on a clock (the opera's) took what the cursor was on
            self.note("choice", *self.asking)
            self.answers, self.asking = self.answers[1:], None
        if asked:                                               # a choice: the cursor goes to the answer first
            want = min(self.answers[0] if self.answers else 0, most - 1)
            now = s.rd(0x056E)
            if not self.told:
                self.asking = most, now
            if now != want:
                return ("down" if now < want else "up",) if tick < 2 else ()
            if tick == 0 and s.rd(0xD3) == 1:
                if not self.told:
                    self.note("choice", most, now)
                    self.answers = self.answers[1:]
                self.told, self.asking = True, None
            return ("a",) if tick < 2 else ()
        self.told = False
        # (only while a window is up: a press as the scene ends would talk to the same person again)
        if mode == FIELD and not (s.rd(0xBA) or s.rd(0x0564)):
            return ()
        return ("a",) if tick < 2 else ()

    POISON = 0x04

    def fight(self, tick):
        """Nothing hurts the party or keeps it from acting; the monsters wear down (so that what they do at an HP mark
        happens) and the party's hits end them."""
        s = self.snes
        foes = [k for k in range(4) if s.rd(0x3A40) >> k & 1]        # characters who fight for the other side (Kefka at the camp)
        wild = next((k for k in foes if s.rd(0x3ED8 + 2 * k) in (self.WILD, *self.guests)), None)
        if wild is not None:
            foes.remove(wild)
            if s.rd(0x3AA0 + 2 * wild) & 1:                          # Gau, once he has jumped out: he is fed, not hit
                self.use(1, self.MEAT)
        if self.loses:                                               # (one that nobody wins: the story wants the party beaten)
            return ("a",) if tick < 3 else ()
        if self.fighting > 60:
            mine = sum(1 << k for k in range(4) if k not in foes)     # (Gau too: a blow would send him away)
            s.wr(0x3A3C, s.rd(0x3A3C) & 0xF0 | mine)                 # invincible: damage is worked out, then dropped
            for k in range(4, 10):
                s.wr(self.SHIELDED + 2 * k, 0xFF)
            for k in range(4):
                if k not in foes and s.rd(0x3ED8 + 2 * k) != 0xFF:
                    for at, bad in self.HARM:
                        s.wr(at + 2 * k, s.rd(at + 2 * k) & ~bad & 255)
                    s.wr(self.CHARMED + 2 * k, 0xFF)                 # (a party charmed whole hits itself forever)
        if self.bait and self.fighting < 5400:
            return ()
        if self.fighting > 200 and self.fighting % 30 == 0:
            for k in (*foes, *range(4, 10)):
                hp, most = s.rd16(0x3BF4 + 2 * k), s.rd16(0x3C1C + 2 * k)
                mark = most // 20 >> max(0, self.fighting - 3600) // 600       # (one that heals more than the hits take: lower and lower)
                new = max(hp - max(1, most // 16), mark + 1)
                if hp > new:
                    s.wr(0x3BF4 + 2 * k, new & 255), s.wr(0x3BF5 + 2 * k, new >> 8)
        if self.fighting > 1800 and self.fighting % 30 == 0:        # (foes that revive each other faster than one fighter fells them)
            worn = [k for k in range(4, 10) if 0 < s.rd16(0x3BF4 + 2 * k) <= s.rd16(0x3C1C + 2 * k) // 16]
            for k in worn if len(worn) > 1 else ():
                s.wr(0x3EE4 + 2 * k, s.rd(0x3EE4 + 2 * k) | self.POISON)
        if self.does:
            self.use(*self.does)
        if self.fighting > 200:
            for k in range(4, 10):
                stands = s.rd16(0x3C1C + 2 * k) not in (0, 0xFFFF) and s.rd16(0x3BF4 + 2 * k) == 0
                self.stood[k] = self.stood.get(k, 0) + 1 if stands else 0
                if self.stood[k] > 900:                          # (its own turn comes first: it may have a scene to play)
                    awaited = self.awaited(k)
                    if awaited:
                        skill = awaited[self.fighting // 300 % len(awaited)]
                        self.use(*skill)
                        if ["skill", *skill] not in [list(x) for x in self.log]:
                            self.note("skill", *skill)
        if self.fighting < 2 or any(s.rd(0x32CC + 2 * k) < 128 for k in range(4)):
            self.acted = self.fighting
        if self.fighting - self.acted > 900 or self.fighting > 5400:    # (a party with nothing but items to use, none for a
            s.wr(self.WAITS, 0)                                         #  fight; or foes that no blow reaches)
            for k in range(4, 10):
                if 0 < s.rd16(0x3BF4 + 2 * k) <= s.rd16(0x3C1C + 2 * k) // 16:
                    s.wr(self.COMING + 2 * k, s.rd(self.COMING + 2 * k) | 0x80)
        return ("a",) if tick < 3 else ()

    COMING = 0x3DD4                         # the statuses a fighter takes as the next deed ends (bit 7: falls)
    WAITS = 0x3A8F                          # whether time stands still while a list is open
    CHARMED = 0x3395                        # whose charm a fighter is under ($FF: nobody's)
    SHIELDED = 0x336C                       # who takes the blows meant for a fighter (the love token's; nobody would ever hit it)
    WILD, MEAT = 11, 254                    # who turns up after a fight on the Veldt, and what he likes
    VELDT, WILDS = 0x2000, 0x40             # the world's ground that is the Veldt, and all where fights begin

    def hunt(self, kind=None):
        """Fights one after another on the ground the party stands on (kind: a bit of it), until one has changed the party,
        given an esper or taken it somewhere else."""
        here = self.map()
        kind = kind or self.WILDS
        ship = self.snes.rd(0x1F62), self.snes.rd(0x1F63)               # (a step back onto it, and the party is off)
        ground = lambda x, y: self.ground(x, y) & kind and not self.ground(x, y) & 0x10 and (x, y) != ship
        for _ in range(30):
            before = self.party(), self.bits(0x1A69, 4)
            self.hunting = True
            try:
                for n in range(400):
                    x, y = self.cell()
                    if self.busy() or not self.one(next(w for w, (dx, dy) in enumerate(STEP) if ground(x + dx & 255, y + dy & 255))):
                        break
            finally:
                self.hunting = False
            self.bait, self.guests = kind == self.WILDS, (14, 15) if kind == self.VELDT else ()
            try:
                self.settle()
            finally:
                self.bait, self.guests = False, ()
            if self.map() != here or (self.party(), self.bits(0x1A69, 4)) != before:
                return
        raise Failed("thirty fights, and nothing came of them")

    def veldt(self):
        """Fights on the Veldt until one has brought Gau into the party (he comes when he likes)."""
        if self.mode() != WORLD or not self.ground(*self.cell()) & self.VELDT:
            near = self.mode() == WORLD and self.veldt_near()
            if not near:
                raise Failed("no Veldt to walk to")
            self.world_walk(near, "the Veldt")
        self.hunt(kind=self.VELDT)

    def veldt_near(self):
        """The cell of the Veldt the fewest steps away on foot, or None."""
        start, avoid = self.cell(), self.tripwires()
        seen, todo = {start}, collections.deque([start])
        while todo:
            here = todo.popleft()
            if self.ground(*here) & self.VELDT and here not in avoid:
                return here
            for dx, dy in STEP:
                then = here[0] + dx & 255, here[1] + dy & 255
                if then not in seen and not self.ground(*then) & 0x10 and then not in avoid:
                    seen.add(then)
                    todo.append(then)
        return None

    def use(self, command, attack):
        """The party's Fights still waiting for their turn become this command."""
        s = self.snes
        for k in range(4):
            slot = s.rd(0x32CC + 2 * k)
            if slot < 128 and s.rd(0x3420 + 2 * slot) == 0:
                s.wr(0x3420 + 2 * slot, command), s.wr(0x3421 + 2 * slot, attack)

    AI = 0x0F8700
    OPERANDS = {**dict.fromkeys(range(0xF0, 0xFE), 3), 0xF1: 1, 0xF3: 2, 0xF7: 1, 0xF8: 2, 0xFB: 2, 0xFD: 0, 0xFE: 0}

    def awaited(self, k):
        """What monster k's own script waits to be hit by (one that stands at 0 HP until a certain skill ends the fight)
        -> [(command, attack)]."""
        at, out = self.snes.rd16(0x3268 + 2 * k), []
        if at == 0xFFFF:
            return out
        at += self.AI
        for _ in range(200):
            op = self.rom[at]
            if op == 0xFF:
                break
            if op == 0xFC and self.rom[at + 1] in (1, 2, 3):
                kind, what = self.rom[at + 1:at + 3]
                out.append((what, 0xFF) if kind == 1 else (1, what) if kind == 3 else
                           (0x07 if 0x55 <= what < 0x5D else 0x0A if 0x5D <= what < 0x65 else 0x02, what))
            at += 1 + self.OPERANDS.get(op, 0)
        return out

    # which statuses a fighter can take (a clear bit: immune): KO, stone, zombie; condemned, berserk, confused, asleep; stopped
    HARM = ((0x331C, 0xC2), (0x331D, 0xB1), (0x3330, 0x10))

    # --- the menus a scene opens ------------------------------------------------------------------------------------
    PARTY_MENU, SLOTS = (0x2D, 0x2E), 0x9D89         # its two states; its cells: 16 of the roster, then four for each party

    def menu(self):
        """The buttons for a menu a scene opened: a name is taken as it is, a party is made as the route says ("party")."""
        s, now = self.snes, self.snes.frame % 48
        if s.rd(0x0200) == 4 and s.rd(0x26) == self.PARTY_MENU[0]:
            if self.wanted:
                self.choose(self.wanted.pop(0))
            made = ("party menu", [s.rd(self.SLOTS + 0x10 + k) for k in range(4 * max(1, s.rd(0x0201) & 7))])
            if made not in self.log[-1:]:           # (it takes a while to close)
                self.note(*made)
        if s.rd(0x0200) == self.SHOP:
            if s.rd(0x26) == self.COUNTER and not any(x[0] == "shop" for x in self.log):
                self.shop()
            return ("b",) if now < 4 else ()
        if s.rd(0x0200) == self.COLISEUM and self.bets and s.rd(0x26) in (self.WAGERS, self.FIGHTERS):
            return self.bet()
        if s.rd(0x0200) == 0:                       # the party's own menu, which a mod's scene may open before a fight
            if ("own menu",) not in self.log:
                self.note("own menu")
            return ("b",) if now < 4 else ()
        return ("start",) if now < 4 else ("a",) if s.rd(0x0200) != 4 and now in range(24, 28) else ()

    COLISEUM, WAGERS, FIGHTERS, WAGER = 7, 0x72, 0x76, 0x0205    # its menu, the states of its two lists, the item chosen

    def bet(self):
        """The item the route bets, then who fights for it. A mod may list the items its own way, so each is tried on a
        copy of the machine's state until the game has the one."""
        s, (item, who) = self.snes, self.bets
        if s.rd(0x26) == self.FIGHTERS:
            self.steer(lambda: s.rd(0x4B), who)
            self.frames(3, "a")
            self.frames(12)
            return ()
        for _ in range(256):
            here = s.state()
            self.frames(3, "a")
            self.frames(12)
            if s.rd(0x26) != self.WAGERS and s.rd(self.WAGER) == item:
                return ()
            s.restore(here)
            self.frames(3, "down")
            self.frames(12)
        raise Failed(f"the party has no item {item} to bet")

    SHOP, COUNTER, GOODS, HOW_MANY = 3, 0x25, 0x26, 0x27       # the menu that is a shop, and its states
    WARES, PRICES, SHELF = 0x9D89, 0x9F09, 8

    def shop(self):
        """The shop's goods and prices noted, and what the route wants bought, the way a player does it."""
        s = self.snes

        def until(state, key):
            for _ in range(20):
                self.frames(3, key)
                self.frames(20)
                if s.rd(0x26) == state:
                    return
            raise Failed(f"the shop doesn't get to its state {state:#x}")
        until(self.GOODS, "a")
        wares = []
        for k in range(self.SHELF):
            if s.rd(self.WARES + k) == 0xFF:
                break
            wares.append([s.rd(self.WARES + k), s.rd16(self.PRICES + 2 * k)])
        self.note("shop", s.rd(0x0201), wares)
        row = 0
        for item, n in self.buys:
            goal = next((k for k, w in enumerate(wares) if w[0] == item), None)
            if goal is None:
                raise Failed(f"the shop has no item {item}")
            for _ in range(abs(goal - row)):
                self.frames(3, "down" if goal > row else "up")
                self.frames(12)
            row = goal
            until(self.HOW_MANY, "a")
            for _ in range(n - 1):
                self.frames(3, "right")
                self.frames(12)
            until(self.GOODS, "a")
        until(self.COUNTER, "b")

    def choose(self, parties):
        """parties: one list of characters for each group. The cursor's way is found by trying the keys."""
        s = self.snes
        at = lambda: s.rd(0x4B) + s.rd(0x4A) + s.rd(0x5A)
        for g, party in enumerate(parties):
            for k, who in enumerate(party):
                cell = next((c for c in range(16 + 4 * len(parties)) if s.rd(self.SLOTS + c) == who), None)
                if cell is None:
                    raise Failed(f"character {who} can't be chosen here")
                if cell == 16 + 4 * g + k:
                    continue
                for goal in (cell, 16 + 4 * g + k):
                    self.steer(at, goal)
                    self.frames(3, "a")
                    self.frames(12)
        self.wanted = self.wanted or []

    def steer(self, at, goal):
        """The cursor `at()` moved to `goal`: the shortest way, found on copies of the machine's state."""
        s = self.snes
        seen, todo = {at()}, collections.deque([(s.state(), at())])
        while todo:
            state, here = todo.popleft()
            if here == goal:
                s.restore(state)
                return
            for key in KEY:
                s.restore(state)
                self.frames(3, key)
                self.frames(9)
                if at() not in seen:
                    seen.add(at())
                    todo.append((s.state(), at()))
        raise Failed(f"the cursor never gets to {goal} (only {sorted(seen)})")

    # --- the room, for walking --------------------------------------------------------------------------------------
    def tile(self, x, y):
        """The two property bytes of the room's tile."""
        s = self.snes
        t = s.rd(0x10000 + ((y & s.rd(0x87)) << 8 | (x & s.rd(0x86))))
        return s.rd(0x7600 + t), s.rd(0x7700 + t)

    def someone(self, x, y):
        """The object that stands on the cell (its number), or None."""
        v = self.snes.rd(0x2000 + (y << 8 | x))
        return None if v & 0x80 else v >> 1

    def step(self, x, y, z, way):
        """The cell and level a step leads to from (x, y) on level z, or None: CheckPlayerMove."""
        a, a2 = self.tile(x, y)
        if way in (RIGHT, LEFT) and a & 0xC0 and not (a & 4 and z == 2):        # the diagonal stairs
            side = 1 if way == RIGHT else -1
            rises = bool(a & 0x40) == (way == RIGHT) and not (a & 0x80 and way == RIGHT)
            dy = -1 if (way == RIGHT and not a & 0x80) or (way == LEFT and a & 0x80) else 1
            b = self.tile(x + side, y + dy)[0]
            if b != WALL and b & (0x80 if a & 0x80 else 0x40):
                return x + side, y + dy, a & 3 if a & 7 < 3 else z
        dx, dy = STEP[way]
        nx, ny = x + dx & self.snes.rd(0x86), y + dy & self.snes.rd(0x87)
        b = self.tile(nx, ny)[0]
        if way == UP and b == WALL and a & 0x20:                                # (a shut door: it opens as the party comes up to it)
            return nx, ny, z
        if not a2 & 15 & EDGE[way] or b & 7 == 7:
            return None
        if a & 4:
            if b & (2 if z & 1 else 1):
                return None
        elif b & 3 != 3:
            if a & 3 == 3:
                if b & 4:
                    return None
            elif (a & 3 ^ 3) & b:
                return None
        who = self.someone(nx, ny)
        if who is not None and not self.through and who * STRIDE != self.snes.rd16(0x0803) and not (b & 4 and z == 2):
            return None
        return nx, ny, (a & 3 if a & 7 < 3 else z)

    @functools.lru_cache(None)
    def placed(self, m):
        return {"exits": SM.exits(self.rom, m, self.tables), "events": SM.event_tiles(self.rom, m, self.tables),
                "npcs": SM.npcs(self.rom, m, self.tables), "chests": SM.chests(self.rom, m, self.tables)}

    def tripwires(self):
        """The cells of the room that set something off under a foot: an exit's, an event's that isn't spent."""
        p = self.placed(self.map())
        return {tuple(c) for e in p["exits"] for c in e["tiles"]} | {(e["x"], e["y"]) for e in p["events"]
                                                                            if self.live(e["event"]) and not (self.aside(e["event"]) or self.pressed(e["event"]) or self.passing(e["event"]))}

    @functools.cache
    def entered(self, at):
        """The ways to look in which a cell's script takes the party as it steps there: () when any will do."""
        at &= 0x3FFFFF
        if not 0xC0 <= self.rom[at] <= 0xC7:
            return ()
        tests = [int.from_bytes(self.rom[at + 1 + 2 * k:][:2], "little") for k in range((self.rom[at] & 7) + 1)]
        return tuple(t - 0x1B0 for t in tests if 0x1B0 <= t <= 0x1B3)

    @functools.cache
    def passing(self, at):
        """Whether a script only notes, in bits the room forgets, that the party was there."""
        import snes_events as E
        for i in E.script(self.program.rom, (at & 0x3FFFFF) - 0x0A0000, 8):
            if i.name == "return":
                return True
            if not (i.op & 0xF0 == 0xC0 or i.name in ("bit_set", "bit_clear") and i.args["bit"][0] in TRANSIENT):
                return False
        return False

    @functools.cache
    def pressed(self, at):
        """The ways to look in which a cell's script answers the action key, when it does nothing without: (), or some of STEP."""
        import event_translate as T
        return (T.action_facings(self.program, (at & 0x3FFFFF) - 0x0A0000) or ()) if self.mode() != WORLD else ()

    @functools.cache
    def asides(self, m):
        """The cells of the room whose script only shows or hides somebody: it runs on and on while the party stands there, and
        never keeps it."""
        return {(e["x"], e["y"]) for e in self.placed(m)["events"] if self.aside(e["event"])}

    @functools.cache
    def aside(self, at):
        """Whether a script is one of those."""
        import snes_events as E
        shown = False
        for i in E.script(self.program.rom, (at & 0x3FFFFF) - 0x0A0000, 16):
            if i.name == "return":
                return shown
            if i.name == "if" and (to := i.args["event"]) != 0x5EB3:           # (the rest of it, elsewhere)
                if not self.aside(0x0A0000 + to):
                    return False
                shown = True
                continue
            if i.name in ("bit_set", "bit_clear") and i.args["bit"][0] < self.STORY or i.name not in ASIDE:
                return False
            shown |= i.name in ("obj_show", "obj_hide")
        return False

    def live(self, at):
        """Whether a trigger's script does anything now. It opens with its conditions ("if the raid is over: return")."""
        unknown = frozenset()
        for _ in range(16):
            at &= 0x3FFFFF
            op = self.rom[at]
            if op == 0xFE:
                return False
            if op in WHOSE:                                       # (its answers are the next tests' bits: not known here)
                at, unknown = at + 1, CASES
                continue
            if not 0xC0 <= op <= 0xCF:
                return True
            n = (op & 7) + 1
            tests = [self.rom[at + 1 + 2 * k] | self.rom[at + 2 + 2 * k] << 8 for k in range(n)]
            if any(t & 0x7FFF in TRANSIENT - ROOM - unknown for t in tests):
                return True                                       # (it asks for the action key, or where the party looks)
            known = [t for t in tests if t & 0x7FFF not in unknown]
            held = [bool(self.snes.rd(0x1E80 + ((t & 0x7FFF) >> 3)) >> (t & 7) & 1) == bool(t & 0x8000) for t in known]
            to = at + 1 + 2 * n
            settled = any(held) if op < 0xC8 else not all(held)
            if len(known) < n and not settled:
                return True
            if (any if op < 0xC8 else all)(held):
                at = 0xA0000 + int.from_bytes(self.rom[to:to + 3], "little")
            else:
                at = to + 3
        return True

    def reach(self, avoid=()):
        """{(x, y, level): (the state before, the way taken)} of everything the party can walk to, round `avoid`."""
        s = self.snes
        start = (*self.cell(), s.rd(0xB2))
        seen, todo = {start: None}, collections.deque([start])
        while todo:
            here = todo.popleft()
            if here != start and here[:2] in avoid:
                continue
            for way in range(4):
                then = self.step(*here, way)
                if then and then not in seen:
                    seen[then] = (here, way)
                    todo.append(then)
        return seen

    def path(self, goals, avoid=()):
        """The ways to take to the nearest of `goals` (cells), or None."""
        seen = self.reach(avoid - set(goals))
        at = next((n for n in seen if n[:2] in goals), None)
        if at is None:
            return None
        out = []
        while seen[at]:
            at, way = seen[at]
            out.append(way)
        return out[::-1]

    def walk(self, goals, avoid=frozenset(), what="", tries=40):
        """Walk to one of the cells for real. -> False when something else took the party on the way (it is busy)."""
        for _ in range(tries * 20):
            if self.busy() not in (None, "a step"):                # (somebody walked into the party)
                return False
            if self.cell() in goals:
                return True
            way = self.path(goals, avoid)
            if way is None and self.loose:                         # (through whoever stands there: up to him, and a word)
                self.through = True
                way = self.path(goals, avoid)
                self.through = False
                if way and not self.one(way[0], 12) and not self.busy():
                    self.frames(4, "a")
                    self.frames(12)
                if way:
                    continue
            if way is None:
                tries -= 1
                if tries <= 0:
                    raise Failed(f"no way to {what or sorted(goals)[:4]} from {self.cell()} on map {self.map()}")
                self.frames(30)                                    # (somebody who walks about may be in the way)
                continue
            for w in way:
                at = self.cell()
                if not self.one(w):
                    break
                if self.cell() == at or self.busy() not in (None, "a step"):
                    break
            if self.busy() not in (None, "a step"):
                self.frames(2)
                if self.busy():
                    return self.cell() in goals
        raise Failed(f"walks and never arrives at {what or sorted(goals)[:4]}")

    def tame(self):
        """The room's people leave it (a hack's own broken script would stop the SNES game when the party runs into them)."""
        s = self.snes
        for n in range(FIRST_NPC, FIRST_NPC + len(self.placed(self.map())["npcs"])):
            s.wr(OBJECT + STRIDE * n, s.rd(OBJECT + STRIDE * n) & 0x3F)
            for at in range(0x2000, 0x6000):
                if s.rd(at) == 2 * n:
                    s.wr(at, 0xFF)

    def across(self, goal):
        """Over a floor whose tiles come and go by a clock, each change with other cells that hurt: what comes next is looked
        at ahead, and the way goes only over what holds, a few steps between two changes."""
        s = self.snes

        def floor():
            hurts, level0, out = self.tripwires() - {goal}, s.rd(0xB2), {}
            near = [(self.cell()[0] + dx, self.cell()[1] + dy) for dx in range(-24, 25) for dy in range(-24, 25)]
            for x, y in near:
                if min(x, y) >= 0 and (x, y) not in hurts:
                    for level in {1, 2, level0}:
                        out[x, y, level] = [(then, way) for way in range(4) for then in [self.step(x, y, level, way)] if then and then[:2] not in hurts]
            return out

        def change():
            was = self.tripwires()
            for _ in range(60 * 10):
                self.quiet()
                self.frame()
                if self.tripwires() != was:
                    self.frames(2)
                    return True
            return False
        start, told, floors = s.state(), len(self.log), []
        for _ in range(4):
            if not change():
                break
            floors.append(floor())
        s.restore(start)
        self.frames(1)
        del self.log[told:]
        if not floors:
            raise Failed(f"no way to {goal}, and the floor stays as it is")
        turns = 2 if len(floors) > 2 and floors[0] == floors[2] else len(floors)
        first = (*self.cell(), s.rd(0xB2))
        queue, seen, n = [(1, 0, 0, first, ())], set(), 0                  # (the change it is after, the steps since, .., where, the ways of each)
        while queue:
            turn, steps, _, at, ways = heapq.heappop(queue)
            if at[:2] == goal:
                break
            if (at, turn % turns, steps) in seen or turn > 60:
                continue
            seen.add((at, turn % turns, steps))
            holds = floors[(turn - 1) % turns]
            for then, way in holds.get(at, ()) if steps < 7 else ():
                n += 1
                heapq.heappush(queue, (turn, steps + 1, n, then, (*ways, (turn, way))))
            if at in floors[turn % turns]:
                n += 1
                heapq.heappush(queue, (turn + 1, 0, n, at, ways))
        else:
            raise Failed(f"no way to {goal} from {first[:2]}, whatever the floor does")
        now = 0
        for turn, way in ways:
            while now < turn:
                if not change():
                    raise Failed("the floor stays as it is")
                now += 1
            if not self.one(way):
                raise Failed(f"held up at {self.cell()} on the way over to {goal}")

    def one(self, way, patience=40):
        """One step with the key held. -> whether the party moved."""
        at = self.cell()
        for _ in range(patience):
            self.quiet()
            self.frame(KEY[way])
            why = self.busy()
            if why == "a step" or self.cell() != at:               # (held any longer, a quick party takes the next cell too)
                break
            if why:
                return False
        else:
            return False
        for _ in range(40):
            if self.busy() != "a step":
                break
            self.quiet()
            self.frame()
        return True

    def quiet(self):
        """No random battle on the way: the counter that grows with each step stays at zero (on the hunt: full)."""
        self.snes.wr(0x1F6E, 0xFF * self.hunting), self.snes.wr(0x1F6F, 0xFF * self.hunting)

    # --- for the scout ----------------------------------------------------------------------------------------------
    STORY = 0x300                       # event bits from here on only show and hide people

    @functools.cached_property
    def program(self):
        import snes_events as E
        import event_layout
        rom = E.Rom(self.rom_path, E.US_DIALECT, E.Tables(), data=self.rom)
        event_layout.grow_code_ranges(rom)                           # (a mod's events go on in banks of their own)
        return E.Program(rom).walk_all()

    def promising(self, event):
        """Whether a script has something left to do for the story: a bit to change, a battle, another room, a gift, somebody
        who joins. The rest is talk."""
        import event_translate as T
        held = self.bits(0x1E80, 0xDC)
        for i in T.scene(self.program, (event & 0x3FFFFF) - 0x0A0000):
            if i.name in ("bit_set", "bit_clear"):
                bit = i.args["bit"][0]
                if bit not in TRANSIENT - ROOM and (bit in held) != (i.name == "bit_set"):
                    return True
            elif i.name in STORY:
                return True
        return False

    def offers(self, everything=False):
        """The targets within reach: a cell of each exit and event, the people. everything: those who only talk and the
        chests not opened yet too."""
        out = []
        if self.busy():
            return out
        if len(self.parties()) > 1:
            out.append("switch")
        p, wires = self.placed(self.map()), self.tripwires()
        if self.mode() == WORLD and self.riding():                  # (nothing is entered in the saddle, or from the air)
            return ["land"] + (["deck"] if self.riding() == 1 else []) + ([f"fly{x},{y}" for x, y in (e["tiles"][0] for e in p["exits"])] if self.riding() == 1 else [])
        if self.mode() == WORLD:
            for c in [tuple(e["tiles"][0]) for e in p["exits"]] + [(e["x"], e["y"]) for e in p["events"] if self.live(e["event"])]:
                if self.world_path(c, wires):
                    out.append(f"c{c[0]},{c[1]}")
            return list(dict.fromkeys(out))
        near = {c[:2] for c in self.reach(wires)}
        seen, sides = set(), collections.Counter(e["event"] for e in p["events"])      # (a plate's sides, for two parties to leave it by)
        for what, cells in [(("exit", k), e["tiles"]) for k, e in enumerate(p["exits"])] + [(e["event"], [(e["x"], e["y"])]) for e in p["events"] if self.live(e["event"])]:
            looks = self.pressed(what) if isinstance(what, int) else ()
            c = next((tuple(c) for c in cells if tuple(c) in near), None)
            if c and looks:                                        # (a wheel, a gap to jump: with the action key, each its own)
                todo = [tuple(c) for c in cells if tuple(c) in near]
                out += [t for c in todo for t in ([f"a{c[0] + STEP[w][0]},{c[1] + STEP[w][1]} side={FROM[w]}" for w in looks] if len(looks) < 4
                                                  else [f"a{c[0] + STEP[0][0]},{c[1] + STEP[0][1]}"]) if t not in out]
                continue
            ways = self.entered(what) if isinstance(what, int) else ()
            if c and ways:                                         # (a pipe, a ladder: for who walks into it)
                here = {n[:2] for n in self.reach(wires - {c})}
                out += [t for t in (f"c{c[0]},{c[1]} side={FROM[w]}" for w in ways if (c[0] - STEP[w][0], c[1] - STEP[w][1]) in here or c in near) if t not in out]
                continue
            if c and (what not in seen or "switch" in out and sides[what] < 6):
                seen.add(what)
                out.append(f"c{c[0]},{c[1]}")
        here = {n: self.object(n) for n in range(len(p["npcs"]))}
        out += [f"e{n}" for n, c in here.items() if c and near & set(self.beside(c)) and (everything or self.promising(p["npcs"][n]["event"]))]
        for n in range(FIRST_NPC - 2):                             # (characters of the story who aren't with the party)
            c, event = self.object(f"p{n}"), self.snes.rd16(0x0889 + STRIDE * n) | self.snes.rd(0x088B + STRIDE * n) << 16
            if c and not self.snes.rd(OBJECT + STRIDE * n) & 7 and near & set(self.beside(c)) and self.live(event) and (everything or self.promising(event)):
                out.append(f"p{n}")
        if not everything:
            return out
        taken = self.bits(0x1E40, 0x40)
        out += [f"a{c['x']},{c['y']}" for c in p["chests"] if c["bit"] not in taken and near & set(self.beside((c["x"], c["y"])))]
        return out

    def standing(self):
        """The room, the story's bits and where the party can go from there."""
        flags = self.bits(0x1E80, 0x60) - (TRANSIENT - ROOM)
        # (by what can be reached: a guard who steps aside opens the way on, and people who roam change nothing)
        part = (self.riding(), *(t for t in self.offers() if t[0] not in "ep"))
        return Standing((self.map(), part, frozenset(flags), tuple(self.party())), flags, ROOM)

    # --- a stop -----------------------------------------------------------------------------------------------------
    def object(self, who):
        """Person n of the room (n or "e<n>"), or character n of the story ("p<n>"): (x, y), or None when it isn't there."""
        n = int(str(who).lstrip("ep"))
        s, p = self.snes, STRIDE * (n if str(who)[0] == "p" else FIRST_NPC + n)
        if s.rd(OBJECT + p) & 0xC0 != 0xC0:
            return None
        return (s.rd16(0x086A + p) >> 4 & 0xFF, s.rd16(0x086D + p) >> 4 & 0xFF)

    def beside(self, cell, sides=range(4), counter=True):
        """{where the party stands: the way it looks} to act on the cell; over a counter too."""
        out = {}
        for way in sides:
            dx, dy = STEP[way]
            x, y = cell[0] - dx, cell[1] - dy
            if min(x, y) < 0:
                continue
            if counter and self.tile(x, y)[0] != WALL and self.tile(x, y)[0] & 7 == COUNTER:
                x, y = x - dx, y - dy
            out[x, y] = way
        return out

    def switch(self):
        """The next of the parties a scene split the characters into (the Y button)."""
        s = self.snes
        was = s.rd(0x1A6D) & 7
        for _ in range(20):
            self.frames(3, "y")
            self.frames(12)
            if s.rd(0x1A6D) & 7 != was:
                return
        raise Failed("no other party to switch to")

    def go(self, target, options=()):
        if target == "switch":
            return self.switch()
        if target == "veldt":
            return self.veldt()
        if target == "hunt":
            return self.hunt()
        if target.startswith("roam"):
            return self.roam(target, next((o[6:] for o in options if o.startswith("until=")), None))
        self.loose = "loose" in options
        if "tame" in options:
            self.tame()
        self.does, self.buys, self.bets, self.loses = does(options), buys(options), bets(options), "lose" in options
        if self.mode() == WORLD:
            return self.world_go(target, options)
        side = next((o[5:] for o in options if o.startswith("side=")), None)
        sides = range(4) if side is None else ({"below": UP, "left": RIGHT, "above": DOWN, "right": LEFT}[side],)
        wires = self.tripwires()
        if target[0] == "c":
            cell = tuple(int(v) for v in target[1:].split(","))
            if cell == self.cell():                               # (it stands there: off it, and on again)
                off = {n[:2] for n, b in self.reach(wires).items() if n[:2] != cell and n[:2] not in wires}
                if not off or not self.walk({min(off, key=lambda c: abs(c[0] - cell[0]) + abs(c[1] - cell[1]))}, wires):
                    raise Failed("the party can't step off the cell and on again")
            if side is not None:
                stand = set(self.beside(cell, sides, counter=False))
                if not self.path(stand, wires) and self.path({cell}, wires) and self.walk({cell}, wires, target):
                    for _ in range(40):                                    # (nothing leads in from there: it turns that way on the cell)
                        self.frame(KEY[sides[0]])
                        if self.busy():
                            return
                    raise Failed(f"nothing begins at {cell} for who looks {KEY[sides[0]]}")
                if self.walk(stand, wires, target) and self.one(sides[0]):
                    return
                raise Failed(f"no step onto {cell} from {side}")
            if "over" in options:
                return self.across(cell)
            here = self.map()
            for _ in range(30 if self.loose else 1):              # (a word with somebody in the way is no part of the stop)
                told = len(self.log)
                if self.walk({cell}, wires, target) or not self.loose:
                    return
                self.settle()
                if self.map() != here or self.cell() == cell:
                    return
                if not any(x[0] == "battle" for x in self.log[told:]):
                    del self.log[told:]
            raise Failed(f"kept from {target} by whoever stands there")
        for _ in range(40 if "loose" in options else 12):
            someone = target[0] in "ep"
            cell = self.object(target) if someone else tuple(int(v) for v in target[1:].split(","))
            if cell is None and self.loose and any(x[0] == "battle" for x in self.log):
                return "beaten"                                    # (an enemy that came along itself)
            if cell is None:
                raise Failed(f"absent {target}")
            if someone and ("person", *cell) not in self.log:
                self.log = [x for x in self.log if x[0] != "person"] + [("person", *cell)]     # (the last place counts: it may roam)
            stands = self.beside(cell, sides)
            if not self.walk(set(stands), wires, f"{target} at {cell}"):
                if "loose" not in options:
                    raise Failed(f"something else began on the way to {target}")
                self.settle()
                continue
            if someone and self.object(target) != cell:
                continue                                           # (it walked away meanwhile)
            way = stands[self.cell()]
            me = self.snes.rd16(0x0803)
            for _ in range(12):
                if self.snes.rd(me + 0x087F) == way:
                    break
                self.frame(KEY[way])
            self.frames(4)
            told = self.map(), self.cell(), len(self.log), self.bits(0x1E80, 0xDC) - TRANSIENT
            bits = self.bits(0x1E80, 0xDC) - TRANSIENT | self.bits(0x1E80, 0xDC) & ROOM
            self.frames(4, "a")
            for _ in range(5):                                     # (the press counts a few frames later)
                self.frames(4)
                now = self.object(target) if someone else cell
                if self.busy() or self.bits(0x1E80, 0xDC) - TRANSIENT | self.bits(0x1E80, 0xDC) & ROOM != bits or now is None or abs(now[0] - cell[0]) + abs(now[1] - cell[1]) > 1:
                    # (or a short event, over already: a switch, a thing picked up, which is put out of the way at once)
                    if target[0] == "a" and self.nothing(told):
                        break
                    moved = now is None or abs(now[0] - cell[0]) + abs(now[1] - cell[1]) > 2
                    return "answered" if moved or self.bits(0x1E80, 0xDC) & ROOM != bits & ROOM else None
        for _ in range(300 if target[0] == "a" else 0):                # (what answers may only pass by: a turtle to ride on)
            self.frames(2, "a")
            self.frames(2)
            if self.busy() and not self.nothing(told):
                return
        raise Failed(f"nothing answers at {target}")

    @functools.cache
    def drawn(self, event):
        """Whether a script draws lots."""
        import event_translate as T
        return any(i.name == "random_jump" for i in T.scene(self.program, (event & 0x3FFFFF) - 0x0A0000))

    def roam(self, target, until=None):
        """Through rooms whose ways on are drawn by lot, until all of `target` is done: roam404e0/e2 a word with those
        people of room 404 (the chests of a cave), roam405c23,19 until that cell is in reach (the way out, left to a stop
        of its own). until 7:22: or until the story's word 7 has come to 22 (enough of what they give). Each draw goes its own way and takes the same lots every time the tape is made, but what comes before
        changes them: a list of steps would be good for one tape only."""
        room, kind, rest = ROAM.match(target).groups()
        room, people = int(room), [f"{kind}{x}".replace("ee", "e") for x in rest.split("/")] if kind == "e" else []
        cell = tuple(int(v) for v in rest.split(",")) if kind == "c" else None
        used = collections.Counter()
        for _ in range(400):
            m = self.map()
            tiles = [(e["x"], e["y"]) for e in self.placed(m)["events"] if self.drawn(e["event"])]
            wires = self.tripwires()
            near = {n[:2] for n in self.reach(wires)}
            if m == room and cell in near:
                return
            if until and self.snes.rd16(0x1FC2 + 2 * int(until.split(":")[0])) >= int(until.split(":")[1]):
                return
            if m == room and people:
                who = next((e for e in people if (c := self.object(e)) and near & set(self.beside(c))), None)
                if who:
                    self.go(who, ("loose",))
                    people.remove(who)
                    self.settle()
                    continue
            if not people and cell is None:
                return
            tiles = [c for c in tiles if c in near]
            if not tiles:
                raise Failed(f"no drawn way on from {self.cell()} on map {m}")
            to = min(tiles, key=lambda c: (used[m, c], c))
            used[m, to] += 1
            self.walk({to}, wires, f"the draw at {to}")
            self.settle()
        raise Failed(f"400 draws and {target} isn't done")

    def nothing(self, before):
        """Whether the event that runs ends at once with all as it was: one that asks for something that isn't there just
        now (the turtle to jump on)."""
        for _ in range(12):
            if not self.busy():
                return before == (self.map(), self.cell(), len(self.log), self.bits(0x1E80, 0xDC) - TRANSIENT)
            self.frame()
        return False

    # --- the world map ----------------------------------------------------------------------------------------------
    PROPS = 0x2E9B14                    # EE/9B14: two bytes a tile, the World of Ruin's 0x200 on

    def ground(self, x, y):
        p = self.PROPS + 0x200 * (self.map() & 1) + 2 * self.snes.rd(0x10000 + ((y & 255) << 8 | x & 255))
        return self.rom[p] | self.rom[p + 1] << 8

    def world_path(self, goal, avoid):
        start = self.cell()
        seen, todo = {start: None}, collections.deque([start])
        while todo and goal not in seen:
            here = todo.popleft()
            for way, (dx, dy) in enumerate(STEP):
                then = here[0] + dx & 255, here[1] + dy & 255
                if then not in seen and not self.ground(*then) & 0x10 and (then == goal or then not in avoid):
                    seen[then] = (here, way)
                    todo.append(then)
        if goal not in seen:
            return None
        out, at = [], goal
        while seen[at]:
            at, way = seen[at]
            out.append(way)
        return out[::-1]

    def world_go(self, target, options):
        if target == "ride":
            ship = self.snes.rd(0x1F62), self.snes.rd(0x1F63)
            self.world_walk(ship, "the airship")
            for _ in range(6):
                self.frames(4, "a")
                self.frames(60)
                if self.busy() or self.riding() or self.mode() != WORLD:
                    self.settle()
                    return
            raise Failed(f"the airship at {ship} doesn't let the party aboard")
        if target == "deck":
            for _ in range(20):
                self.frames(4, "x")
                self.frames(60)
                if self.mode() != WORLD:
                    self.settle()
                    return
            raise Failed("the airship keeps the party at the wheel")
        if target == "land":
            for _ in range(20):
                self.frames(4, "b")
                self.frames(60)
                if not self.riding() or self.mode() != WORLD:
                    return
            raise Failed(f"the airship doesn't land at {self.cell()}")
        cell = tuple(int(v) for v in target.lstrip("cfly").split(","))
        if self.riding():
            return self.fly(cell)
        if cell == self.cell():
            free = next((w for w, (dx, dy) in enumerate(STEP) if not self.ground(cell[0] + dx, cell[1] + dy) & 0x10), None)
            if free is None or not self.one(free):
                raise Failed("the party can't step off the cell and on again")
        self.world_walk(cell, target)

    def world_walk(self, cell, what):
        here = self.map()
        for _ in range(400):
            way = self.world_path(cell, self.tripwires())
            if way is None:
                raise Failed(f"no way on foot to {what} from {self.cell()} on world map {here}")
            for w in way:
                if not self.one(w):
                    break
                if self.busy() or self.map() != here:
                    return
            if self.cell() == cell:
                self.frames(4)
                return
        raise Failed(f"walks and never arrives at {what}")

    def fly(self, cell):
        """The airship to a cell: turned until it heads there, then on. It glides after both, so each key is let go early."""
        s, still = self.snes, 0
        was = s.rd16(0x34), s.rd16(0x38), s.rd16(0x73)
        for n in range(60 * 120):
            px, py, head = s.rd16(0x34), s.rd16(0x38), s.rd16(0x73)
            wrap = lambda v: (v + 2048) % 4096 - 2048
            speed = math.hypot(wrap(px - was[0]), wrap(py - was[1]))
            spin = (head - was[2] + 180) % 360 - 180
            was = px, py, head
            if self.cell() == cell and speed < 0.5:
                still += 1
                self.frame()
                if still > 20:
                    return
                continue
            still = 0
            dx, dy = wrap(cell[0] * 16 + 8 - px), wrap(cell[1] * 16 + 8 - py)
            far = math.hypot(dx, dy)
            # (the heading counts against the clock from the top of the map)
            off = (math.degrees(math.atan2(-dx, -dy)) - head - spin * 9 + 180) % 360 - 180
            keys = []
            if n % 900 > 840:                                      # (circling it: away, and at it again)
                self.frame("a")
                continue
            if abs(off) > 4 and speed < 3 or abs(off) > 2 and far > 160:
                keys.append("left" if off > 0 else "right")
            if abs(off) < (12 if far > 160 else 6) and far > speed * 10 and not (far < 40 and s.frame % 10 > 2):
                keys.append("a")
            self.frame(*keys)
        raise Failed(f"flies and never arrives at {cell} (at {self.cell()})")
