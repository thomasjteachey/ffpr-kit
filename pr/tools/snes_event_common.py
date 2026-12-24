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


def pr_op(mnemonic, i=(), s=(), comment=""):
    iv = list(i) + [0] * (8 - len(i))
    sv = list(s) + [""] * (8 - len(s))
    return {"label": "", "mnemonic": mnemonic, "operands": {"iValues": iv, "rValues": [0.0] * 8, "sValues": sv},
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
DOOR_TYPE = 3                     # ... a door (GotoMap)
# A trigger row's eighth column (PrKit SnesEventPackage.TriggerRole): what the PR object is to the SNES trigger it is
# tied to. None: the object is the trigger. PASS: a door on a step trigger's cell, which gives way to the trigger's
# event and opens when the case list runs none. GATED: a scene actor's stand-in for an SNES NPC, which takes the talk
# only while that NPC's own switch is set (the remaster's own action otherwise). STAND_IN: a scripted object in an SNES
# NPC's place: the mod's event while the NPC's switch is set, nothing once it is off.
PASS, GATED, STAND_IN = 1, 2, 3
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
    cuts a scene keeps the vanilla event's place with bit writes only (Career Day's Tycoon return): that event plays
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


def match_object(objs, kind, x, y):
    """The PR object that stands for an SNES NPC or tile trigger at PR cell (x, y): the nearest of its kind."""
    want = (lambda t, p: t == NPC_TYPE) if kind == "npc" else (lambda t, p: t in STEP_TYPES or (p.get("script_id") or 0) > 0 and t not in (NPC_TYPE, DOOR_TYPE))
    best = None
    for fn, t, ox, oy, p in objs:
        if not want(t, p) or "entity_id" not in p:
            continue
        dist = abs(ox - x) + abs(oy - y)
        lim = 2 if kind == "npc" else 1
        if dist <= lim and (best is None or (dist, fn != "entity_default.json") < best[0]):
            best = ((dist, fn != "entity_default.json"), p)
    return best[1] if best else None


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


