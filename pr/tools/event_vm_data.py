"""Data for the kit's SNES event VM (plugin/PrKit/Events, docs/one-button-porting.md, phase 1).

The VM runs a mod's own SNES event bytecode on the Pixel Remaster instead of translating it. It needs
two kinds of data, both made here and neither of them code:

  dialect   one game's event command set: per opcode its size (or how a variable size is read),
            its operands, how control flows, and the primitive it calls. FF6's comes from
            tools/snes_events.py (its sizes are the ROM's own command table, C0/98C4), so a mod's
            dialect is the same table with its rows added (snes_events.Dialect extra=). Written to
            data/snes_event_dialect_<game>.json; it holds no ROM bytes, so plugins may ship it.
  package   what one run needs: the event code (bytes), dialogue (the SNES text and, where the PR
            has one, its own message key), choice counts, and id maps (items, packs -> PR parties,
            songs, sounds, characters, maps, each map's NPCs -> PR entities). A mod's package holds
            the mod's own bytes (it ships them, as it ships its AI scripts); the vanilla package
            below is for tests only and stays in build/ (the US ROM's bytes are never shipped).

    .venv/Scripts/python tools/event_vm_data.py dialect [ff6]          (data/snes_event_dialect_ff6.json)
    .venv/Scripts/python tools/event_vm_data.py package [--maps 19,30] [--out build/event_vm/ff6_vanilla.json]

A mod's port calls dialect(rom.dialect) and package(rom, ...) with its own ROM (snes_events.load(<name>)).
"""
import argparse
import base64
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import kitpath  # noqa: E402,F401  (a mod repository's: the kit on the path; the kit has none)
except ImportError:
    pass
import prdata as P  # noqa: E402
import snes_events as E  # noqa: E402

DATA = os.path.join(P.ROOT, "data")
OUT = os.path.join(P.ROOT, "build", "event_vm")
VERSION = 1

# SNES command name (snes_events) -> the VM's primitive. Flow and state primitives the VM runs itself
# (call, return, repeat, if_bits, switch, choice, event_bit, word ...); the rest go to the host (the
# PR engine): message, actor, battle ... A name missing here is "unsupported": the VM traces it and goes on.
PRIMS = {
    # flow, run by the VM
    "call": "call", "call_times": "call_times", "return": "return", "end": "end",
    "repeat": "repeat", "repeat_end": "repeat_end", "random_jump": "random_jump",
    "if_battle_bit_clear": "if_battle_bit_clear", "switch": "switch", "choice": "choice",
    "case_party": "case", "case_created": "case", "case_recruited": "case", "case_available": "case",
    "case_leader": "case", "case_parties": "case", "case_active_party": "case",
    # state, kept by the VM (the mod's save)
    "bit_set": "event_bit", "bit_clear": "event_bit", "battle_bit_set": "battle_bit", "battle_bit_clear": "battle_bit",
    "word_set": "word", "word_add": "word", "word_sub": "word", "word_cmp": "word_cmp",
    # the host's
    "dialog": "message", "dialog_nowait": "message", "dialog_close": "message_close", "dialog_keywait": "message_wait",
    "obj": "actor", "obj_wait": "actor_wait", "obj_show": "actor_show", "obj_hide": "actor_hide",
    "obj_create": "actor_show", "obj_delete": "actor_hide", "obj_event": "actor_event",
    "wait_15": "wait", "wait_30": "wait", "wait_45": "wait", "wait_60": "wait", "wait_120": "wait",
    "wait_frames": "wait", "wait_quarters": "wait",
    "fade_in": "fade", "fade_out": "fade", "fade_in_speed": "fade", "fade_out_speed": "fade", "fade_wait": "fade_wait",
    "item_add": "item", "item_remove": "item", "gil_add": "gil", "gil_remove": "gil",
    "esper_add": "esper", "esper_remove": "esper",
    "song": "song", "song_fade_in": "song", "song_volume": "song", "song_fade_out": "song_stop", "song_resume": "song_resume",
    "sound": "sound", "sound_pan": "sound", "song_wait": "nop", "sound_wait": "yield",
    "battle": "battle", "battle_nogameover": "battle",
    "map": "warp", "map_fade": "warp", "parent_map": "warp",
    "party_set": "party_set", "party_char": "party_char", "party_active": "party_active", "party_pos": "party_pos",
    "hp_restore": "restore", "mp_restore": "restore", "status_remove": "restore",
    "shop": "shop", "name_menu": "name_menu", "party_menu": "party_menu",
    "shake": "shake", "flash": "flash",
    "tint_bg": "tint", "tint_sprites": "tint", "tint_bg_range": "tint", "tint_sprite_range": "tint",
    "color_add": "tint", "color_sub": "tint", "color_range": "tint", "colors_reset": "tint",
    # nothing to show on the PR (the field engine's own bookkeeping)
    "screen_hold": "nop", "screen_free": "nop", "player_control": "player_control", "objs_refresh": "nop",
    "party_formation": "nop", "obj_pass_on": "nop", "obj_pass_off": "nop", "party_leader": "nop",
    "tiles_refresh": "nop", "nop": "nop", "obj_touch_on": "nop", "obj_touch_off": "nop",
}

