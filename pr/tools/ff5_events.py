"""FF V's front end for the kit's SNES event VM (plugin/PrKit/Events; docs/one-button-porting.md, phase 4).

The VM is game-free; this module gives it FINAL FANTASY V (SNES, the RPGe English base, or a mod built on
it) as data, the way tools/ff4_events.py gives it FF IV:

  dialect   FF V's event commands (data/snes_event_dialect_ff5.json). The disassembly (build/ff5-disasm,
            src/field/field-main.asm) has no script encoding, so sizes come from each handler's IncEventPtrN /
            AddEventPtr (checked by check_dialect against the source when it is there) and operands from the handlers'
            comments. Shapes the VM gets as data:
              00-6F   one-byte party actions (byte_actions, object PARTY)
              80-9F   two-byte object actions: object = code - $80, the action in the next byte (operand_actions)
              C7      the next n bytes as one block (run together on the SNES; one after another here)
              CE/CF   a block of n bytes run k times
              CD      call event index w (FF ends a called event)
              F0      a yes/no line; "no" skips the 4 bytes after it
              F1      jump forward 2 + 4 * (random & mask)
              F3/F4   map tile changes: 4 + w * h bytes (w, h in the third byte's nibbles)
            A mod's own commands (a new handler in the command table) get rows by their handler (extensions()):
            a known mod's eight are known.
  package   what one run needs, from a ROM (a mod's, at port time): the event bodies packed into one code blob (FF V's
            events reach each other only by index and branch only forward by length, so an event can be copied
            anywhere: a mod's new ones may live in expanded banks), the event index -> address table, trigger
            ("event conditions") and NPC case lists (keyed TRIGGER_BASE + condition list, NPC_BASE + NPC script),
            each NPC's own line list, PR rooms and their objects (data/snes_tile_alignment_ff5.json), warps to PR
            arrival points, event battles -> PR parties, and PR ops for the commands the host has no primitive for
            (jobs, spells, a mod's reward slots: the port's own commands).

FF V's event state as VM bits: event flags 0-511 ($0A14), NPC flags 512-1535 ($0A54: NPC flag n = bit 512 + n). A
condition that tests one bit of that RAM (F8/F5) becomes that bit; other RAM tests can't be read without the game's
RAM and are left unmet (the next case runs), counted in the package's notes.

    .venv/Scripts/python tools/ff5_events.py dialect
    .venv/Scripts/python tools/ff5_events.py package [ROM|.ips|.asm] [--base B] [--own all|changed|1,2] [--out F]
    .venv/Scripts/python tools/ff5_events.py coverage [ROM|.ips|.asm] [--base B]

A port calls package(mod_bytes, name, vanilla=..., ...) and writes it beside the port as event_vm.json with this
dialect as event_dialect.json (SnesEventHost reads whatever the package names).
"""
import base64
import json
import os
import re
import sys
from collections import Counter
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff5snes as F5  # noqa: E402
import snes_event_common as C  # noqa: E402
from snes_event_common import pack, pr_op, relocated, write_json  # noqa: E402
from snes_basedata import fact  # noqa: E402

PR_ROOT = os.path.dirname(HERE)
DATA = os.path.join(PR_ROOT, "data")
OUT = os.path.join(PR_ROOT, "build", "event_vm")
DISASM = os.path.join(PR_ROOT, "build", "ff5-disasm", "src", "field", "field-main.asm")
GAME = "ff5"
# the game's extracted PR data (prkit.games: the project's extract, or a generator bundle's copy, games.set_vanilla
# before this module is imported)
from prkit import games as _games  # noqa: E402
GAME_DIR = _games.get("ff5").vanilla
VERSION = 1
FE = C.FrontEnd(sys.modules[__name__], patch_args=True, own_default="changed", dialect_source="the handlers")

TRIGGER_BASE = 0x100000        # entry of event condition list k
NPC_BASE = 0x200000            # entry of NPC script n
NPC_BIT = 0x200                # NPC flag n = VM bit NPC_BIT + n
FLAG_RAM = 0x0A14              # event flags, then NPC flags at $0A54
BIT_COUNT = NPC_BIT + 1024
PARTY = 32                     # the party's object number (NPC slots are 0-31)
# the NPC sprites ($4B-$51 are the main characters' 64-tile sheets, field-main.asm) that are a party character:
# Bartz, Lenna, Galuf, Faris, Krile -> PR character ids 1-5, whose field entities the PR's scenes puppet as -1..-5
# ($4B mini and $4C toad are the party's status forms: no character of their own)
CHARACTER_SPRITES = {0x4D: 1, 0x4E: 2, 0x4F: 3, 0x50: 4, 0x51: 5}
# vehicles ($0ADC: 1 chocobo, 2 black chocobo, 3 hiryuu, 4 submarine, 5 ship, 6 airship) -> the PR's transportation
# rows (transportation.csv: Boko 3, Black Chocobo 5, Wind Drake 4, Submarine 8, Pirate Ship 2, Airship 6); a vehicle's
# graphic picks a variant where the vanilla scenes pair one (D2 on world 3: the airship slot drawn as the ship, graphic
# 21, is the PR's SetVehicle 17 on the same cell); C2 (hide) drops every row the vehicle can be
VEHICLES = {1: 3, 2: 5, 3: 4, 4: 8, 5: 2, 6: 6}
VEHICLE_GRAPHICS = {(6, 21): 17}
VEHICLE_ROWS = {1: (3, 9), 2: (5,), 3: (4,), 4: (8, 13), 5: (2, 10, 14, 15, 18), 6: (6, 7, 11, 12, 17, 19, 20)}
# the primitives the port gives PR ops (package pr_ops): the host's own ones aside, a shop opens the PR's product group
PR_OP_PRIMS = ("unsupported", "shop", "sound_driver", "starting_jobs")
WORLD_SNES = 32768             # the alignment's id of world map n (0-4)
WORLDS = 5
NEW_GAME_EVENT = 0x10        # field-main.asm NewGame: `ldx #$0010` (the intro) before the field loop
# The party's gil when that event starts. Measured in the emulator (2026-12-24, Career Day seed 12345): $0947 reads 500
# once its new-game event has run, and that event's `AF 32` gives 500 by itself. The remaster starts a new game with
# INIT_GIL 500 and its opening grants none: a port that runs the mod's event on top of that started with 1000.
NEW_GAME_GIL = 0


def hirom(addr):
    return addr & 0x3FFFFF


# --- dialect -------------------------------------------------------------------------------------------------------

def _a(key, kind="b", **mods):
    return [key, kind, mods] if mods else [key, kind]


def _k(key, value):
    """A constant operand (no byte read: at the command's own code, masked to 0, plus the value)."""
    return [key, "b", {"at": 0, "mask": 0, "add": value}]


WAITS = (1, 2, 3, 4, 6, 8)     # $70-$75: 15-frame units (_c0bcef)

