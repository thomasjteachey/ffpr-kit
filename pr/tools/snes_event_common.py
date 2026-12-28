"""Game-free helpers for the SNES event front ends (ff4_events.py, ff5_events.py): what every game's event package
needs and nothing a game's event format decides.

  relocated(mod, van, addr)   where a mod's own code now reads a table that vanilla's code reads at SNES address addr
  pr_op(mnemonic, i, s)        one PR script command (a package's pr_ops rows)
  write_json(path, obj)        a package or dialect file, written atomically
  pack(spans)                  event bodies gathered from anywhere in a ROM into one code blob (games whose events
                               address each other by index and branch only forward by length, as FF V's do)
  walk(code, start, dl, ...)   one event's commands by a game's size_at (and branch reach)
  plays_scene(steps, dl)       whether commands show anything (more than bit writes)
  match_object(objs, kind, x, y)   the PR object that stands for an SNES NPC or tile trigger
  read_alignment(path, ...)    a tile alignment file -> {SNES map: [(PR id, room, dx, dy, aligned)]}
  FrontEnd(spec)               the front end a game's event module builds on: rooms, warps, owned maps, the package
                               skeleton, coverage and the CLI. The game module is its spec (see FrontEnd).
"""
import argparse
import base64
import csv
import json
import os
from collections import Counter
from functools import lru_cache

from snes_basedata import fact

# 65816 opcodes whose operand is a long (24-bit) address: ora/and/eor/adc/sta/lda/cmp/sbc long and long,x
LONG_OPS = {0x0F, 0x1F, 0x2F, 0x3F, 0x4F, 0x5F, 0x6F, 0x7F, 0x8F, 0x9F, 0xAF, 0xBF, 0xCF, 0xDF, 0xEF, 0xFF}


@fact
def relocated(mod, van, addr, code_end=0x80000, code_start=1):
    """Where the mod's code reads a table vanilla's code reads at SNES address addr (long loads and stores with that
    operand, at the same places, where the mod kept the instruction): the address most of them now name, else addr.
    code_start/code_end: the file offsets searched (the game's code banks)."""
    pat = bytes([addr & 0xFF, addr >> 8 & 0xFF, addr >> 16 & 0xFF])
    votes = Counter()
    i = van.find(pat, max(1, code_start), code_end)
    while i >= 0:
        if van[i - 1] in LONG_OPS and mod[i - 1] == van[i - 1]:
            votes[int.from_bytes(mod[i:i + 3], "little")] += 1
        i = van.find(pat, i + 1, code_end)
    if not votes:
        return addr
    best, n = votes.most_common(1)[0]
    return best if n * 2 > sum(votes.values()) else addr


def pr_op(mnemonic, i=(), s=(), comment="", r=()):
    iv = list(i) + [0] * (8 - len(i))
    rv = [float(v) for v in r] + [0.0] * (8 - len(r))
    sv = list(s) + [""] * (8 - len(s))
    return {"label": "", "mnemonic": mnemonic, "operands": {"iValues": iv, "rValues": rv, "sValues": sv},
            "type": 1, "comment": comment}


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def pack(spans):
    """spans: {key: (start, bytes)} -> (code, {key: package address}, {source address: package address}).
    Each distinct start is copied once; a span inside another's (an event entered mid-way) shares its bytes."""
    by_start = {}
    for key, (start, body) in spans.items():
        if start not in by_start or len(body) > len(by_start[start]):
            by_start[start] = body
    code = bytearray()
    where = {}
    order = sorted(by_start)
    covered = []                      # (start, end, package address) of the copied runs
    for s in order:
        body = by_start[s]
        inside = next((c for c in covered if c[0] <= s and s + len(body) <= c[1]), None)
        if inside:
            where[s] = inside[2] + (s - inside[0])
            continue
        where[s] = len(code)
        covered.append((s, s + len(body), len(code)))
        code += body
    return bytes(code), {k: where[s] for k, (s, _b) in spans.items()}, where


# --- the shared front end ----------------------------------------------------------------------------------------------

NPC_TYPE = 6                      # PR map object types: an NPC
POINT_TYPE = 0                    # ... an arrival point (PointIn)
DOOR_TYPE = 3                     # ... a door (GotoMap)
WALL = 1                          # a collision layer's closed cell
DOORSTEP = 2                      # cells: how far the PR moved a doorstep the SNES lands on
DOOR_CELLS = ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0))     # a PR door stands on its SNES trigger's cell, or beside it
LINK_LAND, LINK_DOOR = 3, 2       # cells: how near a warp's landing cell the PR's own door arrives; the way back, its door
CHEST_TYPE = 7                    # ... a treasure chest
ADDED_ENTITY_FIRST = 9000         # entity ids of the NPC objects a port adds to a room
# A trigger row's eighth column (PrKit SnesEventPackage.TriggerRole): what the PR object is to the SNES trigger it is
# tied to. None: the object is the trigger. PASS: a door on a step trigger's cell, which gives way to the trigger's
# event and opens when the case list runs none. GATED: a scene actor's stand-in for an SNES NPC, which takes the talk
# only while that NPC's own switch is set (the remaster's own action otherwise). STAND_IN: a scripted object in an SNES
# NPC's place: the mod's event while the NPC's switch is set, nothing once it is off. BESIDE: an object next to a step
# trigger's cell that shows its event's change of the room; the cell itself is the router's (the room's "steps").
PASS, GATED, STAND_IN, BESIDE = 1, 2, 3, 4
STEP_TYPES = {2, 4, 8, 9, 21}     # event and save points, layer changes, open triggers, story triggers
PARTY_ENTITY = -1001              # the package's entity for the party (the field's player)
# a PR field NPC object's properties (Tiled), with the defaults the game's own NPCs have (FF IV-VI share the format)
NPC_PROPS = [("accept_action_direction", "int", 15), ("action_id", "int", 2), ("affected", "bool", False),
             ("all_layers", "bool", False), ("asset_id", "int", 0), ("birdview_puppet", "bool", False),
             ("direction", "int", 4), ("entity_id", "int", 0), ("eye_contact", "bool", True),
             ("first_interval", "bool", True), ("flight_altitude_ratio", "float", 1), ("idling", "bool", False),
             ("interactive_icon_v_offset", "int", 12), ("link_object_id", "int", 0), ("message_key", "string", ""),
             ("move_interval_id", "int", 0), ("move_speed_id", "int", 0), ("move_step", "int", 0),
             ("move_type", "int", 0), ("move_while_display_message", "bool", False), ("object_id", "int", 0),
             ("object_type", "int", 6), ("pushed", "bool", True), ("script_id", "int", 0),
             ("talk_target_transportation_ids", "string", ""), ("target_character_status_id", "int", 0),
             ("turn_around", "bool", True), ("visible_minimap", "bool", False)]


def walk(code, start, dl, size_at, limit=0x4000, reach=None):
    """[(pos, op, size)] of one event from start to its last command, blocks' bodies included; stops at an unknown
    command. size_at(code, pos, dl): a command's size, or None. reach(code, pos, op, size): the furthest address a
    branching command can land on, or None; the event ends at an FF that no branch so far jumps beyond."""
    out = []
    pos = start
    far = start
    while pos < len(code) and len(out) < limit:
        op = code[pos]
        n = size_at(code, pos, dl)
        if n is None:
            out.append((pos, op, 0))
            break
        out.append((pos, op, n))
        if reach is not None:
            to = reach(code, pos, op, n)
            if to is not None:
                far = max(far, to)
        if op == 0xFF and pos + 1 > far:
            break
        pos += n
    return out


# primitives that only change the story's state: an event made of nothing else plays no scene
STATE_ONLY_PRIMS = frozenset({"event_bit", "battle_bit", "word", "nop", "return", "end", "call"})


def plays_scene(steps, dl):
    """Whether the commands (op codes) show anything: a line, an actor, a fade, a warp, a battle, a song... Anything
    the dialect lists outside STATE_ONLY_PRIMS, or doesn't list at all (party and object actions), counts. A mod that
    cuts a scene keeps the vanilla event's place with bit writes only (a cut Tycoon return): that event plays
    none, and the remaster's own scene for it is cut too (snes_native_flags.json, a row's scene event)."""
    for op in steps:
        row = dl["ops"].get(f"{op:02X}")
        if row is None or row["prim"] not in STATE_ONLY_PRIMS:
            return True
    return False


def npc_object(px, py, eid, look, direction, script_id, name):
    """A PR field NPC (Tiled tile object; its y is the tile's bottom edge) at PR tile (px, py): talking
    runs `script_id` (action_id 2), none = it doesn't talk (action_id 0)."""
    vals = {"action_id": 2 if script_id else 0, "asset_id": look, "direction": direction, "entity_id": eid,
            "script_id": script_id}
    return {"gid": 1024, "height": 16, "id": eid, "name": name, "rotation": 0, "type": "", "visible": True,
            "width": 16, "x": px * 16, "y": (py + 1) * 16,
            "properties": [{"name": n, "type": t, "value": vals.get(n, v)} for n, t, v in NPC_PROPS]}