# operand kinds: b byte, w word (little end), W word (big end: 88-8A status words), m map word
# (map | flags), a event address (3 bytes: a branch target), t timer address (3 bytes: 18 bits + flags),
# r<n> event bit n<<8 | byte (D0-DD)
FF6 = {
    "game": "ff6",
    "address_bank": E.EVENT_BANK,        # event address 0 = CA/0000; bank = CA + its high byte
    "dialog_mask": 0x1FFF,               # 4B/48: the low 13 bits; the top bits place the window
    "bit_count": E.MAX_BIT + 1,          # event bits 7E/1E80 (0x6FF), NPC bits 0x300-0x6FF among them
    "cond_bit_mask": 0x7FFF, "cond_set_flag": 0x8000,   # C0-CF: each bit word, bit 15 = "is set"
    "case_first_bit": E.CASE_BIT,        # the case word ($1EB4) = bits 1A0-1AF
    "word_count": 16,                    # event words $1FC2 + 2n
    "battle_lost_bit": 0x40,             # B7 40 after a battle: set when the party lost (the game-over check)
    "frame_rate": 60.0988,
    # object queues 00-34: <object> <length | 80 = wait> <actions>
    "queue": {"first": 0x00, "last": 0x34, "length_mask": 0x7F, "wait_bit": 0x80,
              "party_first": 0x31, "camera": 0x30, "npc_first": 0x10},
    # one queue's action bytes: 00-7F a pose, 80-9F a step (direction c & 3, (c - 80) / 4 + 1 tiles),
    # A0-BF a diagonal, C0- the named actions (bytes after the code)
    "actions": {"pose_below": 0x80, "move_below": 0xA0, "diag_below": 0xC0,
                "dirs": list(E.DIRS),
                "named": {f"{c:02X}": [n, k] for c, (n, k) in sorted(E.OBJ_ACTIONS.items())},
                "diag": {f"{c:02X}": list(v) for c, v in sorted(E.DIAG_STEPS.items())}},
    # where the SNES keeps what tools read from a running game (tools/event_vm_compare.py): the event pc (3 bytes, SNES
    # address), the field objects (one record per object id from `base`, `stride` bytes each: the tile it stands on at
    # tile_x/tile_y; flags & present = the object is on the map) and the party leader's object (a word: its record's
    # offset from base)
    "snes_ram": {"event_pc": 0xE5, "leader": 0x0803,
                 "objects": {"base": 0x0867, "stride": 0x29, "count": 0x30, "tile_x": 0x13, "tile_y": 0x14,
                             # the pixel position (words): it reaches a step's end a frame before the tile bytes do
                             "pixel_x": 0x03, "pixel_y": 0x06, "cell": 16,
                             "flags": 0x00, "present": 0x40}},
}


def op_row(op):
    row = {"name": op.name, "flow": op.flow, "cls": op.cls, "prim": PRIMS.get(op.name, "unsupported")}
    if op.size is None:
        row["size"] = {0x73: "tiles", 0x74: "tiles", 0xB6: "choice", 0xBE: "switch"}.get(op.code, "?")
    else:
        row["size"] = op.size
        args = []
        for a in op.args:
            key, kind = a.split(":")
            args.append([key, "r" + kind if kind.isdigit() else kind])
        row["args"] = args
    return row


