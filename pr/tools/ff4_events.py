"""FF IV's front end for the kit's SNES event VM (plugin/PrKit/Events; docs/one-button-porting.md, phase 4).

The VM is game-free; this module gives it FINAL FANTASY IV (SNES, US "Final Fantasy II") as data, the way
tools/event_vm_data.py gives it FF6:

  dialect   FF IV's event commands (data/snes_event_dialect_ff4.json): sizes and operand places from the
            disassembly's script encoding (everything8215's ff4-en-rip.json, scriptEncoding.event), checked
            against it here, with the primitive each command calls. One-byte actor commands (object in the high
            nibble, action in the low: 00-BF NPC slots 0-11, C0-CF the party) are the dialect's byte_actions; EB
            (a block of `length` bytes run `count` times) is "block"; F8 (a yes/no line: "no" ends the event) is
            "ask"; DA (fade in or out, by the screen's state) is "fade_toggle". No ROM bytes.
  package   what one run needs, from a ROM (a mod's, at port time): the event code (the event script asset, up
            to its last event's end), the event id -> address table, the trigger and NPC case lists (FF IV's
            triggers and NPCs name a list of "event switches that must hold -> event id" cases, not an event:
            the package's "entries", keyed TRIGGER_BASE + script / NPC_BASE + NPC id), dialogue ids, PR rooms
            and their trigger objects (data/snes_tile_alignment_ff4.json: SNES cell = PR cell + offset), NPC
            entities, warps to PR arrival points, formations -> PR parties, and PR ops for commands the host has
            no primitive for (party joins and leaves: the PR's own SysCalls).

FF IV's event state: event switches 0-255 are VM bits 0-255; NPC switches (NPC ids 0-511) are bits 256-767. A map's
NPC slot n is event object n. NPC lists, NPC scripts and NPC switches come in two banks of 256: the second is for maps
256 and up and for the maps whose own properties say so (Rom.second_bank); on the overworld the last room's properties
alone say it. Battles have their two banks by the map's number alone.

Dialogue ids (the dialect's operand adjustments make them): event dialogue 1 = 0-511 (F0, F1 = 256+, F8), event
dialogue 2 = 0x1000+, battle = 0x8000+, map dialogue = 0x10000 + map * 256 + n (EF; EE indexes the talking NPC's
own list, which its NPC script carries after its cases).

    .venv/Scripts/python tools/ff4_events.py dialect
    .venv/Scripts/python tools/ff4_events.py package [ROM|.ips] [--own all|changed|1,2] [--out build/event_vm/ff4_vanilla.json]
    .venv/Scripts/python tools/ff4_events.py coverage [ROM|.ips]     (commands reached, by primitive)

A port calls package(mod_bytes, name, vanilla=..., dialog_key=...) and writes it beside the port as
event_vm.json with this dialect as event_dialect.json (SnesEventHost reads whatever the package names).
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff4_layout as FL  # noqa: E402
import ff4_worlds  # noqa: E402
import ff4snes as F4  # noqa: E402
import snes_event_common as C  # noqa: E402
import snes_native_scripts  # noqa: E402
import snes_rip as R  # noqa: E402
from snes_event_common import LONG_OPS, relocated, write_json, pr_op as _op  # noqa: E402,F401

PR_ROOT = os.path.dirname(HERE)
DATA = os.path.join(PR_ROOT, "data")
OUT = os.path.join(PR_ROOT, "build", "event_vm")
VERSION = 1
GAME = "ff4"
GAME_DIR = os.path.join(PR_ROOT, "games", "ff4", "vanilla")
FE = C.FrontEnd(sys.modules[__name__], own_default="all", dialect_source="the rip")

TRIGGER_BASE = 0x100000        # entry address of trigger script k
NPC_BASE = 0x200000            # entry address of NPC script n (0-511)
NPC_BIT = 0x100                # NPC switch n = VM bit NPC_BIT + n
PARTY = 0x0C                   # the party's object slot (C0-CF actor commands)
DLG_EVENT2 = 0x1000
DLG_BATTLE = 0x8000
DLG_MAP = 0x10000
MAP_BANK = 256                 # maps 256 and up: the second NPC, battle and layout bank
WORLD = {0xFB: 0, 0xFC: 1, 0xFD: 2}    # map bytes for the overworld, underground, moon
WORLD_MAP = 0x1FB              # SNES map of the overworld (world n: WORLD_MAP + n), as the alignment numbers them
ROOM_CELLS = 32                # a room's width and height
MAP_COUNT = 384                # rooms with properties (the last is empty in the original; a mod can have one there)
MAP_PROPS = 0x159C84           # their properties, 13 bytes each: 3 = the NPC list, 7 = the song, 10 bit 7 = the second
MAP_PROP_SIZE = 13             # NPC bank, 12 = the first of its chests in the chest numbers
MOON_SIZE = 64                 # cells across the third world
PARTY_STEPS = {0xC0: (0, -1), 0xC1: (1, 0), 0xC2: (0, 1), 0xC3: (-1, 0)}       # an event's steps of the party
NPC_SLOTS = 12                 # the objects an event can name (00-BF)
NPC_SPRITES = 0x12F000         # each NPC id's sprite (LoadNPCGfx)
EVENT_TEXT2 = 0x13A700, 0x13A500       # event dialogue 2: its text and its pointers
NEW_GAME = 0x12F200, 64, 0x12F240, 32  # a new game's NPC switches and event switches: address, bytes


# --- dialect -------------------------------------------------------------------------------------------------------

def _a(key, **mods):
    return [key, "b", mods] if mods else [key, "b"]


# The sound program steps a fading song's volume (0-FFFF) every 4.5 ms (timer 0 = 24h of 8 kHz): a song's end (D8, sound
# command 85) and its slow start (EA, 04) by 70h a step; the scenes FD 3D to half (87) and FD 3E up again (89) by 38h.
STEP_SECONDS = 0x24 / 8000
SONG_FADE = round(0x10000 / 0x70 * STEP_SECONDS * 60.0988)
SONG_SCENES = {0x3D: 0.5, 0x3E: 1.0}
SCENE_FADE = round(0x8000 / 0x38 * STEP_SECONDS, 2)

# code -> (name, primitive, args): the kit's reading of each command (the rip gives sizes and operand places; the
# handlers in the disassembly's field/event.asm give what they do)
OPS = {
    0xD0: ("shake", "shake", []),
    0xD1: ("flash", "flash", []),
    0xD2: ("mosaic", "mosaic", [_a("frames", at=0, mask=0, add=64)]),
    0xD3: ("moon_travel", "unsupported", []),
    0xD4: ("fat_chocobo", "unsupported", []),
    0xD5: ("secret_door", "open_door", []),
    0xD6: ("jolt", "shake", [_a("frames", at=0, mask=0, add=2)]),       # (two frames, the picture up half the time)
    0xD7: ("speed_toggle", "party_hurry", []),
    0xD8: ("song_fade_out", "song_stop", [_a("fade_frames", at=0, mask=0, add=SONG_FADE)]),
    0xD9: ("namingway", "naming", []),
    0xDA: ("fade_toggle", "fade_toggle", []),
    0xDB: ("status_toggle", "party_status", [_a("status")]),
    0xDC: ("inn", "offer", [_a("price")]),
    0xDD: ("char_graphics", "party_look", [_a("gfx")]),
    0xDE: ("hp_restore", "party_restore", [_a("amount", mul=10)]),
    0xDF: ("mp_restore", "party_restore", [_a("amount", mul=10)]),
    0xE0: ("item_add", "item", [_a("item")]),
    0xE1: ("item_take_all", "item", [_a("item")]),   # the whole stack, else out of the hand of who holds it
    0xE2: ("spell_learn", "spell", [_a("list"), _a("spell")]),
    0xE3: ("status_keep", "party_status", [_a("status")]),
    0xE4: ("status_set", "party_status", [_a("status")]),
    0xE5: ("gil_add", "gil", [_a("gil", mul=100)]),
    0xE6: ("gil_remove", "gil", [_a("gil", mul=100)]),
    0xE7: ("party_add", "party_add", [_a("char", add=-1)]),
    0xE8: ("party_remove", "party_remove", [_a("char", add=-1)]),
    0xE9: ("wait_frames", "wait", [_a("frames", mul=8)]),
    0xEA: ("song_fade_in", "song", [_a("song"), _a("fade_frames", at=0, mask=0, add=SONG_FADE)]),
    0xEB: ("block", "block", [_a("count"), _a("length")]),
    0xEC: ("battle", "battle", [_a("pack", map_bank=[MAP_BANK, 256, WORLD_MAP])]),
    0xED: ("shop", "shop", [_a("shop")]),
    0xEE: ("npc_line", "message", [_a("dlg", npc_list=True, map_shift=8, add=DLG_MAP)]),
    0xEF: ("map_line", "message", [_a("dlg", map_shift=8, add=DLG_MAP)]),
    0xF0: ("line", "message", [_a("dlg")]),
    0xF1: ("line_hi", "message", [_a("dlg", add=256)]),
    0xF2: ("bit_set", "event_bit", [_a("bit")]),
    0xF3: ("bit_clear", "event_bit", [_a("bit")]),
    0xF4: ("npc_bit_set", "event_bit", [_a("bit", add=NPC_BIT, map_set=["second_bank", 256])]),
    0xF5: ("npc_bit_clear", "event_bit", [_a("bit", add=NPC_BIT, map_set=["second_bank", 256])]),
    0xF6: ("line2", "message", [_a("dlg", add=DLG_EVENT2)]),
    0xF7: ("item_select", "item_ask", [_a("item"), *(_a(k, at=0, mask=0, add=v) for k, v in
                                                     (("wrong", 0x14), ("keep_from", 0xEC), ("keep_to", 0xFD)))]),
    0xF8: ("ask", "ask", [_a("dlg", add=256)]),
    0xF9: ("tint", "tint_toggle", [_a("red", at=1, mask=0x20), _a("green", at=1, mask=0x40), _a("blue", at=1, mask=0x80),
                                   _a("level", at=1, mask=0x0F, mul=2), _a("frames", at=1, mask=0x10, shift=4, mul=7, add=1)]),
    0xFA: ("song", "song", [_a("song")]),
    0xFB: ("sound", "sound", [_a("sound")]),
    0xFC: ("fc", "unsupported", [_a("value")]),
    0xFD: ("cinematic", "unsupported", [_a("cinematic")]),
    0xFE: ("map", "warp", [_a("map", at=1, plus=[[4, 0x80, 256]], means={str(k): 0x100 + k for k in WORLD}),
                           _a("x", at=2, mask=0x3F, whole_if=[1, min(WORLD)]), _a("dir", at=2, mask=0xC0, shift=6),
                           _a("y", at=3), _a("vehicle", at=4, mask=0x1F), _a("fades", at=4, mask=0x20, shift=5),
                           _a("flags", at=4, mask=0x60)]),
    0xFF: ("end", "end", []),
}

# More of a command's row. "no_after": a yes/no line answered "no" goes on after the next byte of this value ("no_from"
# bytes past the command), whatever command that byte belongs to (FindEventTerminator)
# the status byte's bits -> the PR's conditions (ConditionType): poison, darkness, silence, pig, mini, toad, stone, a fall
STATUSES = [10, 9, 6, 403, 401, 402, 11, 5]
ALL_OF_IT = 0xFE * 10           # DE and DF: all the HP or MP there is
INN_PRICES = 0x00EA83, 9        # DC's prices (InnGilTbl)
INN_LINES = {"ask": 0x1A, "refused": 0x1B, "poor": 0x19, "paid": -1}
SCENES = 0x41                    # FD's scenes
NAMING = "ネミングウェイ"        # the PR's own naming window

ROW_EXTRA = {0xF8: {"no_after": 0xFF, "no_from": 1},
             0xDB: {"statuses": STATUSES}, 0xE3: {"statuses": STATUSES}, 0xE4: {"statuses": STATUSES},
             0xDE: {"full": ALL_OF_IT}, 0xDF: {"full": ALL_OF_IT},
             # the scenes that end with the screen black ($80 = 0, where the next DA fades in; field/special.asm), or lit
             0xFD: {"leaves_dark": [0x00, 0x01, 0x04, 0x09, 0x0E, 0x14, 0x17, 0x18, 0x27, 0x2B, 0x32, 0x40], "leaves_lit": [0x2C]}}

# Rows for commands a mod adds (its own handler in the command table), by the handler's shape (extensions()):
#  skip_if  the handler reads its operand byte, tests that event switch and moves the script pointer ($09D3): skip
#           `skip` bytes when switch (b & 7F) is clear (b < 80) or set (b >= 80). A known mod's FC is one; it ends the
#           event instead when the last fight was lost ("lost_ends").
EXT_EXTRA = {"skip_if": {"lost_ends": True}}
EXT_ROWS = {
    "skip_if": ("skip_if", "skip_if", [_a("bit", at=1, mask=0x7F), _a("set", at=1, mask=0x80, shift=7), _a("skip", at=2)], 3),
}

DIRS = ["up", "right", "down", "left"]
# the low nibble of an NPC's action byte (00-BF) and of the party's (C0-CF): field/event.asm _00e35f / _00e4a9
NPC_ACTIONS = [["move", 0, 1], ["move", 1, 1], ["move", 2, 1], ["move", 3, 1],
               ["face_up"], ["face_right"], ["face_down"], ["face_left"],
               ["toggle"], ["jump"], ["spin"], ["spin_fast"], ["pose", 5], ["pose", 4], ["pose", 6], ["pose", 7]]
# frames: an action of an NPC of the slowest pace, a step of the party, one after D7; the poses' looks in the remaster
ACTORS = {"npc": 64, "party": 16, "party_fast": 8,
          "poses": {"4": ["HandUp", 0], "5": ["HandUp", 1], "6": ["LookDown", 0], "7": ["Down", 0]}}
PARTY_ACTIONS = [["move", 0, 1], ["move", 1, 1], ["move", 2, 1], ["move", 3, 1],
                 ["face_up"], ["face_right"], ["face_down"], ["face_left"],
                 ["hide"], ["show"], ["pose", 5], ["pose", 4], ["pose", 6], ["pose", 7],
                 ["walk_anim_toggle"], ["spin_toggle"]]


def rip_lengths(rip=None):
    """{opcode: length} of FF IV's event commands as the disassembly's script encoding gives them."""
    rip = rip or R.Rip.load(R.default_rip_path(F4.GAME))
    out = {}
    for c in rip.doc["scriptEncoding"]["event"]["command"].values():
        op = c.get("opcode")
        ops = op if isinstance(op, list) else [op]
        for o in ops:
            if o == "default" or o is None:
                continue
            o = str(o)
            if "-" in o:
                a, b = (int(x, 16) for x in o.split("-"))
                codes = range(a, b + 1)
            else:
                codes = [int(o, 0)]
            for k in codes:
                if c.get("length") is not None:
                    out[k] = int(c["length"])
    return out


def dialect(ext=None):
    """FF IV's event dialect (a dict, the VM's format); ext: {code: EXT_ROWS key} for a mod's own commands."""
    lengths = rip_lengths()
    ops = {}
    for code, (name, prim, args) in sorted(OPS.items()):
        size = lengths.get(code, 1)
        if code == 0xFF:
            size = 1
        ops[f"{code:02X}"] = {"name": name, "flow": "end" if prim == "end" else "next", "cls": "", "prim": prim,
                              "size": size, "args": args, **ROW_EXTRA.get(code, {})}
    for code, kind in sorted((ext or {}).items()):
        name, prim, args, size = EXT_ROWS[kind]
        ops[f"{code:02X}"] = {"name": name, "flow": "next", "cls": "mod", "prim": prim, "size": size, "args": args,
                              **EXT_EXTRA.get(kind, {})}
    return {
        "game": "ff4", "version": VERSION,
        "address_bank": 0, "dialog_mask": 0xFFFFFF,
        "bit_count": NPC_BIT + 512 + 0x20,         # (the last: the port's own, ff4_cinematics)
        "case_first_bit": -1, "word_count": 1, "battle_lost_bit": -1,
        "frame_rate": 60.0988,
        # no object queues; the party is object 12 (C0-CF), NPC slots 0-11
        "queue": {"first": -1, "last": -1, "party_first": 12, "camera": -1, "npc_first": 0},
        # the overworld keeps the NPC bank of the room the party left; the other worlds have the second
        "map_set_keeps": [WORLD_MAP],
        # a trigger fires once the party has stood on a cell without one since the last ($D6): an event a step started
        # doesn't start the trigger its warp lands on, a talk's does
        "trigger_rearms": True, "talk_turns_back": True, "npc_switches_at_load": True, "party_stays_hidden": True,
        # the remaster's own events play in the field's Event state (no minimap, menu hint or talk bubble)
        "event_state": True,
        # a room an event warps to is seen once the event has set it up, and stays black where the SNES's does
        "rooms_open_black": True,
        # a map an event loads doesn't start its song
        "event_keeps_song": True,
        "actions": {"dirs": DIRS},
        "byte_actions": {"first": 0x00, "last": 0xCF, "obj_shift": 4, "action_mask": 0x0F,
                         "tables": {"default": NPC_ACTIONS, "12": PARTY_ACTIONS}},
        "actors": ACTORS,
        "ops": ops,
    }


