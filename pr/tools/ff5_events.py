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
              E7      jump into a table of 4-byte entries by which characters can act (fit_skip)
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
import bisect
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
import snes_native_scripts  # noqa: E402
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
# the row on one world map (0-4), where the remaster's own scenes use another there: a chocobo of the merged world (9:
# sc_e_0130 and sc_e_0492_1, the SNES's events 192 and 223 on the same cells; row 3 is the Boko of its scenes, who can't be
# got off: its landing group is none), that world's airship (19: sc_e_0162_54), and the airship under its sea (13)
VEHICLE_WORLDS = {(1, 2): 9, (6, 2): 19, (6, 4): 13}
# and in the rooms that are flown through: the airship around the flying Ronka Ruins (sc_e_0072_1, sc_e_0485_4)
VEHICLE_ROOMS = {(6, 221): 12}
# ... while the one that climbed there (11) waits on the world below: the remaster's way down puts the party back on it
# (sc_30190_to_world), and without it leaves them in the grass
VEHICLE_WAITS = {12: 11}
VEHICLE_ROWS = {1: (3, 9), 2: (5,), 3: (4,), 4: (8,), 5: (2, 10, 14, 15, 18), 6: (6, 7, 11, 12, 13, 17, 19, 20)}
# the remaster's own SysCalls that put the party on a row, as its scenes use them after a SetVehicle on the party's cell
# (sc_e_0005, sc_e_0202: Boko; sc_map_30450: a chocobo; sc_e_0025_2: the pirate ship), and the one that takes it off without
# a sound, before a map change (sc_e_0026, sc_30190_to_world). Each boarding call has its row in its code and does nothing
# for another: "飛空艇（第3世界）" is row 7's (GetOnAirShipThird), 19's is GetOnAirShipAmphibious's
BOARD = {3: "乗り物に乗る：チョコボ", 9: "乗り物に乗る：チョコボ(通常)", 5: "乗り物に乗る：黒チョコボ", 4: "乗り物に乗る：飛竜",
         8: "乗り物に乗る：潜水艇", 13: "乗り物に乗る：潜水艇（第3世界）", 2: "乗り物に乗る：船", 6: "乗り物に乗る：飛空艇",
         19: "乗り物に乗る：飛空艇（船、潜水艇）", 12: "乗り物に乗る：飛空艇（空中要塞専用）"}
ALIGHT = "乗り物から降りる【アニメ・BGMなし】"
# the primitives the port gives PR ops (package pr_ops): the host's own ones aside, a shop opens the PR's product group
PR_OP_PRIMS = ("unsupported", "shop", "sound_driver", "starting_jobs", "offer", "name_check")
# the airship's rows that sail (transportation.csv type 2 beside the ship's own 2 and 10): the SNES's vehicle 6 afloat
AFLOAT_ROWS = (12, 14, 15, 17, 18)
WORLD_SNES = 32768             # the alignment's id of world map n (0-4)
WORLDS = 5
NEW_GAME_EVENT = 0x10        # field-main.asm NewGame: `ldx #$0010` (the intro) before the field loop
# The party's gil when that event starts. Measured in the emulator (2026-12-24, a randomizer's seed): $0947 reads 500
# once its new-game event has run, and that event's `AF 32` gives 500 by itself. The remaster starts a new game with
# INIT_GIL 500 and its opening grants none: a port that runs the mod's event on top of that started with 1000.
NEW_GAME_GIL = 0
# and its inventory ($0640), measured the same way: empty, so after the event it holds what the event gave.
NEW_GAME_ITEMS = ()


def hirom(addr):
    return addr & 0x3FFFFF


# --- dialect -------------------------------------------------------------------------------------------------------

def _a(key, kind="b", **mods):
    return [key, kind, mods] if mods else [key, kind]


def _k(key, value):
    """A constant operand (no byte read: at the command's own code, masked to 0, plus the value)."""
    return [key, "b", {"at": 0, "mask": 0, "add": value}]


GIL = {"mask": 0x7F, "mul": 10, "mul_if": [0x80, 1000]}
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
    0xA8: ("hp", "restore", [_a("char", at=1, mask=0xC0, shift=6), _a("amount", at=1, mask=0x3F)], 2),
    0xA9: ("mp", "restore", [_a("char", at=1, mask=0xC0, shift=6), _a("amount", at=1, mask=0x3F)], 2),
    0xAA: ("item_add", "item", [_a("item")], 2),
    0xAB: ("item_remove", "item", [_a("item")], 2),
    0xAC: ("spell_learn", "unsupported", [_a("spell")], 2),
    0xAD: ("inn", "offer", [_a("price")], 2),
    0xAE: ("pixelate", "unsupported", [_a("mode")], 2),
    # the SNES gives ten times the operand (AF 32 in a new game: 500 gil; tools/audit/compare.py saw it on the emulator)
    # and a thousand times one with the high bit set (C0/BF60: B0 E4 takes 100,000)
    0xAF: ("gil_add", "gil", [_a("gil", **GIL)], 2),
    0xB0: ("gil_remove", "gil", [_a("gil", **GIL)], 2),
    0xB1: ("party_gfx", "word", [_k("word", 0), _a("value")], 2),      # the party's figure, kept: LOOK_RAM
    0xB2: ("wait_frames", "wait", [_a("frames")], 2),
    0xB3: ("wait_15", "wait", [_a("frames", mul=15)], 2),
    0xB4: ("song", "song", [_a("song")], 2),
    0xB5: ("sound", "sound", [_a("sound")], 2),
    0xB6: ("cutscene", "unsupported", [_a("cutscene")], 2),
    0xB7: ("party_change", "unsupported", [_a("char")], 2),
    0xB8: ("color_add", "tint", [_a("color")], 2),
    0xB9: ("color_sub", "tint", [_a("color")], 2),
    0xBA: ("status_remove", "status", [_a("char", mask=7), _a("status")], 3),
    0xBB: ("status_set", "status", [_a("char", mask=7), _a("status")], 3),
    0xBC: ("status_toggle", "status", [_a("char", mask=7), _a("status")], 3),
    0xBD: ("battle", "battle", [_a("pack", mask=0x7F), _a("bg"), _a("dark", at=1, mask=0x80)], 3),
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
    0xD1: ("timer", "unsupported", [_a("time"), _a("event", "e")], 4),
    0xD2: ("vehicle_show", "unsupported", [_a("map"), _a("x"), _a("y"), _a("vehicle")], 5),
    # D3: object, ddxxxxxx (facing, x), y; D8: ddoooooo (facing, object), the step from the party (x, y nibbles, signed)
    0xD3: ("object_pos", "object_pos", [_a("obj", at=1, mask=0x7F), _a("x", at=2, mask=0x3F),
                                        _a("dir", at=2, mask=0xC0, shift=6), _a("y", at=3)], 4),
    # the second byte's high digit x 16 frames: how long the song takes to come up (0: at once)
    0xD4: ("song_volume", "song", [_a("song"), _a("fade_frames", at=2, mask=0xF0), _a("volume", at=3)], 4),
    0xD5: ("sound_volume", "sound", [_a("sound"), _a("pan"), _a("volume")], 4),
    0xD6: ("vehicle", "unsupported", [_a("map", "w"), _a("vehicle")], 4),
    0xD7: ("timer_shown", "unsupported", [_a("time"), _a("event", "e")], 4),
    0xD8: ("object_pos_rel", "object_pos", [_a("obj", at=1, mask=0x1F), _a("dir", at=1, mask=0xC0, shift=6),
                                            _a("x", at=2, mask=0xF0, shift=4, signed=4),
                                            _a("y", at=2, mask=0x0F, signed=4), _k("rel", 1)], 3),
    0xD9: ("palette", "unsupported", [_a("a"), _a("b")], 3),
    0xDA: ("da", "unsupported", [_a("a"), _a("b"), _a("c")], 4),
    0xDB: ("party_gfx_update", "nop", [], 1),
    0xDC: ("tutorial_menu", "unsupported", [_a("menu")], 2),
    0xDD: ("char_data", "unsupported", [_a("at", "w"), _a("value")], 4),
    0xDE: ("de", "unsupported", [], 1),
    0xDF: ("df", "unsupported", [], 1),
    0xE0: ("map", "warp", [_a("map", "w", mask=0x3FF), _a("parent", at=2, mask=0x40, shift=6), _a("x", at=3, mask=0x3F), _a("dir", at=3, mask=0xC0, shift=6),
                           _a("y", at=4), _a("vehicle", at=5, mask=0xE0, shift=5)], 6),
    0xE1: ("map_cut", "warp", [_a("map", "w", mask=0x3FF), _a("parent", at=2, mask=0x40, shift=6), _a("x", at=3, mask=0x3F), _a("dir", at=3, mask=0xC0, shift=6),
                               _a("y", at=4), _a("vehicle", at=5, mask=0xE0, shift=5)], 6),
    0xE2: ("battle_can_lose", "battle", [_a("pack", mask=0x7F), _a("bg"), _a("dark", at=1, mask=0x80)], 3),
    0xE3: ("map_fade_out", "warp", [_a("map", "w", mask=0x3FF), _a("parent", at=2, mask=0x40, shift=6), _a("x", at=3, mask=0x3F),
                                    _a("dir", at=3, mask=0xC0, shift=6), _a("y", at=4),
                                    _a("vehicle", at=5, mask=0xE0, shift=5)], 6),
    0xE4: ("wait_spc2", "nop", [], 1), 0xE5: ("wait_spc3", "nop", [], 1),
    0xE6: ("grayscale", "unsupported", [], 1), 0xE7: ("who_acts", "fit_skip", [], 1),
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
# destination; "destination_unread": nothing in the ROM loads it again), "name_check" compares a name the player gives
# with the mod's (own_commands), "reward" gives reward slot b1 from a (type, id) table (DE), "reward_line" rewrites itself as the
# dialogue command with the line the last reward's type picks (one byte: DF, C8 02/04 00), "vehicle_if" a vehicle
# command (D2) behind the mod's own test; any other handler that steps the event pointer by n is "size<n>".
EXT_ROWS = {
    "starting_jobs": ("starting_jobs", "starting_jobs", [], 1),
    "destination": ("destination", "unsupported", [_a("dest")], 2),
    "destination_unread": ("destination", "nop", [_a("dest")], 2),
    "name_check": ("name_check", "name_check", [], 1),
    "reward": ("reward", "unsupported", [_a("slot")], 2),
    "reward_line": ("reward_line", "unsupported", [], 1),
    "vehicle_if": ("vehicle_if", "unsupported", [_a("map"), _a("x"), _a("y"), _a("vehicle")], 5),
}
# a handler that jumps to IncEventPtrN (C0/A628 + 8 (N - 1)) right away is an N-byte command
INC_PTR = 0xA628