def dialect(d, base=FF6):
    """A snes_events.Dialect -> the VM's dialect table (a dict)."""
    out = dict(base)
    out["version"] = VERSION
    ops = {}
    for code in sorted(d.ops):
        ops[f"{code:02X}"] = op_row(d.ops[code])
    for code in range(0xC0, 0xD0):                     # if any / all of (op & 7) + 1 bits
        ops[f"{code:02X}"] = {"name": d.ops[code].name, "flow": "cond", "cls": "flow", "prim": "if_bits",
                              "size": "cond", "bits": (code & 7) + 1, "any": E.matches_any(code)}
    out["ops"] = ops
    return out


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=False)
        f.write("\n")
    os.replace(tmp, path)


def code_blob(rom):
    """The event code the tables can reach: event addresses 0 .. the last code range's end."""
    end = max(b for _, b in rom.tables.code_ranges)
    blob = bytearray(end)
    for a, b in rom.tables.code_ranges:
        for off in range(a, b, 0x8000):
            n = min(0x8000, b - off)
            blob[off:off + n] = rom.ev(off, n)
    return bytes(blob)


def package(rom, maps=(), name="ff6_vanilla", prog=None, owned=(), with_ops=True, *, dialog_hook=None, translator=None,
            matches=None, bound=None):
    """Everything one VM run of `rom` needs except the dialect (see the module's doc). A mod's port passes its own
    pieces (event_autobind.bind, vm mode): dialog_hook (the porter's dialogue index: dialogue -> its PR keys),
    translator (fn(snes map, PR room name) -> the mod's Translator), matches (fn(snes map) -> its PR rooms, the mod's
    own rooms included) and bound (the binder's confident triggers: [{source, decision}], whose PR objects, spawned
    ones included, become the router's triggers)."""
    import event_translate as T
    import idmap
    import snes_dialog
    texts = snes_dialog.dialogs(rom)
    keys = T.dialog_keys()
    choices = rom.dialog_choices or {}
    dialog = {}
    for n, text in enumerate(texts):
        if dialog_hook:
            k, cho = dialog_hook(n)
            msg = k if isinstance(k, list) else [k] if k else []
        else:
            msg = [k for k in keys.get(n, []) if "_c_" not in k][:1]
            cho = [k for k in keys.get(n, []) if "_c_" in k]
        row = {"text": text}
        if msg:
            row["key"] = msg[0]
            if len(msg) > 1:
                row["keys"] = msg          # a mod's line in several turns
        if choices.get(n):
            row["choices"] = choices[n]
            if cho:
                row["choice_keys"] = cho
        dialog[str(n)] = row
    items = {}
    for i in range(256):
        try:
            c = idmap.item_content(i)
        except (KeyError, IndexError):
            c = 0
        if c:
            items[str(i)] = c
    tr = T.Translator(rom, name)
    packs = {}
    for p in range(256):
        f, party = tr.battle_party(p)
        if f is not None:
            packs[str(p)] = {"formation": f, "party": party}
    songs = {}
    for s in range(0x80):
        b = T.song_bgm(s)
        if b is not None:
            songs[str(s)] = b
    sounds = {str(k): v for k, v in T.maps()["se"].items()}
    prog = prog or E.Program(rom).walk_all()
    rooms = map_rooms(rom, name, prog, maps or None, matches=matches, translator=translator, bound=bound)
    ops, warps, at_room, parents = pr_ops(rom, name, prog, rooms, translator, owned=owned) if with_ops else ({}, {}, {}, {})
    return {
        "version": VERSION, "name": name, "game": "ff6",
        "code_base": 0, "code": base64.b64encode(code_blob(rom)).decode("ascii"),
        "dialog": dialog, "items": items, "packs": packs, "songs": songs, "sounds": sounds,
        # SNES character -> the PR character id (-(id+1) are the PR scripts' own entities for them)
        "characters": {str(c): c + 1 for c in range(16)},
        "maps": rooms,
        # SNES maps whose triggers the VM runs instead of the PR's own scenes (map ownership)
        "owned": sorted(int(m) for m in owned),
        # per instruction address: the PR ops the translator writes for commands the host has no primitive of its own
        # for (tiles, party, shops, menus, learned flag ties ...); and each warp's PR arrival
        "pr_ops": ops,
        # per instruction address and PR room id: a room's own ops where they differ from pr_ops' (tile changes: the
        # cells are each room's own; the host takes the room the router chose, else pr_ops')
        "pr_ops_room": at_room,
        "warps": warps,
        # warps back to the parent map ("warps": their addresses) land by the SNES map the event runs in ("maps": SNES
        # map -> [PR map id, point, the parent SNES map], where the map is entered from)
        "parents": parents,
        # SNES map -> the SNES maps its exits lead to: which story copy of a shared PR room the party walked into
        "exits": map_exits(rom, rooms),
    }