# code -> (name, primitive, args, size): sizes from the handlers (field-main.asm), meanings from their comments
OPS = {
    **{0x70 + i: (f"wait_{i}", "wait", [_k("frames", 15 * n)], 1) for i, n in enumerate(WAITS)},
    0x76: ("scroll_normal", "nop", [], 1), 0x77: ("scroll_fast", "nop", [], 1), 0x78: ("scroll_slow", "nop", [], 1),
    0x79: ("mini_map", "nop", [], 1), 0x7A: ("name_menu", "unsupported", [], 1), 0x7B: ("7b", "unsupported", [], 1),
    0x7C: ("timer_off", "unsupported", [], 1), 0x7D: ("7d", "unsupported", [], 1), 0x7E: ("fade_stop", "nop", [], 1),
    0x7F: ("7f", "unsupported", [], 1),
    0xA0: ("npc_line", "message", [_a("dlg", npc_list=True)], 2),
    0xA1: ("shop", "shop", [_a("shop")], 2),
    0xA2: ("bit_set", "event_bit", [_a("bit")], 2),
    0xA3: ("bit_clear", "event_bit", [_a("bit")], 2),
    0xA4: ("bit_hi_set", "event_bit", [_a("bit", add=256)], 2),
    0xA5: ("bit_hi_clear", "event_bit", [_a("bit", add=256)], 2),
    0xA6: ("battle_bit_set", "battle_bit", [_a("bit")], 2),
    0xA7: ("battle_bit_clear", "battle_bit", [_a("bit")], 2),
    0xA8: ("hp", "restore", [_a("hp")], 2),
    0xA9: ("mp", "restore", [_a("mp")], 2),
    0xAA: ("item_add", "item", [_a("item")], 2),
    0xAB: ("item_remove", "item", [_a("item")], 2),
    0xAC: ("spell_learn", "unsupported", [_a("spell")], 2),
    0xAD: ("inn", "inn", [_a("price")], 2),
    0xAE: ("pixelate", "unsupported", [_a("mode")], 2),
    # the SNES gives ten times the operand (AF 32 in a new game: 500 gil; tools/audit/compare.py saw it on the emulator)
    0xAF: ("gil_add", "gil", [_a("gil", mul=10)], 2),
    0xB0: ("gil_remove", "gil", [_a("gil")], 2),
    0xB1: ("party_gfx", "unsupported", [_a("gfx")], 2),
    0xB2: ("wait_frames", "wait", [_a("frames")], 2),
    0xB3: ("wait_15", "wait", [_a("frames", mul=15)], 2),
    0xB4: ("song", "song", [_a("song")], 2),
    0xB5: ("sound", "sound", [_a("sound")], 2),
    0xB6: ("cutscene", "unsupported", [_a("cutscene")], 2),
    0xB7: ("party_change", "unsupported", [_a("char")], 2),
    0xB8: ("color_add", "tint", [_a("color")], 2),
    0xB9: ("color_sub", "tint", [_a("color")], 2),
    0xBA: ("status_remove", "status", [_a("char"), _a("status")], 3),
    0xBB: ("status_set", "status", [_a("char"), _a("status")], 3),
    0xBC: ("status_toggle", "status", [_a("char"), _a("status")], 3),
    0xBD: ("battle", "battle", [_a("pack", mask=0x7F), _a("bg")], 3),
    0xBE: ("shake", "shake", [_a("mode")], 2),
    0xBF: ("special", "unsupported", [_a("sub")], 2),
    0xC0: ("circle_mask", "unsupported", [_a("size")], 2),
    0xC1: ("c1", "unsupported", [_a("value")], 2),
    0xC2: ("vehicle_hide", "unsupported", [_a("vehicle")], 2),
    0xC3: ("fade_in", "fade", [_a("speed")], 2),
    0xC4: ("fade_out", "fade", [_a("speed")], 2),
    0xC5: ("flash", "flash", [_a("color")], 2),
    0xC6: ("job_add", "unsupported", [_a("job")], 2),     # the operand is the job's bit ($0840, high bit first): job_of_bit
    0xC7: ("together", "block", [_a("length")], 2),
    0xC8: ("line", "message", [_a("dlg", "w")], 3),
    0xC9: ("song_resume", "song_resume", [_a("value", "w")], 3),
    0xCA: ("npc_bit_set", "event_bit", [_a("bit", "w", add=NPC_BIT)], 3),
    0xCB: ("npc_bit_clear", "event_bit", [_a("bit", "w", add=NPC_BIT)], 3),
    0xCC: ("cc", "unsupported", [], 1),
    0xCD: ("call", "call", [_a("event", "e")], 3),
    0xCE: ("repeat", "block", [_a("count"), _a("length")], 3),
    0xCF: ("repeat_together", "block", [_a("count"), _a("length")], 3),
    0xD0: ("spc", "sound_driver", [_a("cmd"), _a("value")], 3),
    0xD1: ("timer", "unsupported", [_a("time", "w"), _a("event")], 4),
    0xD2: ("vehicle_show", "unsupported", [_a("map"), _a("x"), _a("y"), _a("vehicle")], 5),
    # D3: object, ddxxxxxx (facing, x), y; D8: ddoooooo (facing, object), the step from the party (x, y nibbles, signed)
    0xD3: ("object_pos", "object_pos", [_a("obj", at=1, mask=0x7F), _a("x", at=2, mask=0x3F),
                                        _a("dir", at=2, mask=0xC0, shift=6), _a("y", at=3)], 4),
    0xD4: ("song_volume", "song", [_a("song"), _a("mode"), _a("volume")], 4),
    0xD5: ("sound_volume", "sound", [_a("sound"), _a("pan"), _a("volume")], 4),
    0xD6: ("vehicle", "unsupported", [_a("map", "w"), _a("vehicle")], 4),
    0xD7: ("timer_music", "unsupported", [_a("time", "w"), _a("event")], 4),
    0xD8: ("object_pos_rel", "object_pos", [_a("obj", at=1, mask=0x1F), _a("dir", at=1, mask=0xC0, shift=6),
                                            _a("x", at=2, mask=0xF0, shift=4, signed=4),
                                            _a("y", at=2, mask=0x0F, signed=4), _k("rel", 1)], 3),
    0xD9: ("palette", "unsupported", [_a("a"), _a("b")], 3),
    0xDA: ("da", "unsupported", [_a("a"), _a("b"), _a("c")], 4),
    0xDB: ("party_gfx_update", "nop", [], 1),
    0xDC: ("tutorial_menu", "unsupported", [_a("menu")], 2),
    0xDD: ("char_data", "unsupported", [_a("a"), _a("b"), _a("c")], 4),
    0xDE: ("de", "unsupported", [], 1),
    0xDF: ("df", "unsupported", [], 1),
    0xE0: ("map", "warp", [_a("map", "w", mask=0x3FF), _a("x", at=3, mask=0x3F), _a("dir", at=3, mask=0xC0, shift=6),
                           _a("y", at=4), _a("vehicle", at=5, mask=0xE0, shift=5)], 6),
    0xE1: ("map_cut", "warp", [_a("map", "w", mask=0x3FF), _a("x", at=3, mask=0x3F), _a("dir", at=3, mask=0xC0, shift=6),
                               _a("y", at=4), _a("vehicle", at=5, mask=0xE0, shift=5)], 6),
    0xE2: ("battle_can_lose", "battle", [_a("pack", mask=0x7F), _a("bg")], 3),
    0xE3: ("map_fade_out", "warp", [_a("map", "w", mask=0x3FF), _a("x", at=3, mask=0x3F),
                                    _a("dir", at=3, mask=0xC0, shift=6), _a("y", at=4),
                                    _a("vehicle", at=5, mask=0xE0, shift=5)], 6),
    0xE4: ("wait_spc2", "nop", [], 1), 0xE5: ("wait_spc3", "nop", [], 1),
    0xE6: ("grayscale", "unsupported", [], 1), 0xE7: ("e7", "unsupported", [], 1),
    0xE8: ("ending_battle", "unsupported", [_a("a"), _a("b")], 3),
    0xE9: ("ending_stats", "unsupported", [_a("value")], 2),
    0xEA: ("map_title", "nop", [], 1),
    0xEB: ("galuf_to_krile", "unsupported", [], 1),
    0xF0: ("ask", "ask", [_a("dlg", "w"), _k("no_skip", 4)], 3),
    0xF1: ("random_jump", "random_skip", [_a("mask")], 2),
    0xF3: ("tiles", "tiles", [], "tiles_nib"),
    0xF4: ("tiles_rel", "tiles", [], "tiles_nib"),
    0xFF: ("end", "return", [], 1),
}

# A mod's own commands (a new handler in the command table), by what the handler does (tools/ff5_mod_code.py reads
# the handler's bytes): name, prim, args, size. "destination" stores its operand in RAM (a mod's warp
# destination), "reward" gives reward slot b1 from a (type, id) table (DE), "reward_line" rewrites itself as the
# dialogue command with the line the last reward's type picks (one byte: DF, C8 02/04 00), "vehicle_if" a vehicle
# command (D2) behind the mod's own test; any other handler that steps the event pointer by n is "size<n>".
EXT_ROWS = {
    "starting_jobs": ("starting_jobs", "starting_jobs", [], 1),
    "destination": ("destination", "unsupported", [_a("dest")], 2),
    "reward": ("reward", "unsupported", [_a("slot")], 2),
    "reward_line": ("reward_line", "unsupported", [], 1),
    "vehicle_if": ("vehicle_if", "unsupported", [_a("map"), _a("x"), _a("y"), _a("vehicle")], 5),
}
# a handler that jumps to IncEventPtrN (C0/A628 + 8 (N - 1)) right away is an N-byte command
INC_PTR = 0xA628

DIRS = ["up", "right", "down", "left"]
# party actions (00-6F) and object actions (80-9F's operand): 01-04 move one cell; the rest are poses and effects
ACTIONS = [[]] + [["move", d, 1] for d in range(4)] + [["pose", k] for k in range(5, 0x70)]
ACTIONS[0x09] = ["show"]
ACTIONS[0x0A] = ["hide"]


def dialect(ext=None):
    """FF V's event dialect (a dict, the VM's format); ext: {code: EXT_ROWS key} for a mod's own commands."""
    ops = {}
    rows = {code: v for code, v in OPS.items()}
    for code, kind in (ext or {}).items():
        rows[code] = EXT_ROWS[kind] + ("mod",)
    for code, row in sorted(rows.items()):
        name, prim, args, size = row[:4]
        r = {"name": name, "flow": "end" if prim == "return" else "next", "cls": row[4] if len(row) > 4 else "",
             "prim": prim, "size": size, "args": args}
        if prim == "random_skip":
            r["stride"] = 4
        ops[f"{code:02X}"] = r
    return {
        "game": "ff5", "version": VERSION,
        "address_bank": 0, "dialog_mask": 0x7FFF,     # bit 15 of a line id: the window at the bottom
        "bit_count": BIT_COUNT,
        "case_first_bit": -1, "word_count": 0, "battle_lost_bit": -1,
        "frame_rate": FRAME_RATE,
        "queue": {"first": -1, "last": -1, "party_first": PARTY, "camera": -1, "npc_first": 0},
        "actions": {"dirs": DIRS},
        "byte_actions": {"first": 0x00, "last": 0x6F, "obj_shift": 8, "action_mask": 0xFF, "obj_add": PARTY,
                         "tables": {"default": ACTIONS}},
        "operand_actions": {"first": 0x80, "last": 0x9F, "obj_add": 0},
        "ops": ops,
    }


@lru_cache(maxsize=None)
@fact
def handler_sizes():
    """{code: size} from the disassembly's handlers (the first IncEventPtrN or `lda #n` + AddEventPtr each reaches);
    {} without the disassembly."""
    if not os.path.exists(DISASM):
        return {}
    lines = open(DISASM, encoding="utf-8").read().split("\n")
    i = next(k for k, l in enumerate(lines) if l.startswith("EventCmdTbl:"))
    names = []
    k = i + 1
    while len(names) < 16 + 96:
        m = re.match(r"\s+\.addr\s+(\S+)", lines[k])
        if m:
            names.append(m.group(1))
        k += 1
    codes = list(range(0x70, 0x80)) + list(range(0xA0, 0x100))
    at = {m.group(1): n for n, l in enumerate(lines) for m in [re.match(r"^(\w+):", l)] if m}
    out = {}
    for code, name in zip(codes, names):
        n = at.get(name)
        if n is None:
            continue
        for j in range(n, min(n + 400, len(lines) - 1)):
            m = re.search(r"IncEventPtr(\d)", lines[j])
            if m:
                out[code] = int(m.group(1))
                break
            m = re.search(r"lda\s+#\$?(\w+)\s*(;.*)?$", lines[j])
            if m and "AddEventPtr" in lines[j + 1]:
                out[code] = int(m.group(1), 16)
                break
    return out


def check_dialect(d=None):
    """Rows whose fixed size disagrees with the handler's (the handlers that branch on their operand before moving on
    are listed in KNOWN_BRANCHING and skipped)."""
    d = d or dialect()
    bad = []
    for code, size in handler_sizes().items():
        row = d["ops"].get(f"{code:02X}")
        if code in KNOWN_BRANCHING or row is None:
            continue
        if row["size"] != size:
            bad.append(f"{code:02X}: handler {size}, dialect {row['size']}")
    return bad


