"""A mod's maps on the Pixel Remaster: where it keeps its map tables, what it changed on vanilla's
maps, and its new and changed rooms as PR maps (kit step; docs/porter.md "Maps", MODDING.md "A
mod's new and changed maps").

    python tools/mod_maps.py MOD.sfc [--json report.json]        where the tables are + what changed
    python tools/mod_maps.py MOD.sfc --build OUT [--name Mod]    also build the maps into a Magicite folder

port.py runs the same step (`port(...)`) for a `--rom X --name Y` port, after the data porters.

1. `locate(mod, vanilla)`: where the mod keeps each map table, read from the field code that reads
   it, as tools/snes_tables.py does for the data tables. Vanilla's long reads into a table (say
   `LDA $C41A10,X`) are looked up at the same place in the mod. A per-map list is read in two
   steps: the routine's first two reads take map m's and map m+1's offsets, the rest read the
   records. The two steps are voted apart, since a mod may move only the records (one mod's NPCs
   still have their offsets at C4/1A10, with the records at 4D/7CC0). A table reached through a
   pointer plus a base (layouts, tile properties, tilesets, graphics) also gets its base from the
   immediates the code adds after the read (one mod's layouts: `ADC #$0000` / `ADC #$51`, so they
   start at 51/0000, not D9/D1B0). Map slots come from the offset lists (n + 1 offsets).
   The result is a `snes_maps.Tables` that every map reader takes (`t=`).
2. `diff(mod, t, vanilla)`: per vanilla map (0-415), what the mod changed. Each map is classed as
   `same`, `records` (only NPCs, event tiles, exits or chests changed: the event and chest steps'
   work), `cells` (some BG1/BG2 cells redrawn), or `room` (a different room on the slot: a new
   layout, look or size). New maps are the slots past vanilla's with properties.
3. `Builder`: new maps become new PR maps. A map is either a copy of the PR room(s) of a vanilla
   map with its layout (`snes_rooms.clone_map`, with changed cells redrawn) or a converted room
   (`snes_rooms.Model`). A changed vanilla room keeps its PR map, with the redrawn cells patched
   in place (`snes_rooms.patch_map`). A whole new room on a vanilla slot is converted and
   written over its PR map (keeping its arrival point ids). Doors become GotoMaps, arrival spots
   become PointIns, and chests on new maps become chest objects (treasure flags from
   `chest_flags`). NPCs and event tiles are listed with their PR spots in the report
   (`<out>/mod_maps.json`) for the event translator.

A mod's own maps tool can be this Builder with its own rooms and rules on top.
"""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import kitpath  # noqa: E402,F401
except ImportError:
    pass
import prdata as P  # noqa: E402
import snes_maps as SM  # noqa: E402

VANILLA_MAPS = 416
GOTO_GID, POINT_GID, CHEST_GID = 996, 997, 1023   # the PR's GotoMap / PointIn / chest objects
DIRECTION = {0: 1, 1: 2, 2: 4, 3: 8}   # SNES facing (up, right, down, left) -> PR direction bits
PARENT, WORLD_MAPS = 0x1FF, (0, 1, 2)
SHOW_NAME = 0x04                # an exit's flag (map word bit 11): the SNES shows the map name on arrival
FIRST_MAP_ID, FIRST_SCRIPT_ID = 644, 629      # PR map ids past the game's 1-643 (800-805: its system maps)
CHEST_FLAGS = (300, 369)        # treasure flags for new maps' chests (vanilla's chests use 0-272; the PR has 1024)
SURE_MATCH = 0.6                # a PR room drawing less than this share of the SNES layout may be another map's
VANILLA_OBJECT_IDS = 3000       # first Tiled object id for objects added to vanilla entity files

# --- 1. where the tables are ----------------------------------------------------------------------
# name, Tables attribute of the offsets (or the whole table), attribute of the records (a per-map
# list whose records may move apart from its offsets), attribute of the base a pointer is added to,
# the reader window (field offsets a reader may add)
GROUPS = (
    ("props", "props", None, None, 33),
    ("layouts", "layout_ptrs", None, "layout_base", 4),
    ("npcs", "npc_ptrs", "npc_data", None, 9),
    ("events", "event_ptrs", "event_data", None, 5),
    ("exits", "exit_ptrs", "exit_data", None, 6),
    ("long_exits", "long_exit_ptrs", "long_exit_data", None, 7),
    ("chest_ptrs", "chest_ptrs", None, None, 4),
    ("chest_data", "chest_data", None, None, 5),
    ("palettes", "palettes", None, None, 4),
    ("gfx", "gfx_ptrs", None, "gfx_base", 4),
    ("entrance", "entrance", None, None, 3),
    ("tile_props", "tile_props_ptrs", None, "tile_props_base", 4),
    ("tilesets", "tileset_ptrs", None, "tileset_base", 4),
    ("map_packs", "map_packs", None, None, 1),
)
LISTS = ("npc_ptrs", "event_ptrs", "exit_ptrs", "long_exit_ptrs")   # per-map offset lists (n maps + 1)


def _snes(off):
    """File offset -> the HiROM address vanilla's code uses for it (C0-FF)."""
    return 0xC00000 + off


def _sites(vanilla, lo, hi, code=None):
    """[(site, field offset)]: vanilla's long reads (any long-addressed opcode) of SNES lo..hi-1."""
    import snes_tables as T
    out = []
    for a, b in code or T.CODE:
        for i in range(a, min(b, len(vanilla) - 3)):
            if vanilla[i] in T.LONG_READS:
                addr = vanilla[i + 1] | vanilla[i + 2] << 8 | vanilla[i + 3] << 16
                if lo <= addr < hi:
                    out.append((i, addr - lo))
    return out


def _roles(sites, split):
    """{"ptrs": [...], "data": [...]}: in each routine (reads within 0x40 bytes of each other) the
    first two reads take the offsets, the rest the records (`split`: a per-map list)."""
    if not split:
        return {"ptrs": sites, "data": []}
    out = {"ptrs": [], "data": []}
    block = []
    for s in sites + [(1 << 30, 0)]:
        if block and s[0] - block[-1][0] > 0x40:
            head = block[:2] if sorted(f for _, f in block[:2]) == [0, 2] else []
            out["ptrs"] += head
            out["data"] += block[len(head):]
            block = []
        block.append(s)
    return out


def _vote(vanilla, mod, sites):
    """(state, delta, votes): the move the mod's operands at vanilla's read sites agree on."""
    votes = collections.Counter()
    for i, _ in sites:
        if i + 4 > len(mod) or mod[i] != vanilla[i]:
            votes["rewritten"] += 1
            continue
        a = vanilla[i + 1] | vanilla[i + 2] << 8 | vanilla[i + 3] << 16
        b = mod[i + 1] | mod[i + 2] << 8 | mod[i + 3] << 16
        votes[b - a] += 1
    moves = {k: n for k, n in votes.items() if k != "rewritten"}
    if not moves:
        return ("rewritten" if votes else "unreferenced"), 0, votes
    delta, n = max(moves.items(), key=lambda kv: (kv[1], kv[0] == 0))
    if len(moves) > 1 and 2 * n < sum(moves.values()):
        return "split", delta, votes
    return ("kept" if delta == 0 else "moved"), delta, votes


def _base_from_code(vanilla, mod, sites, base):
    """A pointer table's base as the code adds it after the read (`ADC #$lo16` / `ADC #$bank` or
    `LDA #$bank`, within 18 bytes of a read): (new base, how many immediates agreed)."""
    lo, bank = base & 0xFFFF, base >> 16
    new_lo, new_bank = collections.Counter(), collections.Counter()
    for i, _ in sites:
        w = vanilla[i + 4:i + 18]
        for k in range(len(w) - 2):
            if w[k] in (0x69, 0xA9) and w[k + 1] | w[k + 2] << 8 == lo and mod[i + 4 + k] == w[k]:
                new_lo[mod[i + 5 + k] | mod[i + 6 + k] << 8] += 1
                break
        for k in range(len(w) - 1):
            if w[k] in (0x69, 0xA9) and w[k + 1] == bank and (k + 2 >= len(w) or w[k + 2] not in (lo >> 8,)) \
                    and mod[i + 4 + k] == w[k]:
                new_bank[mod[i + 5 + k]] += 1
                break
    if not new_lo and not new_bank:
        return base, 0
    nl = new_lo.most_common(1)[0][0] if new_lo else lo
    nb = new_bank.most_common(1)[0][0] if new_bank else bank
    return nb << 16 | nl, sum(new_lo.values()) + sum(new_bank.values())


def _file(snes):
    return SM._file_offset(snes)


def vanilla_tables():
    """US v1.0's map tables with every address the locator checks."""
    return SM.US