def check_dialect(d=None):
    """Every command the rip sizes has a row of the same size, and the rip's operand places agree."""
    d = d or dialect()
    lengths = rip_lengths()
    bad = [f"{k:02X}: rip {v}, dialect {d['ops'].get(f'{k:02X}', {}).get('size')}"
           for k, v in lengths.items() if k >= 0xD0 and d["ops"].get(f"{k:02X}", {}).get("size") != v]
    return bad


# --- reading a ROM ----------------------------------------------------------------------------------------------------

def size_at(code, pos, dl):
    """A command's size at pos (bytes code[pos:]) by the dialect, or None."""
    op = code[pos]
    if op <= dl["byte_actions"]["last"]:
        return 1
    row = dl["ops"].get(f"{op:02X}")
    if row is None:
        return None
    return row["size"]


def no_target(code, pos):
    """Where the event goes on after "no" to the yes/no line (F8) at pos, or None: past the next FF, looked for from the
    second byte after the command (field/event.asm FindEventTerminator)."""
    x = ROW_EXTRA[0xF8]
    j = code.find(bytes([x["no_after"]]), pos + 2 + x["no_from"])
    return j + 1 if j >= 0 else None


def branch_reach(code, pos, op, n):
    """The furthest address a branching command can go on at, or None: "no" to a yes/no line, and a mod's skip_if."""
    if op == 0xF8:
        return no_target(code, pos)
    if op == 0xFC and n == 3:
        return pos + 3 + code[pos + 2]
    return None