# handlers the first-exit scan can't size: F0 (3, or 7 on "no"), F1/F3/F4 (variable), F2/F5-FE (unused: crash)
KNOWN_BRANCHING = {0xF0, 0xF1, 0xF3, 0xF4}


def size_at(code, pos, dl):
    """A command's size at code[pos] by the dialect, or None."""
    op = code[pos]
    if op <= 0x6F:
        return 1
    if 0x80 <= op <= 0x9F:
        return 2
    row = dl["ops"].get(f"{op:02X}")
    if row is None:
        return None
    if row["size"] == "tiles_nib":
        if pos + 3 >= len(code):
            return None
        b = code[pos + 3]
        return 4 + ((b & 0x0F) + 1) * ((b >> 4) + 1)
    return row["size"]


def branch_reach(code, pos, op, n):
    """The furthest address a command can branch to: past a yes/no's "no" bytes, a random jump's table, a block's
    repeats (an event ends at an FF nothing jumps beyond); None for the rest."""
    if op == 0xF0:
        return pos + 3 + 4
    if op == 0xF1:
        return pos + 2 + 4 * code[pos + 1] if pos + 1 < len(code) else pos
    if op in (0xC7, 0xCE, 0xCF):
        return pos + n + code[pos + n - 1]
    return None


def is_actor(op):
    return op <= 0x6F or 0x80 <= op <= 0x9F


walk = FE.walk


# --- conditions (trigger and NPC case lists) --------------------------------------------------------------------------

# NPCCmdNumBytes ($F0-$FF): the size of each condition command
COND_SIZE = {0xF5: 4, 0xF6: 1, 0xF7: 2, 0xF8: 4, 0xF9: 5, 0xFA: 4, 0xFB: 2, 0xFC: 2, 0xFD: 2, 0xFE: 2, 0xFF: 3}
UNMET = BIT_COUNT - 1          # a condition the VM can't read: a bit nothing sets, required set


def ram_bits(addr, mask):
    """A RAM address ($0A14 on: event then NPC flags) and a bit mask -> the VM bits, or [] past the flags."""
    off = addr - FLAG_RAM
    if not 0 <= off < BIT_COUNT // 8:
        return []
    return [off * 8 + b for b in range(8) if mask >> b & 1]


def ram_bit(addr, mask):
    """A RAM bit test -> the VM bit (event and NPC flags), or None."""
    if mask & (mask - 1) or not mask:
        return None
    off = (addr & 0x3FFF) + 0x500 - FLAG_RAM
    if 0 <= off < BIT_COUNT // 8:
        return off * 8 + mask.bit_length() - 1
    return None


GIL_RAM = 0x0947               # 3 bytes
RIDING_RAM = 0x0ADC            # the vehicle the party rides (0: on foot)
VEHICLE_RAM = 0x0ADD           # 4 bytes a vehicle (1-6): map/graphic, flags, x, y
COMPARE_OPS = ("==", ">=", "<")


def ram_compare(addr, kind, value, size):
    """An FA/F9 RAM compare (kind 0 ==, 1 >=, 2 <) -> the kit VM's state compare [quantity, op, values] the PR host
    reads (SnesEventPrHost.Quantity: gil, the transportation ridden, a transportation's cell), or None (unread)."""
    op = COMPARE_OPS[kind] if kind < 3 else None
    if op is None:
        return None
    if addr == GIL_RAM and size == 2:
        return ["gil", op, [value]]                    # the low word; the SNES pairs it with the high byte's test
    if addr == GIL_RAM + 2 and size == 1 and kind == 0 and value == 0:
        return ["gil", "<", [0x10000]]
    if addr == RIDING_RAM and size == 1 and kind == 0:
        return ["riding", "==", list(VEHICLE_ROWS.get(value, ())) if value else [0]]
    v, k = divmod(addr - VEHICLE_RAM, 4)
    if 0 <= v < 6 and k in (2, 3) and size == 1 and v + 1 in VEHICLES:
        return [f"vehicle_{'xy'[k - 2]}:{VEHICLES[v + 1]}", op, [value]]
    return None


def cases(raw):
    """A condition list (event conditions, or an NPC script up to its F0) -> ([(conds [(bit, set)], event)], notes).
    FE/FD: event flag n set/clear; FC/FB: flag 256 + n; F8/F5: a RAM byte/word ANDed with a mask (set / clear: F8
    passes when the bit is set, F5 when it is clear); F6: the A button (talking: met); F7: the party faces d (a state compare, "facing"); FA/F9: RAM
    compares (unmet); FF: run event w."""
    out, conds, notes, i = [], [], Counter(), 0
    raw = bytes(raw)
    while i < len(raw):
        c = raw[i]
        n = COND_SIZE.get(c)
        if c == 0 and not conds:
            break                     # padding after the last case
        if n is None or i + n > len(raw):
            notes["bad"] += 1
            break
        b = raw[i + 1:i + n]
        if c == 0xFF:
            out.append((conds, b[0] | b[1] << 8))
            if not conds:
                break                 # an unconditional case: the game never reads past it (padding follows)
            conds = []
        elif c in (0xFE, 0xFD):
            conds.append((b[0], c == 0xFE))
        elif c in (0xFC, 0xFB):
            conds.append((256 + b[0], c == 0xFC))
        elif c in (0xF8, 0xF5):
            bit = ram_bit(b[0] | b[1] << 8, b[2])
            if bit is None:
                conds.append((UNMET, True))
                notes["ram"] += 1
            else:
                conds.append((bit, c == 0xF8))
        elif c == 0xF6:
            pass
        elif c == 0xF7:
            conds.append(["facing", "==", [b[0] & 3]])
            notes["compare"] += 1
        elif c in (0xFA, 0xF9):
            w = b[0] | b[1] << 8
            value = b[2] if c == 0xFA else b[2] | b[3] << 8
            got = ram_compare(0x500 + (w & 0x3FFF), w >> 14, value, 1 if c == 0xFA else 2)
            if got:
                conds.append(got)
                notes["compare"] += 1
            else:
                conds.append((UNMET, True))
                notes["ram"] += 1
        else:
            conds.append((UNMET, True))
            notes["ram"] += 1
        i += n
    return out, notes


# --- reading a ROM ----------------------------------------------------------------------------------------------------

# the tables an event run reads (SNES addresses: pointer table, its record base, count). A mod may move any of them
# (a mod may move the event conditions to $F04000); where the field code reads them says where they are now. The
# count is one less than the pointers: the last pointer ends the last record.
TABLES = {
    "eventScriptPtrs": 0xC83320,
    "eventCond": (0xD8E080, 0xD8E080, 703),
    "npcScript": (0xCE0000, 0xCE0000, 927),
    "eventTrigger": (0xCE2400, 0xCE2400, 511),
    "entranceTrigger": (0xCE36C0, 0xCE36C0, 511),
    "npcProp": (0xCE59C0, 0xCE59C0, 511),
}
# the maps' properties (26-byte records; a record's first word is the id the map loads under: Rom.loads_as). Read where
# the original game has it: a mod that moved it would need its address found as the tables above are.
MAP_PROPS, MAP_PROPS_SIZE = 0xCE9C00, 26
EVENT_COUNT = (0xC849DC - 0xC83320) // 3
FIELD_CODE = (0x000000, 0x010000)          # bank $C0
DISPATCH_TBL = 0xC0A508                     # EventCmdTbl: $70-$7F, then $A0-$FF


def extensions(mod, van):
    """({code: EXT_ROWS key}, [notes]) for the commands whose handler a mod changed, by what each handler's bytes do
    (tools/ff5_mod_code.py own_commands); a handler it can't size is listed and left out (unsupported)."""
    import ff5_mod_code as MC
    ext, notes = {}, []
    for code, d in sorted(MC.own_commands(mod, van, sizes=MC.vanilla_sizes()).items()):
        kind = d.get("kind")
        if kind in EXT_ROWS:
            ext[code] = kind
            notes.append(f"{code:02X}: the mod's own command (handler {d['handler'] & 0xFFFF:04X}): {kind}")
        else:
            notes.append(f"{code:02X}: the mod's own handler {d['handler'] & 0xFFFF:04X}, not a known kind: unsupported")
    return ext, notes


def job_of_bit(b):
    """C6's operand (a bit of the job field at $0840, high bit first) -> the SNES job id."""
    return (b & ~7) | (7 - (b & 7))


for _n in range(1, 8):
    EXT_ROWS[f"size{_n}"] = (f"mod_{_n}", "unsupported", [], _n)