def point_object(title_id="", title_type=0):
    """An arrival point (PointIn), as every room of FF IV and V has them; its cell and ids are the caller's to set."""
    vals = {"direction": 0, "entity_id": 0, "link_object_id": 0, "object_id": 0, "object_type": 0, "title_id": title_id, "title_type": title_type}
    return {"gid": 997, "height": 16, "id": 0, "name": "PointIn", "rotation": 0, "type": "", "visible": True, "width": 16, "x": 0, "y": 0,
            "properties": [{"name": n, "type": "string" if n == "title_id" else "int", "value": v} for n, v in vals.items()]}


def has_id(p):
    """Whether the field can tell a PR object from the others: its entity_id. The remaster leaves it 0 on what no script
    names (the opening of a door, a layer change, a silent figure), and the router goes by it, so an SNES trigger tied
    to such an object would never start."""
    return (p.get("entity_id") or 0) > 0


def match_object(objs, kind, x, y):
    """The PR object that stands for an SNES NPC or tile trigger at PR cell (x, y): the nearest of its kind."""
    want = (lambda t, p: t == NPC_TYPE) if kind == "npc" else (lambda t, p: t in STEP_TYPES or (p.get("script_id") or 0) > 0 and t not in (NPC_TYPE, DOOR_TYPE))
    best = None
    for fn, t, ox, oy, p in objs:
        if not want(t, p) or not has_id(p):
            continue
        dist = abs(ox - x) + abs(oy - y)
        lim = 2 if kind == "npc" else 1
        if dist <= lim and (best is None or (dist, fn != "entity_default.json") < best[0]):
            best = ((dist, fn != "entity_default.json"), p)
    return best[1] if best else None


WHOLE_MAP = (0, 0, 63, 63)      # an SNES map's cells, first and last


def in_area(area, x, y):
    """Whether an SNES cell lies in (x0, y0, x1, y1), inclusive; None: anywhere."""
    return area is None or area[0] <= x <= area[2] and area[1] <= y <= area[3]


def part_cell(parts):
    """fn(x, y) -> the PR cell of an SNES cell in a room that holds parts [[dx, dy, x0, y0, x1, y1]] of the map: the first
    part that takes the cell (None: none does). A room with one part takes every cell, off its map's edge too."""
    if len(parts) == 1:
        dx, dy = parts[0][:2]
        return lambda x, y: (x + dx, y + dy)
    return lambda x, y: next(((x + p[0], y + p[1]) for p in parts if in_area(p[2:], x, y)), None)


def row_cell(row, x, y, anyway=False):
    """The PR cell of an SNES cell in a room row of the package ("parts": None where no part of the room takes it;
    anyway: then the cell by the room's first offset, where the room would have it)."""
    at = part_cell(row.get("parts") or [[row["dx"], row["dy"]]])(x, y)
    return (x + row["dx"], y + row["dy"]) if at is None and anyway else at


def row_snes_cell(row, x, y):
    """The SNES cell of a PR cell in a room row of the package (row_cell backwards; a cell no part of the room has: by
    the room's first offset)."""
    for dx, dy, *area in row.get("parts", ()):
        if in_area(area, x - dx, y - dy) and row_cell(row, x - dx, y - dy) == (x, y):
            return x - dx, y - dy
    return x - row["dx"], y - row["dy"]


def repaired_alignment(al, fix, room_ids):
    """An alignment ({SNES map: [(PR id, room, dx, dy, aligned)]}) with a game's checked pairs put in: fix {"drop":
    {map: [rooms]}, "pairs": {map: [[room, dx, dy ...]]}}; room_ids: {PR room name: its PR map id}."""
    out = {m: list(rows) for m, rows in al.items()}
    for m, rooms in fix.get("drop", {}).items():
        out[int(m)] = [r for r in out.get(int(m), []) if r[1] not in rooms]
    for m, rows in fix.get("pairs", {}).items():
        out.setdefault(int(m), []).extend((room_ids[r[0]], *r[:3], True) for r in rows)
    return {m: rows for m, rows in out.items() if rows}


SAME_SCRIPT_NEAR = 2      # cells


def story_copies(objs, trig, cell):
    """More trigger rows for the PR objects that share a trigger's place with the one tied to it. The remaster keeps
    an object once per story layout (ev_*.json), each with its own entity id and script: every one the player can act
    on there stands for the same SNES trigger, whichever layout the room's script shows. A trigger's place: its own cell,
    and the cell of the object tied to it when no other trigger stands there; and an unclaimed object with the same script
    within SAME_SCRIPT_NEAR cells of the tied one. trig: the package's rows; cell: SNES
    cell -> PR cell."""
    at = {}
    for _fn, t, x, y, p in objs:
        if has_id(p) and t != DOOR_TYPE and x >= 0 and y >= 0:
            at.setdefault((x, y), []).append((t, p))
    where = {}
    for spot, rows in at.items():
        for _t, p in rows:
            where.setdefault(p["entity_id"], spot)
    own = {cell(r[1], r[2]) for r in trig}
    tied = {(r[0], r[1], r[2], r[3], r[6]) for r in trig}
    out = []
    for r in list(trig):
        spots = [cell(r[1], r[2])]
        if where.get(r[6]) is not None and where[r[6]] not in own:
            spots.append(where[r[6]])
        for spot in spots:
            for t, p in at.get(spot, ()):
                key = (r[0], r[1], r[2], r[3], p["entity_id"])
                acts = (p.get("script_id") or 0) > 0 or t == NPC_TYPE and p.get("message_key")
                if acts and key not in tied and (r[0] == "npc" or t != NPC_TYPE):
                    tied.add(key)
                    out.append(r[:6] + [p["entity_id"]])
    # the remaster lays one event over more cells than the SNES does (a doorway two cells wide become three): an
    # object no trigger claims, with the script of a tied one beside it, is that event too
    script = {p["entity_id"]: p.get("script_id") or 0 for rows in at.values() for _t, p in rows}
    claimed = {r[6] for r in trig + out}
    for (x, y), rows in sorted(at.items()):
        for t, p in rows:
            if t == NPC_TYPE or p["entity_id"] in claimed or not script[p["entity_id"]]:
                continue
            twin = [r for r in trig if script.get(r[6]) == script[p["entity_id"]] and
                    max(abs(where[r[6]][0] - x), abs(where[r[6]][1] - y)) <= SAME_SCRIPT_NEAR]
            if twin:
                r = min(twin, key=lambda r: abs(where[r[6]][0] - x) + abs(where[r[6]][1] - y))
                out.append(r[:6] + [p["entity_id"]])
    return out