def locate(mod, vanilla, vt=None, name="mod"):
    """(snes_maps.Tables, report): where `mod` keeps its map tables, from its field code
    (vanilla's readers at the same place; `vt`: vanilla's Tables, US by default; the Japanese ROM
    keeps the same addresses)."""
    import snes_disasm as D
    vt = vt or vanilla_tables()
    mrom = D.Rom(mod)
    found, report = {}, {}
    for gname, ptrs, data, base_attr, window in GROUPS:
        start = getattr(vt, ptrs)
        lo = _snes(start)
        sites = _sites(vanilla, lo, lo + max(window, 2))
        roles = _roles(sites, data is not None)
        row = {"at": hex(start), "readers": len(sites)}
        for role, attr in (("ptrs", ptrs), ("data", data)):
            if attr is None:
                continue
            rs = roles[role] if data is not None else sites
            state, delta, votes = _vote(vanilla, mod, rs)
            new = start
            if state in ("moved", "split") and delta:
                new_snes = lo + delta
                off = mrom.offset(new_snes)
                if off is not None:
                    new = off
                else:
                    state = "rewritten"
            found[attr] = new
            row[role] = {"state": state, "at": hex(new), "votes": {str(k if isinstance(k, str) else hex(k)): v
                                                                   for k, v in votes.items()}}
        if data is not None and not roles["data"]:     # no record reader told apart: they move together
            found[data] = found[ptrs] + (getattr(vt, data) - start)
        if base_attr:
            base = getattr(vt, base_attr)
            new_base, n = _base_from_code(vanilla, mod, sites, base)
            found[base_attr] = new_base
            row["base"] = {"state": "kept" if new_base == base else "moved", "at": f"{new_base:06X}", "agree": n}
        report[gname] = row
    # map slots: each per-map offset list starts with its own size when its records follow it (vanilla's
    # exit lists already hold 512: the smallest list is the map count)
    counts = []
    for attr in LISTS:
        at = found[attr]
        if found[attr.replace("_ptrs", "_data")] != at:     # records elsewhere: the first offset is theirs
            continue
        first = mod[at] | mod[at + 1] << 8
        if first % 2 == 0 and VANILLA_MAPS // 2 <= first // 2 - 1 <= 1024:
            counts.append(first // 2 - 1)
    maps = min(counts) if counts else vt.maps
    offsets = {}
    if found["chest_ptrs"] == vt.chest_ptrs:
        offsets = dict(vt.offsets)
    t = SM.Tables(name=name, maps=maps, offsets=offsets,
                  **{k: v for k, v in found.items() if k in _TABLE_ARGS})
    for k, v in found.items():
        if k not in _TABLE_ARGS:
            setattr(t, k, v)
    report["maps"] = maps
    return t, report


_TABLE_ARGS = ("props", "layout_ptrs", "layout_base", "exit_ptrs", "exit_data", "long_exit_ptrs", "long_exit_data",
               "npc_ptrs", "npc_data", "event_ptrs", "event_data", "chest_ptrs", "chest_data", "palettes", "gfx_ptrs")


def moved(t, vt=None):
    """{Tables attribute: (vanilla, mod)} for the addresses `t` differs from vanilla in."""
    vt = vt or vanilla_tables()
    keys = [a for g in GROUPS for a in g[1:4] if a]
    return {k: (getattr(vt, k), getattr(t, k)) for k in keys if getattr(vt, k) != getattr(t, k)}


# --- 2. what changed ------------------------------------------------------------------------------
def used_maps(rom, t):
    """Map slots with properties."""
    return [m for m in range(t.maps) if any(rom[t.props + 33 * m:t.props + 33 * m + 33])]


def tile_props(rom, m, t):
    return SM.tile_props(rom, m, t.props, t.tile_props_ptrs, t.tile_props_data)


def layouts(rom, m, t):
    """[BG1, BG2, BG3] rows (None where the map has none or it doesn't decode)."""
    out = []
    for k in (0, 1, 2):
        try:
            out.append(SM.layout(rom, m, k, t=t))
        except (IndexError, ValueError):
            out.append(None)
    return out


def _cells_changed(a, b):
    """Cells where two layouts differ ((x, y) of b's grid); all of b's when the sizes differ."""
    if b is None:
        return set()
    if a is None or len(a) != len(b) or len(a[0]) != len(b[0]):
        return {(x, y) for y in range(len(b)) for x in range(len(b[0]))}
    return {(x, y) for y in range(len(b)) for x in range(len(b[0])) if a[y][x] != b[y][x]}


LOOK_FIELDS = ("graphic_sets", "tilesets", "palette")


def _strip(rs):
    return [{k: v for k, v in r.items() if k not in ("index", "raw")} for r in rs]


def diff_map(mod, t, vanilla, m, vt=None):
    """What the mod changed on vanilla map m: {"kind": same / records / cells / room, ...}."""
    vt = vt or vanilla_tables()
    a, b = SM.map_data(vanilla, m, vt), SM.map_data(mod, m, t)
    pa, pb = a["properties"], b["properties"]
    out = {"map": m}
    fields = [k for k in pa if k != "raw" and pa[k] != pb[k]]
    if fields:
        out["properties"] = fields
    recs = {k: [len(a[k]), len(b[k])] for k in ("npcs", "events", "exits", "chests") if _strip(a[k]) != _strip(b[k])}
    if recs:
        out["records"] = recs
    la, lb = layouts(vanilla, m, vt), layouts(mod, m, t)
    cells = _cells_changed(la[0], lb[0]) if lb[0] else set()
    # BG2 counts at BG1's grid where both layers are that size
    if lb[0] and lb[1] and len(lb[1]) == len(lb[0]) and len(lb[1][0]) == len(lb[0][0]) and             (not la[1] or (len(la[1]), len(la[1][0])) == (len(lb[1]), len(lb[1][0]))):
        cells |= _cells_changed(la[1], lb[1])
    total = len(lb[0]) * len(lb[0][0]) if lb[0] else 0
    tpa, tpb = tile_props(vanilla, m, vt), tile_props(mod, m, t)
    look = [k for k in LOOK_FIELDS if pa[k] != pb[k]]
    if tpa != tpb:
        look.append("tile_props")
        # cells whose tile now walks differently: their collision is redrawn
        if lb[0]:
            cells |= {(x, y) for y, row in enumerate(lb[0]) for x, v in enumerate(row) if tpa[v] != tpb[v]}
    if look:
        out["look"] = look
    out["cells"] = len(cells)
    new_look = any(k in look for k in ("graphic_sets", "tilesets"))
    if not lb[0]:
        out["kind"] = "same" if not la[0] else "room"
    elif not la[0] or pa["bg1_size"] != pb["bg1_size"] or new_look or (total and len(cells) > 0.5 * total):
        # a new room on the slot (its own layout, size or graphics): every cell is redrawn
        out["kind"] = "room"
        cells = {(x, y) for y in range(len(lb[0])) for x in range(len(lb[0][0]))}
    elif cells:
        out["kind"] = "cells"
    elif recs or fields:
        # a recolour (palette) redraws no cell: the room's colours are room_colors' work
        out["kind"] = "records"
    else:
        out["kind"] = "same"
    out["_cells"] = cells
    return out


def diff(mod, t, vanilla, vt=None, maps=None):
    """{m: diff_map(...)} for vanilla maps 0-415 (or `maps`)."""
    return {m: diff_map(mod, t, vanilla, m, vt) for m in (maps if maps is not None else range(VANILLA_MAPS))}


def new_maps(mod, t):
    """The mod's maps past vanilla's slots (not 0x1FF, which an exit can't enter: it means the parent map)."""
    return [m for m in used_maps(mod, t) if VANILLA_MAPS <= m != PARENT]


def summary(rep, d, new):
    """Log lines: the tables that moved, then what changed."""
    kinds = collections.Counter(v["kind"] for v in d.values())
    moves = []
    for g, r in rep.items():
        if g == "maps":
            continue
        where = sorted({r[role]["at"] for role in ("ptrs", "data") if role in r and r[role]["state"] != "kept"})
        states = sorted({r[role]["state"] for role in ("ptrs", "data") if role in r and r[role]["state"] != "kept"})
        if where or states:
            moves.append(f"{g} {'/'.join(states)}" + (f" -> {', '.join(where)}" if where else ""))
        if "base" in r and r["base"]["state"] != "kept":
            moves.append(f"{g} base -> {r['base']['at']}")
    lines = [f"map tables: {rep['maps']} slots; " + ("; ".join(moves) or "all where vanilla keeps them")]
    lines.append(f"vanilla maps: {dict(kinds)}; cells redrawn: {sum(v['cells'] for v in d.values() if v['kind'] in ('cells', 'room'))}"
                 f"; recoloured: {sum('palette' in v.get('look', ()) for v in d.values())}; new maps: {len(new)}")
    return lines


# --- layouts as the game shows them ---------------------------------------------------------------
def entrance_event(data, m, entrance=0x11FA00):
    """Map m's entrance event address (offset from CA/0000; `entrance`: the table's file offset)."""
    return int.from_bytes(data[entrance + 3 * m:entrance + 3 * m + 3], "little")


def entrance_tiles(ev_rom, addr, depth=0):
    """The tile changes (event commands 73/74: x, y | layer << 6, w, h, tiles) an entrance event
    makes on its way through: its straight line and the subroutines it calls (not the branches)."""
    import snes_events as E
    out = []
    for ins in E.script(ev_rom, addr):
        if ins.op in (0x73, 0x74):
            out.append((ins.args["x"], ins.args["y"], ins.args["w"], ins.args["h"], bytes(ins.raw[5:])))
        elif ins.flow == "call" and depth < 3:
            for kind, t in ins.targets:
                out += entrance_tiles(ev_rom, t, depth + 1)
    return out


def apply_tiles(layers, sizes, commands):
    """Layouts [BG1, BG2, BG3] (rows or None) with tile commands applied (y bits 6-7 = the layer)."""
    out = [[r[:] for r in L] if L else None for L in layers]
    for x, y, w, h, tiles in commands:
        layer, y = y >> 6, y & 0x3F
        if layer > 2:
            continue
        if out[layer] is None:
            W, H = sizes[layer]
            out[layer] = [[0] * W for _ in range(H)]
        L = out[layer]
        H, W = len(L), len(L[0])
        for j in range(h):
            for i in range(w):
                if j * w + i < len(tiles):
                    L[(y + j) % H][(x + i) % W] = tiles[j * w + i]
    return out


def shown_layouts(data, ev_rom, m, t):
    """Map m's BG1 and BG2 as its entrance event leaves them (its layouts + tile commands), and the
    commands (none without `ev_rom`)."""
    p = SM.properties(data, m, t.props)
    base = [SM.layout(data, m, k, t=t) for k in (0, 1, 2)]
    cmds = entrance_tiles(ev_rom, entrance_event(data, m, t.entrance)) if ev_rom is not None else []
    shown = apply_tiles(base, (p["bg1_size"], p["bg2_size"], p["bg2_size"]), cmds)
    return shown[0], shown[1], cmds


def like_map(mdl):
    """A vanilla PR map in a snes_rooms model's group to copy the layer setup, map script and map.csv
    row of (write_map's `like`): one of the rooms the model learned from, else any in that group."""
    import snes_rooms as R
    v = R.vanilla()
    for key, _ in mdl.tiers:
        for sm in v.by_key.get(key, []):
            for _, pr, _, _ in v.pairs[sm]:
                if R.group_of(pr) == mdl.group:
                    return pr
    return next(n for n in SM.pr_tilemaps() if R.group_of(n) == mdl.group)


def event_rom(path, t):
    """A snes_events Rom of the mod at `path` reading its entrance events, NPCs and event tiles where
    `t` says, for entrance tile commands and event warps (None if it can't be made)."""
    import snes_events as E
    try:
        rom = E.Rom(path, E.US_DIALECT, E.Tables(maps=t.maps - 1, entrance=t.entrance, tile_ptrs=t.event_ptrs,
                                                 tile_data=t.event_data, npc_ptrs=t.npc_ptrs, npc_data=t.npc_data),
                    name="mod_maps")
        rom.dialog_choices = E._choices_us(rom)
        return rom
    except Exception:     # noqa: BLE001
        return None


# --- 3. the build ---------------------------------------------------------------------------------
class Room:
    """One PR map made for a mod's map: a copy of a vanilla PR room or a converted room."""

    def __init__(self, ted, kind, group, name, pr_id, script_id, dx, dy, walk, src=None, room=None, patch=None):
        # `ted`: the mod's SNES map (the name is the first mod's)
        self.ted, self.kind, self.group, self.name, self.pr_id, self.script_id = ted, kind, group, name, pr_id, script_id
        # Room-specific collision edits must never change the cached template for a later build.
        self.dx, self.dy, self.walk, self.src, self.room, self.patch = dx, dy, set(walk), src, room, patch or {}
        self.objects, self.points = [], {}

    def holds(self, x, y, near=1):
        px, py = x + self.dx, y + self.dy
        return any((px + a, py + b) in self.walk for a in range(-near, near + 1) for b in range(-near, near + 1))


class Builder:
    """A mod's new maps (and, with `changed`, its redrawn vanilla rooms) as PR maps in the Magicite
    folder `out`. `data`: the mod's bytes; `t`: its Tables (locate); `ev`: a snes_events Rom of it
    (entrance tile commands, event warps; None: neither); `prev_path`: the last build's report,
    whose PR map, script and point ids are kept; `reused`: vanilla slots (< 416) the mod made new
    rooms of; `changed`: {vanilla map: diff_map()} whose cells to redraw in place."""

    with_events = False
    mod_name = "mod"
    chest_flags = CHEST_FLAGS
    first_map_id, first_script_id = FIRST_MAP_ID, FIRST_SCRIPT_ID
    keys_name = "mod_maps"
    chest_object_name = "ModChest"

    def __init__(self, data, t, out, ev=None, prev_path=None, log=print, us=None, reused=(), new=None,
                 changed=None):
        import snes_rooms as R
        self.R, self.log = R, log
        self.data, self.t, self.out, self.ev = data, t, out, ev
        self.us = us if us is not None else R.vanilla().us
        self.reused_slots = set(reused)
        # the world maps too: their properties are blank, but their exit tables enter new maps
        self.tables = {m: SM.map_data(self.data, m, t) for m in sorted(set(used_maps(self.data, t)) | set(WORLD_MAPS))}
        self.new = list(new) if new is not None else [m for m in used_maps(data, t) if self.is_new(m)]
        self.changed = changed or {}
        self.rooms = collections.defaultdict(list)     # mod map -> [Room]
        self.ids = {r["map_name"]: int(r["id"]) for r in P.Table("map")}
        self.next_id, self.next_script, self.next_flag = self.first_map_id, self.first_script_id, self.chest_flags[0]
        self.names = collections.defaultdict(set)      # map folder -> names taken
        self._vanilla_folders = set()
        # ids stay put from build to build (tests, the event translator and a merge hold them): a room
        # the last build made keeps its PR id, name and script id; a new one takes the next free ones
        self.prev, self.prev_points = {}, {}
        self.reused = set()                      # prev keys taken by a room whose source changed
        if prev_path and os.path.exists(prev_path):
            with open(prev_path, encoding="utf-8") as f:
                for m, rec in json.load(f).get("maps", {}).items():
                    for r in rec.get("rooms", []):
                        key = (int(m), r["source"] if r["kind"] == "clone" else "convert")
                        self.prev[key] = (r["pr_id"], r["pr_map"], r["script_id"])
                        self.names[r["pr_map"].rsplit("_", 1)[0]].add(r["pr_map"])
                    for pt in rec.get("points", []):
                        self.prev_points[(pt["pr_id"], pt["pr_x"], pt["pr_y"])] = pt["point_id"]
        if self.prev:
            self.next_id = max(self.next_id, 1 + max(v[0] for v in self.prev.values()))
            self.next_script = max(self.next_script, 1 + max(v[2] for v in self.prev.values()))
        self.additions = collections.defaultdict(list)  # vanilla PR map -> objects to add
        self.vanilla_points = {}                        # (PR map, x, y) -> object id (found or added)
        self.notes = collections.Counter()
        self.unresolved = []
        self.info, self.recs = {}, {}
        self.titled = set()        # (map, x, y) arrivals the SNES announces with the map's name
        self.guessed_parents = []
        self.warps, self.arrivals = [], {}
        self.patches = {}          # vanilla PR map -> {(x, y): (stack, collision)} (redrawn vanilla rooms)
        self.changed_report = {}
        self.native_chest_edits = collections.defaultdict(dict)
        self.vanilla_chest_list = []
        self.events = None

    def is_new(self, m):
        """Map m is one of the build's new rooms (not a vanilla PR map)."""
        return (m >= VANILLA_MAPS or m in self.reused_slots) and m != PARENT and m < self.t.maps

    # names and ids
    def room_ids(self, m, key, group, folder):
        """(PR map id, script id, name) for a room of map m: the last build's, else new ones."""
        if (m, key) in self.prev and (m, key) not in self.reused:
            self.reused.add((m, key))
            mid, name, sid = self.prev[(m, key)]
            if name.rsplit("_", 1)[0] != folder:      # a convert whose look now comes from another group's rooms
                name = self.new_name(group, folder)
                self.notes["rooms that kept their ids under a new folder"] += 1
            return mid, name, sid
        # a one-room map whose room changed source (a new snes_maps pair gave it a better PR room to copy):
        # it keeps its PR id and script id, and its name when the folder is the same
        olds = [k for k in self.prev if k[0] == m]
        if len(olds) == 1 and olds[0] not in self.reused:
            self.reused.add(olds[0])
            mid, name, sid = self.prev[olds[0]]
            if name.rsplit("_", 1)[0] != folder:
                name = self.new_name(group, folder)
            self.notes["rooms that kept their ids under a new source"] += 1
            return mid, name, sid
        mid, sid = self.take_ids()
        return mid, self.new_name(group, folder), sid

    def new_name(self, group, folder):
        if folder not in self._vanilla_folders:     # the vanilla maps of the folder, once
            self._vanilla_folders.add(folder)
            import glob
            base = os.path.join(P.VANILLA, group, *self.R.RES.split("/"), folder)
            self.names[folder] |= {os.path.basename(p) for p in glob.glob(os.path.join(base, "*")) if os.path.isdir(p)}
        n = 1 + max([int(x.rsplit("_", 1)[1]) for x in self.names[folder] if x.count("_") == 2 and
                     x.rsplit("_", 1)[1].isdigit()] or [0])
        name = f"{folder}_{n}"
        self.names[folder].add(name)
        return name

    def take_ids(self):
        mid, sid = self.next_id, self.next_script
        self.next_id += 1
        self.next_script += 1
        return mid, sid

    # planning
    def clone_source(self, m):
        """(vanilla SNES map, its PR pairs) whose BG1 layout and size map m shares, best first."""
        p = SM.properties(self.data, m, self.t.props)
        g = self.R.graphics(self.data, m, self.t.props)
        best = None
        for v in range(VANILLA_MAPS):
            q = SM.properties(self.us, v)
            if q["layouts"][0] != p["layouts"][0] or q["bg1_size"] != p["bg1_size"] or not SM.pr_maps(v):
                continue
            if not self.same_layout(m, v):
                continue
            pairs = [t for t in SM.pr_maps(v) if t.pr in SM.pr_tilemaps() and not t.scene]
            if not pairs:
                continue
            score = (q["layouts"][1] == p["layouts"][1], self.R.graphics(self.us, v) == g,
                     any(t.how != "layout" for t in pairs), -v)
            if best is None or score > best[0]:
                best = (score, v, pairs)
        return (best[1], self.by_world(m, best[2])) if best else (None, [])

    same_layout_share = None    # a share of BG1 cells a mod's layout number must still have of vanilla's

    def same_layout(self, m, v):
        """Is map m's layout (vanilla map v's number) still vanilla's? A mod that rewrote its layouts
        keeps numbers that now hold other rooms: with `same_layout_share`, a share of its
        cells must be vanilla's."""
        if self.same_layout_share is None:
            return True
        a, b = SM.layout(self.data, m, 0, t=self.t), SM.layout(self.us, v, 0)
        if a is None or b is None:
            return a is b
        if len(a) != len(b) or len(a[0]) != len(b[0]):
            return False
        same = sum(x == y for ra, rb in zip(a, b) for x, y in zip(ra, rb))
        return same >= self.same_layout_share * len(a) * len(a[0])

    _worlds = None

    def by_world(self, m, pairs):
        """`pairs` with the PR rooms of map m's own world first (each side's nearest world map by its doors:
        the mod's exits, the PR's GotoMaps; snes_maps.world_labels): a World of Balance map copies the World
        of Balance version of a room the PR keeps twice (Figaro Castle 20051 / 20441). Rooms of either world,
        or of none known, count as agreeing; the table's order otherwise."""
        if self._worlds is None:
            g = collections.defaultdict(set)
            for v in used_maps(self.data, self.t):
                for e in SM.exits(self.data, v, self.t):
                    if e["dest"] < self.t.maps and e["dest"] != v:
                        g[v].add(e["dest"])
                        g[e["dest"]].add(v)
            self._worlds = (SM.world_labels(g, SM.WORLD_SOURCES),
                            SM.world_labels(SM.PrDoors().graph(), SM.PR_WORLD_SOURCES))
        mod_w, pr_w = self._worlds
        mine = mod_w.get(m)
        if not mine:
            return pairs
        return sorted(pairs, key=lambda t: 0 if not pr_w.get(t.pr) or pr_w[t.pr] & mine else 1)

    def spots(self, m):
        """Every SNES spot of map m something is placed at or arrives on."""
        d = self.tables[m]
        out = [t for e in d["exits"] for t in e["tiles"]]
        out += [(c["x"], c["y"]) for c in d["chests"]] + [(n["x"], n["y"]) for n in d["npcs"]]
        out += [(e["x"], e["y"]) for e in d["events"]] + self.arrivals.get(m, [])
        return out

    def shown(self, m):
        """(BG1, BG2, tile commands) of map m as the build draws it."""
        return shown_layouts(self.data, self.ev, m, self.t)

    def tile_props(self, m):
        return tile_props(self.data, m, self.t)

    def info_base(self, m, cmds):
        return {"map": m, "entrance_event": f"{0xCA0000 + entrance_event(self.data, m, self.t.entrance):06X}",
                "tile_commands": len(cmds), "properties": SM.properties(self.data, m, self.t.props)["raw"].hex()}

    def plan(self, m):
        """Map m's PR room(s): copies of the vanilla rooms with its layout, else a converted room."""
        bg1, bg2, cmds = self.shown(m)
        v, pairs = self.clone_source(m)
        info = self.info_base(m, cmds)
        props = self.tile_props(m)
        if v is not None:
            self.plan_clone(m, v, pairs, bg1, bg2, props, info)
        else:
            self.plan_convert(m, bg1, bg2, props, info)
        self.info[m] = info
        self.after_plan(m)

    def after_plan(self, m):
        """A mod's touches to map m's planned rooms (cells its route opens)."""

    def chosen_pairs(self, m, pairs):
        """The PR rooms of the vanilla map that hold map m's things (one version of each room)."""
        spots = self.spots(m)
        chosen, covered = [], set()
        # a match by its chests alone can be another map's room that happens to hold the spots: after the sure ones
        for t in sorted(pairs, key=lambda t: t.how == "chests" and t.share < SURE_MATCH):
            wk = SM.pr_walkable(t.pr)
            snes_cells = {(x - t.dx, y - t.dy) for x, y in wk}
            if len(snes_cells & covered) > 0.5 * max(1, len(snes_cells)):
                continue     # another version of a room already chosen (World of Ruin, a scene's copy)
            hits = sum(any((x + t.dx + a, y + t.dy + b) in wk for a in (-1, 0, 1) for b in (-1, 0, 1)) for x, y in spots)
            if hits or not chosen:
                chosen.append((t, wk, hits))
                covered |= snes_cells
        if any(h for _, _, h in chosen):
            chosen = [c for c in chosen if c[2]]
        return chosen

    def clone_changed(self, m, v, t, bg1, bg2):
        """Map m's SNES cells that differ from vanilla map v's layouts (to redraw on a copy of `t`)."""
        vb1, vb2 = SM.layout(self.us, v, 0), SM.layout(self.us, v, 1)
        return [(x, y) for y in range(len(bg1)) for x in range(len(bg1[0]))
                if vb1 and (y >= len(vb1) or x >= len(vb1[0]) or bg1[y][x] != vb1[y][x] or
                            (bg2 and vb2 and y < len(vb2) and x < len(vb2[0]) and bg2[y][x] != vb2[y][x]))]

    def gaps(self, mdl, pair, cells, bg1, bg2):
        """The SNES cells to redraw with `cells` on a copy of `pair`'s PR room though the mod didn't change them: the
        remaster draws them in another of the vanilla map's rooms and leaves them void here, among the changed ones."""
        void, base = mdl.void(), self.R.pr_cells(pair.pr)[0]
        cells, out = set(cells), []

        def missing(x, y):
            px, py = x + pair.dx, y + pair.dy
            return (x, y) not in cells and 0 <= y < len(bg1) and 0 <= x < len(bg1[0]) and 0 <= py < len(base) and \
                0 <= px < len(base[0]) and all(not r or r in void for r in base[py][px][0]) and \
                mdl.drawn(bg1[y][x], bg2[y][x] if bg2 and y < len(bg2) and x < len(bg2[0]) else None)
        beside = lambda x, y: ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))
        todo = [q for p in sorted(cells) for q in beside(*p)]
        while todo:
            x, y = todo.pop()
            if missing(x, y) and sum(q in cells for q in beside(x, y)) >= 2:
                cells.add((x, y))
                out.append((x, y))
                todo += beside(x, y)
        return sorted(out)

    def patch_cells(self, mdl, pr, dx, dy, cells, bg1, bg2, props):
        """{(PR x, PR y): (stack, collision)}: SNES cells redrawn by model `mdl` on PR map `pr`."""
        R = self.R
        patch = {}
        _, tm = R._cells(pr)
        atlases = {R.atlas_of(ts) for ts in tm["tilesets"]}
        for x, y in cells:
            px, py = x + dx, y + dy
            if not (0 <= py < tm["height"] and 0 <= px < tm["width"]):
                continue
            b = bg2[y][x] if bg2 and y < len(bg2) and x < len(bg2[0]) else None
            s, _ = mdl.redraw(bg1[y][x], b, R._around(bg1, x, y), R._shape(bg1, props, x, y), atlases)
            if s is not None:
                patch[(px, py)] = (s, mdl.collision(bg1[y][x], b, props[bg1[y][x]]))
        return patch

    def plan_clone(self, m, v, pairs, bg1, bg2, props, info):
        R = self.R
        for t, wk, hits in self.chosen_pairs(m, pairs):
            group = R.group_of(t.pr)
            folder = t.pr.rsplit("_", 1)[0] if t.pr.count("_") == 2 else t.pr
            patch = {}
            changed = self.clone_changed(m, v, t, bg1, bg2)
            if changed:
                mdl = R.model(self.data, m, self.t.props, group=group, t=self.t)
                changed = list(changed) + self.gaps(mdl, t, changed, bg1, bg2)
                patch = self.adjust_patch(m, t, self.patch_cells(mdl, t.pr, t.dx, t.dy, changed, bg1, bg2, props), bg1, bg2)
                wk = set(wk) | {p for p, (_, c) in patch.items() if c == 0}
                wk -= {p for p, (_, c) in patch.items() if c != 0}
            mid, name, sid = self.room_ids(m, t.pr, group, folder)
            self.rooms[m].append(Room(m, "clone", group, name, mid, sid, t.dx, t.dy, wk, src=t.pr, patch=patch))
        info.update({"how": "clone", "source": {"snes_map": v, "pr_maps": [r.src for r in self.rooms[m]]},
                     "patched_cells": sum(len(r.patch) for r in self.rooms[m])})

    def adjust_patch(self, m, pair, patch, bg1, bg2):
        """A copied room's redrawn cells {(PR x, y): (stack, collision)} after a mod's own touches."""
        return patch

    def convert_model(self, m, bg1, bg2):
        return self.R.model(self.data, m, self.t.props, rows=bg1, t=self.t, rows2=bg2)

    def plan_convert(self, m, bg1, bg2, props, info):
        R = self.R
        mdl = self.convert_model(m, bg1, bg2) if bg1 is not None else None
        if mdl is None or mdl.group is None:
            self.notes["no model"] += 1
            info.update({"how": "none", "why": "no vanilla room with this look" if bg1 is not None else "no layout"})
            return
        # no room of this look to learn from (a look of the mod's own): only the walkable cells and the
        # edge around them; nearest pictures for the void around are noise
        conv = mdl.convert(bg1, bg2, props, trim=3 if mdl.tiers else 1)
        like = self.like_map(mdl)
        conv, dx, dy = self.adjust_convert(m, conv, bg1, bg2)
        folder = like.rsplit("_", 1)[0] if like.count("_") == 2 else like
        wk = {(x, y) for y in range(conv.height) for x in range(conv.width) if conv.collision[y][x] == 0}
        mid, name, sid = self.room_ids(m, "convert", mdl.group, folder)
        self.rooms[m].append(Room(m, "convert", mdl.group, name, mid, sid, dx, dy, wk, src=like, room=conv))
        lk = R.look(R.graphics(self.data, m, self.t.props))
        info.update({"how": "convert", "group": mdl.group, "like": like, "cells": conv.shown,
                     "no_pr_tile": conv.unknown, "guessed": conv.guessed,
                     "look": {"sets": list(lk["sets"]), "tilesets": [lk["ts1"], lk["ts2"]]},
                     "tiers": [k[0] for k, t in mdl.tiers if t.cells]})

    def adjust_convert(self, m, conv, bg1, bg2):
        """A converted room after a mod's own touches: (room, dx, dy) with PR = SNES + (dx, dy)."""
        return conv, 0, 0

    def like_map(self, mdl):
        return like_map(mdl)

    # placing
    def place(self, m, x, y):
        """(Room, PR x, PR y) of map m's SNES (x, y): the room whose walkable cells are there (or
        nearest), else its first room."""
        rooms = self.rooms.get(m, [])
        if not rooms:
            return None
        for near in (0, 1, 2):
            for r in rooms:
                if r.holds(x, y, near):
                    return r, x + r.dx, y + r.dy
        r = rooms[0]
        return r, x + r.dx, y + r.dy

    def point(self, m, x, y, facing=2):
        """(PR map id, point id) of an arrival on new map m at SNES (x, y), made on first use."""
        hit = self.place(m, x, y)
        if not hit:
            return None
        r, px, py = hit
        if (px, py) not in r.points:
            # the id the last build gave this spot, else the next one free in the room (then and now)
            oid = self.prev_points.get((r.pr_id, px, py))
            if oid is None or oid in r.points.values():
                taken = set(r.points.values()) | {v for (pid, _, _), v in self.prev_points.items() if pid == r.pr_id}
                oid = 1 + max([i for i in taken if i < 90] or [0])
            r.points[(px, py)] = oid
            r.objects.append({"name": "PointIn", "x": px, "y": py, "gid": POINT_GID, "properties": {
                "direction": DIRECTION.get(facing, 4), "entity_id": 0, "link_object_id": 0, "object_id": oid,
                "object_type": 0, "title_id": "", "title_type": 0}})
        key = self.title_key(m)
        if key and (m, x, y) in self.titled:     # the PR's arrival banner (title_type 1, as its towns)
            for o in r.objects:
                if o["name"] == "PointIn" and (o["x"], o["y"]) == (px, py):
                    o["properties"].update({"title_id": key, "title_type": 1})
        return r.pr_id, r.points[(px, py)]

    def title_key(self, m):
        """The text key of map m's name for the arrival banner, or None (a mod's own names)."""
        return None

    def vanilla_point(self, m, x, y, facing=2):
        """(PR map id, point id) of an arrival on vanilla SNES map m at (x, y): the PR map's own
        PointIn there (or a tile off), else one added to it (`additions`)."""
        hit = SM.to_pr(m, x, y)
        if not hit:
            return None
        pr, px, py = hit
        if pr not in self.ids:
            return None
        key = (pr, px, py)
        if key not in self.vanilla_points:
            d = SM.pr_map_dirs().get(pr)
            _, points = SM.pr_links(d) if d else ([], {})
            found = next((oid for oid, (qx, qy) in sorted(points.items(), key=lambda kv: abs(kv[1][0] - px) + abs(kv[1][1] - py))
                          if abs(qx - px) <= 1 and abs(qy - py) <= 1), None)
            if found is None:
                taken = set(points) | {o["properties"]["object_id"] for o in self.additions[pr] if o["name"] == "PointIn"}
                found = max([k for k in taken if isinstance(k, int)] or [0]) + 1
                found = max(found, 100)
                while found in taken:
                    found += 1
                self.additions[pr].append({"name": "PointIn", "x": px, "y": py, "gid": POINT_GID, "properties": {
                    "direction": DIRECTION.get(facing, 4), "entity_id": 0, "link_object_id": 0, "object_id": found,
                    "object_type": 0, "title_id": "", "title_type": 0}})
                self.notes["PointIns added to vanilla maps"] += 1
            self.vanilla_points[key] = found
        return self.ids[pr], self.vanilla_points[key]

    def target(self, dest, x, y, facing, src=None):
        """(PR map id, point id) for an exit or warp to SNES map dest at (x, y), or None. An exit to
        the parent map (0x1FF) from map `src` goes back to where the one map that enters `src`
        does it (the SNES keeps that spot when the party enters)."""
        if dest == PARENT and src is not None:
            parents = sorted({(v, t) for v, d in self.tables.items() for e in d["exits"] if e["dest"] == src
                              for t in e["tiles"][:1] if v != src})
            if len({v for v, _ in parents}) == 1:
                v, (px, py) = parents[0]
                return self.target(v, px, py + (1 if v in WORLD_MAPS else 0), 2)
            if not parents:
                # nothing the mod's tables or decoded events lead in by (an event this decoder doesn't
                # follow): the world-map entrance of the vanilla room with its layout, if one
                lay = SM.properties(self.data, src, self.t.props)["layouts"][0]
                world = sorted({(v, t) for r in range(VANILLA_MAPS)
                                if SM.properties(self.us, r)["layouts"][0] == lay
                                for v in WORLD_MAPS for e in SM.exits(self.us, v) if e["dest"] == r
                                for t in e["tiles"][:1]})
                if len(world) == 1:
                    v, (px, py) = world[0]
                    self.notes["parent exits by the vanilla room with the layout"] += 1
                    self.guessed_parents.append({"map": src, "parent": v, "at": [px, py]})
                    return self.target(v, px, py + 1, 2)
            return None
        if self.is_new(dest):
            return self.point(dest, x, y, facing)
        if dest == PARENT or dest >= self.t.maps:
            return None
        return self.vanilla_point(dest, x, y, facing)

    @staticmethod
    def goto(x, y, target, facing):
        return {"name": "GotoMap", "x": x, "y": y, "gid": GOTO_GID, "properties": {
            "action_id": 3, "direction": 0, "entity_id": 0, "link_object_id": 0, "map_id": target[0],
            "object_id": 0, "object_type": 3, "point_id": target[1], "script_id": 0}}

    @staticmethod
    def placeable_exit_tiles(map_data, exit_data):
        """Keep exit tiles in the source field. Some new layouts retain old, larger rooms' exits."""
        width, height = map_data["properties"]["bg1_size"]
        return [(x, y) for x, y in exit_data["tiles"] if 0 <= x < width and 0 <= y < height]

    def collect_arrivals(self):
        """Every SNES spot on a new map an exit (from any map) or an event warp arrives at."""
        arr = collections.defaultdict(list)
        for m, d in self.tables.items():
            for e in d["exits"]:
                if self.is_new(e["dest"]):
                    arr[e["dest"]].append((e["dest_x"], e["dest_y"]))
                    if e["flags"] & SHOW_NAME:
                        self.titled.add((e["dest"], e["dest_x"], e["dest_y"]))
        warps = set()
        if self.ev is not None:
            import snes_events as E
            prog = E.Program(self.ev)
            prog.walk_all()
            for ins in prog.code.values():
                a = ins.args
                if a.get("map") is not None and "x" in a and self.is_new(a["map"]):
                    warps.add((a["map"], a["x"], a["y"], a.get("dir", 2)))
                    if a.get("mapflags", 0) & 0x800:     # 6A/6B's map word bit 11: show the name
                        self.titled.add((a["map"], a["x"], a["y"]))
        for m, x, y, f in sorted(warps):
            arr[m].append((x, y))
        self.warps = sorted(warps)
        self.arrivals = {m: sorted(set(v)) for m, v in arr.items()}

    def chest_object(self, c, px, py, items, flag=None):
        """A PR chest object for a mod's chest (None for a monster-in-a-box: its battle is the event
        translator's)."""
        import port_chests as C
        import idmap as M
        if c["type"] == "monster":
            return None, None
        if c["type"] == "item":
            slot = items.get(c["contents"])
            if isinstance(slot, dict):      # a porter's item table: the content id it made
                cid = slot.get("content")
            else:
                row = (slot.table, slot.pr_id) if slot else M.default_item(c["contents"])
                try:
                    cid = M.content_id(*row) if row else None
                except KeyError:    # a new item's row (made by the porter's item identity step)
                    cid = None
            num, msg = 1, C.MSG_ITEM
            if cid is None:
                self.notes["chest items without a PR row yet (new items)"] += 1
        elif c["type"] == "gil":
            cid, num, msg = 1, c["contents"] * 100, C.MSG_GIL
        else:
            cid, num, msg = 1, 0, C.MSG_EMPTY
        if flag is None:
            flag = self.next_flag
            self.next_flag += 1
            if flag > self.chest_flags[1]:
                raise SystemExit(f"more chests than treasure flags {tuple(self.chest_flags)}: widen the range")
        obj = {"name": self.chest_object_name, "x": px, "y": py, "gid": CHEST_GID, "properties": {
            "accept_action_direction": 15, "action_id": 6, "asset_id": 0, "collision": True,
            "content_id": cid or 0, "content_num": num, "direction": 15, "entity_id": 0, "flag_id": flag,
            "interactive_icon_type": 5, "interactive_icon_v_offset": 0, "link_object_id": 0,
            "message_key": msg, "object_id": 0, "object_type": 7, "pick_up": False, "script_id": 0, "se_id": 909,
            "talk_target_transportation_ids": ""}}
        return obj, flag

    def item_slots(self):
        """The mod's items by SNES slot ({slot: {"content": PR content id}} or {slot: item_identity.Slot});
        empty: idmap's default rows."""
        return {}

    # hooks a mod's builder overrides (a mod's maps tool)
    def variant(self, m):
        """A mod's own rules for new map m's room ({"ignore_exits", "chest_flags"}), or None."""
        return None

    def exit_target(self, m, e):
        """An exit's (dest x, dest y) as the build aims it."""
        return e["dest_x"], e["dest_y"]

    def map_extra(self, m, p, rec):
        """Fields a mod adds to a new map's record (its song, battles...)."""
        rec["monster_set_id"], rec["bgm_id"] = 0, None

    def door_spot(self, v, x, y):
        """A mod's door on vanilla map v at SNES (x, y) -> (PR room, x, y). A SNES map's rooms are PR rooms of their own,
        each drawing the whole map: a door the mod cut into a wall is no room's floor, so it goes in the room its way
        leads to, over the cells the mod walks on (as its entrance event leaves them)."""
        near = [mt for mt in SM.pr_maps(v) if any((x + mt.dx + a, y + mt.dy + b) in SM.pr_walkable(mt.pr)
                                                  for a in (-1, 0, 1) for b in (-1, 0, 1))]
        bg1 = self.shown(v)[0] if not near and v not in WORLD_MAPS else None
        if bg1:
            props, seen, todo = self.tile_props(v), {(x, y)}, collections.deque([(x, y)])
            while todo:
                cx, cy = todo.popleft()
                for mt in SM.pr_maps(v):
                    if (cx + mt.dx, cy + mt.dy) in SM.pr_walkable(mt.pr):
                        return mt.pr, x + mt.dx, y + mt.dy
                for q in ((cx, cy + 1), (cx, cy - 1), (cx - 1, cy), (cx + 1, cy)):
                    if q not in seen and 0 <= q[1] < len(bg1) and 0 <= q[0] < len(bg1[0]) and props[bg1[q[1]][q[0]]][0] != SM.WALL:
                        seen.add(q)
                        todo.append(q)
        return SM.to_pr(v, x, y)

    def into_hit(self, v, e, x, y, hit):
        """A door on vanilla map v into a new map: its PR spot, or None for no door there."""
        return hit

    def before_vanilla_chests(self, into):
        """After the new maps' objects, before the vanilla-map chests (its events)."""

    def vanilla_chests(self):
        """A mod's chests added on vanilla maps that no PR chest stands for. The porter's
        port_chests moves the PR's own chests."""

    def after_objects(self):
        """After every door and chest, before default arrivals (another tool's doors)."""

    def build(self, shots=False):
        self.collect_arrivals()
        for m in self.new:
            self.plan(m)
        self.plan_changed()
        items = self.item_slots()
        out_maps = {}
        for m in self.new:
            d = self.tables[m]
            rec = dict(self.info[m])
            variant = self.variant(m)
            rec["rooms"] = [{"pr_map": r.name, "pr_id": r.pr_id, "group": r.group, "kind": r.kind, "source": r.src,
                             "dx": r.dx, "dy": r.dy, "script": f"sc_map_{r.name[4:].lower()}", "script_id": r.script_id}
                            for r in self.rooms[m]]
            for x, y in self.arrivals.get(m, []):
                self.point(m, x, y)
            exits = []
            for e in d["exits"]:
                facing = e["flags"] >> 3 & 3
                tiles = self.placeable_exit_tiles(d, e)
                if variant:
                    tiles = [tile for tile in tiles if list(tile) not in variant["ignore_exits"]]
                dest_x, dest_y = self.exit_target(m, e)
                tgt = self.target(e["dest"], dest_x, dest_y, facing, src=m) if tiles else None
                placed = []
                for x, y in tiles:
                    hit = self.place(m, x, y)
                    if hit and tgt:
                        r, px, py = hit
                        r.objects.append(self.goto(px, py, tgt, facing))
                        placed.append([r.name, px, py])
                if tiles and not tgt:
                    self.unresolved.append({"map": m, "exit": tiles[0], "dest": e["dest"], "dest_xy": [e["dest_x"], e["dest_y"]]})
                exits.append({"kind": e["kind"], "tiles": e["tiles"], "dest": e["dest"], "dest_x": e["dest_x"],
                              "dest_y": e["dest_y"], "flags": e["flags"], "pr": placed,
                              "to": list(tgt) if tgt else None})
            rec["exits"] = exits
            chests = []
            for c in d["chests"]:
                hit = self.place(m, c["x"], c["y"])
                if not hit:
                    continue
                r, px, py = hit
                legacy_flag = variant["chest_flags"][str(c["bit"])] if variant else None
                obj, flag = self.chest_object(c, px, py, items, flag=legacy_flag)
                if obj:
                    r.objects.append(obj)
                chests.append({k: c[k] for k in ("index", "x", "y", "type", "contents", "bit")} |
                              {"pr_map": r.name, "pr_x": px, "pr_y": py, "flag_id": flag,
                               "content_id": obj["properties"]["content_id"] if obj else None,
                               "placed": obj is not None})
            rec["chests"] = chests
            for key in ("npcs", "events"):
                rows = []
                for n in d[key]:
                    hit = self.place(m, n["x"], n["y"])
                    row = {k: v for k, v in n.items() if k != "raw"}
                    row["event"] = f"{n['event']:06X}"
                    if hit:
                        row.update({"pr_map": hit[0].name, "pr_id": hit[0].pr_id, "pr_x": hit[1], "pr_y": hit[2]})
                    rows.append(row)
                rec[key] = rows
            p = SM.properties(self.data, m, self.t.props)
            rec["song"], rec["random_battles"], rec["name_index"] = p["music"], p["random_battles"], p["name"]
            rec["pack"] = self.data[self.t.map_packs + m]     # its random-battle pack (CF/5600 + map, C0/C306)
            rec["title"] = self.title_key(m)
            self.map_extra(m, p, rec)
            out_maps[str(m)] = rec
            self.recs[m] = rec
        # exits on vanilla maps that lead into the new maps: doors added to their PR maps
        into = []
        for v in range(VANILLA_MAPS):
            if v in self.reused_slots:
                continue
            for e in self.tables.get(v, {}).get("exits", []):
                if not self.is_new(e["dest"]):
                    continue
                facing = e["flags"] >> 3 & 3
                tgt = self.point(e["dest"], e["dest_x"], e["dest_y"], facing)
                placed = []
                for (x, y) in e["tiles"]:
                    hit = self.door_spot(v, x, y)
                    door = self.into_hit(v, e, x, y, hit)
                    if door and tgt and door[0] in self.ids:
                        self.additions[door[0]].append(self.goto(door[1], door[2], tgt, facing))
                    placed.append(list(door or hit or []))
                into.append({"map": v, "tiles": e["tiles"], "dest": e["dest"], "to": list(tgt) if tgt else None,
                             "pr": placed})
        self.before_vanilla_chests(into)
        self.vanilla_chests()
        self.after_objects()
        # a room nothing arrives in still gets an arrival (for warps and tests): inside its first door,
        # else its walkable cell nearest the middle
        for m in self.new:
            for r in self.rooms[m]:
                if r.points or not r.walk:
                    continue
                doors = [(o["x"], o["y"]) for o in r.objects if o["name"] == "GotoMap"]
                spot = None
                for dx_, dy_ in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                    if doors and (doors[0][0] + dx_, doors[0][1] + dy_) in r.walk:
                        spot = (doors[0][0] + dx_, doors[0][1] + dy_)
                        break
                if spot is None:
                    cx = sum(x for x, _ in r.walk) / len(r.walk)
                    cy = sum(y for _, y in r.walk) / len(r.walk)
                    spot = min(sorted(r.walk), key=lambda q: (q[0] - cx) ** 2 + (q[1] - cy) ** 2)
                self.point(m, spot[0] - r.dx, spot[1] - r.dy)
                if not r.points:      # the spot placed itself in another room: put it here
                    r.points[spot] = 1
                    r.objects.append({"name": "PointIn", "x": spot[0], "y": spot[1], "gid": POINT_GID, "properties": {
                        "direction": 4, "entity_id": 0, "link_object_id": 0, "object_id": 1, "object_type": 0,
                        "title_id": "", "title_type": 0}})
                self.notes["default arrivals"] += 1
        for m in self.new:
            out_maps[str(m)]["points"] = [{"pr_map": r.name, "pr_id": r.pr_id, "pr_x": px, "pr_y": py, "point_id": oid,
                                           "snes": [px - r.dx, py - r.dy]}
                                          for r in self.rooms[m] for (px, py), oid in r.points.items()]
        self.write(out_maps, into, shots)

    # redrawn vanilla rooms
    def plan_changed(self):
        """Each changed vanilla map's cells redrawn on the PR rooms that draw it (`patches`)."""
        R = self.R
        for m, d in sorted(self.changed.items()):
            if d["kind"] not in ("cells", "room") or not d.get("_cells"):
                continue
            pairs = [t for t in SM.pr_maps(m) if not t.lookalike and not t.scene and t.pr in SM.pr_tilemaps()]
            row = {"kind": d["kind"], "cells": d["cells"], "pr_maps": []}
            self.changed_report[m] = row
            if not pairs:
                row["why"] = "no PR room"
                self.notes["changed vanilla maps with no PR room"] += 1
                continue
            bg1 = SM.layout(self.data, m, 0, t=self.t)
            bg2 = SM.layout(self.data, m, 1, t=self.t)
            props = self.tile_props(m)
            cells = sorted(d["_cells"])
            for t in pairs:
                try:
                    mdl = R.model(self.data, m, self.t.props, group=R.group_of(t.pr), t=self.t)
                except Exception as e:     # noqa: BLE001
                    row["pr_maps"].append({"pr": t.pr, "why": f"no model: {e}"})
                    continue
                patch = self.patch_cells(mdl, t.pr, t.dx, t.dy, cells, bg1, bg2, props)
                cur, _ = R._cells(t.pr)
                patch = {k: v for k, v in patch.items() if (cur[k[1]][k[0]][0], cur[k[1]][k[0]][1]) != v}
                mine = self.patches.setdefault(t.pr, {})
                n = 0
                for k, v in patch.items():
                    if k not in mine:        # a PR room two SNES maps draw: the first one's cells
                        mine[k] = v
                        n += 1
                row["pr_maps"].append({"pr": t.pr, "dx": t.dx, "dy": t.dy, "cells": n})
                self.notes["PR cells redrawn on vanilla rooms"] += n
            self.patches = {k: v for k, v in self.patches.items() if v}

    def write(self, out_maps, into, shots):
        self._write(out_maps, into, shots)

    def map_row(self, m, r):
        """A new room's map.csv fields. Its host room's Warp permission (moving_availability) says nothing about it: the
        SNES map's does (its properties' byte 1, bit 1)."""
        rec = self.recs[m]
        row = {"monster_set_id": rec.get("monster_set_id", 0), "map_title": rec.get("title") or "None",
               "moving_availability": int(bool(bytes.fromhex(rec["properties"])[1] & 2))}
        if rec.get("bgm_id") is not None:
            row["bgm_id"] = rec["bgm_id"]
        return row

    def write_room(self, m, r, out):
        row = self.map_row(m, r)
        if r.kind == "clone":
            self.R.clone_map(out, r.src, r.name, r.pr_id, r.script_id, r.objects, map_row=row, patch=r.patch)
        else:
            self.R.write_map(out, r.group, r.name, r.pr_id, r.script_id, r.src, r.room, r.objects, map_row=row)

    def write_extra(self, out):
        """A mod's own files beside the maps (events, location names)."""

    # --- the rooms' colors (snes_room_colors, PrKit/RoomColors.cs)
    colors_name = "room_colors.json"
    room_pairs = {}         # {map: [(old color, new color)]} a mod sets itself (a room it draws with its own choice of tiles)

    def room_colors(self):
        """Every room that shows the game's tiles in other colors: [(PR map id, PR map, grade name, pairs, softness)]."""
        import color_grade
        import snes_room_colors as C
        R, ids = self.R, {r["map_name"]: int(r["id"]) for r in self.R.P.Table("map")}
        rows, places = [], collections.defaultdict(list)    # a place: rooms of one look and one painting, which share a grade
        for m, found in C.vanilla_rooms(C.recolored(self.data, self.t, self.us), self.us, log=self.log).items():
            for mt in found:
                if mt.pr in ids:
                    places["", m, R.group_of(mt.pr)].append((m, ids[mt.pr], mt.pr, mt.pr, None, self.patches.get(mt.pr), mt.dx, mt.dy))
        painted = C.painted()
        for m in self.new:
            for r in self.rooms[m]:
                if m in self.room_pairs:
                    rows.append((r.pr_id, r.name, r.name, self.room_pairs[m], color_grade.SOFT))
                elif C.own_look(self.data, self.t, m, self.us, painted[r.group]):
                    look = SM.properties(self.data, m, self.t.props)["palette"], C.sets(self.data, m, self.t)
                    places[look, r.group, r.src if r.kind == "clone" else ""].append(
                        (m, r.pr_id, r.name, r.src, r.room, r.patch, r.dx, r.dy))
        known = C.pictures(R.vanilla().every())
        for place in places.values():
            drawn = [C.blocks(self.cells_of(src, room, patch), R.group_of(src), dx, dy, *self.shown(m)[:2],
                              R.look_of(self.data, m, self.t), known)
                     for m, _, _, src, room, patch, dx, dy in place]
            pairs, _, _ = C.fitted(drawn)
            if pairs:
                rows += [(pr_id, name, place[0][2], pairs, C.NEAR) for _, pr_id, name, *_ in place]
        self.log(f"rooms in the mod's own colors: {len(rows)}, {len({r[2] for r in rows})} color tables")
        return rows

    def cells_of(self, src, room=None, patch=None):
        """The rows of stacks a room draws: a converted `room`'s, else PR map `src`'s with its redrawn cells."""
        if room is not None:
            return [[tuple(room.layers[n][y][x] for n in self.R.LAYERS) for x in range(room.width)] for y in range(room.height)]
        rows = [[tuple(stack) for stack, _ in row] for row in self.R.pr_cells(src)[0]]
        for (x, y), (stack, _) in (patch or {}).items():
            rows[y][x] = tuple(stack)
        return rows

    def report_about(self):
        return (f"tools/mod_maps.py: {self.mod_name}'s new maps as PR maps. Per map: how (clone: a copy of the "
                "PR room(s) of the vanilla map with its layout, changed cells patched in; convert: drawn by "
                "snes_rooms from vanilla rooms that look alike), its rooms (PR map name/id/group, PR = SNES + (dx, "
                "dy)), points (PointIn object ids by spot: ChangeMap [pr_id, point_id]), exits (as GotoMaps), chests "
                "(flag_id: the PR treasure flag), npcs and events (SNES records with their PR spots; event = SNES "
                "address). into: exits on vanilla maps that lead into new maps (doors added to the PR maps in "
                "additions). changed: vanilla maps the mod redrew, with the PR cells patched in place. warps: "
                "event map loads into new maps (SNES map, x, y, facing): each has a point. unresolved: exits with "
                "no PR target (to the parent map 0x1FF, or a place without a PR map).")

    def report_doc(self, out_maps, into):
        rooms = [r for rs in self.rooms.values() for r in rs]
        doc = {"_about": self.report_about(),
               "first_map_id": self.first_map_id, "first_script_id": self.first_script_id,
               "first_chest_flag": self.chest_flags[0], "chest_flags": list(self.chest_flags),
               "map_ids": [min((r.pr_id for r in rooms), default=None), max((r.pr_id for r in rooms), default=None)],
               "script_ids": [min((r.script_id for r in rooms), default=None),
                              max((r.script_id for r in rooms), default=None)],
               "maps": out_maps, "into": into,
               "warps": [list(w) for w in self.warps],
               "additions": {pr: objs for pr, objs in sorted(self.additions.items())},
               "vanilla_chests": self.vanilla_chest_list,
               "unresolved": self.unresolved, "guessed_parents": self.guessed_parents}
        if self.changed_report:
            doc["changed"] = {str(m): row for m, row in sorted(self.changed_report.items())}
        if getattr(self, "table_report", None):
            doc["tables"] = self.table_report
        return doc

    def report_path(self):
        return os.path.join(self.out, "mod_maps.json")

    def _write(self, out_maps, into, shots):
        out = self.out
        for m in self.new:
            for r in self.rooms[m]:
                self.write_room(m, r, out)
        self.write_extra(out)
        import snes_room_colors
        snes_room_colors.write(os.path.join(out, self.colors_name), self.room_colors())
        for pr, patch in sorted(self.patches.items()):     # vanilla PR maps with cells redrawn in place
            self.R.patch_map(out, pr, patch, self.keys_name)
        import snes_world
        snes_world.port(self.data, self.us, out, self.keys_name, self.log)
        for pr in sorted(self.additions.keys() | self.native_chest_edits.keys()):
            self.write_vanilla_entities(out, pr)
        path = self.report_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.report_doc(out_maps, into), f, indent=1, ensure_ascii=False)
        self.log_summary(out_maps, path)
        if shots:
            self.shots(self.shots_dir())

    def shots_dir(self):
        return os.path.join(self.out, "map_shots")

    def write_vanilla_entities(self, out, pr):
        """Vanilla PR map `pr`'s entity file with the build's objects added (and a mod's native chest
        edits), on top of a porter's earlier edit of the same file (port_chests)."""
        R = self.R
        objs = self.additions.get(pr, [])
        src = SM.pr_map_dirs()[pr]
        group = os.path.relpath(src, P.VANILLA).replace("\\", "/").split("/")[0]
        rel = os.path.relpath(src, os.path.join(P.VANILLA, group)).replace("\\", "/")
        dest = os.path.join(out, group, rel)
        here = os.path.join(dest, "entity_default.json")
        with open(here if os.path.exists(here) else os.path.join(src, "entity_default.json"), encoding="utf-8") as f:
            ent = json.load(f)
        existing = {obj["id"]: obj for _, obj in SM._pr_objects_nested(ent)}
        self.edit_native_chests(pr, existing)
        # Tiled ids from VANILLA_OBJECT_IDS up: the porter adds objects at the file's highest id + 1,
        # an event step from 5000 (2026-11-20): a merge never sees one id twice
        default_layer = R.object_layer(src)
        by_layer = collections.defaultdict(list)
        tiled_objects = R._objects(objs, max([VANILLA_OBJECT_IDS] + [i + 1 for i in existing]))
        for obj, tiled in zip(objs, tiled_objects):
            by_layer[obj.get("object_layer", default_layer)].append(tiled)
        for layer, objects in by_layer.items():
            R.put_objects(ent, layer, objects)
        os.makedirs(dest, exist_ok=True)
        with open(here, "w", encoding="utf-8") as f:
            json.dump(ent, f, ensure_ascii=False)
        folder = rel.split("/")
        R.add_keys(out, group, self.keys_name, [(f"{pr}/entity_default", f"{'/'.join(folder[:-1])}/{pr}/entity_default")])

    def edit_native_chests(self, pr, existing):
        """A mod's edits of the PR's own chest objects in vanilla map `pr`."""

    def log_summary(self, out_maps, path):
        hows = collections.Counter(v["how"] for v in out_maps.values())
        n_rooms = sum(len(v) for v in self.rooms.values())
        conv = [v for v in out_maps.values() if v["how"] == "convert"]
        all_ids = [r.pr_id for rs in self.rooms.values() for r in rs] or [0]
        all_sc = [r.script_id for rs in self.rooms.values() for r in rs] or [0]
        self.log(f"{len(out_maps)} new maps: {dict(hows)}; {n_rooms} PR maps (ids {min(all_ids)}-{max(all_ids)}, "
                 f"scripts {min(all_sc)}-{max(all_sc)}); converted cells without a PR tile: "
                 f"{sum(v['no_pr_tile'] for v in conv)} of {sum(v['cells'] for v in conv)}; doors "
                 f"{sum(len(e['pr']) for v in out_maps.values() for e in v['exits'])}, chests "
                 f"{sum(c['placed'] for v in out_maps.values() for c in v['chests'])} of "
                 f"{sum(len(v['chests']) for v in out_maps.values())}, arrival points "
                 f"{sum(len(v['points']) for v in out_maps.values())}; vanilla PR maps changed: {len(self.additions)}; "
                 f"unresolved exits: {len(self.unresolved)}; {dict(self.notes)}")
        if self.changed_report:
            self.log(f"redrawn vanilla rooms: {len(self.patches)} PR maps from {len(self.changed_report)} SNES maps, "
                     f"{sum(len(p) for p in self.patches.values())} cells")
        out = self.out[:-len(".build")] if self.out.endswith(".build") else self.out    # a build swapped in after
        self.log(f"-> {os.path.normpath(out)}, {os.path.normpath(path)}")

    def shots(self, folder):
        """PNGs of every room the build made (any Python with numpy and the game's atlases)."""
        import shutil
        R = self.R
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder, exist_ok=True)
        for m in self.new:
            for r in self.rooms[m]:
                path = os.path.join(folder, f"{m}_{r.name}.png")
                if r.kind == "convert":
                    rows = [[tuple(r.room.layers[n][y][x] for n in R.LAYERS) for x in range(r.room.width)]
                            for y in range(r.room.height)]
                    coll = r.room.collision
                else:
                    cells, _ = R._cells(r.src)
                    rows = [[c[0] for c in row] for row in cells]
                    coll = [[c[1] for c in row] for row in cells]
                    for (x, y), (s, c) in r.patch.items():
                        rows[y][x], coll[y][x] = s, c
                if not r.walk:
                    continue
                xs, ys = [p[0] for p in r.walk], [p[1] for p in r.walk]
                box = (max(0, min(xs) - 4), max(0, min(ys) - 4), min(len(rows[0]), max(xs) + 5),
                       min(len(rows), max(ys) + 5))
                R.render(rows, path, coll, box=box)