class Rom:
    """One FF V ROM's event data, its tables found where its own field code reads them."""

    def __init__(self, data, vanilla=None):
        self.data = data
        self.vanilla = vanilla
        van = vanilla if vanilla is not None else data
        self.ext, self.notes = ({}, [])
        if vanilla is not None:
            self.ext, self.notes = extensions(data, van)
        self.dl = dialect(self.ext)
        self.at = {}
        for name, v in TABLES.items():
            if isinstance(v, int):
                self.at[name] = relocated(data, van, v, FIELD_CODE[1], FIELD_CODE[0])
            else:
                ptr, base, count = v
                self.at[name] = (relocated(data, van, ptr, FIELD_CODE[1], FIELD_CODE[0]),
                                 relocated(data, van, base, FIELD_CODE[1], FIELD_CODE[0]), count)
        self.moved = {k: v for k, v in self.at.items() if v != TABLES[k]}
        p = hirom(self.at["eventScriptPtrs"])
        self.events = [int.from_bytes(data[p + 3 * k:p + 3 * k + 3], "little") for k in range(EVENT_COUNT)]

    def records(self, name):
        """[(start, end)] file offsets of a pointer table's records (record k ends where k + 1 starts)."""
        ptr, base, count = self.at[name]
        p, b = hirom(ptr), hirom(base)      # 16-bit offsets from the base (the field code's long,x reads)
        offs = [self.data[p + 2 * k] | self.data[p + 2 * k + 1] << 8 for k in range(count + 1)]
        return [(b + offs[k], b + max(offs[k], offs[k + 1])) for k in range(count)]

    def event_body(self, e):
        """(start address, bytes) of event e (to its last command)."""
        a = self.events[e]
        off = hirom(a)
        window = self.data[off:off + 0x4000]
        w = walk(window, 0, self.dl)
        if not w:
            return a, b""
        p, _op, n = w[-1]
        return a, bytes(window[:p + max(n, 1)])

    @lru_cache(maxsize=None)
    def cond_overrides(self):
        """({(map, x, y): condition list index}, [(start, end) file offsets of the extra lists]): the spots where the
        mod's own code swaps an event trigger's condition list for one of its own (ff5_mod_code.cond_overrides: Career
        Day's key item locks). The extra lists follow the table's own (their index = count + k); a spot with no event
        trigger in the mod's tables is left out (the field only runs the hook for a trigger there)."""
        if self.vanilla is None:
            return {}, []
        import ff5_mod_code as MC
        count = self.at["eventCond"][2]
        events = {(m, x, y) for m, rows in self._triggers().items() for x, y, kind, *_ in rows if kind == "event"}
        spots, spans = {}, []
        for o in MC.cond_overrides(self.data, self.vanilla):
            key = (o["map"], o["x"], o["y"])
            if key not in events or key in spots:
                continue
            b = hirom(o["base"])
            span = (b + o["start"], b + max(o["start"], o["end"]))
            if span not in spans:
                spans.append(span)
            spots[key] = count + spans.index(span)
        return spots, spans

    @lru_cache(maxsize=None)
    def cond_lists(self):
        return [cases(self.data[s:e]) for s, e in self.records("eventCond") + self.cond_overrides()[1]]

    @lru_cache(maxsize=None)
    def npc_scripts(self):
        """[(cases, notes, the NPC's own line ids)]: the case list runs to F0, the lines (words) follow it."""
        out = []
        for s, e in self.records("npcScript"):
            raw = bytes(self.data[s:e])
            i = 0
            while i < len(raw) and raw[i] != 0xF0:
                i += COND_SIZE.get(raw[i], 1)
            cs, notes = cases(raw[:i])
            lines = [raw[j] | raw[j + 1] << 8 for j in range(i + 1, len(raw) - 1, 2)]
            out.append((cs, notes, lines))
        return out

    @lru_cache(maxsize=None)
    def loads_as(self):
        """{map: the id it loads under}, only where that is another map's. A map's properties start with the id the
        field code keeps as "the map" from then on ($0AD6: C0/5B25), and its event triggers (C0/0644) and NPCs
        (C0/3EA0) are read from that id's lists; only its exits are its own ($0AD4: C0/0683). The original game: the
        Pyramid of Moore's rooms (373, 375, 377, 379-383, 385) and 322. Such a map's own trigger and NPC lists are
        never read."""
        p, out = hirom(MAP_PROPS), {}
        for m in range(self.at["eventTrigger"][2]):
            j = p + MAP_PROPS_SIZE * m
            if j + 1 >= len(self.data):
                break
            k = (self.data[j] | self.data[j + 1] << 8) & 0x0FFF
            if k != m and WORLDS <= k < self.at["eventTrigger"][2] and m >= WORLDS:
                out[m] = k
        return out

    @lru_cache(maxsize=None)
    def npcs(self):
        """{map: [(slot, NPC script, x, y)]} (NPC properties: 7-byte records), a map that loads under another's id
        with that one's."""
        rows = {m: [(k, (self.data[j] | self.data[j + 1] << 8) & 0x3FFF, self.data[j + 3] & 0x3F,
                     self.data[j + 4] & 0x3F) for k, j in enumerate(range(s, e - 6, 7))]
                for m, (s, e) in enumerate(self.records("npcProp"))}
        ids = self.loads_as()
        return {m: rows.get(ids.get(m, m), []) for m in rows}

    @lru_cache(maxsize=None)
    def npc_sprites(self):
        """{map: {slot: sprite}} (byte 2 of an NPC's properties: its graphics)."""
        rows = {m: {k: self.data[j + 2] for k, j in enumerate(range(s, e - 6, 7))}
                for m, (s, e) in enumerate(self.records("npcProp"))}
        ids = self.loads_as()
        return {m: rows.get(ids.get(m, m), {}) for m in rows}

    @lru_cache(maxsize=None)
    def map_triggers(self):
        """{map: [(x, y, kind, a, b, c)]}: kind "event" (a = condition list), "exit" (a = map, b = x, c = y). An event
        trigger on a spot the mod's code gives its own list (cond_overrides) reads that list."""
        spots, ids = self.cond_overrides()[0], self.loads_as()
        return {m: [(x, y, k, spots.get((ids.get(m, m), x, y), a) if k == "event" else a, b, c)
                    for x, y, k, a, b, c in rows]
                for m, rows in self._triggers().items()}

    @lru_cache(maxsize=None)
    def _triggers(self):
        """Event triggers by the id a map loads under (loads_as), exits by the map itself."""
        events = {m: [(self.data[j], self.data[j + 1], "event", self.data[j + 2] | self.data[j + 3] << 8, 0, 0)
                      for j in range(s, e - 3, 4)]
                  for m, (s, e) in enumerate(self.records("eventTrigger"))}
        ids = self.loads_as()
        out = {m: list(events.get(ids.get(m, m), [])) for m in events}
        for m, (s, e) in enumerate(self.records("entranceTrigger")):
            for j in range(s, e - 5, 6):
                x, y, lo, hi, dx, dy = self.data[j:j + 6]
                out.setdefault(m, []).append((x, y, "exit", (lo | hi << 8) & 0x3FF, dx & 0x3F, dy))
        return out


# --- PR rooms --------------------------------------------------------------------------------------------------------

def snes_map_key(m):
    """An SNES map index (0-4 world maps) -> the alignment's id."""
    return WORLD_SNES + m if m < WORLDS else m


PROP_SIZE = 26                 # map properties (MapProp): bg1 layout word at 12, bg2 at 13 (bits 2-11), tileset at 8


def layout_keys(data):
    """{SNES map: [layout keys, surest first]} from the map properties: (bg1, bg2, tileset), then bg1 alone."""
    out = {}
    for m, r in enumerate(F5.Game(data).records("map_prop", PROP_SIZE)):
        bg1 = (r[12] | r[13] << 8) & 0x3FF
        bg2 = ((r[13] | r[14] << 8) & 0xFFC) >> 2
        out[m] = [("full", bg1, bg2, r[8]), ("bg1", bg1)] if bg1 else []
    return out


@lru_cache(maxsize=None)
@fact
def twin_rooms():
    """({SNES map: rows}, {SNES map: why left out}): the rooms of maps the tile alignment left without one, from their
    twins (tools/snes_map_twins.py), read from the vanilla ROM; ({}, {}) without it (a ROM-free port replays it: a
    snes_basedata fact)."""
    import snes_map_twins as T
    path = F5.vanilla_rom_path()
    if not os.path.exists(path):
        return {}, {}
    with open(path, "rb") as f:
        data = f.read()
    rom = Rom(data)
    exits = [(m, a) for m, rows in rom.map_triggers().items() for _x, _y, kind, a, _b, _c in rows if kind == "exit"]
    return T.extend(alignment(twins=False), layout_keys(data), exits)


HOSTS = {}       # {SNES map: (PR id, PR room name, dx, dy)}: a port's host rooms for maps with none (package hosts=)
HOST_SIZE = {}   # {SNES map: (width, height)}: a hosted map that becomes a PR map of its own, that map's size


def alignment(twins=True):
    """{SNES map: [(PR id, PR room name, dx, dy, aligned)]}: PR cell = SNES cell + (dx, dy). twins: the maps the tile
    alignment left without a room get their twins' rooms as copies (twin_rooms), then the port's host rooms (HOSTS:
    a room the mod's data names for a map that has none, as a copy)."""
    out = _alignment(twins)
    if twins and HOSTS:
        out = dict(out)
        for m, (pid, name, dx, dy) in HOSTS.items():
            if not out.get(m):
                out[m] = [(pid, name, dx, dy, False)]
    return out


@lru_cache(maxsize=None)
def room_pairs():
    """The pairs the tiles got wrong or missed, checked by the objects that stand there (data/ff5_room_pairs.json)."""
    from kit_data import kit_data
    with open(kit_data(os.path.join(DATA, "ff5_room_pairs.json"), "the checked SNES map and PR room pairs"),
              encoding="utf-8") as f:
        return json.load(f)


def part_area(m, rname, dx, dy):
    """(x0, y0, x1, y1): the SNES cells a part of a map takes in a PR room that holds several, or None (all)."""
    return next((tuple(r[3]) for r in room_pairs()["pairs"].get(str(m), ()) if r[:3] == [rname, dx, dy] and len(r) > 3),
                None)


@lru_cache(maxsize=None)
def _alignment(twins=True):
    if twins:
        out = dict(_alignment(twins=False))
        out.update(twin_rooms()[0])
        return _repaired(out, room_pairs().get("after") or {})
    path = os.path.join(DATA, "snes_tile_alignment_ff5.json")
    out = C.read_alignment(path, skip=("empty", "unmatched"))
    return _repaired(out, room_pairs())


@lru_cache(maxsize=None)
def _room_ids():
    """{PR room name: its PR map id}, of the rooms the tile alignment names."""
    with open(os.path.join(DATA, "snes_tile_alignment_ff5.json"), encoding="utf-8") as f:
        return {name: int(pid) for name, _, pid in (k.partition("#") for k in json.load(f))}


def _repaired(al, fix):
    """An alignment with the checked pairs put in: fix {"drop": {map: [rooms]}, "pairs": {map: [[room, dx, dy ...]]}}."""
    out = {m: list(rows) for m, rows in al.items()}
    for m, rooms in fix.get("drop", {}).items():
        out[int(m)] = [r for r in out.get(int(m), []) if r[1] not in rooms]
    for m, rows in fix.get("pairs", {}).items():
        out.setdefault(int(m), []).extend((_room_ids()[r[0]], *r[:3], True) for r in rows)
    return {m: rows for m, rows in out.items() if rows}


