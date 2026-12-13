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

FF IV's event state: event switches 0-255 are VM bits 0-255; NPC switches (NPC ids 0-511: maps 256 and up use
the second 256) are bits 256-767. A map's NPC slot n is event object n.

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
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff4snes as F4  # noqa: E402
import snes_event_common as C  # noqa: E402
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


# --- dialect -------------------------------------------------------------------------------------------------------

def _a(key, **mods):
    return [key, "b", mods] if mods else [key, "b"]


# code -> (name, primitive, args): the kit's reading of each command (the rip gives sizes and operand places; the
# handlers in the disassembly's field/event.asm give what they do)
OPS = {
    0xD0: ("shake", "shake", []),
    0xD1: ("flash", "flash", []),
    0xD2: ("mosaic", "unsupported", []),
    0xD3: ("moon_travel", "unsupported", []),
    0xD4: ("fat_chocobo", "unsupported", []),
    0xD5: ("secret_door", "unsupported", []),
    0xD6: ("d6", "unsupported", []),
    0xD7: ("speed_toggle", "nop", []),
    0xD8: ("song_fade_out", "song_stop", []),
    0xD9: ("namingway", "unsupported", []),
    0xDA: ("fade_toggle", "fade_toggle", []),
    0xDB: ("status_toggle", "status", [_a("status")]),
    0xDC: ("inn", "inn", [_a("price")]),
    0xDD: ("char_graphics", "unsupported", [_a("gfx")]),
    0xDE: ("hp_restore", "restore", [_a("hp", mul=10)]),
    0xDF: ("mp_restore", "restore", [_a("mp", mul=10)]),
    0xE0: ("item_add", "item", [_a("item")]),
    0xE1: ("item_remove", "item", [_a("item")]),
    0xE2: ("spell_learn", "spell", [_a("list"), _a("spell")]),
    0xE3: ("status_remove", "status", [_a("status")]),
    0xE4: ("status_set", "status", [_a("status")]),
    0xE5: ("gil_add", "gil", [_a("gil", mul=100)]),
    0xE6: ("gil_remove", "gil", [_a("gil", mul=100)]),
    0xE7: ("party_add", "party_add", [_a("char", add=-1)]),
    0xE8: ("party_remove", "party_remove", [_a("char", add=-1)]),
    0xE9: ("wait_frames", "wait", [_a("frames", mul=8)]),
    0xEA: ("song_fade_in", "song", [_a("song")]),
    0xEB: ("block", "block", [_a("count"), _a("length")]),
    0xEC: ("battle", "battle", [_a("pack", map_bank=[MAP_BANK, 256])]),
    0xED: ("shop", "shop", [_a("shop")]),
    0xEE: ("npc_line", "message", [_a("dlg", npc_list=True, map_shift=8, add=DLG_MAP)]),
    0xEF: ("map_line", "message", [_a("dlg", map_shift=8, add=DLG_MAP)]),
    0xF0: ("line", "message", [_a("dlg")]),
    0xF1: ("line_hi", "message", [_a("dlg", add=256)]),
    0xF2: ("bit_set", "event_bit", [_a("bit")]),
    0xF3: ("bit_clear", "event_bit", [_a("bit")]),
    0xF4: ("npc_bit_set", "event_bit", [_a("bit", add=NPC_BIT, map_bank=[MAP_BANK, 256])]),
    0xF5: ("npc_bit_clear", "event_bit", [_a("bit", add=NPC_BIT, map_bank=[MAP_BANK, 256])]),
    0xF6: ("line2", "message", [_a("dlg", add=DLG_EVENT2)]),
    0xF7: ("item_select", "unsupported", [_a("item")]),
    0xF8: ("ask", "ask", [_a("dlg", add=256)]),
    0xF9: ("tint", "tint", [_a("color")]),
    0xFA: ("song", "song", [_a("song")]),
    0xFB: ("sound", "sound", [_a("sound")]),
    0xFC: ("fc", "unsupported", [_a("value")]),
    0xFD: ("cinematic", "unsupported", [_a("cinematic")]),
    0xFE: ("map", "warp", [_a("map", at=1, plus=[[4, 0x80, 256]]), _a("x", at=2, mask=0x3F), _a("dir", at=2, mask=0xC0, shift=6),
                           _a("y", at=3), _a("vehicle", at=4, mask=0x1F), _a("flags", at=4, mask=0x60)]),
    0xFF: ("end", "end", []),
}

# Rows for commands a mod adds (its own handler in the command table), by the handler's shape (extensions()):
#  skip_if  the handler reads its operand byte, tests that event switch and moves the script pointer ($09D3): skip
#           `skip` bytes when switch (b & 7F) is clear (b < 80) or set (b >= 80). A known mod's FC is one.
EXT_ROWS = {
    "skip_if": ("skip_if", "skip_if", [_a("bit", at=1, mask=0x7F), _a("set", at=1, mask=0x80, shift=7), _a("skip", at=2)], 3),
}