# --- the porter's step and the command line -------------------------------------------------------
def _bytes(path):
    with open(path, "rb") as f:
        data = f.read()
    return data[0x200:] if len(data) % 0x8000 == 0x200 else data


class ModBuilder(Builder):
    """The porter's build for any mod: a new map copies a vanilla room only where its layout still
    is vanilla's (a mod may reuse layout numbers for rooms of its own)."""
    same_layout_share = 0.5
    chest_flags = (300, 1023)    # the PR keeps 1024 treasure flags; its own chests use 0-272

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        # a list's last map can run into the free space after it (RotDS's map 510: 357 "chests" of FF bytes)
        for d in self.tables.values():
            for k in ("npcs", "chests"):
                d[k] = [r for r in d[k] if r.get("raw") != "ff" * (len(r.get("raw", "")) // 2)]
            for k in ("events", "exits"):
                d[k] = [r for r in d[k] if (r.get("x"), r.get("y")) != (255, 255) and
                        not any(t == (255, 255) for t in r.get("tiles", []))]


def port(mod_path, out, log=print, vanilla_path=None, name="mod", prev_path=None, build=True, events=True,
         shots=False):
    """The map step of a port: locate the mod's map tables, diff them against vanilla's, and (with
    `build`) write its new and changed rooms into the Magicite folder `out` (report: out/mod_maps.json).
    Returns (Tables, locate report, diff)."""
    mod, van = _bytes(mod_path), _bytes(vanilla_path or P.VANILLA_ROM)
    t, rep = locate(mod, van, name=name)
    d = diff(mod, t, van)
    new = new_maps(mod, t)
    for line in summary(rep, d, new):
        log(line)
    if not build:
        return t, rep, d
    if not new and not any(v["kind"] in ("cells", "room") for v in d.values()):
        log("maps: nothing to build")
        return t, rep, d
    ev = event_rom(mod_path, t) if events else None
    b = ModBuilder(mod, t, out, ev=ev, prev_path=prev_path, log=log, changed=d)
    b.mod_name = name
    b.table_report = rep
    b.build(shots=shots)
    return t, rep, d, b


def report_rows(rep, d, new):
    """The locate report and diff as JSON."""
    return {"tables": rep, "new_maps": new,
            "vanilla_maps": {str(m): {k: v for k, v in r.items() if not k.startswith("_")} for m, r in d.items()
                             if r["kind"] != "same"}}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("rom")
    ap.add_argument("--vanilla", default=None)
    ap.add_argument("--json", help="write the tables and the diff here")
    ap.add_argument("--build", metavar="OUT", help="build the maps into this Magicite folder")
    ap.add_argument("--name", default="mod")
    ap.add_argument("--no-events", action="store_true", help="no entrance tile commands or event warps")
    ap.add_argument("--shots", action="store_true", help="PNGs of the built rooms (OUT/map_shots)")
    a = ap.parse_args(argv)
    res = port(a.rom, a.build, vanilla_path=a.vanilla, name=a.name, build=bool(a.build), events=not a.no_events,
               prev_path=os.path.join(a.build, "mod_maps.json") if a.build else None, shots=a.shots)
    t, rep, d = res[:3]
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(report_rows(rep, d, new_maps(_bytes(a.rom), t)), f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