def reached(rom):
    """{SNES map: {(x, y)}}: the cells that show where in a map the game has anything: its event triggers, exits and
    NPCs, and where the exits and events of the whole game land on it."""
    out = {}
    for m, rows in rom.map_triggers().items():
        for x, y, kind, a, b, c in rows:
            out.setdefault(m, set()).add((x, y))
            if kind == "exit":
                out.setdefault(a, set()).add((b, c))
    for m, rows in rom.npcs().items():
        out.setdefault(m, set()).update((x, y) for _slot, _sc, x, y in rows if (x, y) != (0, 0))
    for e in range(1, len(rom.events)):
        body = _body_bytes(rom, rom.events[e])
        for pos, op, n in walk(body, 0, rom.dl):
            if op in (0xE0, 0xE1, 0xE3) and n == 6:
                out.setdefault((body[pos + 1] | body[pos + 2] << 8) & 0x3FF, set()).add((body[pos + 3] & 0x3F, body[pos + 4]))
    return out


def in_room(rname, dx, dy, x, y):
    """Whether SNES cell (x, y) falls inside a PR room at that offset."""
    w, h = room_size(rname)
    return 0 <= x + dx < w and 0 <= y + dy < h


def rooms_in_use(rom, al=None):
    """The alignment without the rooms a map only shares its layout with. The SNES keeps several places in one layout,
    each map using a part of it, so a map's twins (twin_rooms) and the tile alignment name rooms the party never sees on
    that map: a room goes from a map that has nothing in it (reached) while another map has. Left in, such a map made
    the port own the room, and the remaster's own script there answered for a place the mod has elsewhere."""
    al = alignment() if al is None else al
    cells, use = reached(rom), {}
    for m, rows in al.items():
        for r in rows:
            if m >= WORLDS:
                x0, y0, x1, y1 = part_area(m, r[1], r[2], r[3]) or (0, 0, 63, 63)
                use[m, r[0], r[2], r[3]] = any(x0 <= x <= x1 and y0 <= y <= y1 and in_room(r[1], r[2], r[3], x, y)
                                               for x, y in cells.get(m, ()))
    live = {k[1] for k, v in use.items() if v}
    return {m: [r for r in rows if m < WORLDS or m in HOSTS or use[m, r[0], r[2], r[3]] or r[0] not in live]
            for m, rows in al.items()}


@lru_cache(maxsize=None)
def _script_weights():
    from kit_data import kit_data
    with open(kit_data(os.path.join(DATA, "ff5_script_weights.json"), "what the remaster's own field scripts do"),
              encoding="utf-8") as f:
        return json.load(f)


def script_weights():
    """{the remaster's field script: "reward" | "scene"} (data/ff5_script_weights.json: tools/audit/prscript.py)."""
    return _script_weights()["scripts"]


def object_scripts():
    """{script id: name} of the remaster's field scripts."""
    return C.script_names(os.path.join(GAME_DIR, "master", "Assets", "GameAssets", "Serial", "Data", "Master"))


TILE_PRIMS = ("tiles",)


def room_changes(rom, maps, owned, entries):
    """The rooms' "shows" rows, {entity id: [script, [events]]}: a trigger's event changes the map's tiles (a wall opens,
    a switch turns), which the VM can't do to a PR room, whose walls are objects with scripts of their own. The script
    of the PR object tied to the trigger shows the same change; the router starts it once the event is over. Only a
    script that does nothing else, its fight apart (tools/audit/prscript.shows): then the one its fight goes on to runs,
    so a fight the mod took out stays out and one it kept is the event's."""
    names, shows = object_scripts(), _script_weights()["shows"]
    changing, n = {}, 0

    def changes(e):
        if e not in changing:
            changing[e] = any(rom.dl["ops"].get(f"{op:02X}", {}).get("prim") in TILE_PRIMS for c in calls(rom, e)
                              for _pos, op, _n in walk(_body_bytes(rom, rom.events[c]), 0, rom.dl))
        return changing[e]
    for m in owned:
        for r in (maps.get(str(m)) or {}).get("rooms", []):
            objs = room_objects(r["name"])
            script = {p.get("entity_id"): names.get(p.get("script_id") or 0) for _fn, _t, _x, _y, p in objs}
            rows, tied = {}, {t[6] for t in r["triggers"]}
            # a step trigger no object stands on, next to objects that show its change: the mod moved the trigger (its
            # Phoenix Tower has one spot between the two walls): they are its objects
            for x, y, entry in r.get("steps", []):
                at = C.row_cell(r, x, y)
                if at is None or not any(e and changes(e) for _c, e in entries[str(entry)]["cases"]):
                    continue
                for e in sorted({p["entity_id"] for _fn, t, ox, oy, p in objs if "entity_id" in p and p["entity_id"] not in tied
                                 and shows.get(script[p["entity_id"]]) is not None
                                 and max(abs(ox - at[0]), abs(oy - at[1])) <= 1}):
                    r["triggers"].append(["tile", x, y, entry, -1, -1, e])
                    tied.add(e)
                    if e in r.get("cut", ()):
                        r["cut"].remove(e)
            for t in r["triggers"]:
                if t[6] in rows or shows.get(script.get(t[6])) is None:
                    continue
                evs = sorted({e for _c, e in entries[str(t[3])]["cases"] if e and changes(e)})
                if evs:
                    rows[t[6]] = [shows[script[t[6]]] or script[t[6]], evs]
            if rows:
                r["shows"] = {str(k): v for k, v in sorted(rows.items())}
                n += len(rows)
    return n


def flag_driven(maps, owned):
    """The maps the mod left alone that the port must own all the same: an object that stands for one of the map's
    triggers has a script that gives something, fights, changes the party or plays a scene, and goes by the remaster's
    own story flags. A port sets those only where the mod's bits say so (native_flags), so the script goes by a story
    that never happened (the Fork Tower's: who is in which team); the SNES map's own event goes by the bits the mod's
    events do set, on the VM."""
    names, by_flags = object_scripts(), set(_script_weights()["by_flags"])
    out = set()
    for m, d in maps.items():
        if int(m) < WORLDS or int(m) in owned:
            continue
        for r in d["rooms"]:
            tied = {t[6] for t in r["triggers"]}
            if any(p.get("entity_id") in tied and names.get(p.get("script_id") or 0) in by_flags
                   for _fn, _t, _x, _y, p in room_objects(r["name"])):
                out.add(int(m))
    return out


def landings(rom):
    """{SNES map: {(event, x, y)}} of the events that warp the party onto one of its step triggers: on the SNES the
    trigger under an arriving party runs."""
    steps = {(m, x, y) for m, rows in rom.map_triggers().items() for x, y, kind, _a, _b, _c in rows if kind == "event"}
    out = {}
    for e in range(1, len(rom.events)):
        body = _body_bytes(rom, rom.events[e])
        for pos, op, n in walk(body, 0, rom.dl):
            if op in (0xE0, 0xE1, 0xE3) and n == 6:
                m = (body[pos + 1] | body[pos + 2] << 8) & 0x3FF
                if m >= WORLDS and (m, body[pos + 3] & 0x3F, body[pos + 4]) in steps:
                    out.setdefault(m, set()).add((e, body[pos + 3] & 0x3F, body[pos + 4]))
    return out


def landed_on(rom, maps, owned, entries):
    """{SNES map: {(x, y)}}: the step triggers an event of an owned map warps the party onto. The remaster has no trigger
    there: the script it left the first map by does that part too, and the port plays the mod's event in its place (the
    Fork Tower: who climbs which side is settled on arrival). The kit runs the trigger under an arriving party
    (SnesEventRouter.EventDone), so the port owns those maps and answers those cells, changed or not. Left alone: a
    trigger that goes by the way the party faces or by the flags the SNES keeps a trigger quiet with right after a warp
    (508-511): none of those runs on arrival."""
    played = {e for m in owned for r in [maps.get(str(m)) or {}]
              for entry in [t[2] for t in r.get("tiles", [])] + [n[3] for n in r.get("npcs", [])]
              for _c, first in entries.get(str(entry), {}).get("cases", []) for e in calls(rom, first)}
    steps = {(m, x, y): a for m, rows in rom.map_triggers().items() for x, y, kind, a, _b, _c in rows if kind == "event"}
    out = {}
    for m, spots in landings(rom).items():
        if not (maps.get(str(m)) or {}).get("rooms"):
            continue
        for e, x, y in spots:
            cases = entries[str(TRIGGER_BASE + steps[m, x, y])]["cases"]
            quiet = any(c[0] == "facing" or isinstance(c[0], int) and 508 <= c[0] <= 511 for cs, _ev in cases for c in cs)
            if e in played and not quiet and any(ev for _c, ev in cases):
                out.setdefault(m, set()).add((x, y))
    return out


CHEST_TYPE = 7      # a PR object that is a treasure chest


def cut_objects(rom):
    """FrontEnd.maps' cut: the objects of a PR room whose own script gives a reward, starts a fight, changes the party
    or plays a scene, where the SNES map the room stands for has nothing on their cell. The map's own tables say
    everything a player can meet there, so on the SNES nothing happens on that cell: the mod took the event out, or
    has it somewhere else. Left alone: an object on one of the map's exits (the remaster's scripted doors), a chest
    (the port's chest tables decide it) and one parked off the room's cells (scenes start those, no player does)."""
    names, weights, triggers = object_scripts(), script_weights(), rom.map_triggers()

    def cut(m, _rname, objs, trig, cell):
        if m < WORLDS:
            return []           # the world maps: the PR's own vehicles and doors
        doors = {cell(x, y) for x, y, kind, _a, _b, _c in triggers.get(m, []) if kind == "exit"}
        tied = {r[6] for r in trig}
        return sorted({p["entity_id"] for _fn, t, x, y, p in objs
                       if "entity_id" in p and p["entity_id"] not in tied and (x, y) not in doors
                       and t != CHEST_TYPE and x >= 0 and y >= 0
                       and names.get(p.get("script_id") or 0) in weights})
    return cut


room_dir, room_objects, points, warp = FE.room_dir, FE.room_objects, FE.points, FE.warp
ADDED_ENTITY_FIRST = 9000      # entity ids of the NPC objects a port adds to a host room
INIT_NPC_SWITCH = (0xD8E000, 0x80)   # the NPC switches a new game starts with (the disassembly's init_npc_switch)