def map_exits(rom, rooms):
    """{SNES map: [[x, y, the SNES map the exit there leads to]]} for the maps with a PR room (the ROM's short and long exit
    tables, at the ROM's own map tables; 0x1FF, back to the parent map, left out). The router reads it when a PR room
    stands for several SNES maps."""
    import event_translate as T
    import snes_maps
    t = T.rom_map_tables(rom) or snes_maps.US       # a mod that moved its map tables: where its field code reads them
    out = {}
    for m in sorted(int(k) for k in rooms):
        try:
            to = sorted({(x, y, d) for tiles, d, _x, _y in snes_maps.snes_exits(rom.data, m, t) if d != 0x1FF for x, y in tiles})
        except (IndexError, KeyError, ValueError):
            continue
        if to:
            out[str(m)] = [list(row) for row in to]
    return out


# --- routing: the ROM's own triggers, and each SNES map's PR rooms ----------------------------------------------------

def map_rooms(rom, name, prog, only=None, *, matches=None, translator=None, bound=None):
    """{SNES map: {"pr", "entities" (the first room's, phase 1's form), "rooms": [{id, name, dx, dy, entities}],
    "entrance", "tiles": [[x, y, addr]], "npcs": [[n, x, y, addr, show bit]]}} for every SNES map with a trigger or a
    PR room. A PR cell is the SNES cell + (dx, dy) (snes_maps.pr_maps). Entities: SNES object (hex) -> the PR entity
    the translator would move (characters, party slots, the room's NPCs)."""
    import event_translate as T
    import snes_maps
    ids, _ = T.map_ids()
    trig = {}
    for addr, kind, m, det in E.entry_points(rom):
        if only is not None and m not in only:
            continue
        t = trig.setdefault(m, {"entrance": -1, "tiles": [], "npcs": []})
        if kind == "entrance":
            t["entrance"] = addr if rom.tables.is_code(addr) and addr else -1
        elif kind == "tile":
            t["tiles"].append([det[0], det[1], addr])
        elif kind == "npc":
            t["npcs"].append([det["npc"], det["x"], det["y"], addr, det["bit"]])
    npcs = T.snes_npcs(rom)
    matches = matches or snes_maps.pr_maps
    by_room = bound_triggers(bound) if bound is not None else None
    out = {}
    for m in sorted(trig):
        rs = []
        for mt in matches(m):
            if mt.pr_id is None and ids.get(mt.pr) is None:
                continue
            t = translator(m, mt.pr) if translator else T.Translator(rom, name, snes_map=m, prog=prog, pr_map=mt.pr)
            ents = {f"{o:02X}": -(o + 1) for o in range(0x10)}
            ents.update({f"{o:02X}": -1001 - (o - 0x31) for o in range(0x31, 0x35)})
            for (mm, n) in npcs:
                if mm != m:
                    continue
                try:
                    e = t.npc_entity(n)
                except Exception:      # a room whose entity files don't read: no actor
                    e = None
                if e is not None:
                    ents[f"{0x10 + n:02X}"] = e
            rs.append({"id": mt.pr_id if mt.pr_id is not None else ids.get(mt.pr), "name": mt.pr, "dx": mt.dx, "dy": mt.dy,
                       "copy": bool(getattr(mt, "lookalike", 0) or getattr(mt, "cross", 0)),
                       "entities": ents,
                       "triggers": by_room.get((m, mt.pr), []) if by_room is not None else room_triggers(trig[m], mt)})
        row = dict(trig[m])
        row["rooms"] = rs
        row["pr"] = {"name": rs[0]["name"], "id": rs[0]["id"]} if rs else None
        row["entities"] = rs[0]["entities"] if rs else {}
        out[str(m)] = row
    return out