walk = FE.walk


def is_actor(op):
    return op <= 0xCF


def cases(raw, npc=False):
    """A trigger or NPC script -> ([(conds [(bit, set)], event)], the NPC's own texts). FF IV's ExecTriggerScript /
    ExecNPCScript: a case is switch bytes (FE n: n set; n: n clear) then FF event; an NPC script's texts follow its
    last case's event (the last FF of the script)."""
    raw = bytes(raw)
    texts = []
    if npc and 0xFF in raw:
        last = raw.rindex(0xFF)
        texts = list(raw[last + 2:])
        raw = raw[:last + 2]
    out, conds, i = [], [], 0
    while i < len(raw):
        c = raw[i]
        if c == 0xFE and i + 1 < len(raw):
            conds.append((raw[i + 1], True))
            i += 2
        elif c == 0xFF:
            out.append((conds, raw[i + 1] if i + 1 < len(raw) else 0))
            conds = []
            i += 2
        else:
            conds.append((c, False))
            i += 1
    return out, texts


def can_fail(cs):
    """Whether some state of the switches a case list reads makes every one of its cases fail."""
    bits = sorted({b for conds, _e in cs for b, _set in conds})
    if not cs or any(not conds for conds, _e in cs):
        return False
    for n in range(1 << len(bits)):
        on = {b: bool(n >> k & 1) for k, b in enumerate(bits)}
        if not any(all(on[b] == want for b, want in conds) for conds, _e in cs):
            return True
    return False


# The tables an event run reads: (name, pointer table, data base, count). A mod may move any of them; where the
# field code reads it says where it is now (relocated()).
TABLES = {
    "eventScript": (0x128000, 0x128200, 256),
    "triggerScript": (0x12F260, 0x12F460, 256),
    "npcScript": (0x139800, 0x139C00, 512),
    "npcProperties": (0x138000, 0x138300, 384),
    "mapTriggers1": (0x158000, 0x158300, 256),
    "mapTriggers2": (0x158200, 0x158300, 128),
}


DISPATCH = bytes.fromhex("e9d0643e0a263e853da63dbd")    # sbc #$d0; stz $3e; asl; rol $3e; sta $3d; ldx $3d; lda tbl,x


def extensions(mod, van):
    """({code: EXT_ROWS key}, [notes]) for the commands whose handler a mod changed: a new handler in the command table
    whose shape is a known kind becomes that row; the rest are listed."""
    i = van.find(DISPATCH, 0, 0x8000)
    if i < 0 or mod[i:i + len(DISPATCH)] != DISPATCH:
        return {}, ["the event command dispatch isn't vanilla's: no extensions read"]
    tbl = (van[i + len(DISPATCH)] | van[i + len(DISPATCH) + 1] << 8) & 0x7FFF
    ext, notes = {}, []
    for k in range(48):
        a = van[tbl + 2 * k] | van[tbl + 2 * k + 1] << 8
        b = mod[tbl + 2 * k] | mod[tbl + 2 * k + 1] << 8
        code = 0xD0 + k
        h = mod[b & 0x7FFF:(b & 0x7FFF) + 0x90] if b else b""
        if a != b and code not in (0xEB,):        # EB runs in ExecEvent itself: its entry is never read
            if bytes.fromhex("8dd309") in h and bytes.fromhex("add609") in h:
                ext[code] = "skip_if"
                notes.append(f"{code:02X}: the mod's own command (handler {b:04X}): skip_if")
            else:
                notes.append(f"{code:02X}: the mod's own handler {b:04X}, not a known kind: unsupported")
        elif a and van[a & 0x7FFF:(a & 0x7FFF) + 12] != mod[a & 0x7FFF:(a & 0x7FFF) + 12]:
            notes.append(f"{code:02X}: handler {a:04X} patched in place (read as vanilla's)")
    return ext, notes


def lorom(addr):
    return ((addr >> 16) & 0x7F) * 0x8000 + (addr & 0x7FFF)


SPELL_LISTS = 0x1560, 24, 13    # the party's spell lists in RAM: address, spells in one, lists
COPY = re.compile(rb"\xBF(...)\x9D(..)\xE8\xE0(..)\xD0", re.S)       # LDA long,X / STA abs,X / INX / CPX # / BNE