@lru_cache(maxsize=None)
def room_id(name):
    """The PR map id of a room name (map.csv), or None."""
    import csv
    with open(os.path.join(GAME_DIR, "master", "Assets", "GameAssets", "Serial", "Data", "Master", "map.csv"),
              encoding="utf-8") as f:
        return next((int(r["id"]) for r in csv.DictReader(f) if r["map_name"] == name), None)


@lru_cache(maxsize=None)
def room_size(name):
    """(width, height) of a PR room's tile grid (its collision layers; a room without one, as the world maps: its
    tile map's), (0, 0) for a room the game names and doesn't have."""
    d = room_dir(name)
    if not os.path.isdir(d):
        return 0, 0
    for part in ("collision.json", "tilemap.json", "entity_default.json"):
        path = os.path.join(d, part)
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
        layers = got["layers"] if part == "collision.json" else [got]
        if layers and layers[-1].get("width"):
            return layers[-1]["width"], layers[-1].get("height") or 0
    return 0, 0


@lru_cache(maxsize=None)
@fact
def npc_looks():
    """{SNES NPC sprite: PR look (asset_id)}: the look most of the PR's NPC objects standing where the game's own
    NPCs with that sprite stand have (the tile alignment's own rooms, the vanilla ROM's placements; {} without it: a
    ROM-free port replays it, a snes_basedata fact)."""
    from collections import defaultdict
    path = F5.vanilla_rom_path()
    if not os.path.exists(path):
        return {}
    with open(path, "rb") as f:
        rom = Rom(f.read())
    votes = defaultdict(Counter)
    sprites = rom.npc_sprites()
    al = alignment(twins=False)
    for m, rows in rom.npcs().items():
        for _pid, rname, dx, dy, _ok in al.get(m, []):
            objs = room_objects(rname)
            for slot, _sc, x, y in rows:
                p = match_object(objs, "npc", x + dx, y + dy)
                if p and "asset_id" in p:
                    votes[sprites[m][slot]][p["asset_id"]] += 1
    return {g: c.most_common(1)[0][0] for g, c in votes.items()}
match_object = C.match_object


def _ff4():
    import ff4_events as F4E
    return F4E


def vehicle_ops(op, b, mn):
    """D2 (show vehicle: world map, x, y, vvvaaagg) -> SetVehicle [PR transportation, PR world map, x, y, 0]; C2 (hide
    vehicle v) -> LoseVehicle per row v can be. mn(name, i): a PR script command. None for anything else."""
    if op == 0xD2 and len(b) >= 4:
        v, g = b[3] >> 5, b[3] & 0x1F
        rows = alignment().get(b[0]) if b[0] < WORLDS else None
        t = VEHICLE_GRAPHICS.get((v, g), VEHICLES.get(v))
        if not rows or not t:
            return None
        pid, _name, dx, dy, _aligned = rows[0]
        return [mn("SetVehicle", i=[t, pid, b[1] + dx, b[2] + dy, 0])]
    if op == 0xC2 and b and b[0] in VEHICLE_ROWS:
        return [mn("LoseVehicle", i=[t]) for t in VEHICLE_ROWS[b[0]]]
    return None


# B7 (add/remove character: bit 7 removes, bits 0-2 the character; bit 3 is the character byte's own flag, kept as the
# handler ORs it in) -> the PR's own named SysCalls, one per character (Last.Interpreter.Instructions.SystemCall.Current
# JoinButz ... SecededKrile): Bartz, Lenna, Galuf, Faris, Krile
PARTY_NAMES = ["バッツ", "レナ", "ガラフ", "ファリス", "クルル"]
PARTY_JOIN, PARTY_LEAVE = "パーティ加入：", "パーティ離脱："


def party_ops(b, mn):
    """B7 <char> -> [SysCall "パーティ加入：<name>"] or, with bit 7, "パーティ離脱：<name>"; None for no character."""
    if not b or (b[0] & 7) >= len(PARTY_NAMES):
        return None
    return [mn("SysCall", s=[(PARTY_LEAVE if b[0] & 0x80 else PARTY_JOIN) + PARTY_NAMES[b[0] & 7]],
               comment=f"SNES B7 {b[0]:02X}")]


FRAME_RATE = 60.0988   # the SNES's frames a second (NTSC)


def spc_ops(b, mn):
    """D0 <interrupt> <value> (the sound driver's interrupts, ff5-spc.asm IntPtrs) -> PR ops, or None:
    80/81 ddddmmmm: fade the playing BGM to volume m/15 over d*16 frames -> {"ops": [], "bgm_fade": [volume 0-1,
    seconds]}: the event host fades the channels that play, independent of the user's mixer setting;
    F0/F1/F2: stop song and sounds / the song / the sounds -> StopBGM, StopSE. 82 (sounds alone), 83-8B (relative
    volume, tempo, pitch) and F3-F5 (mono, mute) have no PR command yet."""
    if len(b) < 2:
        return None
    cmd = b[0]
    if cmd in (0x80, 0x81):
        return {"ops": [], "bgm_fade": [round((b[1] & 15) / 15, 4), round((b[1] >> 4) * 16 / FRAME_RATE, 4)]}
    if cmd in (0xF0, 0xF1, 0xF2):
        out = []
        if cmd != 0xF2:
            out.append(mn("StopBGM", r=[0]))
        if cmd != 0xF1:
            out.append(mn("StopSE", i=[1]))
        return out
    return None


# --- package ---------------------------------------------------------------------------------------------------------

def _body_bytes(rom, a):
    off = hirom(a)
    return FE.body(rom.data[off:off + 0x4000], 0, rom.dl)


def map_events(rom):
    """{SNES map: {event ids its triggers and NPCs can run}} (the whole ROM's, worked out once per Rom: a port asks for
    it per map)."""
    got = getattr(rom, "_map_events", None)
    if got is None:
        got = FE.map_events(rom, Rom.cond_lists, Rom.npc_scripts)
        rom._map_events = got
    return got


def calls(rom, e, seen=None):
    """Event e and every event it calls (CD), transitively."""
    seen = set() if seen is None else seen
    if e in seen or not 0 < e < len(rom.events):
        return seen
    seen.add(e)
    body = _body_bytes(rom, rom.events[e])
    for pos, op, n in walk(body, 0, rom.dl):
        if op == 0xCD and n == 3:
            calls(rom, body[pos + 1] | body[pos + 2] << 8, seen)
    return seen


def owned_maps(mod, van):
    """SNES maps whose triggers, NPCs, case lists or reachable events (calls included) the mod changed."""
    me = map_events(mod)

    def events(rom, m):
        evs = set()
        for e in me.get(m, ()):
            calls(rom, e, evs)
        return evs
    return FE.changed_maps(mod, van, Rom.cond_lists, Rom.npc_scripts, events,
                           lambda rom, e: _body_bytes(rom, rom.events[e]),
                           case_key=lambda c: c[0], npc_key=lambda c: (c[0], c[2]))


def vanilla_triggers(mod, van):
    """{SNES map: [[kind, x, y, entry]]} ("tile" or "npc", the package's entry key): the triggers and NPCs the mod left
    exactly as the original game has them (their cell, case list and every event they can run), for the port audit:
    on those the port has nothing of the mod's to carry (FrontEnd.same_triggers)."""
    got = FE.same_triggers(mod, van, Rom.cond_lists, Rom.npc_scripts, calls,
                           lambda rom, e: _body_bytes(rom, rom.events[e]),
                           case_key=lambda c: c[0], npc_key=lambda c: (c[0], c[2]))
    return {m: [[k, x, y, (TRIGGER_BASE if k == "tile" else NPC_BASE) + i] for k, x, y, i in rows]
            for m, rows in sorted(got.items())}


def npc_objects(objs):
    """[(entity id, asset id, x, y, rank)]: a PR room's NPC objects, in any of its layouts (rank 0: the room's own
    layout entity_default.json, always on the field; 1: a story layout)."""
    t = C.NPC_TYPE
    seen = {}
    for fn, kind, x, y, p in objs:
        if kind == t and "entity_id" in p and "asset_id" in p:
            row = (p["entity_id"], p["asset_id"], x, y, 0 if fn == "entity_default.json" else 1)
            if p["entity_id"] not in seen or row[4] < seen[p["entity_id"]][4]:
                seen[p["entity_id"]] = row
    return list(seen.values())


@lru_cache(maxsize=None)
@fact
def sprite_votes():
    """{SNES sprite: {PR asset: share}} over the vanilla ROM's position-matched NPCs (tools/snes_room_actors.py); {}
    without the ROM (a ROM-free port replays it: a snes_basedata fact)."""
    import snes_room_actors as RA
    path = F5.vanilla_rom_path()
    if not os.path.exists(path):
        return {}
    with open(path, "rb") as f:
        rom = Rom(f.read())
    sprites, pairs = rom.npc_sprites(), []
    for m, rows in alignment(twins=False).items():
        for _pid, rname, dx, dy, _aligned in rows:
            objs = room_objects(rname)
            for slot, _sc, x, y in rom.npcs().get(m, []):
                p = match_object(objs, "npc", x + dx, y + dy)
                if p and "asset_id" in p and sprites[m][slot] not in CHARACTER_SPRITES:
                    pairs.append((sprites[m][slot], p["asset_id"]))
    return RA.sprite_votes(pairs)


def scene_cells(rom, m):
    """{NPC slot: (x, y)}: the SNES cell map m's events first put each slot on (D3, absolute)."""
    out = {}
    evs = set()
    for e in sorted(map_events(rom).get(m, ())):
        calls(rom, e, evs)
    for e in sorted(evs):
        body = _body_bytes(rom, rom.events[e])
        for pos, op, n in walk(body, 0, rom.dl):
            if op == 0xD3 and n == 4:
                out.setdefault(body[pos + 1] & 0x7F, (body[pos + 2] & 0x3F, body[pos + 3]))
    return out


DOOR_TYPE = 3     # PR map object type: a door (GotoMap)
NO_SPRITE = 0     # the SNES sprite of an NPC with no picture (a spot that is talked to): its PR look draws nothing