def bound_triggers(bound):
    """{(SNES map, PR room): [[kind, x, y, event, object id, object_id property, entity id]]} from the binder's
    confident triggers (entrances are the SNES map's own, routed as the room loads); the properties are -1 unless the
    binder looked them up (event_autobind.vm_package)."""
    out = {}
    for b in bound:
        src, t = b["source"], b["decision"]["target"]
        if src["kind"] not in ("tile", "npc") or "object_id" not in t:
            continue
        d = src["source_detail"]
        x, y = (d[0], d[1]) if src["kind"] == "tile" else (d["x"], d["y"])
        out.setdefault((src["map"], t["room"]), []).append(
            [src["kind"], x, y, E.parse_addr(src["source_entry"]), t["object_id"], t.get("vm_object_id", -1),
             t.get("vm_entity_id", -1)])
    return out


_index = {}


def room_triggers(trig, mt):
    """The PR objects in room mt that stand for SNES map's tile and NPC triggers (event_bindings' own matching: a step-on
    object on the projected cell, an NPC within 2 cells): [[kind, SNES x, SNES y, event address, the object's id, its
    object_id property, its entity_id property]]. The router matches the PR's talked-to or stepped-on object by these."""
    import event_bindings as EB
    from prkit import data
    if "ix" not in _index:
        _index["ix"] = EB.RoomAssets(data.GameData())
        _index["rows"] = _index["ix"].map_rows()
    ix, rows = _index["ix"], _index["rows"]
    if mt.pr not in ix.rooms:
        return []
    out = []
    srcs = [("tile", (x, y), a) for x, y, a in trig["tiles"]]
    srcs += [("npc", {"x": x, "y": y}, a) for _n, x, y, a, _b in trig["npcs"]]
    for kind, det, addr in srcs:
        try:
            cands = list(EB._triggers({"kind": kind, "source_detail": det}, mt, ix, rows))
        except (FileNotFoundError, KeyError, ValueError):
            continue
        sx, sy = det if kind == "tile" else (det["x"], det["y"])
        for c in sorted(cands, key=lambda c: c.get("distance", 0))[:1]:
            t = c["target"]
            props = {}
            for _layer, obj in ix.objects(t["room"], t["asset"]):
                if obj.get("id") == t["object_id"]:
                    props = EB._properties(obj)
                    break
            out.append([kind, sx, sy, addr, t["object_id"], props.get("object_id", -1) if type(props.get("object_id")) is int else -1,
                        props.get("entity_id", -1) if type(props.get("entity_id")) is int else -1])
    return out


# host primitives the kit does itself (SnesEventPrHost); every other command gets the translator's PR ops
HOST_PRIMS = {"message", "message_close", "message_wait", "choice", "actor", "actor_wait", "actor_show", "actor_hide",
              "wait", "fade", "fade_wait", "item", "gil", "song", "song_stop", "song_resume", "sound", "shake", "flash",
              "battle", "warp", "nop", "yield", "player_control", "actor_event", "party_pos"}
VM_PRIMS = {"call", "call_times", "return", "end", "repeat", "repeat_end", "random_jump", "if_battle_bit_clear", "switch",
            "case", "if_bits", "battle_bit", "word_cmp"}
CONTROL = {"Jump", "Branch", "Exit", "Return", "Encount", "EncountBoss", "Select", "Msg"}


def _self_contained(ops, blocks):
    """Whether every @label the ops use is one of their own blocks' (no jumps into the rest of a translated scene)."""
    labels = {o.get("label") for _, b in blocks for o in b if o.get("label")}
    for o in list(ops) + [o for _, b in blocks for o in b]:
        for v in o["operands"]["iValues"]:
            if isinstance(v, str) and v.startswith("@") and v[1:] not in labels:
                return False
    return True


# commands whose PR ops depend on the room they run in (each room's own cells): translated per PR room
ROOM_OPS = {"tiles_set", "tiles_set_later"}