def list_written(data, code):
    """(spell list, [its spells]) that a piece of the mod's code writes whole from a table in the ROM, or None."""
    first, size, lists = SPELL_LISTS
    for m in COPY.finditer(code):
        to, n = (int.from_bytes(m.group(k), "little") for k in (2, 3))
        if n == size and (to - first) % size == 0 and 0 <= to - first < size * lists:
            at = lorom(int.from_bytes(m.group(1), "little"))
            return (to - first) // size, [s for s in data[at:at + n] if s]
    return None


class Rom:
    """One FF IV ROM's event data, its tables found where its own field code reads them (vanilla's places from the rip)."""

    def __init__(self, data, vanilla=None):
        self.g = F4.Game(data)
        self.img = self.g.img
        self.data = data = self.img.data
        self.van = van = vanilla if vanilla is not None else data
        self.ext, self.notes = extensions(data, van) if vanilla is not None else ({}, [])
        self.dl = dialect(self.ext)
        self.at = {}
        for name, (ptr, base, count) in TABLES.items():
            self.at[name] = (relocated(data, van, ptr), relocated(data, van, base), count)
        self.moved = {k: [f"{v[0]:06X}", f"{v[1]:06X}"] for k, v in self.at.items() if v[:2] != TABLES[k][:2]}
        ptr, base, count = self.at["eventScript"]
        lo = lorom(base)
        self.lo = lo
        self.events = [self.word(lorom(ptr) + 2 * k) for k in range(count)]
        # the code: from the script's base to the last event's end (offsets are 16-bit: within 64 KB of the base)
        window = data[lo:lo + 0x10000]
        end = 0
        for s in self.events:
            w = walk(window, s, self.dl)
            if w:
                p, _op, n = w[-1]
                end = max(end, p + max(n, 1))
        self.code = bytes(window[:end])

    def scene_lists(self):
        """{FD's number: (spell list, [spells])}: the scenes that end in code of the mod's which fills a spell list."""
        d, van = self.data, self.van
        i = van.find(DISPATCH, 0, 0x8000)
        if i < 0 or d is van:
            return {}
        handler = self.word((self.word(i + len(DISPATCH)) & 0x7FFF) + 2 * (0xFD - 0xD0)) & 0x7FFF
        table = self.word(d.index(b"\xBD", handler) + 1) & 0x7FFF               # LDA table,X
        starts = {k: self.word(table + 2 * k) & 0x7FFF for k in range(SCENES)}
        out = {}
        for k, at in starts.items():
            end = min((a for a in starts.values() if a > at), default=at + 0x200)
            for p in range(at, end):
                if d[p] in (0x5C, 0x22) and d[p:p + 4] != van[p:p + 4]:         # (a jump the mod put there)
                    to = lorom(int.from_bytes(d[p + 1:p + 4], "little"))
                    if to + 0x40 <= len(d) and (row := list_written(d, d[to:to + 0x40])):
                        out[k] = row
        return out

    def word(self, off):
        return self.data[off] | self.data[off + 1] << 8

    def records(self, name):
        """[(start, end)] file offsets of a pointer table's records, each up to where the next pointer goes, as the game
        reads them: of two pointers to one place the first is an empty record. Where the next pointer goes back, a
        record ends at the next start further on; the last one of the data ends with vanilla's asset, or (a mod wrote
        past that) with its first case, the least a list can be."""
        ptr, base, count = self.at[name]
        b = lorom(base)
        # (map triggers 1 and 2 are one table of the game's code, in two halves of the rip)
        shared = [(p2, c2) for p2, b2, c2 in self.at.values() if b2 == base]
        starts = [b + self.word(lorom(ptr) + 2 * k) for k in range(count)]
        after = [b + self.word(lorom(p2)) for p2, _c in shared if p2 == ptr + 2 * count]
        bounds = sorted({b + self.word(lorom(p2) + 2 * k) for p2, c2 in shared for k in range(c2)})
        asset_end = max(self.img.rip.span(n)[1] for n, v in TABLES.items() if v[1] == base) if base == TABLES[name][1] else 0
        out = []
        for s, e in zip(starts, starts[1:] + (after or [None])):
            if e is None or e < s:
                e = next((x for x in bounds if x > s), None) or (asset_end if s < asset_end else self.data.find(b"\xff", s) + 2)
            out.append((s, e))
        return out

    # --- maps ---

    @lru_cache(maxsize=None)
    def map_props(self):
        """[13 bytes] of every room's properties, where the ROM's own loader reads them."""
        a = lorom(relocated(self.data, self.van, MAP_PROPS))
        return [bytes(self.data[a + MAP_PROP_SIZE * m:a + MAP_PROP_SIZE * (m + 1)]) for m in range(MAP_COUNT)]

    def inn_price(self, k):
        """An inn's price, by DC's operand."""
        a = lorom(relocated(self.data, self.van, INN_PRICES[0]))
        return int.from_bytes(self.data[a + 2 * k:a + 2 * k + 2], "little") if k < INN_PRICES[1] else 0

    @lru_cache(maxsize=None)
    def second_bank(self):
        """{SNES map}: the maps whose NPC list, scripts and switches are the second 256's: the maps from 256 up, the maps
        with bit 7 of property byte 10, and the worlds below and above."""
        return frozenset({m for m, p in enumerate(self.map_props()) if m >= MAP_BANK or p[10] & 0x80} | {WORLD_MAP + 1, WORLD_MAP + 2})

    def chest_rows(self, m):
        """How many of room m's trigger rows are chests: they come first, and the next room's first chest number says how
        many there are (property byte 12)."""
        props = self.map_props()
        return (props[m + 1][12] - props[m][12]) & 0xFF if m + 1 < len(props) else 0

    def _case_lists(self, name, npc=False):
        """[(cases, texts)] of a table of case lists. A list whose cases can all fail runs what the game's loop then
        reads as its event: the byte after the last case (an NPC's first text, or the next list's first byte)."""
        out = []
        for s, e in self.records(name):
            if e <= s:              # an empty list: the game reads on into the next one
                e = next((x for t, x in self.records(name) if t == s and x > s), s)
            cs, texts = cases(self.data[s:e], npc=npc)
            if can_fail(cs):
                past = texts[0] if texts else self.data[e]
                cs = cs + [([], past)]
            out.append((cs, texts))
        return out

    @lru_cache(maxsize=None)
    def triggers_scripts(self):
        return self._case_lists("triggerScript")

    @lru_cache(maxsize=None)
    def npc_scripts(self):
        return self._case_lists("npcScript", npc=True)

    @lru_cache(maxsize=None)
    def npc_rows(self):
        """{room: [(slot, npc id 0-511, x, y, flags, looks)]} as InitNPCs reads them: the list its properties name, up to a 0
        NPC byte. flags: the bits above the x, looks: the row's last byte."""
        recs, out = self.records("npcProperties"), {}
        for m, p in enumerate(self.map_props()):
            bank = MAP_BANK if m in self.second_bank() else 0
            rows, j = [], recs[p[3] + bank][0] if p[3] + bank < len(recs) else None
            while j is not None and self.data[j] and len(rows) < NPC_SLOTS:
                n, x, y, look = self.data[j:j + 4]
                rows.append((len(rows), n + bank, x & 0x3F, y, x & 0xC0, look))
                j += 4
            out[m] = rows
        return out

    @lru_cache(maxsize=None)
    def npcs(self):
        """{room: [(slot, npc id 0-511, x, y)]}."""
        return {m: [r[:4] for r in rows] for m, rows in self.npc_rows().items()}

    @lru_cache(maxsize=None)
    def npc_sprites(self):
        """{room: {slot: sprite}}."""
        a = lorom(relocated(self.data, self.van, NPC_SPRITES))
        return {m: {r[0]: self.data[a + r[1]] for r in rows} for m, rows in self.npc_rows().items()}

    @lru_cache(maxsize=None)
    def map_triggers(self):
        """{map: [(x, y, kind, a, b, c)]}: kind "event" (a = trigger script), "chest", "exit" (a = map, b = x, c = y).
        The rooms, and the worlds (WORLD_MAP + n), whose triggers only a party on foot sets off."""
        out = {}
        for asset, base in (("mapTriggers1", 0), ("mapTriggers2", MAP_BANK)):
            for k, (s, e) in enumerate(self.records(asset)):
                rows = self._trigger_rows(s, e, base)       # (the last map's list has no next one to end it: what follows isn't rows)
                out[base + k] = rows if all(max(r[:2]) < ROOM_CELLS for r in rows) else []
        for w, (s, e) in enumerate(self.world_records()):
            out[WORLD_MAP + w] = self._trigger_rows(s, e, MAP_BANK if w else 0)
        return out

    def _trigger_rows(self, s, e, bank):
        rows = []
        for j in range(s, e - 4, 5):
            x, y, mm, b3, b4 = self.data[j:j + 5]
            if mm == 0xFF:
                rows.append((x, y, "event", b3, 0, 0))
            elif mm == 0xFE:
                rows.append((x, y, "chest", b3, b4, 0))
            elif mm >= 0xFB:
                rows.append((x, y, "exit", 0x100 + mm, b3, b4))     # a world map: 0x1FB-0x1FD
            else:
                rows.append((x, y, "exit", mm + bank, b3 & 0x3F, b4))
        return rows

    @lru_cache(maxsize=None)
    def world_records(self):
        """[(start, end)] of the three worlds' trigger lists. The code that reads them: lda $1700; asl; tax; lda f:ptrs,x
        ... ldx $3d; lda f:rows,x; cmp $1706. The last list ends with its bank, or at a row off its world."""
        at = self.data.find(bytes.fromhex("ad00170aaabf"), 0, 0x8000)
        rows = self.data.find(bytes.fromhex("a63dbf"), at)
        ptr, base = (lorom(int.from_bytes(self.data[i:i + 3], "little")) for i in (at + 6, rows + 3))
        starts = [base + self.word(ptr + 2 * w) for w in range(len(WORLD))]
        end, bank_end = starts[-1], (base // 0x8000 + 1) * 0x8000
        while end + 5 <= bank_end and max(self.data[end:end + 2]) < MOON_SIZE and any(self.data[end:end + 5]):
            end += 5
        return list(zip(starts, starts[1:] + [end]))

    def init_bits(self):
        """The switches a new game starts with, as VM bits from 0: event switches, then NPC switches (InitEventSwitch,
        InitNPCSwitch)."""
        npc_at, npc_n, ev_at, ev_n = NEW_GAME
        npc, ev = (lorom(relocated(self.data, self.van, a)) for a in (npc_at, ev_at))
        return bytes(self.data[ev:ev + ev_n]) + bytes(self.data[npc:npc + npc_n])

    def dialogue(self):
        """{dialogue key: text}, event dialogue 2 from where the ROM's own code reads it."""
        out = dict(self.g.dialogue())
        base, ptr = (relocated(self.data, self.van, a) for a in EVENT_TEXT2)
        if (base, ptr) != EVENT_TEXT2:
            codec = self.img.codec(self.img.rip.spec("eventDialog2")["assembly"].get("encoding", "nullTerminated"))
            for n in range(256):
                s = e = lorom(base) + self.word(lorom(ptr) + 2 * n)
                while (e := self.data.find(b"\0", e)) > s and self.data[e - 1] in (3, 4):
                    e += 1          # (a parameter of the byte before it, not the end)
                out["event2", n] = codec.decode(self.data[s:e])
        return out

    def lines_past(self, listed):
        """{("map", map, line): text}: the lines that events show of a map whose own list is shorter (EF). The ROM counts
        ends from the map's first line, so it goes on into what is stored behind them: the next map's lines, or an empty
        one (nothing to show). listed: dialogue()'s."""
        spec = self.img.rip.spec("mapDialog")
        codec = self.img.codec(spec["assembly"]["assembly"].get("encoding", "nullTerminated"))
        starts, stop = [s for s, _e in self.img.offsets("mapDialog")], self.img.rip.span("mapDialog")[1]
        out, lines = {}, {}
        for m, events in map_events(self).items():
            for e in events:
                rows = [(pos, op, n) for pos, op, n in walk(self.code, self.events[e], self.dl) if op in (0xEF, 0xFE)]
                maps = {m} | {at[0] for pos, op, n in rows if op == 0xFE and (at := warp_at(self.code, pos, op, n))}
                for pos, op, _n in rows:
                    for at in maps if op == 0xEF else ():
                        key = ("map", at, self.code[pos + 1])
                        if key in listed or key in out or at >= len(starts) or is_world(at):
                            continue
                        if at not in lines:
                            lines[at] = codec.decode(self.data[starts[at]:min(stop, starts[at] + 0x4000)], stop=False).split("\\0")
                        out[key] = lines[at][key[2]] if key[2] < len(lines[at]) else ""
        return out


def dialog_id(key):
    tag = key[0]
    if tag == "event1":
        return key[1]
    if tag == "event2":
        return DLG_EVENT2 + key[1]
    if tag == "battle":
        return DLG_BATTLE + key[1]
    return DLG_MAP + (key[1] << 8) + key[2]


# --- PR rooms --------------------------------------------------------------------------------------------------------

def is_world(m):
    """Whether an SNES map is one of the worlds."""
    return m >= WORLD_MAP


def wrapped(m, x, y, row):
    """An SNES cell of map m as one its PR room (a room row) has: the moon goes round at its edges, and the PR cut it elsewhere."""
    if m != WORLD_MAP + 2:
        return x, y
    w, h = room_size(row["name"])
    return (x + row["dx"]) % w - row["dx"], (y + row["dy"]) % h - row["dy"]


def warp_at(code, pos, op, n):
    """(SNES map, x, y) the warp command at pos lands on, or None (no warp)."""
    if op != 0xFE or n != 5:
        return None
    m, x, y, flags = code[pos + 1:pos + 5]
    return (0x100 + m, x, y) if m in WORLD else (m + (256 if flags & 0x80 else 0), x & 0x3F, y)


def event_bytes(rom, e):
    """Event e's commands, to walk from 0."""
    return FE.body(rom.code, rom.events[e], rom.dl)


def calls(rom, e, seen=None):
    """Event e and every event it calls: FF IV's call none."""
    seen = set() if seen is None else seen
    if 0 < e < len(rom.events):
        seen.add(e)
    return seen


def warp_commands(rom):
    """[(event, SNES map, x, y)]: every warp command of every event."""
    return [(e, *at) for e in range(1, len(rom.events)) for pos, op, n in walk(rom.code, rom.events[e], rom.dl)
            if (at := warp_at(rom.code, pos, op, n))]


def steps_off(rom):
    """{event: addresses}: the party's steps that take it off the edge of the room the event warped it to, where the event leaves
    it there. The game then takes the party back to the cell the warp took it from (trigger.asm, CheckTriggerSub)."""
    out = {}
    for e in range(1, len(rom.events)):
        at, steps = None, []
        for pos, op, n in walk(rom.code, rom.events[e], rom.dl):
            if to := warp_at(rom.code, pos, op, n):
                at, steps = None if is_world(to[0]) else to[1:], []
            elif at and op in PARTY_STEPS:
                at = at[0] + PARTY_STEPS[op][0], at[1] + PARTY_STEPS[op][1]
                if not (0 <= at[0] < ROOM_CELLS and 0 <= at[1] < ROOM_CELLS):
                    steps.append(pos)
        if at and steps and not (0 <= at[0] < ROOM_CELLS and 0 <= at[1] < ROOM_CELLS):
            out[e] = steps
    return out


def returns(rom, maps, added, closed):
    """The package's "returns": {a step off the room's edge: {the SNES map its event began on: [PR map, point]}}, the point by the
    trigger that starts the event (the party stands before a person it talks to)."""
    tiles, people = rom.triggers_scripts(), rom.npc_scripts()
    off, out = steps_off(rom), {}
    began = [(m, x, y, tiles[a]) for m, rows in rom.map_triggers().items() for x, y, kind, a, _b, _c in rows
             if kind == "event" and a < len(tiles)] + \
            [(m, x, y + 1, people[s]) for m, rows in rom.npcs().items() for _slot, s, x, y in rows if s < len(people)]
    for m, x, y, cases in began:
        for _conds, e in cases[0]:
            rows = maps.get(str(m), {}).get("rooms", [])
            if e in off and not any(str(m) in out.get(str(pos), {}) for pos in off[e]) \
                    and (w := FE.landing(rows, m, x, y, added, closed=(x, y) in closed(m))):
                for pos in off[e]:
                    out.setdefault(str(pos), {})[str(m)] = w[:2]
    return out


def quiet_on_arrival(conds):
    """Whether a trigger's conditions keep it from running under a party a warp put on it: none of FF IV's do (the
    dialect's trigger_rearms says when it runs)."""
    return False


def layout_keys(rom):
    """{SNES map: [layout keys, surest first]} from the rooms' properties: (first layout, second, tileset), then the first
    layout alone. A room's layouts have a high bit (byte 10 bit 0) and two banks (the maps from 256 up)."""
    out = {}
    for m, p in enumerate(rom.map_props()):
        first = p[1], p[10] & 1, m >= MAP_BANK
        out[m] = [("full", *first, p[8], p[2] & 0x0F), ("bg1", *first)]
    return out


@lru_cache(maxsize=None)
def _tile_alignment():
    return C.read_alignment(os.path.join(DATA, "snes_tile_alignment_ff4.json"), world_at=WORLD_MAP)


@lru_cache(maxsize=None)
def _twins():
    """({SNES map: rows}, {SNES map: why none}): the tile alignment and the rooms of the maps it left without one
    (FrontEnd.twin_rooms), read from the vanilla ROM; the alignment alone without it."""
    path = F4.vanilla_rom_path()
    if not (path and os.path.exists(path)):
        return _tile_alignment(), {}
    with open(path, "rb") as f:
        rom = Rom(f.read())
    return FE.twin_rooms(rom, _tile_alignment(), layout_keys(rom), Rom.triggers_scripts, [WORLD_MAP + w for w in WORLD.values()],
                         {}, FE.room_ids())


def alignment(twins=True):
    """{SNES map (0-382; 0x1FB+ world maps): [(PR id, PR room name, dx, dy, aligned)]}: PR cell = SNES cell + (dx, dy).
    twins: the maps the tile alignment left without a room get their twins' rooms, as copies; and a port's maps have the
    rooms it gave them (use_rooms)."""
    return {**_twins()[0], **_PORT_ROOMS} if twins else _tile_alignment()


_PORT_ROOMS = {}


def use_rooms(places, folders, ids):
    """A port's own rooms (ff4_map_port): {SNES map: its rows in alignment()}, {room: the folder with the port's files},
    {new room: PR map id}. Empty ones: the game's own again."""
    _PORT_ROOMS.clear()
    _PORT_ROOMS.update(places)
    FE.use_rooms(folders, ids)


def _room_ids():
    return FE.room_ids()


room_size = FE.room_size
room_dir, room_objects, points, warp = FE.room_dir, FE.room_objects, FE.points, FE.warp
NPC_TYPE, STEP_TYPES, match_object = C.NPC_TYPE, C.STEP_TYPES, C.match_object
# the remaster's own scripted objects in the rooms a port owns: what is cut, what shows a room change (the rules:
# tools/snes_native_scripts.py; the scripts: data/ff4_script_weights.json)
NS = snes_native_scripts.NativeScripts(FE)


@lru_cache(maxsize=None)
def npc_looks():
    """{SNES NPC sprite: PR look (asset_id)}: the look most of the PR's NPC objects standing where the original game's NPCs
    with that sprite stand have ({} without its ROM)."""
    path = F4.vanilla_rom_path()
    if not (path and os.path.exists(path)):
        return {}
    with open(path, "rb") as f:
        rom = Rom(f.read())
    votes = defaultdict(Counter)
    for sprite, look in FE.sprite_pairs(rom, alignment(twins=False), rom.npc_sprites()):
        votes[sprite][look] += 1
    return {g: c.most_common(1)[0][0] for g, c in votes.items()}


# --- package ---------------------------------------------------------------------------------------------------------

def reach(rom, starts):
    """{event id} -> [(pos, op, size)] for the given event ids."""
    return {e: walk(rom.code, rom.events[e], rom.dl) for e in starts if 0 < e < len(rom.events)}


def map_events(rom):
    """{SNES map: {event ids its triggers and NPCs can run}}."""
    return FE.map_events(rom, Rom.triggers_scripts, Rom.npc_scripts)


def owned_maps(mod, van):
    """SNES maps whose triggers, NPCs, case lists or reachable events the mod changed (they run on the VM)."""
    me = map_events(mod)
    return FE.changed_maps(mod, van, Rom.triggers_scripts, Rom.npc_scripts,
                           lambda rom, m: [e for e in me.get(m, ()) if e < len(rom.events)], event_bytes)


def _same_triggers(mod, van):
    """{SNES map: {(kind, x, y, entry)}}: the triggers and NPCs a mod left exactly as the original game has them."""
    got = FE.same_triggers(mod, van, Rom.triggers_scripts, Rom.npc_scripts, calls, event_bytes)
    return {m: {(k, x, y, (TRIGGER_BASE if k == "tile" else NPC_BASE) + i) for k, x, y, i in rows} for m, rows in got.items()}


NEW_GAME_EVENT = 0x10          # the event a new game runs (field.asm, after InitNPCSwitch and InitEventSwitch)


SECRET_DOOR = 0x60              # the tile of a door D5 opens (field/event.asm, EventCmd_d5)
DOOR_SE = 11                   # the sound the remaster's own scripts for those doors play


@lru_cache(maxsize=None)
def door_scripts(room):
    """[(x, y, script, flag category, flag)]: a PR room's scripts that open one of its shut doors and do nothing else (the
    sound, the shut door's objects hidden, the door that swings open), the cell of that door, and the story flag that
    keeps it open (None, 0 without one). A script of several doors opens them in turn, each with its flag. A script that
    moves something the room no longer has is none (the engine leaves the door shut then)."""
    path, out = room_dir(room), {}
    at = {p["entity_id"]: (x, y) for _fn, _t, x, y, p in room_objects(room) if p.get("entity_id")}
    for fn in sorted(os.listdir(path)) if os.path.isdir(path) else ():
        if not re.fullmatch(r"sc_(s_|\w*door)\w*\.json", fn.lower()):
            continue
        with open(os.path.join(path, fn), encoding="utf-8-sig") as f:
            code = json.load(f)["Mnemonics"]
        kinds = {c["mnemonic"] for c in code}
        if not any(c["mnemonic"] == "PlaySE" and c["operands"]["iValues"][0] == DOOR_SE for c in code) or \
                kinds & {"Msg", "Move", "ChangeMap", "Encount"}:
            continue
        flags = [(c["operands"]["sValues"][0], c["operands"]["iValues"][0]) for c in code if c["mnemonic"] == "SetFlag"]
        if any(c["mnemonic"] == "SetPuppet" and c["operands"]["iValues"][1] not in at for c in code):
            continue
        opens = [c["operands"]["iValues"][1] for c in code if c["mnemonic"] == "SetPuppet" and
                 code[c["operands"]["iValues"][2] + 1]["mnemonic"] == "PlayAnim"]
        for k, who in enumerate(opens):
            if who in at:
                flag = flags[k] if len(flags) == len(opens) else flags[0] if flags else (None, 0)
                out.setdefault(at[who], (*at[who], fn[:-5], *flag))
    return list(out.values())


def closed_cells(data, vanilla=None):
    """map -> {(x, y)}: the cells of an SNES map nobody walks on; a world's: none."""
    from ff4_maps import MAPS, Maps
    maps = Maps(data, vanilla)

    def closed(m):
        if m >= MAPS:
            return frozenset()
        tileset, bg1, _bg2, _p = maps.map(m)
        props = maps.tile_props(tileset)
        return frozenset((x, y) for y, row in enumerate(bg1) for x, v in enumerate(row) if not props[v & 0x7F][0] & 7)
    return lru_cache(maxsize=None)(closed)


def secret_doors(maps, layouts, props):
    """Give each room row of the package the doors D5 can open in it: "doors": [[SNES x, y, script, flag category, flag]],
    each on a door tile of the mod's own map. -> how many."""
    n = 0
    for m, row in maps.items():
        if is_world(int(m)) or int(m) >= len(props):
            continue
        p, tiles = props[int(m)], None
        for r in row["rooms"]:
            doors = []
            for x, y, *rest in door_scripts(r["name"]):
                if tiles is None:
                    tiles = layouts.cells(p[1], p[10] & 1, int(m) >= MAP_BANK)
                x, y = x - r["dx"], y - r["dy"]
                if 0 <= x < 32 and 0 <= y < 32 and tiles[y][x] & 0x7F == SECRET_DOOR:
                    doors.append([x, y, *rest])
            if doors:
                r["doors"] = sorted(doors, key=lambda d: (d[1], d[0]))
                n += len(doors)
    return n


TEXT_FRAMES = 8                 # frames a count of a text's \\wait is worth


def line_play(text):
    """What a line's text codes do beside showing words: {"song": the song it starts, "jingle": the line waits for it (a
    \\wait behind the song), "frames": how long the line stays before it closes by itself (\\x06 ends it, no button)}."""
    out = {}
    songs = [m for m in re.finditer(r"\\song\[([0-9A-F]{2})\]", text)]
    waits = [(m.start(), int(m.group(1), 16)) for m in re.finditer(r"\\wait\[([0-9A-F]{2})\]", text)]
    if songs:
        out["song"] = int(songs[-1].group(1), 16)
        if any(at > songs[-1].start() for at, _n in waits):
            out["jingle"] = True
    if waits and "\\x06" in text:
        out["frames"] = sum(n for _at, n in waits) * TEXT_FRAMES
    return out


def untie_layers(maps, owned, objects):
    """FF IV's scriptless ToLayer objects switch floors without starting an event.
    A neighboring save point can also move a scene's start by one step. Leave
    both objects in place and let the step handler answer the original cell.
    """
    cells = {}
    for m in owned:
        for r in maps.get(str(m), {}).get("rooms", ()):
            if not any(t[0] == "tile" for t in r["triggers"]):
                continue
            layers, saves, other = set(), {}, set()
            for _, kind, x, y, props in objects(r["name"]):
                eid = props.get("entity_id")
                if kind == 4 and not props.get("script_id"):
                    layers.add(eid)
                elif kind == 9 and not props.get("script_id"):
                    saves.setdefault(eid, set()).add((x, y))
                else:
                    other.add(eid)
            only = (layers | set(saves)) - other - {None, 0}
            for t in r["triggers"][:]:
                if t[0] == "tile" and t[6] in only and (t[6] not in saves or C.row_cell(r, t[1], t[2]) not in saves[t[6]]):
                    r["triggers"].remove(t)
                    cells.setdefault(m, set()).add((t[1], t[2]))
    return cells


def package(data, name="ff4_vanilla", *, vanilla=None, own="changed", dialog_key=None, texts=None, parties=None,
            items=None, songs=None, sounds=None, ambience=None, spells=None, spell_lists=None, shops=None, people=None,
            walkers=None, scenes=None, save_mark=None, party=None, again=None):
    """The VM package (a dict) for FF IV ROM bytes `data`.
    vanilla: the vanilla ROM's bytes (owned maps = those the mod changed; own="all" owns every map and the new game, a list
    owns those);
    dialog_key: fn(dialogue key tuple) -> the PR message key holding the line (a port's), or a list of them (one a speaker),
    else None (the text rides along);
    texts: fn(SNES text) -> PR text; parties: the PR monster_party ids that exist (formation f -> party f + 1);
    items: {SNES item id: PR content id}; songs / sounds: {SNES song / sound: PR bgm / SE} (tools/ff4_song_map.py),
    ambience: {SNES song: the PR SE its place's ambient channel plays}; spells: fn(spell list, SNES spell) -> PR ability, spell_lists:
    {spell list: the PR characters it is}, shops: {SNES shop: PR product group};
    people: ff4_people.People: the port's rooms have none of the remaster's people, and every NPC gets an object of its own;
    walkers: {a character's number in the party commands (E7, DD): the PR characters it can be, the likeliest first};
    party: ff4_party.Members: who joins and leaves; again: ff4_again's rules, of a mod with a New Game+;
    scenes: ff4_cinematics.Scenes: the pictures and vehicles of the port's rooms;
    save_mark: {"switches": [any of these], "says": the words beside such a file in the save list} (Events/SaveMarks.cs)."""
    rom = Rom(data, vanilla)
    dl, tally = rom.dl, Counter()
    # dialogue
    asks = FE.asks(rom.code, rom.events, dl,
                   lambda code, pos, op, n: 256 + code[pos + 1] if op == 0xF8 and n else None)
    dialog = {}
    said = rom.dialogue()
    for key, text in (*said.items(), *rom.lines_past(said).items()):
        n = dialog_id(key)
        row = {"text": texts(text) if texts else text, **line_play(text)}
        k = dialog_key(key) if dialog_key and key in said else None
        if isinstance(k, list):
            if len(k) > 1:
                row["keys"] = k
            k = k[0]
        if k:
            row["key"] = k
        dialog[str(n)] = FE.ask_row(row) if n in asks else row
    entries = FE.entries(rom.triggers_scripts(), rom.npc_scripts())
    # maps and rooms
    maps = FE.maps(rom, al=FE.rooms_in_use(rom), cut=NS.cut_objects(rom), empty=FE.reached(rom), npc=people and (lambda *_npc: True))
    for m, props in enumerate(rom.map_props()):         # the song a map starts when the party walks into it
        if str(m) in maps and not is_world(m):         # (a world's is the PR's own, by the vehicle)
            maps[str(m)]["song"] = props[7]
    tally["secret_doors"] = secret_doors(maps, FL.MapLayouts(data), list(rom.map_props()))
    owned = FE.owned(own, maps, rom, vanilla)
    vrom = Rom(vanilla) if vanilla is not None else None
    whole = own == "all"
    landed = NS.claim(rom, maps, owned, entries, grow=own == "changed" and vrom is not None)
    for m, cells in untie_layers(maps, owned, room_objects).items():
        landed.setdefault(m, set()).update(cells)
    for m, cells in FE.untie_beside(maps, owned, entries, room_objects, FE.walls).items():
        landed.setdefault(m, set()).update(cells)
    # the triggers and people no PR object stands for: the port answers them itself (all of them where it owns the game)
    added, sprites = C.AddedPeople(NPC_BASE), rom.npc_sprites()

    def add(m, slot, entry, x, y, r, at, look):
        look = npc_looks().get(sprites[m][slot], look)
        if look is None:
            return False
        added.add(m, slot, entry - NPC_BASE, x, y, (r["id"], r["name"], at[0] - x, at[1] - y), r["entities"], r["triggers"],
                  look, NPC_BIT + entry - NPC_BASE)
        return True
    if vrom is not None or whole:
        same = {} if whole or vrom is None else _same_triggers(rom, vrom)
        for m, cells in landed.items():
            same[m] = {row for row in same.get(m, ()) if not (row[0] == "tile" and row[1:3] in cells)}
        # (which of the remaster's story layouts a port can show: none of its flags is ever set)
        met = FE.layouts([])
        left = FE.unanswered(maps, owned, entries, same, lambda entry: set(), met)
        if people:
            tally.update(people.place(maps, added, room_size))
            left = {m: {k: [r for r in rows if r[0] != "npc"] for k, rows in by_room.items()} for m, by_room in left.items()}
        tally.update(FE.answer(maps, left, lambda m, r: room_size(r["name"]), room_objects, add, met=met))
    if vrom is not None:
        tally["people_gone"] = NS.left_behind(rom, vrom, maps, owned)
    # warps and PR ops, per command
    warps, ops, added_points, scene_lists, closed = {}, {}, {}, rom.scene_lists(), closed_cells(data, vanilla)

    def teach(k, spells_, comment):
        who = ",".join(map(str, (spell_lists or {}).get(k, ())))
        tied = [a for s in spells_ if spells and (a := spells(k, s))]
        tally["spells_untied"] += len(spells_) - (len(tied) if who else 0)
        return [_op("SysCall", s=[f"KIT:teach {who} {a}"], comment=comment) for a in tied if who]
    for pos, op, n in FE.each_command(rom.code, rom.events, dl):
        if at := warp_at(rom.code, pos, op, n):
            dest, x, y = at
            # (a world: its first room, at the cell as it is; the command names no facing there)
            rows = maps.get(str(dest), {}).get("rooms", [])[:1 if is_world(dest) else None]
            if rows:
                x, y = wrapped(dest, x, y, rows[0])
            w = FE.landing(rows, dest, x, y, added_points, None if is_world(dest) else rom.code[pos + 2] >> 6,
                           closed=(x, y) in closed(dest)) or warp(dest, x, y)
            if w:
                warps[str(pos)] = w
        elif op == 0xDD and n == 2:
            if who := (walkers or {}).get(rom.code[pos + 1]):
                ops[str(pos)] = {"ops": [_op("SysCall", s=["KIT:walks " + " ".join(map(str, who))], comment="who walks for the party")]}
        elif op == 0xD9:
            ops[str(pos)] = {"ops": [_op("SysCall", s=[NAMING], comment="SNES naming")]}
        elif op == 0xDC and n == 2:
            ops[str(pos)] = {"ops": [], "offer": {"price": rom.inn_price(rom.code[pos + 1]), **INN_LINES}}
            ask = str(INN_LINES["ask"])
            dialog[ask] = FE.ask_row(dict(dialog.get(ask, {})))
        elif op == 0xE2 and n == 3:
            if row := teach(rom.code[pos + 1], [rom.code[pos + 2]], f"SNES spell {rom.code[pos + 2]:02X} to list {rom.code[pos + 1]}"):
                ops[str(pos)] = {"ops": row}
        elif op == 0xFD and n == 2 and rom.code[pos + 1] in scene_lists:
            k, learned = scene_lists[rom.code[pos + 1]]
            ops[str(pos)] = {"ops": teach(k, learned, f"SNES scene {rom.code[pos + 1]:02X}: spell list {k}"),
                             "learn": [[k, s] for s in learned]}
        elif op == 0xFD and n == 2 and rom.code[pos + 1] in SONG_SCENES:
            ops[str(pos)] = {"ops": [], "bgm_fade": [SONG_SCENES[rom.code[pos + 1]], SCENE_FADE]}
        elif op == 0xED and n == 2:
            if (group := (shops or {}).get(rom.code[pos + 1])) is not None:
                ops[str(pos)] = {"ops": [_op("SysCall", s=[f"KIT:shop {group}"], comment=f"SNES shop {rom.code[pos + 1]:02X}")]}
            else:
                tally["shops_untied"] += 1
        elif op == 0xFD and n == 2 and party and rom.code[pos + 1] == party.rules.get("turn"):
            ops[str(pos)] = {"ops": [_op("SysCall", s=[party.turn()], comment="Cecil turns, dark knight or paladin")]}
        elif op in (0xE7, 0xE8) and n == 2 and party:
            number, add = rom.code[pos + 1], op == 0xE7
            call = party.join(number) if add else party.leave(number)
            if call is not None:
                ops[str(pos)] = {"ops": [_op("SysCall", s=[call], comment=f"SNES party {'add' if add else 'remove'} {number}")] if call else []}
    if scenes:
        tally["pictures"] = scenes.rows(ops, sounds)
    if again:
        import ff4_again
        tally["stories_again"] = ff4_again.rows(rom, ops, again, party, teach, *(scenes.own() if scenes else ()))
    second = rom.second_bank()
    extra = {"map_sets": {"second_bank": sorted(second), "second_bank_kept": sorted(m for m, p in enumerate(rom.map_props()) if p[10] & 0x80)},
             "init_bits": {"first": 0, "hex": rom.init_bits().hex()}}
    if whole and (start := FE.start(rom.code, rom.events, dl, warps, NEW_GAME_EVENT)):
        extra["start"] = start
        if again:
            import ff4_again
            start["again"] = ff4_again.begins(rom.data, again["talk"])
    if back := returns(rom, maps, added_points, closed):
        extra["returns"] = back
    if added_points:
        extra["added_points"] = C.points_document(added_points)
    extra["world_arrivals"] = FE.world_arrivals(maps, extra.get("added_points", {}))
    extra["native_flags"] = [[0, flag, switch] for switch, flag in (*ff4_worlds.STORY.values(), *ff4_worlds.BOOK.values())]
    if scenes:
        told = scenes.extra()
        extra["native_flags"] += told.pop("native_flags")
        extra.update(told)
    if added:
        extra["added"] = added.document()
    if people:
        extra["people"] = people.document()
    if save_mark:
        extra["save_mark"] = save_mark
    packs = FE.packs({f: f for f in range(512)}, parties)
    if party:
        for battle, call in party.fights().items():
            if str(battle) in packs:
                packs[str(battle)]["ops"] = {"ops": [_op("SysCall", s=[call], comment="who fights")]}
        extra["members"] = {str(n): c for n, c in party.characters().items()}
    if ambience:
        extra["ambience"] = {str(k): v for k, v in ambience.items()}
    return FE.document(name, rom.code, rom.events, entries, dialog, items, packs, maps,
                       owned, ops, warps, FE.exits(rom, maps, Rom.triggers_scripts), songs, sounds, **extra,
                       notes={**tally, "added_npcs": len(added), "moved_tables": rom.moved, "commands": rom.notes})


def coverage(data, vanilla=None):
    """{primitive: commands} over every event's commands, and the unknown ones."""
    rom = Rom(data, vanilla)
    return FE.count(rom.dl, ((rom.code, rom.events[e]) for e in range(1, len(rom.events))))


def _load(path):
    import snes_patch as SP
    with open(F4.vanilla_rom_path(), "rb") as f:
        van = SP.unheader(f.read())
    return (SP.load(path, van) if path else van), van


main = FE.main


if __name__ == "__main__":
    main()