DIRS = ["up", "right", "down", "left"]
# party actions (00-6F) and object actions (80-9F's operand): 01-04 move one cell; 06 makes the object's next step a leap of
# two cells (05 only lifts the figure on its way: one cell as ever); the rest are poses and effects
ACTIONS = [[]] + [["move", d, 1] for d in range(4)] + [["pose", k] for k in range(5, 0x70)]
ACTIONS[0x06] = ["leap"]
ACTIONS[0x09] = ["show"]
ACTIONS[0x0A] = ["hide"]


# the PR characters of the SNES's character numbers: Bartz, Lenna, Galuf, Faris, Krile, Galuf and Krile in one place in the
# party (C0/C164 takes 2 and 4 for the same)
CHARACTERS = [[1], [2], [3, 5], [4], [3, 5]]
# the PR's condition of each bit of a member's first status byte ($051A): dark, zombie, poison, float, mini, toad, stone,
# wounded
STATUSES = [9, 34, 10, 409, 401, 402, 11, 5]
# E7: the bits the handler ORs together for the characters that can act, and the table it jumps into (15 calls of 4 bytes)
FIT = [[1, 1], [2, 2], [3, 4], [4, 8], [5, 4]]
FIT_STRIDE, FIT_ENTRIES = 4, 15
# more of a command's dialect row than its arguments (SnesEventOp)
ROW_FIELDS = {
    0xA8: {"characters": CHARACTERS, "full": 0x1F}, 0xA9: {"characters": CHARACTERS, "full": 0x1F},
    0xBA: {"characters": CHARACTERS, "statuses": STATUSES}, 0xBB: {"characters": CHARACTERS, "statuses": STATUSES},
    0xBC: {"characters": CHARACTERS, "statuses": STATUSES},
    0xE7: {"stride": FIT_STRIDE, "fit": FIT}, 0xF1: {"stride": 4},
}
# What a command does to the screen's light ($43 the fade's step, $45 the brightness): the events say it each time. E0 fades out,
# loads the map and fades in before the event goes on; E3 leaves the new map black and E1 the screen as it was, until C3. A menu,
# a shop and a fight come back with the screen lit (a fight whose number has bit 7: black, the event fades in), as does the map's title.
LIGHT = {"in": (0xC3, 0xE0, 0xBD, 0xE2, 0xEA, 0x7A, 0xDC, 0xA1, 0xEB), "out": (0xC4, 0xE3), "keep": (0xE1,)}
for _light, _codes in LIGHT.items():
    for _code in _codes:
        ROW_FIELDS.setdefault(_code, {})["light"] = _light
# what a command does on the SNES that the port leaves out, and why ("limit" of its row; the port audit lists a command a
# player can reach that has no primitive, no PR command and no reason here)
_VIEW = "a picture effect of the SNES's own (it changes nothing in the story): "
LIMITS = {
    0x7B: _VIEW + "the background scrolls by itself, by a register the remaster's maps have no part for",
    0x7D: _VIEW + "the window mask is turned off, and the port never draws the mask (C0)",
    0x7F: _VIEW + "the ending's own drawing mode",
    0xAE: _VIEW + "the mosaic; the remaster's fades play around it",
    0xB1: "the VM keeps the number (a trigger can ask for it); the party's figure stays the remaster's own",
    0xB6: "a cutscene drawn by its own program (the title, the crystals breaking): the remaster's are movies and scripts "
          "of its own (the credits, F0, are played: credits_ops)",
    0xB8: _VIEW + "a colour added to the screen", 0xB9: _VIEW + "a colour taken from the screen",
    0xBF: _VIEW + "programs of the SNES's scenes (the ground giving way, the meteorite, the tornado)",
    0xC0: _VIEW + "a circle of light that closes or opens around the party",
    0xC1: _VIEW + "which layers and sprites the colour effects take in",
    0xD9: _VIEW + "one background palette changed for another",
    0xDA: _VIEW + "one colour of a palette",
    0xDC: "the Beginner's House's menu lessons, which play by themselves: the remaster has none (their line is shown)",
    0xDD: "a byte of a party member's record: none but the monster they caught is kept that way in the remaster (it counts "
          "the party's escapes itself, what the Brave Blade's event resets)",
    0xE6: _VIEW + "the ending's sepia picture (the remaster's own needs an end the SNES event never gives)",
    0xE8: "the ending's battle pictures: the remaster's credits have them (credits_ops)",
    0xE9: "the ending's records, after the credits: the remaster's credits end on the title (credits_ops)",
}

# the operands a row's reason doesn't cover, since they do change the game (the audit lists them where the port has no
# command for them): BF 00 is the game over (command_ops), BF 01 the way back to the world map's cell the party came from
LIMITS_BUT = {0xBF: {"sub": [0, 1]}}