DIRS = ["up", "right", "down", "left"]
# the low nibble of an NPC's action byte (00-BF) and of the party's (C0-CF): field/event.asm _00e35f / _00e4a9
NPC_ACTIONS = [["move", 0, 1], ["move", 1, 1], ["move", 2, 1], ["move", 3, 1],
               ["face_up"], ["face_right"], ["face_down"], ["face_left"],
               ["toggle"], ["jump"], ["spin"], ["spin_fast"], ["pose", 5], ["pose", 4], ["pose", 6], ["pose", 7]]
PARTY_ACTIONS = [["move", 0, 1], ["move", 1, 1], ["move", 2, 1], ["move", 3, 1],
                 ["face_up"], ["face_right"], ["face_down"], ["face_left"],
                 ["hide_party"], ["show_party"], ["pose", 5], ["pose", 4], ["pose", 6], ["pose", 7],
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
                              "size": size, "args": args}
    for code, kind in sorted((ext or {}).items()):
        name, prim, args, size = EXT_ROWS[kind]
        ops[f"{code:02X}"] = {"name": name, "flow": "next", "cls": "mod", "prim": prim, "size": size, "args": args}
    return {
        "game": "ff4", "version": VERSION,
        "address_bank": 0, "dialog_mask": 0xFFFFFF,
        "bit_count": NPC_BIT + 512,
        "case_first_bit": -1, "word_count": 0, "battle_lost_bit": -1,
        "frame_rate": 60.0988,
        # no object queues; the party is object 12 (C0-CF), NPC slots 0-11
        "queue": {"first": -1, "last": -1, "party_first": 12, "camera": -1, "npc_first": 0},
        "actions": {"dirs": DIRS},
        "byte_actions": {"first": 0x00, "last": 0xCF, "obj_shift": 4, "action_mask": 0x0F,
                         "tables": {"default": NPC_ACTIONS, "12": PARTY_ACTIONS}},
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


walk = FE.walk


def is_actor(op):
    return op <= 0xCF


def cases(raw, npc=False):
    """A trigger or NPC script -> ([(conds [(bit, set)], event)], the NPC's own texts). FF IV's ExecTriggerScript /
    ExecNPCScript: a case is switch bytes (FE n: n set; n: n clear) then FF event; an NPC script's texts follow its
    last case's event."""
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


class Rom:
    """One FF IV ROM's event data, its tables found where its own field code reads them (vanilla's places from the rip)."""

    def __init__(self, data, vanilla=None):
        self.g = F4.Game(data)
        self.img = self.g.img
        self.data = data = self.img.data
        van = vanilla if vanilla is not None else data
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

    def word(self, off):
        return self.data[off] | self.data[off + 1] << 8

    def records(self, name):
        """[(start, end)] file offsets of a pointer table's records (each ends where the next distinct one starts)."""
        ptr, base, count = self.at[name]
        b = lorom(base)
        starts = [b + self.word(lorom(ptr) + 2 * k) for k in range(count)]
        # tables sharing the data (map triggers 1 and 2) end each other's records; an unmoved table ends at its asset's end
        bounds = set(starts)
        for other, (p2, b2, c2) in self.at.items():
            if other != name and b2 == base:
                bounds.update(b + self.word(lorom(p2) + 2 * k) for k in range(c2))
        bank_end = (b // 0x8000 + 1) * 0x8000
        if base == TABLES[name][1]:
            names = [n for n, v in TABLES.items() if v[1] == base]
            bank_end = min(bank_end, max(self.img.rip.span(n)[1] for n in names))
        order = sorted(bounds)
        nxt = {s: (order[i + 1] if i + 1 < len(order) else bank_end) for i, s in enumerate(order)}
        return [(s, min(nxt[s], bank_end) if s < bank_end else s) for s in starts]

    @lru_cache(maxsize=None)
    def triggers_scripts(self):
        return [cases(self.data[s:e]) for s, e in self.records("triggerScript")]

    @lru_cache(maxsize=None)
    def npc_scripts(self):
        return [cases(self.data[s:e], npc=True) for s, e in self.records("npcScript")]

    @lru_cache(maxsize=None)
    def npcs(self):
        """{map: [(slot, npc id 0-511, x, y)]} from the NPC properties (4-byte records; a 0 NPC byte ends a map's list)."""
        out = {}
        for m, (s, e) in enumerate(self.records("npcProperties")):
            rows = []
            for j in range(s, e - 3, 4):
                if self.data[j] == 0:
                    break
                rows.append((len(rows), self.data[j] + (MAP_BANK if m >= MAP_BANK else 0), self.data[j + 1] & 0x3F, self.data[j + 2] & 0x3F))
            out[m] = rows
        return out

    @lru_cache(maxsize=None)
    def map_triggers(self):
        """{map: [(x, y, kind, a, b, c)]}: kind "event" (a = trigger script), "chest", "exit" (a = map, b = x, c = y)."""
        out = {}
        for asset, base in (("mapTriggers1", 0), ("mapTriggers2", MAP_BANK)):
            for k, (s, e) in enumerate(self.records(asset)):
                raw = self.data[s:e]
                rows = []
                for j in range(0, len(raw) - 4, 5):
                    x, y, mm, b3, b4 = raw[j:j + 5]
                    if mm == 0xFF:
                        rows.append((x, y, "event", b3, 0, 0))
                    elif mm == 0xFE:
                        rows.append((x, y, "chest", b3, b4, 0))
                    elif mm >= 0xFB:
                        rows.append((x, y, "exit", 0x100 + mm, b3, b4))     # a world map: 0x1FB-0x1FD
                    else:
                        rows.append((x, y, "exit", mm + base, b3 & 0x3F, b4))
                out[base + k] = rows
        return out

    def dialogue(self):
        return self.g.dialogue()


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

@lru_cache(maxsize=None)
def alignment():
    """{SNES map (0-382; 0x1FB+ world maps): [(PR id, PR room name, dx, dy, aligned)]}: PR cell = SNES cell + (dx, dy)."""
    return C.read_alignment(os.path.join(DATA, "snes_tile_alignment_ff4.json"), world_at=0x1FB)


room_dir, room_objects, points, warp = FE.room_dir, FE.room_objects, FE.points, FE.warp
NPC_TYPE, STEP_TYPES, match_object = C.NPC_TYPE, C.STEP_TYPES, C.match_object


# --- package ---------------------------------------------------------------------------------------------------------

# E7/E8's character (CharInitEquip index) -> the PR's join / leave SysCall name (FF IV PR's own scripts, e.g. "カイン加入")
CHAR_NAMES = {0: "セシル", 1: "カイン", 2: "リディア", 3: "テラ", 4: "ギルバート", 5: "ローザ", 6: "ヤン", 7: "パロム",
              8: "ポロム", 9: "テラ", 10: "セシル", 11: "テラ", 12: "ヤン", 13: "シド", 14: "カイン", 15: "ローザ",
              16: "リディア", 17: "エッジ", 18: "フースーヤ", 19: "カイン", 20: "ゴルベーザ"}


def reach(rom, starts):
    """{event id} -> [(pos, op, size)] for the given event ids."""
    return {e: walk(rom.code, rom.events[e], rom.dl) for e in starts if 0 < e < len(rom.events)}


def map_events(rom):
    """{SNES map: {event ids its triggers and NPCs can run}}."""
    return FE.map_events(rom, Rom.triggers_scripts, Rom.npc_scripts)


def event_bytes(rom, e):
    return FE.body(rom.code, rom.events[e], rom.dl)


def owned_maps(mod, van):
    """SNES maps whose triggers, NPCs, case lists or reachable events the mod changed (they run on the VM)."""
    me = map_events(mod)
    return FE.changed_maps(mod, van, Rom.triggers_scripts, Rom.npc_scripts,
                           lambda rom, m: [e for e in me.get(m, ()) if e < len(rom.events)], event_bytes)


def package(data, name="ff4_vanilla", *, vanilla=None, own="changed", dialog_key=None, texts=None, parties=None,
            items=None):
    """The VM package (a dict) for FF IV ROM bytes `data`.
    vanilla: the vanilla ROM's bytes (owned maps = those the mod changed; own="all" owns every map, a list owns those);
    dialog_key: fn(dialogue key tuple) -> the PR message key holding the line (a port's), else None (the text rides along);
    texts: fn(SNES text) -> PR text; parties: the PR monster_party ids that exist (formation f -> party f + 1);
    items: {SNES item id: PR content id}."""
    rom = Rom(data, vanilla)
    dl = rom.dl
    # dialogue
    asks = FE.asks(rom.code, rom.events, dl,
                   lambda code, pos, op, n: 256 + code[pos + 1] if op == 0xF8 and n else None)
    dialog = {}
    for key, text in rom.dialogue().items():
        n = dialog_id(key)
        row = {"text": texts(text) if texts else text}
        k = dialog_key(key) if dialog_key else None
        if k:
            row["key"] = k
        dialog[str(n)] = FE.ask_row(row) if n in asks else row
    maps = FE.maps(rom)
    owned = FE.owned(own, maps, rom, vanilla)
    # warps and PR ops, per command
    warps, ops = {}, {}
    for pos, op, n in FE.each_command(rom.code, rom.events, dl):
        if op == 0xFE and n == 5:
            b1, b2, b3, b4 = rom.code[pos + 1:pos + 5]
            dest = b1 + (256 if b4 & 0x80 else 0)
            if 0xFB <= b1 <= 0xFD:
                dest = 0x100 + b1
            w = warp(dest, b2 & 0x3F if dest < 0x1FB else b2, b3)
            if w:
                warps[str(pos)] = w
        elif op in (0xE7, 0xE8) and n == 2:
            c = rom.code[pos + 1] - 1
            nm = CHAR_NAMES.get(c)
            if nm:
                ops[str(pos)] = {"ops": [_op("SysCall", s=[nm + ("加入" if op == 0xE7 else "離脱")],
                                             comment=f"SNES party {'add' if op == 0xE7 else 'remove'} {c}")]}
    return FE.document(name, rom.code, rom.events, FE.entries(rom.triggers_scripts(), rom.npc_scripts()), dialog,
                       items, FE.packs({f: f for f in range(512)}, parties), maps, owned, ops, warps,
                       FE.exits(rom, maps))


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