def script_names(master_dir):
    """Map a PR object's script ID to the script name in the master table."""
    out = {}
    with open(os.path.join(master_dir, "script.csv"), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                out[int(row["id"])] = row["script_name"]
            except (KeyError, ValueError):
                pass
    return out


def read_alignment(path, skip=("empty",), world_at=0, include_same_layout=False):
    """{SNES map: [(PR id, PR room name, dx, dy, aligned)]} from a tile alignment file (PR cell = SNES cell + (dx, dy)),
    aligned rooms first. Rows whose status is in skip are left out; world maps (ids 32768 and up) become world_at + n."""
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    out = {}
    for key, row in doc.items():
        if row.get("status") in skip or "snes" not in row:
            continue
        name, _, pid = key.partition("#")
        snes = row["snes"]
        if snes >= 32768:
            snes = world_at + (snes - 32768)
        ox, oy = row["offset"]
        out.setdefault(snes, []).append((int(pid), name, -ox, -oy, row.get("status") == "aligned"))
        if include_same_layout and row["status"] == "aligned":
            for variant, vx, vy, *_ in row.get("same_layout", ()):
                out.setdefault(variant, []).append((int(pid), name, -vx, -vy, True))
    for v in out.values():
        v.sort(key=lambda r: (not r[4], r[0]))
    return out


def _cases(cs, cond):
    return [[[cond(x) for x in c], ev] for c, ev in cs]


def stand_ins(objs, x, y):
    """[entity id] of the PR objects at cell (x, y) that run a script when the player acts on them and are neither NPCs
    nor doors (the remaster's event objects: a pedestal, a sealed weapon, a piano, a boss's spot), the room's own layout
    first: those on the cell, else those one cell from it (the remaster puts a piano's object on the piano, the SNES
    its NPC on the stool)."""
    out = []
    for fn, t, ox, oy, p in objs:
        dist = abs(ox - x) + abs(oy - y)
        if dist <= 1 and t not in (NPC_TYPE, DOOR_TYPE) and (p.get("script_id") or 0) > 0 and "entity_id" in p:
            out.append((dist, fn != "entity_default.json", p["entity_id"]))
    near = min((r[0] for r in out), default=0)
    seen = []
    for _dist, _late, eid in sorted(r for r in out if r[0] == near):
        if eid not in seen:
            seen.append(eid)
    return seen


def same_script(objs, trig):
    """More STAND_IN rows, for the scripted objects near a stand-in that run its script and that no trigger claims: the
    remaster starts a boss from the cell in front of it, where the airship comes to a stop, and the boss's own object
    only stands in the way (FF V's flying ruins)."""
    claimed = {t[6] for t in trig}
    mine = [(t, ox, oy, p["script_id"]) for t in trig if t[7:] == [STAND_IN]
            for _fn, _t, ox, oy, p in objs if p.get("entity_id") == t[6] and (p.get("script_id") or 0) > 0]
    out = {}
    for _fn, t, x, y, p in objs:
        eid = p.get("entity_id") or 0
        near = [(max(abs(ox - x), abs(oy - y)), r) for r, ox, oy, script in mine if script == p.get("script_id")]
        if eid <= 0 or eid in claimed or eid in out or t in (NPC_TYPE, DOOR_TYPE) or not near:
            continue
        dist, r = min(near, key=lambda n: n[0])
        if dist <= SAME_SCRIPT_NEAR:
            out[eid] = r[:6] + [eid, STAND_IN]
    return list(out.values())


class AddedPeople:
    """The NPC objects a port adds to PR rooms (the package's "added"): each talks through the event router and shows only
    while its room stands for its SNES map and the NPC's switch is set. The port writes them into the rooms
    (snes_port.SnesPort.added_npcs)."""

    def __init__(self, npc_base):
        self.npc_base, self.rows = npc_base, {}     # {(PR map id, room name): [row]}

    def __len__(self):
        return sum(map(len, self.rows.values()))

    def row(self, m, slot, x, y, room, look, show_bit, **more):
        """An object that nobody talks to and no event moves. more: what the game's port says of it beside its cell and
        look (SnesPort.added_npcs and PrKit SnesPeople read it). Returns its entity id."""
        pid, rname, dx, dy = room
        rows = self.rows.setdefault((pid, rname), [])
        eid = ADDED_ENTITY_FIRST + len(rows)
        rows.append({"room": rname, "snes_map": m, "npc": slot, "x": x + dx, "y": y + dy, "look": look, "show_bit": show_bit,
                     "entity": eid, **more})
        return eid

    def add(self, m, slot, script, x, y, room, ents, trig, look, show_bit, **more):
        """An object for NPC `slot` of SNES map m, whose cell in the room is SNES (x, y) + the room's offset. room: (PR map
        id, room name, dx, dy). show_bit -1: an actor of a scene, nobody talks to it."""
        eid = self.row(m, slot, x, y, room, look, show_bit, **more)
        ents[f"{slot:02X}"] = eid
        if show_bit >= 0:
            trig.append(["npc", x, y, self.npc_base + script, -1, -1, eid])
        return eid

    def document(self):
        """The package's "added": {PR map id: [rows]}."""
        return {str(pid): rows for (pid, _r), rows in sorted(self.rows.items())}


def points_document(added_points):
    """The package's "added_points" (FrontEnd.landing's `added`): {PR map id: [rows]}, for the port to write."""
    return {str(pid): [{"room": r, "point": i, "x": x, "y": y, "snes_map": d, **({} if way is None else {"direction": way})}
                       for i, x, y, d, way in rows]
            for (pid, r), rows in sorted(added_points.items()) if rows}


def npc_objects(objs):
    """[(entity id, asset id, x, y, rank)]: a PR room's NPC objects, in any of its layouts (rank 0: the room's own
    layout entity_default.json, always on the field; 1: a story layout)."""
    seen = {}
    for fn, kind, x, y, p in objs:
        if kind == NPC_TYPE and "entity_id" in p and "asset_id" in p:
            row = (p["entity_id"], p["asset_id"], x, y, 0 if fn == "entity_default.json" else 1)
            if p["entity_id"] not in seen or row[4] < seen[p["entity_id"]][4]:
                seen[p["entity_id"]] = row
    return list(seen.values())


class FrontEnd:
    """A game's event front end. The game's module is the spec, read when a method runs:
      GAME, GAME_DIR, DATA, OUT, VERSION        its name ("ff4"), extracted PR data, data/ and build/event_vm/
      TRIGGER_BASE, NPC_BASE, NPC_BIT, PARTY    entry keys, the NPC bit base, the party's object slot
      Rom(data, vanilla)                        its ROM reader: map_triggers(), npcs(), events, dl, moved, notes;
                                                (optional) npc_switch(script): the script whose switch shows the NPC
      size_at(code, pos, dl), branch_reach      command sizes; where a branching command can land (optional)
      alignment()                               {SNES map: [(PR id, room, dx, dy, aligned)]}
      is_actor(op)                              a one-command actor action (coverage counts them as "actor")
      dialect(), check_dialect(d), _load(...)   the dialect, its check, ROM bytes for the CLI
      room_size(name), part_area(m, room, dx, dy)   (FrontEnd.room_size, optional) a PR room's cells; the SNES cells one of a map's rooms takes
      is_world(m), warp_commands(rom)           (for rooms_in_use) a world map; [(event, SNES map, x, y)] of every warp
      calls(rom, e), event_bytes(rom, e), warp_at(code, pos, op, n), _room_ids()    (for ways and doors) event e and the
        events it calls; its commands; (SNES map, x, y) a warp lands on, or None; {PR room name: its PR map id}
    The package's game parts (entries, dialogue, warps and PR ops) are passed to the methods that use them."""

    def __init__(self, spec, patch_args=False, own_default="changed", dialect_source="the dialect's source"):
        self.g = spec
        self.patch_args = patch_args          # the CLI takes --base and --define (a patch on a base ROM)
        self.own_default = own_default
        self.dialect_source = dialect_source
        self.room_objects = lru_cache(maxsize=None)(self._room_objects)
        self.points = lru_cache(maxsize=None)(self._points)
        self.doors = lru_cache(maxsize=None)(self._doors)
        self.walls = lru_cache(maxsize=None)(self._walls)
        self.ways_out = lru_cache(maxsize=None)(self._ways_out)
        self._next = {}                       # _beside's: {PR room: the rooms its doors lead to or come from}
        self.room_size = lru_cache(maxsize=None)(self._room_size)
        self.room_ids = lru_cache(maxsize=None)(self._room_ids)

    # --- events ---

    def walk(self, code, start, dl, limit=0x4000):
        """[(pos, op, size)] of one event from start (see walk())."""
        return walk(code, start, dl, self.g.size_at, limit, getattr(self.g, "branch_reach", None))

    def body(self, code, start, dl):
        """One event's bytes, start to its last command."""
        w = self.walk(code, start, dl)
        if not w:
            return b""
        p, _, n = w[-1]
        return bytes(code[start:p + max(n, 1)])

    def each_command(self, code, events, dl):
        """(pos, op, size) of every command of every event (1 and up), each distinct start walked once."""
        done = set()
        for e in range(1, len(events)):
            if events[e] in done:
                continue
            done.add(events[e])
            yield from self.walk(code, events[e], dl)

    def start(self, code, events, dl, warps, event, call=lambda code, pos, op, n: None):
        """The package's "start" (the kit's PortStart: a port's own New Game): {"event", "map", "point", "snes_map"}
        = the event a new game runs and where its first warp lands, the events it calls followed where they're called
        (call(code, pos, op, size) -> the called event id, or None; warps: the package's), or None (no warp)."""
        seen = set()

        def first(e):
            if not 0 < e < len(events) or e in seen:
                return None
            seen.add(e)
            for pos, op, n in self.walk(code, events[e], dl):
                if str(pos) in warps:
                    return warps[str(pos)], pos
                callee = call(code, pos, op, n)
                if callee is not None and (w := first(callee)):
                    return w
            return None
        hit = first(event)
        if hit is None:
            return None
        w, pos = hit
        return {"event": event, "map": w[0], "point": w[1], "snes_map": w[2], "warp": pos}

    def count(self, dl, bodies):
        """({primitive: commands}, {unknown code: n}) over [(code, start)] event bodies."""
        c, unknown = Counter(), Counter()
        for code, start in bodies:
            for pos, op, n in self.walk(code, start, dl):
                if n == 0:
                    unknown[op] += 1
                elif self.g.is_actor(op):
                    c["actor"] += 1
                else:
                    c[dl["ops"][f"{op:02X}"]["prim"]] += 1
        return c, unknown

    # --- PR rooms ---

    def use_rooms(self, folders, ids):
        """A port's own files for rooms from here on, new ones among them: {room: its folder}, {new room: its PR map id}."""
        self.own_folders, self.own_ids = dict(folders), dict(ids)
        self._next.clear()
        for read in (self.room_objects, self.points, self.doors, self.walls, self.ways_out, self.room_size, self.room_ids):
            read.cache_clear()

    own_folders, own_ids = {}, {}

    def room_dir(self, name):
        if name in self.own_folders:
            return self.own_folders[name]
        folder = "_".join(name.split("_")[:2])          # Map_20010
        return os.path.join(self.g.GAME_DIR, folder.lower(), "Assets", "GameAssets", "Serial", "Res", "Map", folder, name)

    def _room_objects(self, name):
        """[(file, object type, PR cell x, y, props)] of a PR room's entity files (the default layer and story layers)."""
        d = self.room_dir(name)
        out = []
        if not os.path.isdir(d):
            return out
        for fn in sorted(os.listdir(d)):
            if not (fn == "entity_default.json" or fn.startswith("ev_")) or not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(d, fn), encoding="utf-8") as f:
                    doc = json.load(f)
            except (OSError, ValueError):
                continue
            for layer in doc.get("layers", []):
                for o in layer.get("objects", []):
                    p = {x["name"]: x["value"] for x in o.get("properties", [])}
                    x, y = int(o["x"] // 16), int(o["y"] // 16) - ("gid" in o)
                    out.append((fn, p.get("object_type"), x, y, p))
        return out

    def _room_size(self, name):
        """(width, height) of a PR room's tile grid (its collision layers; a room without one, as the world maps: its
        tile map's), (0, 0) for a room the game names and doesn't have."""
        d = self.room_dir(name)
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

    def _room_ids(self):
        """{PR room name: its PR map id} (map.csv)."""
        path = os.path.join(self.g.GAME_DIR, "master", "Assets", "GameAssets", "Serial", "Data", "Master", "map.csv")
        with open(path, encoding="utf-8") as f:
            return {**{r["map_name"]: int(r["id"]) for r in reversed(list(csv.DictReader(f)))}, **self.own_ids}

    def twin_rooms(self, rom, al, keys, cases, worlds, fix, room_ids):
        """({SNES map: rows}, {SNES map: why left out}): a tile alignment (al) with the rooms of the maps it left without one
        (their twins') and the rooms it gave to the wrong twin put right, by where the doors go (tools/snes_map_twins.py:
        extend, settle). rom: the game's own; keys: {SNES map: [layout keys, surest first]}; cases(rom): the triggers'
        case lists; worlds: the world maps; fix: the game's checked pairs, "after" the twins' ({"pairs", "after"})."""
        import snes_map_twins as T
        exits = [(m, a) for m, rows in rom.map_triggers().items() for _x, _y, kind, a, _b, _c in rows if kind == "exit"]
        twins, left = T.extend(al, keys, exits)
        al = repaired_alignment({**al, **twins}, fix.get("after") or {}, room_ids)
        # (a map drawn as parts of a room is measured by hand: its rows say which cells each part takes)
        parts = {int(m) for doc in (fix, fix.get("after") or {}) for m, rows in doc.get("pairs", {}).items()
                 if any(len(r) > 3 for r in rows)}
        got = T.settle(al, keys, self.ways(rom, cases), self.doors,
                       lambda room, x, y: self.in_room(room, 0, 0, x, y), worlds, parts)
        return got, {m: why for m, why in left.items() if m not in got}

    def sprite_pairs(self, rom, al, sprites):
        """[(SNES sprite, PR look (asset_id))] of the game's own NPCs that a PR NPC object stands for by its place (the rooms
        of al, the game's own ROM), as often as they do. sprites: {SNES map: {NPC slot: sprite}}."""
        out = []
        for m, rows in rom.npcs().items():
            for _pid, rname, dx, dy, _ok in al.get(m, []):
                objs = self.room_objects(rname)
                for slot, _sc, x, y in rows:
                    p = match_object(objs, "npc", x + dx, y + dy)
                    if p and "asset_id" in p:
                        out.append((sprites[m][slot], p["asset_id"]))
        return out

    def room_script(self, name):
        """A PR room's load script, or None."""
        d, want = self.room_dir(name), f"sc_map_{name[4:]}.json".lower()
        for fn in os.listdir(d) if os.path.isdir(d) else ():
            if fn.lower() == want:
                with open(os.path.join(d, fn), encoding="utf-8-sig") as f:
                    return json.load(f)
        return None

    def layouts(self, native_flags):
        """room_layouts.Layouts of the game's rooms: met(room, entity) -> {True, False}, whether an object can be on the
        field and whether it can be missing. native_flags: the package's."""
        from room_layouts import Layouts
        # every room's script, wanted or not: a player's port has the files that the ports of a few seeds opened
        # (the bundle's traced_inputs), and which rooms matter is the seed's
        scripts = {r[1]: self.room_script(r[1]) for rows in self.g.alignment().values() for r in rows}
        return Layouts(self.room_objects, lambda room: scripts[room] if room in scripts else self.room_script(room),
                       native_flags)

    def _points(self, name):
        """[(point id, x, y)] of a PR room's arrival points (PointIn objects)."""
        return [(p.get("object_id", 0), x, y) for fn, t, x, y, p in self.room_objects(name)
                if t == POINT_TYPE and fn == "entity_default.json"]

    def warp(self, dest, x, y):
        """[PR map id, arrival point, SNES map] for an SNES map and cell: the arrival point nearest the cell in the
        map's PR room that holds the cell (else its first) that has one, or None."""
        rows = self.g.alignment().get(dest, [])
        size = getattr(self.g, "room_size", None)
        if size and len(rows) > 1:
            # a map drawn as several rooms, or in several parts of one: the one the cell is in
            def inside(r):
                w, h = size(r[1])
                return in_area(self.part_area(dest, *r[1:4]), x, y) and 0 <= x + r[2] < w and 0 <= y + r[3] < h
            rows = sorted(rows, key=lambda r: not inside(r))
        for pid, rname, dx, dy, _aligned in rows:
            pts = self.points(rname)
            if not pts:
                continue
            px, py = x + dx, y + dy
            best = min(pts, key=lambda q: (abs(q[1] - px) + abs(q[2] - py), q[0]))
            return [pid, best[0], dest]
        return None

    def landings(self, rom, event):
        """[(SNES map, x, y)]: where an event's warps land, in order (the events it calls included)."""
        g = self.g
        return [at for e in g.calls(rom, event) for body in [g.event_bytes(rom, e)]
                for pos, op, n in self.walk(body, 0, rom.dl) if (at := g.warp_at(body, pos, op, n))]

    def ways(self, rom, cases):
        """[(SNES map, x, y, SNES map, x, y)]: every way from a cell to a cell: the maps' exits, and the warps of the
        events their step triggers can run."""
        out, lands, lists = [], lru_cache(maxsize=None)(lambda e: self.landings(rom, e)), cases(rom)
        for m, rows in rom.map_triggers().items():
            for x, y, kind, a, b, c in rows:
                if kind == "exit":
                    out.append((m, x, y, a, b, c))
                elif a < len(lists):
                    out += [(m, x, y, *at) for _conds, e in lists[a][0] for at in lands(e)]
        return out

    def _doors(self, name):
        """{(x, y): {(PR room, its cell or None)}}: where the doors of a PR room lead, in any of its layouts."""
        names = {i: n for n, i in self.g._room_ids().items()}
        out = {}
        for _fn, t, x, y, p in self.room_objects(name):
            to = names.get(p.get("map_id")) if t == DOOR_TYPE else None
            if to:
                at = next(((q[1], q[2]) for q in self.points(to) if q[0] == p.get("point_id")), None)
                out.setdefault((x, y), set()).add((to, at))
        return out

    def _ways_out(self, name):
        """_doors, and where the room's scripted doors lead: an object whose own script changes the map."""
        names = {i: n for n, i in self.g._room_ids().items()}
        scripts = script_names(os.path.join(self.g.GAME_DIR, "master", "Assets", "GameAssets", "Serial", "Data", "Master"))
        out, d = {at: set(to) for at, to in self.doors(name).items()}, self.room_dir(name)
        files = {fn.lower(): fn for fn in os.listdir(d)} if os.path.isdir(d) else {}
        for _fn, t, x, y, p in self.room_objects(name):
            fn = t != DOOR_TYPE and files.get(scripts.get(p.get("script_id") or 0, "").lower() + ".json")
            if not fn:
                continue
            with open(os.path.join(d, fn), encoding="utf-8-sig") as f:
                doc = json.load(f)
            goes = next((m["operands"]["iValues"] for m in doc.get("Mnemonics", []) if m["mnemonic"] == "ChangeMap"), None)
            if goes and goes[0] in names:
                at = next(((q[1], q[2]) for q in self.points(names[goes[0]]) if q[0] == goes[1]), None)
                out.setdefault((x, y), set()).add((names[goes[0]], at))
        return out

    def _beside(self, name):
        """{PR room: how many doors away}, over the doors either way, the world maps not walked through."""
        if not self._next:
            worlds = {r[1] for m, rows in self.g.alignment().items() if self.g.is_world(m) for r in rows}
            rooms = {r[1] for rows in self.g.alignment().values() for r in rows} - worlds
            for a in rooms:
                for b in {to for ways in self.ways_out(a).values() for to, _at in ways} - worlds:
                    self._next.setdefault(a, set()).add(b)
                    self._next.setdefault(b, set()).add(a)
        far, todo = {name: 0}, [name]
        for n in todo:
            for to in self._next.get(n, ()):
                if to not in far:
                    far[to] = far[n] + 1
                    todo.append(to)
        return far

    def linked(self, maps, sources, dest, x, y):
        """{PR map id a scene starts in: the row of the PR room it goes on in}, for a warp to SNES map `dest`'s cell. The
        remaster can draw one SNES map as several rooms (a save room in every dungeon, a ship in each world, look-alike
        caves); a scene started in one of them must not end in another place's, whose doors lead elsewhere. A row only
        where that isn't the first of the map's rooms that draws the cell (landing's). sources: [(SNES map, x, y)], the
        cells of the triggers and people whose events run the warp. By, in this order: the room the scene starts in, when
        it stands for `dest` too; the remaster's own door on the trigger's cell (from a world map: the room's door back to
        that cell), if it arrives near the landing cell; the nearest room by doors, where the first can't be walked to."""
        def draws(r, cx, cy):
            at, (w, h) = row_cell(r, cx, cy), self.g.room_size(r["name"])
            return at if at and 0 <= at[0] < w and 0 <= at[1] < h else None

        def near(a, b, cells):
            return bool(a and b) and abs(a[0] - b[0]) + abs(a[1] - b[1]) <= cells

        def door(r, at, c):
            to = draws(c, x, y)
            if self.g.is_world(m):
                return any(room == r["name"] and near(back, at, LINK_DOOR)
                           for ways in self.ways_out(c["name"]).values() for room, back in ways)
            return any(room == c["name"] and near(cell, to, LINK_LAND) for q in DOOR_CELLS
                       for room, cell in self.ways_out(r["name"]).get((at[0] + q[0], at[1] + q[1]), ()))
        rooms = [r for r in maps.get(str(dest), {}).get("rooms", []) if draws(r, x, y)]
        out = {}
        if len({r["id"] for r in rooms}) < 2:
            return out
        for m, sx, sy in sorted(sources):
            for r in maps.get(str(m), {}).get("rooms", []):
                at = draws(r, sx, sy)
                if at is None or r["id"] in out:
                    continue
                pick = next((c for c in rooms if c["id"] == r["id"]), None) or next((c for c in rooms if door(r, at, c)), None)
                if pick is None and not self.g.is_world(m):
                    far = self._beside(r["name"])
                    if rooms[0]["name"] not in far:
                        pick = min((c for c in rooms if c["name"] in far), key=lambda c: far[c["name"]], default=None)
                if pick is not None and pick["id"] != rooms[0]["id"]:
                    out[r["id"]] = pick
        return out

    def _walls(self, name):
        """{(x, y)}: the cells of a PR room nobody walks on (every collision layer closed)."""
        path = os.path.join(self.room_dir(name), "collision.json")
        if not os.path.exists(path):
            return frozenset()
        with open(path, encoding="utf-8") as f:
            layers = [lay for lay in json.load(f)["layers"] if lay.get("width")]
        w = layers[0]["width"] if layers else 1
        return frozenset((i % w, i // w) for i, v in enumerate(zip(*(lay["data"] for lay in layers))) if set(v) == {WALL})

    def landing(self, rows, dest, x, y, added, facing=None, size=None, closed=False):
        """[PR map id, arrival point, SNES map] of a warp to SNES map `dest`'s cell (x, y), on that very cell: a scene
        goes on from where the party stands, so the game's nearest arrival point won't do. rows: the map's PR rooms (the
        package's room rows), the first that draws the cell taken; None where none does. A point of the room on the
        cell that faces the way the party arrives is used as it is, else one is added: added {(PR map id, room): [(point
        id, x, y, SNES map, direction or None)]} is the port's list for all its warps. A cell the PR closed beside an
        open one is a doorstep it moved: the open one is taken (the player may go on from there), unless nobody walks there
        on the SNES either (closed: a scene puts the party there). size: a room's (width, height), where it isn't the game's."""
        for r in rows:
            at = row_cell(r, x, y)
            w, h = size or self.g.room_size(r["name"])
            if at and size:
                at = at[0] % w, at[1] % h         # (a map of its own is the SNES map whole, wrapped at its edges)
            if at is None or not (0 <= at[0] < w and 0 <= at[1] < h):
                continue
            pts, walls = self.points(r["name"]), () if size else self.walls(r["name"])
            if at in walls and not closed:
                spots = {(q[1], q[2]) for q in pts}
                near = [(abs(ax) + abs(ay), c not in spots, c) for ax in range(-DOORSTEP, DOORSTEP + 1)
                        for ay in range(-DOORSTEP, DOORSTEP + 1) if abs(ax) + abs(ay) <= DOORSTEP
                        for c in [(at[0] + ax, at[1] + ay)] if 0 <= c[0] < w and 0 <= c[1] < h and c not in walls]
                at = min(near)[2] if near else at
            way = None if facing is None else 1 << facing
            faces = {p.get("object_id", 0): p.get("direction") for fn, t, _x, _y, p in self.room_objects(r["name"])
                     if t == POINT_TYPE and fn == "entity_default.json"}
            mine = added.setdefault((r["id"], r["name"]), [])
            have = [q[0] for q in pts if (q[1], q[2]) == at and way in (None, faces.get(q[0]))] + \
                   [q[0] for q in mine if (q[1], q[2]) == at and way in (None, q[4])]
            if not have:
                have = [max([q[0] for q in pts] + [q[0] for q in mine] + [0]) + 1]
                mine.append((have[0], *at, dest, way))
            return [r["id"], have[0], dest]
        return None

    # --- owned maps ---

    @staticmethod
    def changed_maps(mod, van, cases, npc_scripts, events, body, case_key=None, npc_key=None):
        """SNES maps whose triggers or NPCs moved, or whose trigger case lists, NPC scripts or reachable events changed.
        cases / npc_scripts(rom): the case lists; case_key / npc_key: the part of an entry compared (all of it by
        default); events(rom, m): the event ids map m's triggers and NPCs reach; body(rom, e): an event's bytes."""
        ck = case_key or (lambda c: c)
        nk = npc_key or (lambda c: c)
        mt, vt = mod.map_triggers(), van.map_triggers()
        mn, vn = mod.npcs(), van.npcs()
        mc, vc = cases(mod), cases(van)
        ms, vs = npc_scripts(mod), npc_scripts(van)
        out = set()
        for m in set(mt) | set(mn):
            if mt.get(m) != vt.get(m) or mn.get(m) != vn.get(m):
                out.add(m)
                continue
            if any(k == "event" and a < len(mc) and (a >= len(vc) or ck(mc[a]) != ck(vc[a]))
                   for _x, _y, k, a, _b, _c in mt.get(m, [])):
                out.add(m)
                continue
            if any(s < len(ms) and (s >= len(vs) or nk(ms[s]) != nk(vs[s])) for _k, s, _x, _y in mn.get(m, [])):
                out.add(m)
                continue
            if any(e >= len(van.events) or body(mod, e) != body(van, e) for e in events(mod, m)):
                out.add(m)
        return out

    @staticmethod
    def same_triggers(mod, van, cases, npc_scripts, calls, body, case_key=None, npc_key=None):
        """{SNES map: [("tile" | "npc", x, y, list index)]}: the event triggers and NPCs the mod left exactly as the
        original has them: the same cell (an NPC: the same slot too), the same case list, and every event the list can
        run (calls(rom, e): with the events it calls) byte for byte the original's. changed_maps says which maps hold
        anything else; this says which of a changed map's triggers are still the original's."""
        ck = case_key or (lambda c: c)
        nk = npc_key or (lambda c: c)
        mt, vt = mod.map_triggers(), van.map_triggers()
        mn, vn = mod.npcs(), van.npcs()
        mc, vc = cases(mod), cases(van)
        ms, vs = npc_scripts(mod), npc_scripts(van)
        same_event = {}

        def events_same(case_list):
            for _c, e in case_list:
                if not e:
                    continue
                if e not in same_event:
                    same_event[e] = all(x < len(van.events) and body(mod, x) == body(van, x) for x in calls(mod, e))
                if not same_event[e]:
                    return False
            return True
        out = {}
        for m in set(mt) | set(mn):
            theirs = set(vt.get(m, []))
            for row in mt.get(m, []):
                x, y, k, a = row[:4]
                if k == "event" and row in theirs and a < len(mc) and a < len(vc) and ck(mc[a]) == ck(vc[a]) \
                        and events_same(mc[a][0]):
                    out.setdefault(m, []).append(("tile", x, y, a))
            theirs = set(vn.get(m, []))
            for row in mn.get(m, []):
                _slot, s, x, y = row
                if row in theirs and s < len(ms) and s < len(vs) and nk(ms[s]) == nk(vs[s]) and events_same(ms[s][0]):
                    out.setdefault(m, []).append(("npc", x, y, s))
        return out

    @staticmethod
    def map_events(rom, cases, npc_scripts):
        """{SNES map: {event ids its triggers and NPCs can run}}."""
        trig, npcs = cases(rom), npc_scripts(rom)
        out = {}
        for m, rows in rom.map_triggers().items():
            for x, y, kind, a, _b, _c in rows:
                if kind == "event" and a < len(trig):
                    out.setdefault(m, set()).update(e for _, e in trig[a][0] if e)
        for m, rows in rom.npcs().items():
            for _slot, sc, _x, _y in rows:
                if sc < len(npcs):
                    out.setdefault(m, set()).update(e for _, e in npcs[sc][0] if e)
        return out

    @staticmethod
    def untie_beside(maps, owned, entries, objects, walls=lambda room: ()):
        """Takes away the tie of each step trigger of the owned maps whose PR object stands only on the cells of other
        triggers tied to it: -> {SNES map: {(x, y)}}, for the port to answer by the step (unanswered, then answer).
        The remaster has one object for two SNES triggers side by side; it acts for the cell it stands on, so a step on
        the other started nothing. Not a trigger whose own cell nobody walks on in the room (walls(room name) -> its
        closed cells) or that starts no event: there the tie takes nothing away.
        objects(room name) -> the room's PR objects [(file, type, x, y, properties)]."""
        out = {}
        for m in sorted(owned):
            for r in (maps.get(str(m)) or {}).get("rooms", ()):
                stands, tied = {}, {}
                for _fn, _t, x, y, p in objects(r["name"]) if r["triggers"] else ():
                    if has_id(p):
                        stands.setdefault(p["entity_id"], set()).add((x, y))
                for t in r["triggers"]:
                    tied.setdefault(t[6], set()).add(row_cell(r, t[1], t[2]))
                drop = []
                for t in r["triggers"]:
                    own, at = row_cell(r, t[1], t[2]), stands.get(t[6])
                    if t[0] == "tile" and len(t) == 7 and at and own is not None and own not in at and at <= tied[t[6]] and \
                            own not in walls(r["name"]) and any(e for _c, e in entries[str(t[3])]["cases"]):
                        drop.append(t)
                if drop:
                    r["triggers"] = [t for t in r["triggers"] if t not in drop]
                    out.setdefault(m, set()).update((t[1], t[2]) for t in drop)
        return out

    @staticmethod
    def unanswered(maps, owned, entries, same, writes, met=lambda room, entity: {True}, known=()):
        """{SNES map: {room index: [(kind, x, y, entry, slot)]}}: the triggers ("tile", slot -1) and NPCs ("npc") of the
        owned maps that no PR object stands for in that room of the map, and that the port has to answer itself: the
        mod's own, or the original game's with an event that writes a flag one of the mod's own case lists goes by.
        So is a tile of the original game's that goes by a flag only the port's events write, the remaster having none
        for it (known: the flags it has): it can't tell which case holds (the lifts of the Fire-Powered Ship, whose lever
        the port pulls: their doors led back to the deck the party came from).
        A trigger whose every PR object can be missing (met: FrontEnd.layouts) is answered too, whoever's it is: those
        objects wait for a story of the remaster's that a port doesn't tell. So is an NPC whose own event switches them off
        and whose actor (the room's "entities") can never be there: the remaster brings that one in by a scene the port
        plays itself (three of the monsters on Xezat's Fleet).
        same: {map: {(kind, x, y, entry)}}, the triggers the mod left exactly as the original game has them (the
        remaster plays its own version of those, as in a map the mod didn't change); writes(entry) -> {bit}.
        The port audit's `native/unfired` is the same rule read from the finished package (audit/native.py)."""
        def rows_of(d):
            return [("tile", t[0], t[1], t[2], -1) for t in d.get("tiles", [])] + \
                   [("npc", n[1], n[2], n[3], n[0]) for n in d.get("npcs", [])]
        reads = set()
        for m in owned:
            for kind, x, y, entry, _slot in rows_of(maps.get(str(m)) or {}):
                if (kind, x, y, entry) in same.get(m, ()):
                    continue
                for conds, _ev in (entries.get(str(entry)) or {}).get("cases", []):
                    reads.update(c[0] for c in conds or [] if isinstance(c, list) and len(c) == 2 and isinstance(c[0], int))

        ours = FrontEnd.port_flags(maps, owned, entries, same, writes, known)
        out = {}
        for m in sorted(owned):
            d = maps.get(str(m)) or {}
            switches = {n[0]: n[4] for n in d.get("npcs", []) if len(n) > 4}
            for k, r in enumerate(d.get("rooms", [])):
                tied = {}           # row -> whether one of its objects is always there
                for t in r.get("triggers", []):
                    tied[tuple(t[:4])] = tied.get(tuple(t[:4]), False) or False not in met(r["name"], t[6])
                for row in rows_of(d):
                    kind, x, y, entry, slot = row
                    if tied.get(row[:4]) or not any(ev for _c, ev in (entries.get(str(entry)) or {}).get("cases", [])):
                        continue
                    actor = r.get("entities", {}).get(f"{slot:02X}", 0) if kind == "npc" else 0
                    waits = actor > 0 and switches.get(slot) in writes(entry) and True not in met(r["name"], actor)
                    if row[:4] not in tied and row[:4] in same.get(m, ()) and not waits and not (writes(entry) & reads) \
                            and not (kind == "tile" and FrontEnd.goes_by(entries, entry) & ours):
                        continue
                    out.setdefault(m, {}).setdefault(k, []).append(row)
        return out

    @staticmethod
    def goes_by(entries, entry):
        """{bit}: the flags an entry's case list goes by."""
        return {c[0] for conds, _ev in (entries.get(str(entry)) or {}).get("cases", []) for c in conds or []
                if isinstance(c, list) and len(c) == 2 and isinstance(c[0], int)}

    @staticmethod
    def port_flags(maps, owned, entries, same, writes, known=()):
        """{bit}: the flags the events of the owned maps' triggers write that the port runs in the remaster's place: those
        a PR object is tied to or a step cell stands for, the mod's own, and the original game's tiles that go by one of
        these (unanswered takes them for the port's, so what they write is the port's as well). Without the `known`: the
        remaster has a flag of its own for those."""
        rows, ours, known = {}, set(), set(known)
        for m in owned:
            d = maps.get(str(m)) or {}
            tied = {tuple(t[:4]) for r in d.get("rooms", []) for t in r.get("triggers", [])} | \
                   {("tile", *s[:3]) for r in d.get("rooms", []) for s in r.get("steps", [])}
            for row in [("tile", t[0], t[1], t[2]) for t in d.get("tiles", [])] + [("npc", n[1], n[2], n[3]) for n in d.get("npcs", [])]:
                if row in tied or row not in same.get(m, ()):
                    ours |= writes(row[3]) - known
                elif row[0] == "tile":
                    rows[(m, *row)] = row[3]
        while more := {k for k, entry in rows.items() if FrontEnd.goes_by(entries, entry) & ours}:
            for k in more:
                ours |= writes(rows.pop(k)) - known
        return ours

    @staticmethod
    def answer(maps, left, size, objects, add_npc, no_object=lambda m, slot: False, met=lambda room, entity: {True}):
        """The triggers and NPCs no PR object stands for (`left`: unanswered's), answered by the port itself, room by
        room; -> a tally (Counter). An object that can never be on the field (met) stands for nothing.
          - a step trigger: the room's "steps" row [x, y, entry]: the kit's router starts it when the party steps on
            the cell (PrKit SnesEventRouter), but for an object tied to it that is on the field then. A door of the
            remaster's on the cell is tied to it as a PASS trigger (entity 0, a door without an id: the router goes by
            the cell the party stands on).
          - an NPC a scene actor match already gave a PR object (the room's "entities"): that object, GATED.
          - an NPC with a scripted object of the remaster's on its cell or beside it (stand_ins): that object, STAND_IN
            (its own script, which a port may have edited to give the mod's reward, never runs). Not one that is already
            another NPC's, or stands on another's cell: with both there, only one of the two could ever be talked to.
          - any other NPC: an NPC object of the port's own, add_npc(m, slot, entry, x, y, room, (PR x, PR y),
            look) -> whether it made one. look: the asset of the remaster's object tied to the NPC, which can be missing,
            or None. (The router hides the port's while that one is there.)
        size(m, room) -> the room's (width, height) in cells; a cell no room of the map draws stays unanswered (an
        object put there would count as one the player can reach). objects(room name) -> the room's
        PR objects [(file, type, x, y, properties)]. no_object(m, slot): an NPC the port gives no object where the
        remaster has none (a game's party members)."""
        tally = Counter()
        for m, by_room in left.items():
            d = maps[str(m)]
            sizes = [size(m, r) for r in d["rooms"]]

            def held(k, x, y):
                at = row_cell(d["rooms"][k], x, y)
                return at if at is not None and 0 <= at[0] < sizes[k][0] and 0 <= at[1] < sizes[k][1] else None

            def taken(r, at, entry, o):
                """Whether PR object o is, or stands where, an NPC with another entry on another cell than PR cell at."""
                eid = o[4].get("entity_id")
                mine = {(t[1], t[2], t[3]) for t in r["triggers"] if t[0] == "npc" and t[6] == eid}
                mine |= {(n[1], n[2], n[3]) for n in d["npcs"] if row_cell(r, n[1], n[2]) == (o[2], o[3])}
                return any(e != entry and row_cell(r, x, y, anyway=True) != at for x, y, e in mine)
            for k, rows in sorted(by_room.items()):
                r, objs = d["rooms"][k], None
                for kind, x, y, entry, slot in rows:
                    actor = r["entities"].get(f"{slot:02X}", 0) if kind == "npc" else 0
                    tied = {t[6] for t in r["triggers"] if tuple(t[:4]) == (kind, x, y, entry)}
                    if kind == "npc" and not tied and no_object(m, slot):
                        tally["unanswered"] += 1
                        continue
                    there = met(r["name"], actor) if actor > 0 else {False}
                    if True in there and actor not in tied:
                        # (wherever the remaster stands it: the object is in the room)
                        r["triggers"].append(["npc", x, y, entry, -1, -1, actor, GATED])
                        tally["actor_talks"] += 1
                    if False not in there:
                        continue
                    at = held(k, x, y)
                    if at is None:
                        tally["unanswered"] += not any(held(j, x, y) for j in range(len(sizes)))
                        continue
                    if objs is None:
                        objs = [o for o in objects(r["name"]) if True in met(r["name"], o[4].get("entity_id"))]
                    if kind == "tile":
                        r.setdefault("steps", []).append([x, y, entry])
                        tally["step_cells"] += 1
                        for eid in sorted({p["entity_id"] for _fn, t, ox, oy, p in objs
                                           if t == DOOR_TYPE and (ox, oy) == at and "entity_id" in p}):
                            r["triggers"].append(["tile", x, y, entry, -1, -1, eid, PASS])
                            tally["door_triggers"] += 1
                    elif eids := stand_ins([o for o in objs if not taken(r, at, entry, o)], *at):
                        for eid in eids:
                            r["triggers"].append(["npc", x, y, entry, -1, -1, eid, STAND_IN])
                        tally["stand_ins"] += 1
                    else:
                        look = next((p.get("asset_id") for *_o, p in objects(r["name"]) if p.get("entity_id") in tied), None)
                        if not add_npc(m, slot, entry, x, y, r, at, look):
                            tally["unanswered"] += 1
                        elif actor < 0 or True in there:
                            r["entities"][f"{slot:02X}"] = actor    # (scenes move the party's character, or the remaster's)
                for row in same_script(objs or (), r["triggers"]):
                    r["triggers"].append(row)
                    tally["stand_ins"] += 1
        return tally

    def owned(self, own, maps, rom, vanilla):
        """The owned SNES maps: "all", "changed" (against vanilla's bytes) or a list."""
        if own == "all":
            return set(int(k) for k in maps)
        if own == "changed":
            return self.g.owned_maps(rom, self.g.Rom(vanilla)) if vanilla is not None else set()
        return set(own)

    # --- package ---

    def entries(self, triggers, npcs, cond=lambda c: [c[0], int(c[1])]):
        """The package's entries: [(cases, ...)] trigger case lists and [(cases, ..., npc list)] NPC scripts."""
        g = self.g
        out = {}
        for k, t in enumerate(triggers):
            out[str(g.TRIGGER_BASE + k)] = {"cases": _cases(t[0], cond)}
        for k, t in enumerate(npcs):
            out[str(g.NPC_BASE + k)] = {"cases": _cases(t[0], cond), "npc_list": t[-1]}
        return out

    def asks(self, code, events, dl, ask):
        """{line id} of the yes/no lines: ask(code, pos, op, size) -> a line id or None."""
        out = set()
        for pos, op, n in self.each_command(code, events, dl):
            d = ask(code, pos, op, n)
            if d is not None:
                out.add(d)
        return out

    @staticmethod
    def ask_row(row):
        """A yes/no line: the PR's two-answer window (Select with no keys)."""
        row["choices"] = 2
        row["choice_keys"] = []
        return row

    def maps(self, rom, npc=None, room=None, al=None, cut=None, empty=()):
        """{SNES map: its tiles, NPCs and PR rooms (entities and trigger objects)}. npc(m, slot, script, x, y, PR object,
        entities, triggers) -> True when the game placed that NPC itself; room(m, objs, dx, dy, entities): more
        entities for a room after its NPCs; al: the alignment to use (alignment()); cut(m, room name, objs, triggers,
        cell) -> the entity ids of the room's objects whose own script must not start while the room stands for m (the
        room row's "cut": SnesEventRouter). empty: maps to list although they have no trigger and no NPC (a way leads
        there: a warp needs the room to arrive in, and the router an answer other than their twin).
        A room the alignment names more than once for one map holds parts of it the remaster moved apart (FF V's Big
        Bridge): one row with its first part's dx and dy, and all of them in "parts" ([[dx, dy, x0, y0, x1, y1]]: the
        SNES cells each takes; the first that holds a cell wins)."""
        g = self.g
        al = g.alignment() if al is None else al
        out = {}
        mt, mn = rom.map_triggers(), rom.npcs()
        switch, empty_npcs = getattr(rom, "npc_switch", lambda sc: sc), getattr(rom, "empty_npcs", dict)()
        for m in sorted(set(mt) | set(mn) | set(empty) & set(al)):
            tiles = [[x, y, g.TRIGGER_BASE + a] for x, y, kind, a, _b, _c in mt.get(m, []) if kind == "event"]
            npcs = [[slot, x, y, g.NPC_BASE + sc, g.NPC_BIT + switch(sc)] for slot, sc, x, y in mn.get(m, [])]
            rooms, places = [], {}
            for pid, rname, dx, dy, aligned in al.get(m, []):
                places.setdefault(pid, []).append((rname, dx, dy, aligned))
            for pid, parts in places.items():
                rname, dx, dy, aligned = parts[0]
                parts = [[q[1], q[2], *(self.part_area(m, *q[:3]) or WHOLE_MAP)] for q in parts]
                cell = part_cell(parts)
                objs = self.room_objects(rname)
                ents = {f"{g.PARTY:02X}": PARTY_ENTITY}
                trig = []
                for slot, sc, x, y in mn.get(m, []):
                    # (an empty record is nobody: the nearest figure would act for it wherever an event moves it)
                    if cell(x, y) is None or slot in empty_npcs.get(m, ()):
                        continue
                    p = match_object(objs, "npc", *cell(x, y))
                    if npc is not None and npc(m, slot, sc, x, y, p, ents, trig):
                        continue
                    if p:
                        ents[f"{slot:02X}"] = p["entity_id"]
                        trig.append(["npc", x, y, g.NPC_BASE + sc, -1, -1, p["entity_id"]])
                    # (no NPC of the remaster's stands for it: a scripted object on its cell, a sealed weapon or a
                    # piano, keeps the remaster's own script. Tying the trigger alone to it was tried 2026-12-24 and
                    # taken out: the mod's event hides its NPC when it has given its reward, the object has no such
                    # switch, and the router would run the event again on the next talk. The audit lists these with
                    # the object (native/unfired `objects`) and the walker plays the object against the SNES.)
                if room is not None:
                    room(m, objs, dx, dy, ents)
                for x, y, a in [(t[0], t[1], t[2]) for t in tiles]:
                    p = match_object(objs, "tile", *cell(x, y)) if cell(x, y) else None
                    if p:
                        trig.append(["tile", x, y, a, -1, -1, p["entity_id"]])
                trig += story_copies(objs, trig, cell)
                row = {"id": pid, "name": rname, "dx": dx, "dy": dy, "copy": not aligned, "entities": ents,
                       "triggers": trig}
                if len(parts) > 1:
                    row["parts"] = parts
                gone = cut(m, rname, objs, trig, cell) if cut is not None else None
                if gone:
                    row["cut"] = gone
                rooms.append(row)
            out[str(m)] = {"entrance": -1, "tiles": tiles, "npcs": npcs, "rooms": rooms,
                           "pr": {"name": rooms[0]["name"], "id": rooms[0]["id"]} if rooms else None,
                           "entities": rooms[0]["entities"] if rooms else {}}
        return out

    def in_room(self, rname, dx, dy, x, y):
        """Whether SNES cell (x, y) falls inside a PR room at that offset."""
        w, h = self.g.room_size(rname)
        return 0 <= x + dx < w and 0 <= y + dy < h

    def reached(self, rom):
        """{SNES map: {(x, y)}}: the cells that show where in a map the game has anything: its event triggers, exits
        and NPCs, and where the exits and events of the whole game land on it."""
        out = {}
        for m, rows in rom.map_triggers().items():
            for x, y, kind, a, b, c in rows:
                out.setdefault(m, set()).add((x, y))
                if kind == "exit":
                    out.setdefault(a, set()).add((b, c))
        for m, rows in rom.npcs().items():
            out.setdefault(m, set()).update((x, y) for _slot, _sc, x, y in rows if (x, y) != (0, 0))
        for _e, m, x, y in self.g.warp_commands(rom):
            out.setdefault(m, set()).add((x, y))
        return out

    def rooms_in_use(self, rom, al=None, keep=()):
        """The alignment without the rooms a map only shares its layout with. The SNES keeps several places in one
        layout, each map using a part of it, so a map's twins and the tile alignment name rooms the party never sees on
        that map: a room goes from a map that has nothing in it (reached) while another map has. Left in, such a map
        made the port own the room, and the remaster's own script there answered for a place the mod has elsewhere.
        keep: maps whose rooms all stay (a port's own choice of room)."""
        g = self.g
        al = g.alignment() if al is None else al
        cells, use = self.reached(rom), {}
        for m, rows in al.items():
            for r in rows:
                if not g.is_world(m):
                    area = self.part_area(m, r[1], r[2], r[3]) or WHOLE_MAP
                    use[m, r[0], r[2], r[3]] = any(in_area(area, x, y) and self.in_room(r[1], r[2], r[3], x, y)
                                                   for x, y in cells.get(m, ()))
        live = {k[1] for k, v in use.items() if v}
        return {m: [r for r in rows if g.is_world(m) or m in keep or use[m, r[0], r[2], r[3]] or r[0] not in live]
                for m, rows in al.items()}

    def part_area(self, m, rname, dx, dy):
        """The SNES cells one of a map's PR rooms takes (the game's part_area), or None: all of them."""
        area = getattr(self.g, "part_area", None)
        return area(m, rname, dx, dy) if area else None

    def exits(self, rom, maps, cases=None):
        """The package's ways out of its maps, for the router's choice among the SNES maps a PR room stands for: "exits"
        {SNES map: [[x, y, the map the exit there leads to]]}, and with cases (fn(rom) -> the triggers' case lists)
        [x, y, -1, entry] for a step trigger whose events can warp, and "lands" {event: [the maps its warps lead to]}."""
        out, lands, lists = {}, {}, cases(rom) if cases else []
        for m, rows in rom.map_triggers().items():
            if str(m) not in maps:
                continue
            mine = []
            for x, y, kind, a, _b, _c in rows:
                if kind == "exit":
                    mine.append([x, y, a])
                elif a < len(lists):
                    evs = {e for _conds, e in lists[a][0] if e}
                    for e in evs - set(lands):
                        lands[e] = list(dict.fromkeys(at[0] for at in self.landings(rom, e)))
                    if any(lands[e] for e in evs):
                        mine.append([x, y, -1, self.g.TRIGGER_BASE + a])
            if mine:
                out[str(m)] = mine
        return {"exits": out, "lands": {str(e): to for e, to in sorted(lands.items()) if to}} if cases else {"exits": out}

    def world_arrivals(self, maps, added):
        """{SNES world map: [[x, y, PR map id, point]]}: the arrival points of the PR's own world map (its first room; the
        others are scenes' pictures of it), at the SNES cells they stand on, for the host's Teleport
        (Events/WorldReturn.cs). maps: the package's; added: its added_points."""
        out = {}
        for m, room in maps.items():
            r = next(iter(room.get("rooms", [])), {}) if self.g.is_world(int(m)) else {}
            if r.get("id") is None or not r.get("name"):
                continue
            own = [(p["point"], p["x"], p["y"]) for p in added.get(str(r["id"]), []) if p["snes_map"] == int(m)]
            rows = {(x - r["dx"], y - r["dy"], r["id"], pid) for pid, x, y in [*self.points(r["name"]), *own] if pid}
            if rows:
                out[m] = [list(row) for row in sorted(rows)]
        return out

    @staticmethod
    def packs(groups, parties, rare_odds=0, party_of=lambda f: f + 1):
        """{battle: {formation, party}}: groups {battle: SNES formation}, PR party = party_of(formation) where it exists.
        A group can be (formation, second formation): where the second is another, the row has it as "rare", fought
        rare_odds times in 256."""
        out = {}
        for b, group in groups.items():
            f, second = group if isinstance(group, tuple) else (group, group)
            if parties is not None and party_of(f) not in parties:
                continue
            out[str(b)] = row = {"formation": f, "party": party_of(f)}
            if second != f and (parties is None or party_of(second) in parties):
                row["rare"] = {"formation": second, "party": party_of(second), "odds": rare_odds}
        return out

    def document(self, name, code, events, entries, dialog, items, packs, maps, owned, ops, warps, ways,
                 songs=None, sounds=None, **extra):
        """The package dict, in the order the VM's tools write it. ways: exits()."""
        out = {
            "version": self.g.VERSION, "name": name, "game": self.g.GAME,
            "code_base": 0, "code": base64.b64encode(code).decode("ascii"),
            "events": events,
            "entries": entries,
            "dialog": dialog,
            "items": {str(k): v for k, v in (items or {}).items()},
            "packs": packs, "songs": {str(k): v for k, v in (songs or {}).items()},
            "sounds": {str(k): v for k, v in (sounds or {}).items()},
            "characters": {},
            "maps": maps,
            "owned": sorted(owned),
            "pr_ops": ops, "pr_ops_room": {},
            "warps": warps,
            "parents": {"warps": [], "maps": {}},
            **ways,
        }
        out.update(extra)
        return out

    # --- the CLI ---

    def main(self, argv=None):
        """dialect / package / coverage (the game module's docstring says how)."""
        g = self.g
        ap = argparse.ArgumentParser(description=g.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        sub = ap.add_subparsers(dest="cmd", required=True)
        p = sub.add_parser("dialect")
        p.add_argument("--out", default=os.path.join(g.DATA, f"snes_event_dialect_{g.GAME}.json"))
        for cmd in ("package", "coverage"):
            p = sub.add_parser(cmd)
            p.add_argument("rom", nargs="?")
            if self.patch_args:
                p.add_argument("--base")
                p.add_argument("--define", action="append", default=[])
            if cmd == "package":
                p.add_argument("--own", default=self.own_default)
                p.add_argument("--name", default=f"{g.GAME}_vanilla")
                p.add_argument("--out", default=os.path.join(g.OUT, f"{g.GAME}_vanilla.json"))
        a = ap.parse_args(argv)
        if a.cmd == "dialect":
            d = g.dialect()
            bad = g.check_dialect(d)
            if bad:
                raise SystemExit(f"dialect disagrees with {self.dialect_source}: " + "; ".join(bad))
            write_json(a.out, d)
            print(a.out)
            return
        data, van = g._load(a.rom, a.base, a.define) if self.patch_args else g._load(a.rom)
        if a.cmd == "package":
            own = a.own if a.own in ("all", "changed") else [int(x, 0) for x in a.own.split(",") if x]
            more = getattr(g, "cli_package_args", None)
            pkg = g.package(data, a.name, vanilla=van, own=own, **(more(data) if more else {}))
            write_json(a.out, pkg)
            said = getattr(g, "package_summary", None)
            print(a.out, *(said(pkg) if said else ()))
            return
        got = g.coverage(data, van)
        c, unknown = got[0], got[1]
        r = g.Rom(data, van)
        moved = getattr(g, "moved_text", None)
        print("moved tables:", moved(r.moved) if moved else r.moved)
        print("commands:", r.notes)
        total = sum(c.values()) + sum(unknown.values())
        if len(got) > 2:
            print(f"{got[2]} event bodies, {total} commands")
        for k, v in c.most_common():
            print(f"{v:6d} {k}")
        print("unknown:", {f"{k:02X}": v for k, v in unknown.items()}, *(() if len(got) > 2 else (f"of {total}",)))