# The flags the game clears itself, with no event command. An event sets 1FC or 1FD to keep the trigger it stands on
# quiet (55 case lists want 1FC clear) and the next step the party takes clears both (C0/102F and C0/1357, the start of
# a step on the world map and in a field: LDA #$FC / JSR $C796 / LDA #$FD / JSR $C796). Both map loaders call
# C0/54A7. STZ $0A34 and STZ $0A35 at C0/54BF clear the temporary flags 100..10F, then C0/54E4 clears 1F1 and
# 1FD. Otherwise a switch in a different dungeon can skip the Odin fight (101 is also its victory flag).
STEP_CLEARS = (0x1FC, 0x1FD)
LOAD_CLEARS = (*range(0x100, 0x110), 0x1F1, 0x1FD)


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
        if code not in (ext or {}):
            r.update(ROW_FIELDS.get(code, {}))
            if code in LIMITS:
                r["limit"] = LIMITS[code]
                if code in LIMITS_BUT:
                    r["limit_but"] = LIMITS_BUT[code]
        ops[f"{code:02X}"] = r
    return {
        "game": "ff5", "version": VERSION,
        "address_bank": 0, "dialog_mask": 0x7FFF,     # bit 15 of a line id: the window at the bottom
        "bit_count": BIT_COUNT,
        "case_first_bit": -1, "word_count": 1, "battle_lost_bit": -1,
        "step_clears": list(STEP_CLEARS), "load_clears": list(LOAD_CLEARS),
        "frame_rate": FRAME_RATE,
        "keep_song_bit": KEEP_SONG_BIT,
        "cell_after_event": 1,        # the field looks at the cell the party rests on every turn (C0/0147 -> C0/061A)
        # a room an event warps to stays black until the event lights it (LIGHT); on a lit screen it is seen with the first command
        # that takes time (changing the map's tiles takes none)
        "rooms_open_black": {"set_up": ["tiles"]},
        "view_follows_party": 1,      # the party's object is what the view follows, also while it is hidden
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
    if op == 0xE7:
        return pos + 1 + FIT_STRIDE * (FIT_ENTRIES - 1)
    return None


def is_actor(op):
    return op <= 0x6F or 0x80 <= op <= 0x9F


def prim(dl, op):
    """What a command does: its dialect primitive; "actor": the party's step or pose; "object": another figure's."""
    return "actor" if op <= 0x6F else "object" if is_actor(op) else (dl["ops"].get(f"{op:02X}") or {}).get("prim")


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


def _ram_bits(addr, mask):
    """ram_bits of a word's address and mask."""
    return ram_bits(addr, mask & 0xFF) + ram_bits(addr + 1, mask >> 8)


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
LOOK_RAM = 0x0ADA              # the party's figure (B1 writes it: the VM's word 0)
MEMBER_RAM, MEMBER_SIZE, HELD = 0x0500, 0x50, 0x15    # a party member's record, and in it the monster they caught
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
    if addr == LOOK_RAM and size == 1:
        return ["word:0", op, [value]]
    who, k = divmod(addr - MEMBER_RAM, MEMBER_SIZE)
    if 0 <= who < 4 and k == HELD and size == 1 and kind == 0:
        return [f"held_monster:{who}", "==", [value]]  # the SNES's monster: package() gives it the PR's id
    v, k = divmod(addr - VEHICLE_RAM, 4)
    if 0 <= v < 6 and k in (2, 3) and size == 1 and v + 1 in VEHICLES:
        rows = dict.fromkeys([VEHICLES[v + 1], *VEHICLE_ROWS[v + 1]])      # (whichever of them the player has)
        return [f"vehicle_{'xy'[k - 2]}:{','.join(map(str, rows))}", op, [value]]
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
            notes["button"] += 1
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
        if kind == "destination" and d.get("read") is False:
            kind = "destination_unread"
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


EXTRA_LIST = 0x40     # how far a condition list past the table's own is read (cases() stops at its first plain case)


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
        count = self.at["eventCond"][2] + len(self.added_triggers()[1])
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
    def added_triggers(self):
        """({(map, x, y): condition list index}, [(start, end) of lists past the table's own], {(map, x, y): {"unless":
        [bits], "sets": [bits]}}): the event triggers the mod's own code adds to a map's (ff5_mod_code.trigger_spots:
        a rift's door, the second world's submarine): the first row for the party's cell from the hook's first to
        its last. A list index past the table's own is read through the pointers there, as the field code would."""
        if self.vanilla is None:
            return {}, [], {}
        import ff5_mod_code as MC
        ptr, base, count = self.at["eventCond"]
        spots, spans, rules = {}, [], {}
        ids = self.loads_as()
        for o in MC.trigger_spots(self.data, self.vanilla):
            t = hirom(o["table"])
            m = ids.get(o["map"], o["map"])
            first = o["from"] if o["from"] is not None else self.records("eventTrigger")[m][0] - t
            row = next((j for j in range(t + first, t + o["to"], 4)
                        if self.data[j] == o["x"] and self.data[j + 1] == o["y"]), None)
            if row is None:
                continue
            k = self.data[row + 2] | self.data[row + 3] << 8
            if k >= count:
                p = hirom(ptr) + 2 * k
                s = self.data[p] | self.data[p + 1] << 8
                spans.append((hirom(base) + s, hirom(base) + s + EXTRA_LIST))
                k = count + len(spans) - 1
            key = (m, o["x"], o["y"])
            spots[key] = k
            rule = {"unless": _ram_bits(*o["unless"]) if o["unless"] else [],
                    "sets": [b for a, mask in o["sets"] for b in _ram_bits(a, mask)]}
            if rule["unless"] or rule["sets"]:
                rules[key] = rule
        return spots, spans, rules

    @lru_cache(maxsize=None)
    def trigger_rules(self):
        """{condition list index: {"unless", "sets"}} of the added triggers with a test or writes of their own (lists only
        they read: cond_lists adds the test to every case, package() the writes)."""
        spots, _spans, rules = self.added_triggers()
        own = self.cond_overrides()[0]
        return {own.get(key, spots[key]): rule for key, rule in rules.items()}

    @lru_cache(maxsize=None)
    def npc_overrides(self):
        """({(map, slot): NPC script index}, [(start, end) file offsets of the extra lists]): cond_overrides for talking:
        the NPCs beside a cell from which the mod's own code gives the talk a case list of its own
        (ff5_mod_code.npc_overrides: an Odin who waits for a flag). The extra lists follow the table's own,
        one for each NPC, whose own script still numbers the flag that shows it (npc_switch)."""
        if self.vanilla is None:
            return {}, []
        import ff5_mod_code as MC
        count, rows = self.at["npcScript"][2], self._npcs()
        slots, spans = {}, []
        for o in MC.npc_overrides(self.data, self.vanilla):
            b = hirom(o["base"])
            for k, _sc, x, y in rows.get(o["map"], ()):
                if abs(x - o["x"]) + abs(y - o["y"]) == 1:
                    slots[o["map"], k] = count + len(spans)
                    spans.append((b + o["start"], b + max(o["start"], o["end"])))
        return slots, spans

    def npc_switch(self, script):
        """The NPC script whose number is the flag that shows an NPC with this script: its own, or for a case list of
        the mod's code (npc_overrides) the one the NPC's record names."""
        at = {k: spot for spot, k in self.npc_overrides()[0].items()}.get(script)
        return script if at is None else next(sc for slot, sc, _x, _y in self._npcs()[at[0]] if slot == at[1])

    @lru_cache(maxsize=None)
    def cond_lists(self):
        out = [cases(self.data[s:e]) for s, e in
               self.records("eventCond") + self.added_triggers()[1] + self.cond_overrides()[1]]
        for k, rule in self.trigger_rules().items():
            cs, notes = out[k]
            out[k] = [([(b, False) for b in rule["unless"]] + conds, event) for conds, event in cs], notes
        return out

    @lru_cache(maxsize=None)
    def npc_scripts(self):
        """[(cases, notes, the NPC's own line ids)]: the case list runs to F0, the lines (words) follow it."""
        out = []
        for s, e in self.records("npcScript") + self.npc_overrides()[1]:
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

    def _npcs(self):
        """{map: [(slot, NPC script, x, y)]} (NPC properties: 7-byte records), by the id a map loads under."""
        return {m: [(k, (self.data[j] | self.data[j + 1] << 8) & 0x3FFF, self.data[j + 3] & 0x3F,
                     self.data[j + 4] & 0x3F) for k, j in enumerate(range(s, e - 6, 7))]
                for m, (s, e) in enumerate(self.records("npcProp"))}

    @lru_cache(maxsize=None)
    def npcs(self):
        """_npcs, a map that loads under another's id with that one's; an NPC the mod's code gives its own case list
        (npc_overrides) has that script."""
        rows, ids, own = self._npcs(), self.loads_as(), self.npc_overrides()[0]
        return {m: [(k, own.get((ids.get(m, m), k), sc), x, y) for k, sc, x, y in rows.get(ids.get(m, m), [])]
                for m in rows}

    @lru_cache(maxsize=None)
    def empty_npcs(self):
        """{map: {slot}} of the NPC records that are all zeros: how a mod takes one off a map without moving the rest."""
        rows = {m: {k for k, j in enumerate(range(s, e - 6, 7)) if not any(self.data[j:j + 7])}
                for m, (s, e) in enumerate(self.records("npcProp"))}
        ids = self.loads_as()
        return {m: rows.get(ids.get(m, m), set()) for m in rows}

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
        for (m, x, y), k in self.added_triggers()[0].items():
            events[m] = [t for t in events.get(m, []) if t[:2] != (x, y)] + [(x, y, "event", k, 0, 0)]
        ids = self.loads_as()
        out = {m: list(events.get(ids.get(m, m), [])) for m in events}
        for m, (s, e) in enumerate(self.records("entranceTrigger")):
            for j in range(s, e - 5, 6):
                x, y, lo, hi, dx, dy = self.data[j:j + 6]
                out.setdefault(m, []).append((x, y, "exit", (lo | hi << 8) & 0x3FF, dx & 0x3F, dy))
        return out

    def arrival_facing(self):
        """{map: [[x, y, way]]}: the cells a door leads to whose event trigger goes by the way the party faces, with the
        way that door has it look (0 up, 1 right, 2 down, 3 left). A cell whose doors disagree is left out. The field
        looks at the cell the party rests on, so such a trigger runs, or not, as the party arrives."""
        conds, asks, ways = self.cond_lists(), set(), {}
        for m, rows in self.map_triggers().items():
            asks |= {(m, x, y) for x, y, kind, a, _b, _c in rows if kind == "event" and a < len(conds)
                     and any(c[0] == "facing" for cs, e in conds[a][0] if e for c in cs)}
        for s, e in self.records("entranceTrigger"):
            for j in range(s, e - 5, 6):
                _x, _y, lo, hi, dx, dy = self.data[j:j + 6]
                ways.setdefault(((lo | hi << 8) & 0x3FF, dx & 0x3F, dy), set()).add(dx >> 6)
        out = {}
        for m, x, y in sorted(asks & set(ways)):
            if len(ways[m, x, y]) == 1:
                out.setdefault(str(m), []).append([x, y, *ways[m, x, y]])
        return out


# --- PR rooms --------------------------------------------------------------------------------------------------------

KEEP_SONG_BIT = 510           # a map that loads plays its own song unless this flag is set (C0/57BD-57C9)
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
    """({SNES map: rows}, {SNES map: why left out}): the tile alignment with the rooms of the maps it left without one
    (their twins') and the rooms it gave to the wrong twin put right, by where the doors go (tools/snes_map_twins.py:
    extend, settle; data/ff5_room_pairs.json "after": what the doors can't tell). Read from the vanilla ROM; ({}, {})
    without it (a ROM-free port replays it: a snes_basedata fact)."""
    path = F5.vanilla_rom_path()
    if not os.path.exists(path):
        return {}, {}
    with open(path, "rb") as f:
        data = f.read()
    return FE.twin_rooms(Rom(data), _alignment(twins=False), layout_keys(data), Rom.cond_lists, range(WORLDS), room_pairs(),
                         _room_ids())


HOSTS = {}       # {SNES map: (PR id, PR room name, dx, dy)}: a port's host rooms for maps with none (package hosts=)
HOST_SIZE = {}   # {SNES map: (width, height)}: a hosted map that becomes a PR map of its own, that map's size


def alignment(twins=True):
    """{SNES map: [(PR id, PR room name, dx, dy, aligned)]}: PR cell = SNES cell + (dx, dy). twins: the maps the tile
    alignment left without a room get their twins' rooms as copies (twin_rooms), then the port's host rooms (HOSTS:
    a room named for a map that has none, as a copy)."""
    out = _alignment(twins)
    if twins and HOSTS:
        out = {**out, **{m: [(*host, False)] for m, host in HOSTS.items()}}
    return out


def room_hosts(rom, mine=()):
    """{SNES map: {"room", "dx", "dy", ...}}: the host rooms of a port: its mod's own (mine), then those of the game's maps
    the remaster has no room for (data/ff5_room_hosts.json) that a way of this ROM leads to."""
    from kit_data import kit_data
    with open(kit_data(os.path.join(DATA, "ff5_room_hosts.json"), "the rooms for maps the remaster doesn't have"),
              encoding="utf-8") as f:
        game = {int(m): h for m, h in json.load(f).items() if m.isdigit()}
    led = {b for _a, _x, _y, b, _bx, _by in FE.ways(rom, Rom.cond_lists)}
    out = {int(m): h for m, h in dict(mine).items()}
    return {**out, **{m: h for m, h in sorted(game.items()) if m in led and m not in out}}


@lru_cache(maxsize=None)
def room_pairs():
    """The pairs the tiles got wrong or missed, checked by the objects that stand there (data/ff5_room_pairs.json)."""
    from kit_data import kit_data
    with open(kit_data(os.path.join(DATA, "ff5_room_pairs.json"), "the checked SNES map and PR room pairs"),
              encoding="utf-8") as f:
        return json.load(f)


def part_area(m, rname, dx, dy):
    """(x0, y0, x1, y1): the SNES cells a part of a map takes in a PR room that holds several, or None (all)."""
    fix = room_pairs()
    return next((tuple(r[3]) for pairs in (fix["pairs"], fix["after"]["pairs"]) for r in pairs.get(str(m), ())
                 if r[:3] == [rname, dx, dy] and len(r) > 3), None)


@lru_cache(maxsize=None)
def _alignment(twins=True):
    if twins:
        return twin_rooms()[0] or C.repaired_alignment(_alignment(twins=False), room_pairs().get("after") or {},
                                                       _room_ids())
    path = os.path.join(DATA, "snes_tile_alignment_ff5.json")
    out = C.read_alignment(path, skip=("empty", "unmatched"))
    return C.repaired_alignment(out, room_pairs(), _room_ids())


@lru_cache(maxsize=None)
def _room_ids():
    """{PR room name: its PR map id}, of the rooms the tile alignment names."""
    with open(os.path.join(DATA, "snes_tile_alignment_ff5.json"), encoding="utf-8") as f:
        return {name: int(pid) for name, _, pid in (k.partition("#") for k in json.load(f))}


def is_world(m):
    """Whether an SNES map id is one of the world maps."""
    return m < WORLDS


WARP_OPS = (0xE0, 0xE1, 0xE3)


def warp_at(code, pos, op, n):
    """(SNES map, x, y) the warp command at pos lands on, or None (no warp)."""
    if op not in WARP_OPS or n != 6:
        return None
    dest = (code[pos + 1] | code[pos + 2] << 8) & 0x3FF
    return dest, code[pos + 3] if dest < WORLDS else code[pos + 3] & 0x3F, code[pos + 4]


def warp_commands(rom):
    """[(event, SNES map, x, y)]: every warp command of every event."""
    out = []
    for e in range(1, len(rom.events)):
        body = event_bytes(rom, e)
        out += [(e, *w) for pos, op, n in walk(body, 0, rom.dl) if (w := warp_at(body, pos, op, n))]
    return out


def quiet_on_arrival(conds):
    """Whether a trigger's conditions keep it from running under a party a warp put on it: it goes by the way the party
    faces, or by the flags an event sets to keep a trigger quiet until the party's next step (1FC-1FF: STEP_CLEARS)."""
    return any(c[0] == "facing" or isinstance(c[0], int) and 0x1FC <= c[0] <= 0x1FF for c in conds)


def rooms_in_use(rom, al=None):
    """The alignment without the rooms a map only shares its layout with (FrontEnd.rooms_in_use); a port's host rooms
    (HOSTS) stay."""
    return FE.rooms_in_use(rom, al, keep=HOSTS)


# the remaster's own scripted objects in the rooms a port owns: what is cut, what shows a room change, what the port
# owns because of them (the rules: tools/snes_native_scripts.py; the scripts: data/ff5_script_weights.json)
NS = snes_native_scripts.NativeScripts(FE)


room_dir, room_objects, points, warp = FE.room_dir, FE.room_objects, FE.points, FE.warp
INIT_NPC_SWITCH = (0xD8E000, 0x80)   # the NPC switches a new game starts with (the disassembly's init_npc_switch)


def room_id(name):
    """The PR map id of a room name, or None."""
    return FE.room_ids().get(name)


room_size = FE.room_size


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
    for sprite, look in FE.sprite_pairs(rom, alignment(twins=False), rom.npc_sprites()):
        votes[sprite][look] += 1
    return {g: c.most_common(1)[0][0] for g, c in votes.items()}


match_object = C.match_object


# SetVehicle's layer on a world map (3 the remaster's "UpperLayer", 2 its "GroundLayer"): the one the party walks on there,
# the first world's another than the others' (their entrances' in entity_default, and the remaster's scenes for the third
# world). 0 would be the one the party stands on at that moment: a scene in some room's upper part left its vehicle where
# the world map neither shows it nor lets anybody board it.
WORLD_LAYER = {0: 3, 1: 2, 2: 2, 3: 2, 4: 2}


# SetVehicle's facing (0 up, 1 right, 2 down, 3 left), as the remaster's scenes give it: an airship is parked
# facing left. The first world's map has an airship of its own whose facing is used instead, the others have none.
FACES, FACES_LEFT = 2, (6, 7, 11, 17, 18, 19, 20)


def place_vehicle(v, graphic, m, x, y, mn, layer):
    """The PR ops that stand vehicle v (its graphic, None unknown) on a cell of SNES map m, a world map or a room that is
    flown through: any other row it can be off the maps first (the SNES has one of each: the airship the game turned into a
    ship is another row), then SetVehicle [row, PR map, x, y, layer, facing]. Returns (row, ops), or (None, None)."""
    rows = alignment().get(m)
    row = VEHICLE_ROOMS.get((v, m)) if m >= WORLDS else \
        VEHICLE_GRAPHICS.get((v, graphic)) or VEHICLE_WORLDS.get((v, m)) or VEHICLES.get(v)
    if not rows or not row:
        return None, None
    pid, _name, dx, dy, _aligned = rows[0]
    return row, [mn("LoseVehicle", i=[t]) for t in VEHICLE_ROWS[v] if t not in (row, VEHICLE_WAITS.get(row))] + \
        [mn("SetVehicle", i=[row, pid, x + dx, y + dy, layer, 3 if row in FACES_LEFT else FACES])]


def vehicle_ops(op, b, mn):
    """D2 (show vehicle: world map, x, y, vvvaaagg) -> SetVehicle [PR transportation, PR world map, x, y, layer, facing], the rows
    vehicle v could also be off the maps; C2 (hide vehicle v) -> LoseVehicle per row v can be. mn(name, i): a PR script
    command. None for anything else."""
    if op == 0xD2 and len(b) >= 4:
        return place_vehicle(b[3] >> 5, b[3] & 0x1F, b[0], b[1], b[2], mn, WORLD_LAYER.get(b[0], 0))[1]
    if op == 0xC2 and b and b[0] in VEHICLE_ROWS:
        return [mn("LoseVehicle", i=[t]) for t in VEHICLE_ROWS[b[0]]]
    return None


def arrival_ops(op, b, mn):
    """The vehicle a warp says the party arrives on (E0, E1, E3: the last operand's top 3 bits, 0 on foot) -> the PR ops
    once it is there: the vehicle on the party's cell and the party on it, as the remaster's scenes do it (SetVehicle, then
    BOARD). None on foot, and in a room that isn't flown through: the party walks there on the SNES too, whatever the
    warp says (Fork Tower's 403, seen in the emulator)."""
    v = b[4] >> 5 if op in WARP_OPS and len(b) == 5 else 0
    m = (b[0] | b[1] << 8) & 0x3FF if v in VEHICLES else 0
    # (in a room the column's top bits are the way the party faces)
    row, ops = place_vehicle(v, None, m, b[2] if m < WORLDS else b[2] & 0x3F, b[3], mn, 0) if v in VEHICLES else (None, None)
    return ops and [*ops, mn("SysCall", s=[BOARD[row]], comment=f"SNES {op:02X}: arrives on vehicle {v}")]


def ride_off(mn):
    """{row: the PR ops before an event's warp while the party rides it} (the package's "ride_off"): off it, as the
    remaster's own scenes before a map change, and the vehicle off the map: the SNES hides the one ridden ($0ADD's bit), and
    it stands nowhere until a D2 or an arrival puts it somewhere."""
    return {str(t): {"ops": [mn("SysCall", s=[ALIGHT]), mn("LoseVehicle", i=[t])]}
            for t in sorted(t for rows in VEHICLE_ROWS.values() for t in rows)}


# B7 (add/remove character: bit 7 removes, bits 0-2 the character; bit 3 is the character byte's own flag, kept as the
# handler ORs it in): Bartz, Lenna, Galuf, Faris, Krile, by the names of the PR's own SysCalls
PARTY_NAMES = ["バッツ", "レナ", "ガラフ", "ファリス", "クルル"]
MEMBER = "KIT:member"         # PrKit/Ff5/PartyPlaces.cs
ONE_RECORD = frozenset((2, 4))      # Galuf and Krile: B7 looks for the slot that holds either of them (C0/C164)


def party_ops(b, mn):
    """B7 <char> -> the kit's own party command, "KIT:member +<character status id>" or, with bit 7, "-<id>"; None for no
    character. Not the remaster's joins and departures: those know Galuf and Krile as two members (on the SNES she takes
    his place in the party, with everything he has), and they heal."""
    if not b or (b[0] & 7) >= len(PARTY_NAMES):
        return None
    return [mn("SysCall", s=[f"{MEMBER} {'-' if b[0] & 0x80 else '+'}{(b[0] & 7) + 1}"], comment=f"SNES B7 {b[0]:02X}")]


def party_call(text):
    """party_ops's SysCall -> B7's operand, or None for any other call."""
    way, who = text[len(MEMBER) + 1:][:1], text[len(MEMBER) + 2:]
    return (0x80 if way == "-" else 0) | int(who) - 1 if text.startswith(MEMBER + " ") else None


def party_after(party, b):
    """The characters with the party (a set of the SNES's numbers) after B7 <b>: "Krile joins" puts her where Galuf was,
    either name takes out whoever of the two is there."""
    who = b & 7
    same = ONE_RECORD if who in ONE_RECORD else frozenset((who,))
    there = same & party
    return frozenset(party - same) | (frozenset() if b & 0x80 else frozenset((who,)) if who == max(ONE_RECORD) or not there else there)


GAME_OVER = "コンティニュー画面を表示"
TELEPORT = 8                   # BF's program that flickers the party into view: it is drawn when that is over


def game_over_ops(mn):
    """The remaster's game over, as its own time-up scenes end."""
    black = (0, 0, 0, 255)
    return [mn("FadeOut", black, r=[0.7]), mn("StopBGM", r=[1.4]), mn("Wait", r=[2]), mn("FadeIn", black, r=[-0.35]),
            mn("SysCall", s=[GAME_OVER])]


CREDITS = 0xF0                 # B6's credits, where the SNES's ending leaves its events for good
CREDITS_MAP, CREDITS_SCRIPT = 629, "sc_e_0162_47"


def credits_ops(mn):
    """The remaster's credits, as every branch of its own ending starts them: the staff roll, then the party's four
    battle pictures and the thanks (the SNES's E9 and E8 after B6 F0), the clear save and the title screen. Its own script
    takes over there ("ends"): the SNES's event has only those pictures left."""
    return {"ops": [mn("ChangeMap", i=[CREDITS_MAP, 1, 0, 1, 1], s=[CREDITS_SCRIPT], comment="SNES B6 F0: the credits")],
            "ends": True}


def command_ops(op, b, mn):
    """The PR ops of commands of the game's own that need nothing a port knows: B6 F0 (the credits), 7A (the player names
    Bartz), BF 00 (the game starts over: a game over), DD (writes a byte of a party member's record: none for the monster
    they caught, what the frog's buyer takes). None for the rest."""
    if op == 0xB6 and b and b[0] == CREDITS:
        return credits_ops(mn)
    if op == 0xBF and b and b[0] == 0:
        return game_over_ops(mn)
    if op == 0xBF and b and b[0] == TELEPORT:
        return [mn("ShowPlayer", comment="SNES BF 08")]
    if op == 0x7A:
        return [mn("SysCall", s=["名前入力：" + PARTY_NAMES[0]], comment="SNES 7A")]
    if op == 0xDD and len(b) == 3 and b[2] == 0xFF and (b[0] | b[1] << 8) % MEMBER_SIZE == HELD:
        return [mn("SysCall", s=["コルナゴ消費"], comment="SNES DD")]
    return None


TIMERS = {0xD1: (1, 0), 0xD7: (4, 0x10)}   # the timer commands: seconds a unit, and the kit timer's "shown" flag
# The events that end a long, shown timer -> the remaster's script of the same scene (the first two are there in every
# room). The remaster's own timer starts them: it runs in battles too, and its timed battles (sc_b_timer) end with it.
TIME_UP = {279: "sc_walse_time_over", 1312: "sc_e_0047_5", 680: "sc_e_0285_2"}


def timer_ops(op, b, events, mn, unchanged=lambda e: True):
    """D1/D7 <time> <event> (7C: off) -> the timer's PR ops, None for anything else. The SNES has one timer, so each command
    also stops what the other kind left running. A shown timer (D7) whose event is one of TIME_UP's, as the game has it
    (unchanged(event)), is the remaster's own; any other the kit's, which runs the event when it is up (KIT:timer_start:
    PrKit's FieldTimers). events: where each event starts in the package."""
    if op == 0x7C:
        return [mn("FinishTimer"), mn("SysCall", s=["KIT:timer_reset 0"], comment="SNES 7C")]
    if op not in TIMERS or len(b) != 3:
        return None
    (unit, shown), event = TIMERS[op], b[1] | b[2] << 8
    seconds = b[0] * unit
    if shown and event in TIME_UP and unchanged(event):
        return [mn("SysCall", s=["KIT:timer_reset 0"]),
                mn("SetTimer", r=[seconds], s=[TIME_UP[event]], comment=f"SNES {op:02X}: {seconds} s")]
    return [mn("FinishTimer"), mn("SysCall", s=[f"KIT:timer_start 0 {round(seconds * FRAME_RATE)} {shown} snesev:{events[event]}"],
                                  comment=f"SNES {op:02X}: {seconds} s")]


def void_portals(maps, owned):
    """The four Void portals set bit 508 to suppress the return step until the party walks away."""
    if owned.intersection(range(505, 510)):
        owned.update(m for m in range(505, 510) if str(m) in maps)


def underwater_approaches(maps, owned):
    """Map 343 is the shared submarine dock. Its exits read the destination bit set on the dive map."""
    if 343 in owned:
        owned.update(m for m in (3, 4) if str(m) in maps)


def pyramid_stairs(rom, maps, owned, entries):
    """Let a Pyramid staircase finish changing floors after event 707 resets the traps on the same step.

    Some rooms stand for several SNES floors. The PR uses a script on 3F (also cancels the traps) and
    ordinary doors elsewhere. Only resume an actual SNES exit whose only event is the reset.
    """
    exits = {(x, y) for m, rows in rom.map_triggers().items() if 374 <= m <= 386
             for x, y, kind, *_ in rows if kind == "exit"}
    n = 0
    for m in owned:
        for room in maps.get(str(m), {}).get("rooms", ()):
            if not room["name"].startswith("Map_30461_"):
                continue
            ways = {p["entity_id"]: ["", p["map_id"], p["point_id"]]
                    for _f, kind, _x, _y, p in room_objects(room["name"]) if kind == C.DOOR_TYPE
                    and all(k in p for k in ("entity_id", "map_id", "point_id"))}
            if room["name"] == "Map_30461_6":
                ways[4] = ["sc_30461_6_to_30461_7_1", 417, 1]
            for kind, x, y, entry, _a, _b, eid, *_role in room["triggers"]:
                if kind != "tile" or (x, y) not in exits or eid not in ways:
                    continue
                if {e for _, e in entries[str(entry)]["cases"] if e} != {707}:
                    continue
                doors = room.setdefault("scripted_doors", {})
                if str(eid) not in doors:
                    doors[str(eid)] = [[], [*ways[eid], x, y]]
                    n += 1
    return n


def shrine_levers(maps, owned):
    """The Island Shrine air duct reads the SNES levers, which the PR draws as two wall buttons."""
    if 387 not in owned:
        return
    shrine = maps.get("387", {})
    for room in shrine.get("rooms", ()):
        if room["name"] != "Map_30471_4":
            continue
        for _slot, x, y, entry, _flag in shrine.get("npcs", ()):
            entity = {(53, 11): 14, (55, 11): 1}.get((x, y))
            if entity is None or any(t[6] == entity for t in room["triggers"]):
                continue
            room["triggers"].append(["npc", x, y, entry, -1, -1, entity, C.STAND_IN])


# sc_map_20231_7 shows the boarding switch at the lift. The same flag selects
# a story scene at Castle Tycoon, where the SNES airship bit has no meaning.
ROOM_FLAGS = [[296, 0, 65, 176]]  # PR map, scenario segment, index, SNES bit


def airship_deck(rows, start, dest, x, y, matched):
    """The lift and the deck share layouts. Staying on the lift leaves Cray Claw off the map."""
    if start == 296 and (dest, x, y) == (190, 30, 22):
        return next((r for r in rows if r["id"] == 601 and not r.get("copy")), matched)
    return matched


def sunken_tower(maps, linked, pos, dest, x, y):
    """The shared dock's timed exit leads to the submerged Walse tower, not its dry World 1 copy."""
    if (dest, x, y) != (311, 8, 4):
        return
    dock = next((r for r in maps.get("343", {}).get("rooms", ()) if r["name"] == "Map_30531_11"), None)
    tower = next((r for r in maps.get("424", {}).get("rooms", ()) if r["name"] == "Map_30531_1"), None)
    if dock and tower:
        linked.setdefault(str(pos), {})[str(dock["id"])] = [tower["id"], 1]


def rift_approaches(rom, maps, owned):
    """Keep added approach checks one step before the Rift exits, off their door sounds."""
    for (m, x, y), _ in rom.added_triggers()[0].items():
        if m not in owned or (m, x, y) not in {(492, 44, 56), (496, 22, 44)}:
            continue
        for room in maps.get(str(m), {}).get("rooms", ()):
            for t in room["triggers"][:]:
                if t[:3] != ["tile", x, y]:
                    continue
                if not any(kind == 8 and d.get("entity_id") == t[6] and
                           (px, py) == (x + room["dx"], y + room["dy"] - 1)
                           for _, kind, px, py, d in room_objects(room["name"])):
                    continue
                room["triggers"].remove(t)
                if t[1:4] not in room.setdefault("steps", []):
                    room["steps"].append(t[1:4])


def rift_step_doors(maps, owned):
    """In the Rift a check can walk the party the last step onto a remaster door."""
    for m, pr, sx, sy in ((476, 525, 53, 14), (479, 530, 12, 46),
                          (492, 550, 44, 56), (496, 553, 22, 44), (496, 652, 22, 44)):
        if m not in owned:
            continue
        for r in maps.get(str(m), {}).get("rooms", ()):
            if r["id"] != pr or not any(s[:2] == [sx, sy] for s in r.get("steps", ())):
                continue
            for _, kind, x, y, d in room_objects(r["name"]):
                if kind != C.DOOR_TYPE or (x, y) != (sx + r["dx"], sy + r["dy"] - 1):
                    continue
                if d.get("map_id") and d.get("point_id"):
                    r["step_doors"] = [[sx, sy, sx, sy - 1, d["map_id"], d["point_id"]]]
                    # The remaster uses one deck for several flights. Its southern exit here is always
                    # the Rift sands, not the desert copy that a different flight reaches.
                    if pr == 525:
                        for other in ("195", "485"):
                            rows = maps.get(other, {}).get("rooms", [])
                            rows[:] = [a for a in rows if a["id"] != pr or not a.get("copy")]


def desert_crossing(maps, owned):
    """Keep the northbound Sandworm step on its actual cell in the Desert of Shifting Sands.

    The PR event is one tile south. Approaching that tile from below puts the party on
    quicksand that carries it west. Entering it from the side fails the SNES facing check.
    Leave the sand intact and let the next step north run the original conditional event.
    """
    if 199 not in owned:
        return
    for room in maps.get("199", {}).get("rooms", ()):
        if room["name"] != "Map_30170":
            continue
        for t in room["triggers"][:]:
            if t[:3] != ["tile", 53, 13] or t[6] != 65:
                continue
            room["triggers"].remove(t)
            if 65 not in room.setdefault("cut", []):
                room["cut"].append(65)
            if t[1:4] not in room.setdefault("steps", []):
                room["steps"].append(t[1:4])


def fleet_landings(maps, owned):
    """The Hiryuu can land anywhere on Xezat's ships. The remaster gives each landing
    its own entity in a story layer embedded in the world package. All run the one
    SNES trigger. Leave passage overhead and the PR's other vehicle actions alone."""
    world = maps.get("1")
    if not world or 1 not in owned:
        return
    entry = next((e for x, y, e in world["tiles"] if (x, y) == (178, 163)), None)
    if entry is None:
        return
    for room in world["rooms"]:
        if room["name"] != "Map_10020":
            continue
        path = os.path.join(os.path.dirname(room_dir(room["name"])), "package.json")
        with open(path, encoding="utf-8-sig") as f:
            package = json.load(f)
        area = next(a for a in package["map"] if a["name"] == room["name"])
        layer = next(a for a in area["entity"] if a["name"] == "ev_e_0372")
        if layer.get("inline"):
            doc = json.loads(base64.b64decode(layer["inline"]))
        else:
            with open(os.path.join(room_dir(room["name"]), "ev_e_0372.json"), encoding="utf-8-sig") as f:
                doc = json.load(f)
        claimed = {t[6] for t in room["triggers"]}
        for group in doc["layers"]:
            for obj in group.get("objects", []):
                props = {p["name"]: p["value"] for p in obj.get("properties", [])}
                eid = props.get("entity_id", 0)
                if (eid > 0 and eid not in claimed and props.get("object_type") == 21
                        and str(VEHICLES[3]) in str(props.get("target_transportation_ids", "")).split(",")):
                    room["triggers"].append(["tile", 178, 163, entry, -1, -1, eid])
                    claimed.add(eid)


def step_riding(rom):
    """Which transportation the world maps' event triggers answer (the package's "step_riding"): on foot, on a chocobo
    and in the ship (C0/061E: $0ADC 0, 1 or 5 while the map's number is below 3), and the cells the mod's own code opens
    to one more (ff5_mod_code.step_riding: a canal's gate, to the airship afloat)."""
    ship = [r for r in VEHICLE_ROWS[5] if r not in AFLOAT_ROWS]
    out = {"maps": [0, 1, 2], "riding": [0, *VEHICLE_ROWS[1], *ship], "cells": []}
    if rom.vanilla is not None:
        import ff5_mod_code as MC
        for o in MC.step_riding(rom.data, rom.vanilla):
            rows = AFLOAT_ROWS if o["vehicle"] == 6 else VEHICLE_ROWS.get(o["vehicle"], ())
            out["cells"].append([o["map"], o["x"], o["y"], list(rows)])
    return out


INN = 0xAD
NAME_RAM = 0x0990              # the characters' names, six letters each
INN_PRICES = 0xC0BC41          # gil by the inn command's operand (words)
INN_LINES = {"ask": 13, "paid": 14, "poor": 15}   # its lines in the dialogue's table


def inn_price(rom, k):
    a = hirom(INN_PRICES) + 2 * k
    return rom.data[a] | rom.data[a + 1] << 8


FRAME_RATE = 60.0988   # the SNES's frames a second (NTSC)


def spc_ops(b, mn, sounds=None):
    """D0 <command> <value> (the sound driver's own commands, each recorded in the emulator) -> PR ops, or None:
    80/81/82 ddddmmmm: song and sounds / the song / the sounds to volume m/15 over d*16 frames -> "bgm_fade" and
    "se_fade" [volume 0-1, seconds]: the event host fades what plays, whatever the player's mixer says;
    F0/F1/F2: stop both / the song / the sounds -> StopBGM and a sound fade to nothing at once;
    below 80: a sound of the driver's own -> PlaySE (sounds: {SNES sound: PR SE}, ff5_song_map's driver sounds).
    83-8B (tempo, pitch, balance) and F3-F5 (mono, mute) have no PR command."""
    if len(b) < 2:
        return None
    cmd = b[0]
    if cmd < 0x80:
        import ff5_song_map as SM
        se = (sounds or {}).get(SM.DRIVER_SOUND + cmd)
        return None if se is None else {"ops": [mn("PlaySE", i=[se, 1])]}
    if cmd in (0x80, 0x81, 0x82):
        to = [round((b[1] & 15) / 15, 4), round((b[1] >> 4) * 16 / FRAME_RATE, 4)]
        return {"ops": [], **({"bgm_fade": to} if cmd != 0x82 else {}), **({"se_fade": to} if cmd != 0x81 else {})}
    if cmd in (0xF0, 0xF1, 0xF2):
        return {"ops": [mn("StopBGM", r=[0])] if cmd != 0xF2 else [], **({"se_fade": [0.0, 0.0]} if cmd != 0xF1 else {})}
    return None


# --- package ---------------------------------------------------------------------------------------------------------

def _body_bytes(rom, a):
    off = hirom(a)
    return FE.body(rom.data[off:off + 0x4000], 0, rom.dl)


def event_bytes(rom, e):
    """Event e's commands, to walk from 0."""
    return _body_bytes(rom, rom.events[e])


def map_events(rom):
    """{SNES map: {event ids its triggers and NPCs can run}} (the whole ROM's, worked out once per Rom: a port asks for
    it per map)."""
    got = getattr(rom, "_map_events", None)
    if got is None:
        got = FE.map_events(rom, Rom.cond_lists, Rom.npc_scripts)
        rom._map_events = got
    return got


def run_from(rom, maps, entries):
    """{event: {(SNES map, x, y)}}: the cells of the triggers and people whose case lists run it, the events it is called
    by included."""
    out = {}
    for m, d in maps.items():
        for x, y, entry in [t[:3] for t in d.get("tiles", [])] + [n[1:4] for n in d.get("npcs", [])]:
            for _conds, first in entries.get(str(entry), {}).get("cases", []):
                for e in calls(rom, first) if first else ():
                    out.setdefault(e, set()).add((int(m), x, y))
    return out


def calls(rom, e, seen=None):
    """Event e and every event it calls (CD), transitively."""
    seen = set() if seen is None else seen
    if e in seen or not 0 < e < len(rom.events):
        return seen
    seen.add(e)
    body = _body_bytes(rom, rom.events[e])
    for pos, op, n in walk(body, 0, rom.dl):
        if op == 0xCD and n == 3 or op in TIMERS:       # (a timer's event starts by itself when it runs out)
            calls(rom, body[pos + n - 2] | body[pos + n - 1] << 8, seen)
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


npc_objects = C.npc_objects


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
    pairs = FE.sprite_pairs(rom, alignment(twins=False), rom.npc_sprites())
    return RA.sprite_votes([(g, a) for g, a in pairs if g not in CHARACTER_SPRITES])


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


NO_SPRITE = 0     # the SNES sprite of an NPC with no picture (a spot that is talked to): its PR look draws nothing
UNSEEN = (NO_SPRITE, 0xFF)
OBSTACLE = 0x12   # ... of one that is only in the way: a counter to talk over, the lock of a door


def left_to_the_game(vanilla, maps, entries, landed={}, must_hear=()):
    """{map: {(kind, x, y, entry)}}: the triggers the mod left as the original game has them (vanilla: vanilla_triggers)
    that the remaster can go on answering itself. Not a step trigger of `landed`'s cells, nor an NPC who says a line of
    must_hear and whom no room of the map has an object for (_answer_untied says what both are)."""
    tellers, out = {int(k) for k, row in entries.items() if set(row.get("npc_list", ())) & set(must_hear)}, {}
    for m in {*vanilla, *landed}:
        tied = {t[3] for r in (maps.get(str(m)) or {}).get("rooms", ()) for t in r.get("triggers", ())}
        out[m] = {row for row in map(tuple, vanilla.get(m, ()))
                  if not (row[0] == "tile" and row[1:3] in landed.get(m, ())) and row[3] not in tellers - tied}
    return out


def _answer_untied(rom, vrom, maps, owned, entries, code, events, add_npc, flags, landed={}, must_hear=()):
    """The mod's triggers and NPCs that no PR object stands for, answered by the port itself (FrontEnd.unanswered and
    FrontEnd.answer: step cells, pass doors, stand-ins, gated actors, NPC objects of the port's own); -> a tally. FF V's
    part: the original game's own triggers (vanilla_triggers), the flags an entry's events write, a room's size, the
    party members' sprites (no object: the party's own characters stand for those) and the look of an added NPC.
    flags: the package's native_flags (which of the remaster's story layouts a port can show).
    landed: {map: {(x, y)}}, step triggers answered whether the mod changed them or not (NativeScripts.landed_on).
    must_hear: dialogue lines with a text of the mod's own that a player has to be able to hear: an NPC who says one, and
    whom no room of the map has an object for, is answered too, though everything but the line is the original game's."""
    from types import SimpleNamespace
    from audit.events import Events
    ev = Events(SimpleNamespace(dl=rom.dl, pkg={"entries": entries}, code=code, events=events, owned=owned))
    same = left_to_the_game(vanilla_triggers(rom, vrom), maps, entries, landed, must_hear)
    met = FE.layouts(flags)
    left = FE.unanswered(maps, owned, entries, same, lambda entry: {b for b, _v in ev.entry_effects(entry).bits}, met,
                         known={row[2] for row in flags or ()})
    sprites = rom.npc_sprites()

    def add(m, slot, entry, x, y, r, at, look):
        # (a sprite with no PR look: the remaster's own object's, else that of the SNES's unseen NPCs, so the spot is
        # talked to)
        return add_npc(m, slot, entry - NPC_BASE, x, y, r["id"], r["name"], at[0] - x, at[1] - y, r["entities"],
                       r["triggers"], look=look or npc_looks().get(NO_SPRITE))
    return FE.answer(maps, left, lambda m, r: HOST_SIZE.get(m) or room_size(r["name"]), room_objects, add,
                     no_object=lambda m, slot: sprites.get(m, {}).get(slot) in CHARACTER_SPRITES, met=met)


def actors_left(rom, maps, owned):
    """{SNES map: {NPC slot: sprite}}: the NPCs of the owned maps that no object stands for in any of the map's rooms, so an
    event that places or moves one shows nothing there. Those with no picture (UNSEEN) lose nothing by it; the rest are
    pictures the remaster's room has no object for (effects of a scene, mostly) and the port knows no look for. (An empty
    record is nobody.)"""
    out, sprites, empty = {}, rom.npc_sprites(), rom.empty_npcs()
    for m in sorted(owned):
        rooms = (maps.get(str(m)) or {}).get("rooms", ())
        tied = {slot for r in rooms for slot in r["entities"]}
        left = {str(slot): sprites.get(m, {}).get(slot) for slot, *_ in rom.npcs().get(m, ())
                if f"{slot:02X}" not in tied and slot not in empty.get(m, ())}
        if rooms and left:
            out[str(m)] = left
    return out


def _cond(c):
    """A case condition as the package writes it: [bit, 1|0], or a state compare [quantity, op, [values]]."""
    return list(c) if isinstance(c, list) else [c[0], int(c[1])]


def package(data, name="ff5_vanilla", *, vanilla=None, own="changed", items=None, parties=None, battle_groups=None,
            pr_ops=None, dialog=None, songs=None, sounds=None, ambience=None, hosts=None, monsters=None,
            party_of=lambda f: f + 1, must_hear=()):
    """The VM package (a dict) for FF V ROM bytes `data`.
    vanilla: RPGe's bytes (owned maps = those the mod changed; own="all" owns every map, a list owns those);
    items: {SNES item id: PR content id}; parties: the PR monster_party ids that exist; battle_groups: {event battle
    index: SNES formation} (the event battle table); party_of: fn(SNES formation) -> its PR party (ff5_idmap.party); pr_ops: fn(rom, op, operand bytes) -> [PR ops] or None, for the
    commands the port gives the PR's own commands (jobs, spells, rewards); dialog: {line id: row} (the text step's);
    songs / sounds: {SNES song / sound: PR bgm / SE} (tools/ff5_song_map.py), ambience: {SNES song: the PR SE its
    ambient channel plays for it}; monsters: {SNES monster: PR monster} (a case that asks what a member caught); hosts: {SNES map: {"room", "dx", "dy"}}, a
    PR room the mod's data gives a map no PR room stands for: the map's talking NPCs that fall inside it and have no PR
    object get new ones (added_npcs), shown only while the room stands for that map (the package's "added");
    must_hear: lines whose speakers need an object (_answer_untied)."""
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

    def cond(c):
        # (a caught monster by the PR's id; one it has no pair for: unread)
        if isinstance(c, list) and str(c[0]).startswith("held_monster:"):
            ids = [monsters[v] for v in c[2] if v in (monsters or {})]
            return [c[0], c[1], ids] if ids else [UNMET, 1]
        return _cond(c)
    entries = FE.entries(conds, scripts, cond)
    for k, (_cs, note) in enumerate(conds):
        if note["button"] and str(TRIGGER_BASE + k) in entries:
            entries[str(TRIGGER_BASE + k)]["button"] = True     # the player answers it, its cell alone doesn't
    for k, rule in rom.trigger_rules().items():
        row = entries[str(TRIGGER_BASE + k)]
        if rule["sets"]:
            row["sets"] = [[[b, 1] for b in rule["sets"]] for _ in row["cases"]]
    # dialogue: yes/no lines get the PR's two-answer window
    lines = dict(dialog or {})
    for d in FE.asks(code, events, dl, lambda b, pos, op, n: b[pos + 1] | b[pos + 2] << 8 if op == 0xF0 and n == 3 else None):
        lines[str(d)] = FE.ask_row(dict(lines.get(str(d), {})))
    # maps and rooms
    import snes_room_actors as RA
    mn = rom.npcs()
    sprites, votes, scenes, tally = rom.npc_sprites(), sprite_votes(), {}, Counter()

    added = C.AddedPeople(NPC_BASE)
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
        added.add(m, slot, sc, x, y, (pid, rname, dx, dy), ents, trig, look, -1 if scene_actor else NPC_BIT + rom.npc_switch(sc))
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
    maps = FE.maps(rom, npc, room, al=rooms_in_use(rom), cut=NS.cut_objects(rom), empty=FE.reached(rom))
    # the song a map starts when it loads (the world maps choose theirs by the story: the PR's own do too)
    import ff5_song_map as SM
    for m, song in SM.map_songs(data).items():
        if m >= WORLDS and str(m) in maps:
            maps[str(m)]["song"] = song
    owned = FE.owned(own, maps, rom, vanilla)
    underwater_approaches(maps, owned)
    void_portals(maps, owned)
    landed = NS.claim(rom, maps, owned, entries, grow=own == "changed" and vanilla is not None)
    if vanilla is not None:   # answered by the step as well: one object can't act for two cells
        for m, cells in FE.untie_beside(maps, owned, entries, room_objects, FE.walls).items():
            landed.setdefault(m, set()).update(cells)
    vrom = Rom(vanilla) if vanilla is not None else None
    # the PR scenario flags the remaster's own scripts check for scenes the VM plays (data/snes_native_flags.json)
    flags = native_flags(rom=rom)
    if vrom is not None:
        tally.update(_answer_untied(rom, vrom, maps, owned, entries, code, events, add_npc, flags, landed, must_hear))
        tally["people_gone"] = NS.left_behind(rom, vrom, maps, owned)
    desert_crossing(maps, owned)
    rift_approaches(rom, maps, owned)
    shrine_levers(maps, owned)
    fleet_landings(maps, owned)
    tally["room_changes"] = NS.room_changes(rom, maps, owned, entries)
    tally["gates"] = NS.gates(rom, maps, owned, entries)
    tally["doors"] = NS.doors(rom, maps, owned) + pyramid_stairs(rom, maps, owned, entries)
    at, size = INIT_NPC_SWITCH
    switches = bytes(rom.data[hirom(at):hirom(at) + size])
    tally["stands"] = NS.stands(maps, owned, lambda bit: bool(switches[(bit - NPC_BIT) >> 3] >> ((bit - NPC_BIT) & 7) & 1),
                                lambda m, slot: sprites.get(m, {}).get(slot) not in (*UNSEEN, None),
                                lambda m, slot: sprites.get(m, {}).get(slot) == OBSTACLE, OPEN_DOORS)
    # warps and PR ops, per command
    warps, ops = {}, {}
    added_points = {}   # FrontEnd.landing's: the arrival points the rooms lack

    def as_the_game(e):
        return vrom is None or _body_bytes(rom, rom.events[e]) == _body_bytes(vrom, vrom.events[e])

    runs = run_from(rom, maps, entries)
    at_start = {at: {e for e in range(1, len(events)) if events[e] == at} for at in set(events[1:])}
    starts, linked = sorted(at_start), {}
    for pos, op, n in FE.each_command(code, events, dl):
        if at := warp_at(code, pos, op, n):
            dest, wx, wy = at
            # (a world map: its first room, at the cell as it is; the command names no facing there)
            rows = maps.get(str(dest), {}).get("rooms", [])[:1 if dest < WORLDS else None]
            w = FE.landing(rows, dest, wx, wy, added_points, None if dest < WORLDS else code[pos + 3] >> 6,
                           HOST_SIZE.get(dest)) or warp(dest, wx, wy)
            if w:
                warps[str(pos)] = w
                mine = at_start[starts[bisect.bisect_right(starts, pos) - 1]]
                for start, r in ({} if dest < WORLDS else
                                 FE.linked(maps, set().union(*(runs.get(e, ()) for e in mine)), dest, wx, wy)).items():
                    r = airship_deck(rows, start, dest, wx, wy, r)
                    if way := FE.landing([r], dest, wx, wy, added_points, code[pos + 3] >> 6, HOST_SIZE.get(dest)):
                        linked.setdefault(str(pos), {})[str(start)] = way[:2]
                sunken_tower(maps, linked, pos, dest, wx, wy)
                if got := arrival_ops(op, bytes(code[pos + 1:pos + n]), pr_op):
                    ops[str(pos)] = {"ops": got}
        elif got := timer_ops(op, bytes(code[pos + 1:pos + n]), events, pr_op, as_the_game):
            ops[str(pos)] = {"ops": got}
        elif pr_ops is not None and dl["ops"].get(f"{op:02X}", {}).get("prim") in PR_OP_PRIMS:
            got = pr_ops(rom, op, bytes(code[pos + 1:pos + n]))
            if got:
                # a list of PR ops, or {"ops": [...], "bits": [[bit, 1|0]]} (VM bits the command sets as well)
                row = got if isinstance(got, dict) else {"ops": got}
                next_pos = pos + n
                # The opening puts its vehicle at the destination just before loading the world map. The PR
                # initializes world-map transportation during that load, so apply the placement on arrival.
                if (op == 0xD2 and next_pos + 5 < len(code) and code[next_pos] in WARP_OPS
                        and ((code[next_pos + 2] << 8 | code[next_pos + 1]) & 0x3FF) == code[pos + 1] < WORLDS):
                    row["after_warp"] = next_pos
                ops[str(pos)] = row
    for row in ops.values():
        if "offer" in row:
            ask = str(row["offer"]["ask"])
            lines[ask] = FE.ask_row(dict(lines.get(ask, {})))
    # a mod that rewrote the new-game event starts there (the kit's PortStart), not in the PR's own opening
    start = None
    if vrom is not None:
        mine, theirs = calls(rom, NEW_GAME_EVENT), calls(vrom, NEW_GAME_EVENT)
        if mine != theirs or any(_body_bytes(rom, rom.events[e]) != _body_bytes(vrom, vrom.events[e]) for e in mine):
            start = FE.start(code, events, dl, warps, NEW_GAME_EVENT,
                             lambda b, pos, op, n: b[pos + 1] | b[pos + 2] << 8 if op == 0xCD and n == 3 else None)
            if start:
                start["gil"] = NEW_GAME_GIL   # (snes_port.set_start: the event's own grant is the whole of it)
                start["items"] = [list(i) for i in NEW_GAME_ITEMS]
    extra = {"start": start} if start else {}
    if ambience:
        extra["ambience"] = {str(k): v for k, v in ambience.items()}
    if rom.loads_as():
        # the maps that load under another's id (their triggers and NPCs above are that map's): the SNES names them
        # by that id (the port audit's records)
        extra["loads_as"] = {str(m): k for m, k in sorted(rom.loads_as().items())}
    rift_step_doors(maps, owned)
    extra["save_room"] = True
    extra["room_flags"] = ROOM_FLAGS
    extra["warp_rooms"] = linked        # {warp command: {the PR map its scene starts in: [PR map, point]}} (FrontEnd.linked)
    extra["step_riding"] = step_riding(rom)
    extra["arrival_facing"] = rom.arrival_facing()
    extra["ride_off"] = ride_off(pr_op)
    added_spots = rom.added_triggers()[0]
    if added_spots:
        # the triggers the mod's own code adds to a map's (in "maps" with the rest): SNES map, cell, the entry used
        own = rom.cond_overrides()[0]
        extra["added_triggers"] = [{"snes_map": m, "x": x, "y": y, "entry": TRIGGER_BASE + own.get((m, x, y), k)}
                                   for (m, x, y), k in sorted(added_spots.items())]
    spots = rom.cond_overrides()[0]
    if spots:
        # the mod's own condition lists for set trigger spots (its key item locks): SNES map, cell, the entry used
        extra["cond_overrides"] = [{"snes_map": m, "x": x, "y": y, "entry": TRIGGER_BASE + k}
                                   for (m, x, y), k in sorted(spots.items())]
    talks = rom.npc_overrides()[0]
    if talks:
        # the same for its NPCs: SNES map, NPC slot, the entry used
        extra["npc_overrides"] = [{"snes_map": m, "npc": s, "entry": NPC_BASE + k} for (m, s), k in sorted(talks.items())]
    # the NPC switches a new game starts with (the game copies the table into its NPC flags): the VM starts from them, so
    # NPCs the mod shows from the start (its warp area's stars) aren't hidden
    extra["init_bits"] = {"first": NPC_BIT, "hex": switches.hex()}
    left = actors_left(rom, maps, owned)
    if left:
        extra["actors_left"] = left
    if flags:
        extra["native_flags"] = flags
    if by_world := SM.world_songs(data):
        extra["world_songs"] = {str(w): row for w, row in by_world.items()}
    if added_points:
        # the port writes these arrival points into the rooms (added_points)
        extra["added_points"] = C.points_document(added_points)
    extra["world_arrivals"] = FE.world_arrivals(maps, extra.get("added_points", {}))
    if added:
        # the port writes these objects into the rooms (added_npcs); the host shows each only while its room stands
        # for its SNES map and the NPC's show bit is set
        extra["added"] = added.document()
    HOSTS, HOST_SIZE = {}, {}
    return FE.document(
        name, code, events, entries, lines, items, FE.packs(battle_groups or {}, parties, RARE_ODDS, party_of), maps, owned, ops, warps,
        FE.exits(rom, maps, Rom.cond_lists), songs, sounds, **extra,
        notes={"unread_conditions": notes.get("ram", 0), "state_compares": notes.get("compare", 0),
               "bad_condition_lists": notes.get("bad", 0),
               "actors_without_object": sum(g not in UNSEEN for row in left.values() for g in row.values()),
               "actors_unseen": sum(g in UNSEEN for row in left.values() for g in row.values()),
               "scene_actors": tally["actors"], "added_npcs": tally["added_npcs"],
               "step_cells": tally["step_cells"], "door_triggers": tally["door_triggers"],
               "people_gone": tally["people_gone"], "actor_talks": tally["actor_talks"], "stand_ins": tally["stand_ins"], "unanswered": tally["unanswered"],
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


# doors the remaster keeps shut with story flags of its own until one of the original's scenes has been played, while on
# the SNES the door itself is open from the start and only the scene stands before it: (SNES map, x, y) of the exit.
# Tried in the emulator, 2026-12-27.
OPEN_DOORS = {(119, 16, 15),        # the Walse Meteorite's way in (the PR's flag 0:38, the King of Walse's scene)
              (194, 12, 46)}        # below the desert, on to the catapult (its flag 0:63, the scene after the Sandworm)


RARE_ODDS = 64          # of 256: how often an event battle is its group's second formation


def battle_groups(data):
    """{event battle: (formation, the rarer second formation)} (the event battle table, $D07800: 128 groups of two
    words). The command at C0/BD5E reads word 2 * (battle & 7F), or the one after it for a random byte of C0 and up
    (RARE_ODDS)."""
    word = lambda at: data[at] | data[at + 1] << 8     # noqa: E731  (by index: a ROM-free base keeps the bytes it sees read)
    return {k: (word(at), word(at + 2)) for k in range(128) for at in (hirom(0xD07800) + 4 * k,)}


BATTLE_OPS = (0xBD, 0xE2)       # event battle (& 7F), background
MAP_BACKGROUND = 0xFF           # as the background: the map's own (C0/BD5E: $1124, byte 24 of its properties)


def event_battles(rom):
    """{event battle: {the battle backgrounds it is fought before}}: every fight an event of a map starts."""
    out, fights = {}, {}
    for m, events in map_events(rom).items():
        own = rom.data[hirom(MAP_PROPS) + MAP_PROPS_SIZE * m + 24]
        for e in {x for e in events for x in calls(rom, e)}:
            if e not in fights:
                code = event_bytes(rom, e)
                fights[e] = {(code[p + 1] & 0x7F, code[p + 2]) for p, op, _n in walk(code, 0, rom.dl) if op in BATTLE_OPS}
            for battle, look in fights[e]:
                out.setdefault(battle, set()).add(own if look == MAP_BACKGROUND else look)
    return out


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