class FrontEnd:
    """A game's event front end. The game's module is the spec, read when a method runs:
      GAME, GAME_DIR, DATA, OUT, VERSION        its name ("ff4"), extracted PR data, data/ and build/event_vm/
      TRIGGER_BASE, NPC_BASE, NPC_BIT, PARTY    entry keys, the NPC bit base, the party's object slot
      Rom(data, vanilla)                        its ROM reader: map_triggers(), npcs(), events, dl, moved, notes
      size_at(code, pos, dl), branch_reach      command sizes; where a branching command can land (optional)
      alignment()                               {SNES map: [(PR id, room, dx, dy, aligned)]}
      is_actor(op)                              a one-command actor action (coverage counts them as "actor")
      dialect(), check_dialect(d), _load(...)   the dialect, its check, ROM bytes for the CLI
    The package's game parts (entries, dialogue, warps and PR ops) are passed to the methods that use them."""

    def __init__(self, spec, patch_args=False, own_default="changed", dialect_source="the dialect's source"):
        self.g = spec
        self.patch_args = patch_args          # the CLI takes --base and --define (a patch on a base ROM)
        self.own_default = own_default
        self.dialect_source = dialect_source
        self.room_objects = lru_cache(maxsize=None)(self._room_objects)
        self.points = lru_cache(maxsize=None)(self._points)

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

    def room_dir(self, name):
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

    def _points(self, name):
        """[(point id, x, y)] of a PR room's arrival points (PointIn objects)."""
        return [(p.get("object_id", 0), x, y) for fn, t, x, y, p in self.room_objects(name)
                if t == 0 and fn == "entity_default.json"]

    def warp(self, dest, x, y):
        """[PR map id, arrival point, SNES map] for an SNES map and cell: the arrival point nearest the cell in the
        map's first PR room that has one, or None."""
        for pid, rname, dx, dy, _aligned in self.g.alignment().get(dest, []):
            pts = self.points(rname)
            if not pts:
                continue
            px, py = x + dx, y + dy
            best = min(pts, key=lambda q: (abs(q[1] - px) + abs(q[2] - py), q[0]))
            return [pid, best[0], dest]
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
    def unanswered(maps, owned, entries, same, writes):
        """{SNES map: {room index: [(kind, x, y, entry, slot)]}}: the triggers ("tile", slot -1) and NPCs ("npc") of the
        owned maps that no PR object stands for in that room of the map, and that the port has to answer itself: the
        mod's own, or the original game's with an event that writes a flag one of the mod's own case lists goes by.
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
        out = {}
        for m in sorted(owned):
            d = maps.get(str(m)) or {}
            for k, r in enumerate(d.get("rooms", [])):
                tied = {(t[0], t[1], t[2], t[3]) for t in r.get("triggers", [])}
                for row in rows_of(d):
                    kind, x, y, entry, _slot = row
                    if row[:4] in tied or not any(ev for _c, ev in (entries.get(str(entry)) or {}).get("cases", [])):
                        continue
                    if row[:4] in same.get(m, ()) and not (writes(entry) & reads):
                        continue
                    out.setdefault(m, {}).setdefault(k, []).append(row)
        return out

    @staticmethod
    def answer(maps, left, holds, objects, add_npc, no_object=lambda m, slot: False):
        """The triggers and NPCs no PR object stands for (`left`: unanswered's), answered by the port itself, room by
        room; -> a tally (Counter).
          - a step trigger: the room's "steps" row [x, y, entry]: the kit's router starts it when the party steps on
            the cell (PrKit SnesEventRouter). A door of the remaster's on the cell is tied to it as a PASS trigger.
          - an NPC a scene actor match already gave a PR object (the room's "entities"): that object, GATED.
          - an NPC with a scripted object of the remaster's on its cell or beside it (stand_ins): that object, STAND_IN
            (its own script, which a port may have edited to give the mod's reward, never runs).
          - any other NPC: an NPC object of the port's own, add_npc(m, slot, entry, x, y, room) -> whether it made one.
        holds(m, room) -> fn(x, y): whether the room draws that SNES cell; a cell no room of the map draws stays
        unanswered (an object put there would count as one the player can reach). objects(room name) -> the room's
        PR objects [(file, type, x, y, properties)]. no_object(m, slot): an NPC the port gives no object (a game's
        party members)."""
        tally = Counter()
        for m, by_room in left.items():
            d = maps[str(m)]
            inside = {k: holds(m, r) for k, r in enumerate(d["rooms"])}
            for k, rows in sorted(by_room.items()):
                r, objs = d["rooms"][k], None
                for kind, x, y, entry, slot in rows:
                    actor = r["entities"].get(f"{slot:02X}", 0) if kind == "npc" else 0
                    if kind == "npc" and no_object(m, slot):
                        tally["unanswered"] += 1
                        continue
                    if actor > 0:       # (wherever the remaster stands it: the object is in the room)
                        r["triggers"].append(["npc", x, y, entry, -1, -1, actor, GATED])
                        tally["actor_talks"] += 1
                        continue
                    if not inside[k](x, y):
                        tally["unanswered"] += not any(f(x, y) for f in inside.values())
                        continue
                    objs = objects(r["name"]) if objs is None else objs
                    px, py = x + r["dx"], y + r["dy"]
                    if kind == "tile":
                        r.setdefault("steps", []).append([x, y, entry])
                        tally["step_cells"] += 1
                        for eid in sorted({p["entity_id"] for _fn, t, ox, oy, p in objs
                                           if t == DOOR_TYPE and (ox, oy) == (px, py) and "entity_id" in p}):
                            r["triggers"].append(["tile", x, y, entry, -1, -1, eid, PASS])
                            tally["door_triggers"] += 1
                    elif stand_ins(objs, px, py):
                        for eid in stand_ins(objs, px, py):
                            r["triggers"].append(["npc", x, y, entry, -1, -1, eid, STAND_IN])
                        tally["stand_ins"] += 1
                    elif not add_npc(m, slot, entry, x, y, r):
                        tally["unanswered"] += 1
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

    def maps(self, rom, npc=None, room=None):
        """{SNES map: its tiles, NPCs and PR rooms (entities and trigger objects)}. npc(m, slot, script, x, y, PR object,
        entities, triggers) -> True when the game placed that NPC itself; room(m, objs, dx, dy, entities): more
        entities for a room after its NPCs."""
        g = self.g
        al = g.alignment()
        out = {}
        mt, mn = rom.map_triggers(), rom.npcs()
        for m in sorted(set(mt) | set(mn)):
            tiles = [[x, y, g.TRIGGER_BASE + a] for x, y, kind, a, _b, _c in mt.get(m, []) if kind == "event"]
            npcs = [[slot, x, y, g.NPC_BASE + sc, g.NPC_BIT + sc] for slot, sc, x, y in mn.get(m, [])]
            rooms = []
            for pid, rname, dx, dy, aligned in al.get(m, []):
                objs = self.room_objects(rname)
                ents = {f"{g.PARTY:02X}": PARTY_ENTITY}
                trig = []
                for slot, sc, x, y in mn.get(m, []):
                    p = match_object(objs, "npc", x + dx, y + dy)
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
                    p = match_object(objs, "tile", x + dx, y + dy)
                    if p:
                        trig.append(["tile", x, y, a, -1, -1, p["entity_id"]])
                rooms.append({"id": pid, "name": rname, "dx": dx, "dy": dy, "copy": not aligned, "entities": ents,
                              "triggers": trig})
            out[str(m)] = {"entrance": -1, "tiles": tiles, "npcs": npcs, "rooms": rooms,
                           "pr": {"name": rooms[0]["name"], "id": rooms[0]["id"]} if rooms else None,
                           "entities": rooms[0]["entities"] if rooms else {}}
        return out

    @staticmethod
    def exits(rom, maps):
        """{SNES map: [the other maps its exits lead to]}."""
        out = {}
        for m, rows in rom.map_triggers().items():
            to = sorted({a for _x, _y, kind, a, _b, _c in rows if kind == "exit" and a != m})
            if to and str(m) in maps:
                out[str(m)] = to
        return out

    @staticmethod
    def packs(groups, parties):
        """{battle: {formation, party}}: groups {battle: SNES formation}, PR party = formation + 1 where it exists."""
        return {str(b): {"formation": f, "party": f + 1} for b, f in groups.items() if parties is None or f + 1 in parties}

    def document(self, name, code, events, entries, dialog, items, packs, maps, owned, ops, warps, exits,
                 songs=None, sounds=None, **extra):
        """The package dict, in the order the VM's tools write it."""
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
            "exits": exits,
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