def pr_ops(rom, name, prog, rooms, translator=None, owned=()):
    """({address: {"ops": [...], "blocks": [[label, [ops]]]}}, {address: [PR map id, point, SNES map]},
    {address: {PR room id: ops}}, {"warps": [address], "maps": {SNES map: warp}}): what the translator (event_translate.Translator.instr) writes for one command, in
    the first PR room of the SNES map the command is reached from, for each command whose primitive the host lacks
    (tiles, party, shops, menus, character changes, timers ...) and each event bit with a learned PR flag or a character
    bit (the mirror: only PR flags the PR's own systems read). A command the translator writes as nothing (a tile change
    the PR map already shows, a party slot the PR's join fills) gets no ops: done, not missing. Commands it can only stub
    are left out (the VM traces them as unsupported). Warps: the PR map and arrival point (learned, else the nearest
    PointIn). ROOM_OPS commands are also written for every PR room of each `owned` SNES map they are reached from, kept
    by room where they differ from the first's. A warp back to the parent map lands by the map the event runs in: the
    parent arrival of each owned SNES map."""
    import event_translate as T
    flags = T.maps()["flags"]
    owned = set(owned)
    trs = {}
    ops, warps, at_room, parent_warps = {}, {}, {}, []

    def tr(m, room=None):
        if room is None:
            r = rooms.get(str(m)) if m is not None else None
            room = r["rooms"][0]["name"] if r and r["rooms"] else None
        if (m, room) not in trs:
            trs[(m, room)] = translator(m, room) if translator else T.Translator(rom, name, snes_map=m, prog=prog, pr_map=room)
        return trs[(m, room)]

    def one(t, ins):
        """The command's PR ops in translator t: {"ops", "blocks"?} (no ops: the translator writes it as nothing on purpose;
    a stub is never empty), or None (a stub, flow, or not self-contained)."""
        nb = len(t.blocks)
        try:
            got, _cont = t.instr(ins, False, None)
        except Exception:
            return None
        blocks = [[lb, b] for lb, b in t.blocks[nb:]]
        got = [o for o in got if o["mnemonic"] not in ("Exit", "Return")]
        if ins.name == "timer_start":
            # the expiry event runs on the VM (FieldTimers.Starters["snesev"]), not as a translated scene of the room
            for o in got:
                sv = o["operands"]["sValues"]
                if o["mnemonic"] == "SysCall" and sv and sv[0].startswith("KIT:timer_start "):
                    w = sv[0].split(" ")
                    sv[0] = " ".join(w[:4] + ["snesev:%d" % ins.args["event"]])
            blocks = []
        if any(o["mnemonic"] == "SysCall" and o["operands"]["sValues"][0].startswith("SNES:") for o in got):
            return None
        if any(o["mnemonic"] in CONTROL for o in got) or not _self_contained(got, blocks):
            return None
        return {"ops": got, "blocks": blocks} if blocks else {"ops": got}

    for (off, mode), ins in sorted(prog.code.items(), key=lambda kv: kv[0][0]):
        if mode != "field" or ins.op <= 0x34:
            continue
        prim = PRIMS.get(ins.name, "unsupported")
        bit = ins.args.get("bit") if isinstance(ins.args.get("bit"), (tuple, list)) else None
        m = min(prog.maps_of.get(off) or {None}, key=lambda v: (v is None, v or 0))
        if prim == "warp":
            if ins.args["map"] == E.PARENT_MAP:
                # back to the parent map: where depends on the map the event runs in (shared code reached from many
                # maps; the walk keeps only the first map for it), so the host looks it up in "parents"
                parent_warps.append(off)
                continue
            w = _warp(tr(m), ins, rooms)
            if w:
                warps[str(off)] = w
            continue
        if prim == "event_bit":
            if bit is None or not (bit[0] in T.CHAR_BITS or (flags.get(bit[0]) is not None and bit[0] not in T.SCRATCH)):
                continue
        elif prim == "word":
            if ins.args.get("word") not in T.WORD_VARIABLES:
                continue
        elif prim in HOST_PRIMS or prim in VM_PRIMS:
            continue
        first = one(tr(m), ins)
        if first is not None:
            ops[str(off)] = first
        if ins.name not in ROOM_OPS:
            continue
        for mm in sorted(x for x in (prog.maps_of.get(off) or ()) if x in owned):
            for r in (rooms.get(str(mm)) or {}).get("rooms", []):
                if r.get("id") is None:
                    continue
                got = one(tr(mm, r["name"]), ins)
                if got is not None and got != first:
                    at_room.setdefault(str(off), {})[str(r["id"])] = got
    parents = {}
    for m in sorted(owned or {int(k) for k in rooms}):     # no owned maps (a test package): every map
        if str(m) in rooms:
            w = _warp(tr(m), _Args({"map": E.PARENT_MAP, "x": 0, "y": 0}), rooms)
            if w:
                parents[str(m)] = w
    return ops, warps, at_room, {"warps": sorted(parent_warps), "maps": parents}