def _stand_ins(objs, x, y):
    """[entity id] of the PR objects at cell (x, y) that run a script when the player acts on them and are neither NPCs
    nor doors (the remaster's event objects: a pedestal, a sealed weapon, a piano, a boss's spot), the room's own layout
    first: those on the cell, else those one cell from it (the remaster puts a piano's object on the piano, the SNES
    its NPC on the stool)."""
    out = []
    for fn, t, ox, oy, p in objs:
        dist = abs(ox - x) + abs(oy - y)
        if dist <= 1 and t not in (C.NPC_TYPE, DOOR_TYPE) and (p.get("script_id") or 0) > 0 and "entity_id" in p:
            out.append((dist, fn != "entity_default.json", p["entity_id"]))
    near = min((r[0] for r in out), default=0)
    seen = []
    for _dist, _late, eid in sorted(r for r in out if r[0] == near):
        if eid not in seen:
            seen.append(eid)
    return seen


def _answer_untied(rom, vrom, maps, owned, entries, code, events, add_npc, landed={}):
    """The mod's triggers and NPCs that no PR object stands for (FrontEnd.unanswered), answered by the port itself, room
    by room; -> a tally.
      - a step trigger: the room's "steps" row [x, y, entry]: the kit's router starts it when the party steps on the
        cell (PrKit SnesEventRouter). A door of the remaster's on the cell is tied to it as a "pass" trigger (an
        eighth column, 1): the door gives way to the trigger's event and opens when the case list runs none, as the
        SNES checks a cell's event before its exit.
      - an NPC a scene actor match already gave a PR object: that object takes the talk while the NPC's own switch
        is set (a "gated" trigger, the eighth column 2: the mod's event hides its NPC when it has given its reward,
        and the remaster's object has no such switch).
      - an NPC with a scripted object of the remaster's on its cell or beside it (_stand_ins: a crystal shard, a
        sealed weapon, a piano): the object stands in for it (a "stand-in" trigger, the eighth column 3): the mod's
        event while the NPC's own switch is set, and nothing once it is off, as the SNES has nothing there then (the
        object's own script, which the port may have edited to give the mod's reward, never runs).
      - any other NPC: an NPC object of the port's own (add_npc; the package's "added"), on its record's cell.
    landed: {map: {(x, y)}}, step triggers answered whether the mod changed them or not (landed_on).
    A cell outside every room of the map stays unanswered (the audit's finding), a step cell or an NPC's: no room
    draws that part of the map, and an object put there would count as one the player can reach."""
    from types import SimpleNamespace
    from audit.events import Events
    ev = Events(SimpleNamespace(dl=rom.dl, pkg={"entries": entries}, code=code, events=events, owned=owned))
    same = {m: {tuple(r) for r in rows} for m, rows in vanilla_triggers(rom, vrom).items()}
    for m, cells in landed.items():
        same[m] = {row for row in same.get(m, ()) if row[0] != "tile" or row[1:3] not in cells}
    left = FE.unanswered(maps, owned, entries, same, lambda entry: {b for b, _v in ev.entry_effects(entry).bits})
    sprites, tally = rom.npc_sprites(), Counter()
    for m, by_room in left.items():
        d = maps[str(m)]
        inside = {}
        for k, r in enumerate(d["rooms"]):
            w, h = HOST_SIZE.get(m) or room_size(r["name"])
            def fits(x, y, r=r, w=w, h=h):
                at = C.row_cell(r, x, y)
                return at is not None and 0 <= at[0] < w and 0 <= at[1] < h
            inside[k] = fits
        for k, rows in sorted(by_room.items()):
            r = d["rooms"][k]
            objs = None
            for kind, x, y, entry, slot in rows:
                if kind == "tile":
                    if not inside[k](x, y):
                        tally["unanswered"] += not any(f(x, y) for f in inside.values())
                        continue
                    r.setdefault("steps", []).append([x, y, entry])
                    tally["step_cells"] += 1
                    objs = room_objects(r["name"]) if objs is None else objs
                    for eid in sorted({p["entity_id"] for _fn, t, ox, oy, p in objs if t == DOOR_TYPE
                                       and (ox, oy) == C.row_cell(r, x, y) and "entity_id" in p}):
                        r["triggers"].append(["tile", x, y, entry, -1, -1, eid, 1])
                        tally["door_triggers"] += 1
                    continue
                key = f"{slot:02X}"
                if sprites.get(m, {}).get(slot) in CHARACTER_SPRITES:
                    tally["unanswered"] += 1
                elif r["entities"].get(key, 0) > 0:
                    r["triggers"].append(["npc", x, y, entry, -1, -1, r["entities"][key], 2])
                    tally["actor_talks"] += 1
                elif not inside[k](x, y):
                    tally["unanswered"] += not any(f(x, y) for f in inside.values())
                elif eids := _stand_ins(objs := room_objects(r["name"]) if objs is None else objs,
                                        *(C.row_cell(r, x, y) or (x + r["dx"], y + r["dy"]))):
                    for eid in eids:
                        r["triggers"].append(["npc", x, y, entry, -1, -1, eid, 3])
                    tally["stand_ins"] += 1
                else:
                    # (a sprite with no PR look: the look of the SNES's own unseen NPCs, so the spot is talked to)
                    px, py = C.row_cell(r, x, y) or (x + r["dx"], y + r["dy"])
                    if not add_npc(m, slot, entry - NPC_BASE, x, y, r["id"], r["name"], px - x, py - y, r["entities"],
                                   r["triggers"], look=npc_looks().get(NO_SPRITE)):
                        tally["unanswered"] += 1
    return tally


def _cond(c):
    """A case condition as the package writes it: [bit, 1|0], or a state compare [quantity, op, [values]]."""
    return list(c) if isinstance(c, list) else [c[0], int(c[1])]