class _Args:
    """A stand-in command for _warp: only its args."""
    def __init__(self, args):
        self.args = args


def _warp(t, ins, rooms=None):
    """A warp command -> [PR map id, arrival point, SNES map] as Translator.warp places it, or None. When the translator
    can't place it (the spot is outside every PR room's drawing of the map, or the map is one the mod built), the
    arrival point nearest the spot in the map's PR rooms (`rooms`: map_rooms', the mod's own rooms included): the
    VM's warp lands the party there and the SNES event goes on."""
    import event_translate as T
    a = ins.args
    if a["map"] == E.PARENT_MAP:
        spot = t.parent_map(t.snes_map)
        if spot is None:
            return None
        a = dict(a, map=spot[0], x=spot[1], y=spot[2])
    try:
        p = t.place(a["map"], a["x"], a["y"])
    except Exception:
        p = None
    if p is None or p[0] is None:
        return _nearest_arrival(a["map"], a["x"], a["y"] & 0x3F, rooms)
    pr_id, pr_name, x, y, point = p
    if point is None:
        pts = T.pr_points(pr_name)
        if not pts:
            return None
        point = min(pts, key=lambda q: (abs(q[1] - x) + abs(q[2] - y), q[0]))[0]
    return [pr_id, point, a["map"]]


def _nearest_arrival(m, x, y, rooms):
    """[PR map id, point, SNES map]: the arrival point nearest SNES (x, y) of map m among its PR rooms (own rooms before
    copies), or None (no PR room, or none with an arrival point)."""
    import event_translate as T
    best = None
    for r in ((rooms or {}).get(str(m)) or {}).get("rooms", []):
        if r.get("id") is None or not r.get("name"):
            continue
        px, py = x + r["dx"], y + r["dy"]
        for pid, qx, qy in T.pr_points(r["name"]):
            k = (bool(r.get("copy")), abs(qx - px) + abs(qy - py), pid)
            if best is None or k < best[0]:
                best = (k, [r["id"], pid, m])
    return best[1] if best else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("dialect")
    p.add_argument("game", nargs="?", default="ff6")
    p.add_argument("--out")
    p = sub.add_parser("package")
    p.add_argument("--maps", default="", help="only these SNES maps' triggers and rooms (default: all)")
    p.add_argument("--own", default="", help="SNES maps the VM owns (runs their triggers): a list, or 'all'")
    p.add_argument("--no-ops", action="store_true", help="leave out the translator's per-command PR ops")
    p.add_argument("--out", default=os.path.join(OUT, "ff6_vanilla.json"))
    a = ap.parse_args(argv)
    if a.cmd == "dialect":
        if a.game != "ff6":
            raise SystemExit("phase 1: only FF6's dialect (FF IV / FF V come from their disassemblies, phase 4)")
        out = a.out or os.path.join(DATA, "snes_event_dialect_ff6.json")
        write_json(out, dialect(E.US_DIALECT))
        print(out)
    else:
        rom = E.load("us")
        maps = [int(x, 0) for x in a.maps.split(",") if x]
        own = range(0x200) if a.own == "all" else [int(x, 0) for x in a.own.split(",") if x]
        write_json(a.out, package(rom, maps, owned=own, with_ops=not a.no_ops))
        print(a.out)


if __name__ == "__main__":
    main()