def package(data, name="ff5_vanilla", *, vanilla=None, own="changed", items=None, parties=None, battle_groups=None,
            pr_ops=None, dialog=None, songs=None, sounds=None, hosts=None):
    """The VM package (a dict) for FF V ROM bytes `data`.
    vanilla: RPGe's bytes (owned maps = those the mod changed; own="all" owns every map, a list owns those);
    items: {SNES item id: PR content id}; parties: the PR monster_party ids that exist; battle_groups: {event battle
    index: SNES formation} (the event battle table); pr_ops: fn(rom, op, operand bytes) -> [PR ops] or None, for the
    commands the port gives the PR's own commands (jobs, spells, rewards); dialog: {line id: row} (the text step's);
    songs / sounds: {SNES song / sound: PR bgm / SE} (tools/ff5_song_map.py); hosts: {SNES map: {"room", "dx", "dy"}}, a
    PR room the mod's data gives a map no PR room stands for: the map's talking NPCs that fall inside it and have no PR
    object get new ones (added_npcs), shown only while the room stands for that map (the package's "added")."""
    global HOSTS, HOST_SIZE
    HOSTS, HOST_SIZE = {}, {}
    for m, h in (hosts or {}).items():
        if (h.get("own_map") or {}).get("size"):
            HOST_SIZE[int(m)] = tuple(h["own_map"]["size"])
        pid = room_id(h["room"])
        if pid is not None:
            HOSTS[int(m)] = (pid, h["room"], int(h.get("dx", 0)), int(h.get("dy", 0)))
    rom = Rom(data, vanilla)
    dl = rom.dl
    # events: every body packed into one blob (FF V's events branch only forward by length and call by index)
    spans = {e: (a, _body_bytes(rom, a)) for e, a in enumerate(rom.events) if e}
    code, at, _where = pack(spans)
    events = [0] + [at[e] for e in range(1, len(rom.events))]
    # entries
    conds, scripts = rom.cond_lists(), rom.npc_scripts()
    notes = Counter()
    for t in list(conds) + list(scripts):
        notes.update(t[1])
    entries = FE.entries(conds, scripts, _cond)
    # dialogue: yes/no lines get the PR's two-answer window
    lines = dict(dialog or {})
    for d in FE.asks(code, events, dl, lambda b, pos, op, n: b[pos + 1] | b[pos + 2] << 8 if op == 0xF0 and n == 3 else None):
        lines[str(d)] = FE.ask_row(dict(lines.get(str(d), {})))
    # maps and rooms
    import snes_room_actors as RA
    mn = rom.npcs()
    sprites, votes, scenes, tally = rom.npc_sprites(), sprite_votes(), {}, Counter()

    added = {}      # (PR map id, room name) -> [(SNES map, slot, NPC record cell in the room, look, show bit, entity)]
    looks = None

    def add_npc(m, slot, sc, x, y, pid, rname, dx, dy, ents, trig, scene_actor=False, look=None):
        # an NPC object of the port's own for SNES NPC `slot` in this room (the package's "added"): it talks through
        # the router, and shows while the room stands for map m and the NPC's switch is set
        nonlocal looks
        if looks is None:
            looks = npc_looks()
        look = looks.get(sprites.get(m, {}).get(slot), look)
        if look is None:
            return False
        rows = added.setdefault((pid, rname), [])
        eid = ADDED_ENTITY_FIRST + len(rows)
        rows.append((m, slot, x + dx, y + dy, look, -1 if scene_actor else NPC_BIT + sc, eid))
        ents[f"{slot:02X}"] = eid
        if not scene_actor:
            trig.append(["npc", x, y, NPC_BASE + sc, -1, -1, eid])
        tally["added_npcs"] += 1
        return True

    def npc(m, slot, sc, x, y, p, ents, trig):
        # a party character's sprite: the scene moves that character's PR field entity (its talk trigger, if the
        # PR has an object there, stays the object's)
        c = CHARACTER_SPRITES.get(sprites.get(m, {}).get(slot))
        if not c:
            scene_npcs = (hosts or {}).get(m, {}).get("scene_npcs", ())
            scene_actor = slot in scene_npcs
            if m in HOSTS and (p is None or scene_actor) and ((x, y) != (0, 0) or scene_actor):
                pid, rname, dx, dy = HOSTS[m]
                w, h = HOST_SIZE.get(m) or room_size(rname)
                if 0 <= x + dx < w and 0 <= y + dy < h:
                    return add_npc(m, slot, sc, x, y, pid, rname, dx, dy, ents, trig, scene_actor)
            return False
        ents[f"{slot:02X}"] = -c
        tally["chars"] += 1
        if p:
            trig.append(["npc", x, y, NPC_BASE + sc, -1, -1, p["entity_id"]])
        return True

    def room(m, objs, dx, dy, ents):
        # scene actors position matching missed: the free NPC object with their picture, nearest where the map's
        # events put them (tools/snes_room_actors.py)
        free = [(slot, sprites.get(m, {}).get(slot), x, y) for slot, _sc, x, y in mn.get(m, [])
                if f"{slot:02X}" not in ents]
        if free and votes:
            cells = scenes.setdefault(m, scene_cells(rom, m))
            got = RA.match([(slot, g, (cells.get(slot, (x, y))[0] + dx, cells.get(slot, (x, y))[1] + dy))
                            for slot, g, x, y in free], npc_objects(objs), set(ents.values()), votes)
            for slot, e in got.items():
                ents[f"{slot:02X}"] = e
            tally["actors"] += len(got)
    maps = FE.maps(rom, npc, room, al=rooms_in_use(rom), cut=cut_objects(rom))
    owned = FE.owned(own, maps, rom, vanilla)
    landed = {}
    if own == "changed" and vanilla is not None:
        owned |= flag_driven(maps, owned)
        landed = landed_on(rom, maps, owned, entries)
        owned |= set(landed)
    for m, d in maps.items():
        if int(m) not in owned:
            for r in d["rooms"]:
                r.pop("cut", None)      # the remaster's own events are that map's port
    vrom = Rom(vanilla) if vanilla is not None else None
    if vrom is not None:
        tally.update(_answer_untied(rom, vrom, maps, owned, entries, code, events, add_npc, landed))
    tally["room_changes"] = room_changes(rom, maps, owned, entries)
    # warps and PR ops, per command
    warps, ops = {}, {}
    added_points = {}   # (PR map id, room name) -> [(point id, PR cell x, y)]: arrival points a host room lacks

    def exact_point(dest, x, y, pid, rname, dx, dy):
        # World maps and hosted rooms load directly on the SNES event's destination cell.
        px, py = x + dx, y + dy
        pts = points(rname)
        if any(q[1] == px and q[2] == py for q in pts):
            return [pid, next(q[0] for q in pts if q[1] == px and q[2] == py), dest]
        rows = added_points.setdefault((pid, rname), [])
        hit = next((r for r in rows if r[1] == px and r[2] == py), None)
        if hit is None:
            hit = (max([q[0] for q in pts] + [r[0] for r in rows] + [0]) + 1, px, py, dest)
            rows.append(hit)
        return [pid, hit[0], dest]

    for pos, op, n in FE.each_command(code, events, dl):
        if op in (0xE0, 0xE1, 0xE3) and n == 6:
            dest = (code[pos + 1] | code[pos + 2] << 8) & 0x3FF
            wx, wy = code[pos + 3] & 0x3F if dest >= WORLDS else code[pos + 3], code[pos + 4]
            rows = alignment().get(dest, ()) if dest < WORLDS else ()
            if rows:
                w = exact_point(dest, wx, wy, *rows[0][:4])
            elif dest in HOSTS:
                w = exact_point(dest, wx, wy, *HOSTS[dest])
            else:
                w = warp(dest, wx, wy)
            if w:
                warps[str(pos)] = w
        elif pr_ops is not None and dl["ops"].get(f"{op:02X}", {}).get("prim") in PR_OP_PRIMS:
            got = pr_ops(rom, op, bytes(code[pos + 1:pos + n]))
            if got:
                # a list of PR ops, or {"ops": [...], "bits": [[bit, 1|0]]} (VM bits the command sets as well)
                row = got if isinstance(got, dict) else {"ops": got}
                next_pos = pos + n
                # The opening puts its vehicle at the destination just before loading the world map. The PR
                # initializes world-map transportation during that load, so apply the placement on arrival.
                if (op == 0xD2 and next_pos + 5 < len(code) and code[next_pos] in (0xE0, 0xE1, 0xE3)
                        and ((code[next_pos + 2] << 8 | code[next_pos + 1]) & 0x3FF) == code[pos + 1] < WORLDS):
                    row["after_warp"] = next_pos
                ops[str(pos)] = row
    # a mod that rewrote the new-game event starts there (the kit's PortStart), not in the PR's own opening
    start = None
    if vrom is not None:
        mine, theirs = calls(rom, NEW_GAME_EVENT), calls(vrom, NEW_GAME_EVENT)
        if mine != theirs or any(_body_bytes(rom, rom.events[e]) != _body_bytes(vrom, vrom.events[e]) for e in mine):
            start = FE.start(code, events, dl, warps, NEW_GAME_EVENT,
                             lambda b, pos, op, n: b[pos + 1] | b[pos + 2] << 8 if op == 0xCD and n == 3 else None)
            if start:
                start["gil"] = NEW_GAME_GIL   # (snes_port.set_start: the event's own grant is the whole of it)
    extra = {"start": start} if start else {}
    if rom.loads_as():
        # the maps that load under another's id (their triggers and NPCs above are that map's): the SNES names them
        # by that id (the port audit's records)
        extra["loads_as"] = {str(m): k for m, k in sorted(rom.loads_as().items())}
    spots = rom.cond_overrides()[0]
    if spots:
        # the mod's own condition lists for set trigger spots (its key item locks): SNES map, cell, the entry used
        extra["cond_overrides"] = [{"snes_map": m, "x": x, "y": y, "entry": TRIGGER_BASE + k}
                                   for (m, x, y), k in sorted(spots.items())]
    # the NPC switches a new game starts with (the game copies the table into its NPC flags): the VM starts from them, so
    # NPCs the mod shows from the start (its warp area's stars) aren't hidden
    a, n = INIT_NPC_SWITCH
    extra["init_bits"] = {"first": NPC_BIT, "hex": bytes(rom.data[hirom(a):hirom(a) + n]).hex()}
    # the PR scenario flags the remaster's own scripts check for scenes the VM plays (data/snes_native_flags.json)
    flags = native_flags(rom=rom)
    if flags:
        extra["native_flags"] = flags
    if added_points:
        # the port writes these arrival points into the rooms (added_points)
        extra["added_points"] = {str(pid): [{"room": r, "point": i, "x": x, "y": y, "snes_map": d} for i, x, y, d in rows]
                                 for (pid, r), rows in sorted(added_points.items())}
    if added:
        # the port writes these objects into the rooms (added_npcs); the host shows each only while its room stands
        # for its SNES map and the NPC's show bit is set
        extra["added"] = {str(pid): [{"room": r, "snes_map": m, "npc": slot, "x": x, "y": y, "look": look, "show_bit": bit,
                                      "entity": e} for m, slot, x, y, look, bit, e in rows]
                          for (pid, r), rows in sorted(added.items())}
    HOSTS, HOST_SIZE = {}, {}
    return FE.document(
        name, code, events, entries, lines, items, FE.packs(battle_groups or {}, parties), maps, owned, ops, warps,
        FE.exits(rom, maps), songs, sounds, **extra,
        notes={"unread_conditions": notes.get("ram", 0), "state_compares": notes.get("compare", 0),
               "bad_condition_lists": notes.get("bad", 0),
               "scene_actors": tally["actors"], "added_npcs": tally["added_npcs"],
               "step_cells": tally["step_cells"], "door_triggers": tally["door_triggers"],
               "actor_talks": tally["actor_talks"], "unanswered": tally["unanswered"],
               "character_slots": tally["chars"],
               "moved_tables": {k: (f"{v:06X}" if isinstance(v, int) else [f"{x:06X}" for x in v[:2]])
                                for k, v in rom.moved.items()},
               "commands": rom.notes})


def native_flags(game="ff5", rom=None):
    """[[segment, flag index, SNES event bit]]: the game's rows of data/snes_native_flags.json (KitDataMissing without
    the file: a port without it would quietly leave the scenes' flags out). A row that names its scene's SNES event
    (its fifth column) gets a fourth, 1, when the mod's version of that event plays no scene (scene_cut): the mod cut
    it, so the remaster's own scene stays cut too (NativeStoryFlags reads the flag as set)."""
    from kit_data import kit_data
    path = kit_data(os.path.join(DATA, "snes_native_flags.json"), "the PR scenario flags of scenes the VM plays")
    with open(path, encoding="utf-8") as f:
        rows = json.load(f).get(game, [])
    out = []
    for r in rows:
        row = list(r[:3])
        if rom is not None and len(r) > 4 and r[4] is not None and scene_cut(rom, r[4]):
            row.append(1)
        out.append(row)
    return out


def scene_cut(rom, e):
    """Whether event e, with every event it calls, plays no scene in this ROM (snes_event_common.plays_scene): a mod
    that cut the scene left bit writes in its place."""
    steps = [op for x in sorted(calls(rom, e)) for _pos, op, _n in walk(_body_bytes(rom, rom.events[x]), 0, rom.dl)]
    return bool(steps) and not C.plays_scene(steps, rom.dl)


def battle_groups(data):
    """{event battle index: SNES formation} (the event battle table, $D07800: 256 words)."""
    off = hirom(0xD07800)
    return {k: data[off + 2 * k] | data[off + 2 * k + 1] << 8 for k in range(256)}


def coverage(data, vanilla=None):
    """({primitive: commands} over every event's commands, {unknown code: n}, events that walked)."""
    rom = Rom(data, vanilla)
    starts = list(dict.fromkeys(rom.events[e] for e in range(1, len(rom.events))))
    c, unknown = FE.count(rom.dl, ((_body_bytes(rom, a), 0) for a in starts))
    return c, unknown, len(starts)


def _load(path, base=None, defines=()):
    import snes_patch as SP
    with open(F5.vanilla_rom_path(), "rb") as f:
        van = SP.unheader(f.read())
    if not path:
        return van, van
    return SP.load(path, van, base=base, defines=SP.defines(list(defines))), van


def cli_package_args(data):
    return {"battle_groups": battle_groups(data)}


def package_summary(pkg):
    return f"{len(pkg['owned'])} owned maps, {len(base64.b64decode(pkg['code']))} code bytes,", pkg["notes"]


def moved_text(moved):
    return {k: (hex(v) if isinstance(v, int) else [hex(x) for x in v[:2]]) for k, v in moved.items()}


main = FE.main


if __name__ == "__main__":
    main()
