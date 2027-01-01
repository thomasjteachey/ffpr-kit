"""Bind a mod's field events to the triggers of its ported rooms unattended (docs/event-bindings.md "Automatic
binding"). A blind port (port.py --rom) runs it after the map and dialogue steps:

    python tools/event_autobind.py MOD.sfc --out mods/<Mod> --name <Mod>

1. Finds the mod's event tables (event_layout.discover), widens the decoder's code ranges to every bank its events
   jump into (event_layout.grow_code_ranges: a mod's events often live in banks vanilla keeps data in) and lists its
   changed triggers (event_port.inventory).
2. Adds what the port's rooms lack (Spawner): an NPC for a changed NPC trigger with no PR NPC near it, a step-on
   trigger for a changed tile, and the NPCs a bound scene moves, shows or hides; an added NPC is hidden by its room's
   load script until a scene sets its SNES show bit (unless a new game starts with it set).
3. Proposes PR rooms and triggers for them (event_bindings.suggest), in the mod's own rooms where it has them
   (mod_maps.json: its new maps, and vanilla rooms it rebuilt, which keep no PR room) and vanilla's pairs elsewhere.
4. Approves only confident proposals (`confident`): one PR trigger left after rooms that are another place's
   lookalike or another world's are set aside, claimed by no other trigger, and every warp the scene makes lands on
   one PR arrival point (a warp to the parent map lands outside the place's world-map entrance). A trigger the mod removed has its PR scene switched off where one confident PR trigger
   stands at its spot.
5. Stages each approved scene on its own (event_bindings.stage), so one that doesn't translate leaves the rest.
   The mod's flags come from the PR's free ranges (flag_ranges). Stubs of the classes in COSMETIC become Nops (each is reported); any other stub keeps the scene out.
6. Writes the scenes into the port's folder and <out>/event_bindings.json: the approved manifest, the trigger
   switch-offs and every trigger left unbound with its reason. Script ids are kept from one port to the next.
"""
import argparse
import collections
import copy
import json
import os
import re
import sys
from pathlib import Path

import event_bindings as EB
import event_layout as EL
import event_port as EP
import event_translate as T
import snes_events as E
import snes_maps as SM
from prkit import data, magicite

COSMETIC = frozenset({"sound", "screen", "camera"})   # stub classes a scene plays without (Nops, each reported)
COSMETIC_COMMANDS = frozenset({"obj_palette"})        # and stubbed commands of other classes (an NPC's colours)
FIRST_SCRIPT_ID = 20000                               # script.csv ids of bound scenes (vanilla's end below 1000)
REPORT = "event_bindings.json"
MAP_PATH = EB.MAP_PATH
SYSCALL_CLASS = {row[1]: row[5] for row in E.VANILLA}
SYSCALL_CLASS.update({name: "vehicle" for name in E.VEHICLE_NAMES.values()})


# --- the mod's ROM and rooms ----------------------------------------------------------------------------------------
def load_rom(path, name, dialect="us"):
    """The mod's ROM for the event decoder, its event tables found from the field code (event_layout.discover)."""
    rom = E.Rom(Path(path), getattr(E, f"{dialect.upper()}_DIALECT"), E.Tables(), name=name)
    report = EL.discover(rom)
    if report["selected"] is None:
        raise ValueError("event tables not found: " + "; ".join(report["problems"]))
    rom.tables = E.Tables(**report["selected"])
    rom.code_banks = EL.grow_code_ranges(rom)       # its scripts in banks of their own, reached by calls
    rom.dialog_choices = E.dialog_choices(rom)
    return rom


class ModRooms:
    """The PR rooms of a ported mod's SNES maps (its mod_maps.json): a new map's own rooms (PR = SNES + (dx, dy)),
    none for a vanilla map it rebuilt as a room the PR doesn't have, vanilla's pairs (snes_maps) for the rest."""

    def __init__(self, out):
        self.out = out
        path = os.path.join(out, "mod_maps.json")
        doc = T.read_json(path) if os.path.exists(path) else {"maps": {}, "changed": {}}
        self.rooms, self.new = {}, {}
        for m, row in doc.get("maps", {}).items():
            self.new[int(m)] = [SM.Match(r["pr_map"], r["pr_id"], r["dx"], r["dy"], "mod-" + r["kind"],
                                         0, 0, 0, 0, 0, 0) for r in row.get("rooms", [])]
            for r in row.get("rooms", []):
                self.rooms[r["pr_map"]] = (r["group"], "Map_" + r["group"][len("map_"):])
        self.gone = {int(m) for m, v in doc.get("changed", {}).items() if v.get("kind") == "room"}

    def matches(self, m):
        if m in self.new:
            return self.new[m]
        if m in self.gone:
            return []
        return SM.pr_maps(m)

    def offset(self, m, pr_map):
        return next(((mt.dx, mt.dy) for mt in self.matches(m) if mt.pr == pr_map), None)


FLAGS = "event_flags.json"   # a port's own FlagAlloc file (event_translate.FlagAlloc): the PR flags of the mod's bits


def flags_file(out, prev_dir=None):
    """The port folder `out`'s FlagAlloc file (FLAGS), started from the last port's (`prev_dir`'s) when `out` has none
    yet, so a bit keeps its flag from one build to the next. A port without a profile's own FlagAlloc file
    (snes_event_alloc: a one-button port) gives every step that needs a mod bit's flag this one, the binder's, so
    they agree (event_translate.story_flag)."""
    path = os.path.join(out, FLAGS)
    prev = os.path.join(prev_dir, FLAGS) if prev_dir else None
    if not os.path.exists(path) and prev and os.path.exists(prev):
        import shutil
        os.makedirs(out, exist_ok=True)
        shutil.copyfile(prev, path)
    return path


def flag_ranges(out):
    """The PR flags the mod's own bits take: the PR's free scenario flags (event_translate.FREE_FLAG_RANGES), then
    the treasure flags 512-767 above the port's new chests' (mod_maps.json's flag_id, given out from 300)."""
    path = os.path.join(out, "mod_maps.json")
    doc = T.read_json(path) if os.path.exists(path) else {}
    chests = [c.get("flag_id") or 0 for m in doc.get("maps", {}).values() for c in m.get("chests", [])]
    first = max([511] + chests) + 1
    return T.FREE_FLAG_RANGES + ((("TreasureFlag3", first - 512, 255),) if first <= 767 else ())


def battle_parties(rom_path, out):
    """The translator's `party_lookup` for a port: a formation the mod left as vanilla's fights vanilla's PR party
    (False: the translator's own idmap.party); one the mod changed fights the first party the porter made for it
    (port_encounters.party_ids in the port's monster_party.csv), or None when it made none (the scene stays out:
    vanilla's party would put the wrong monsters on, or none the port draws)."""
    import csv
    import ff6snes as S
    import port_encounters as PE
    import prdata as P
    mod, van = S.rom_bytes(rom_path), S.rom_bytes(P.VANILLA_ROM)
    path = os.path.join(out, "master", "Assets", "GameAssets", "Serial", "Data", "Master", "monster_party.csv")
    rows = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = {int(r["id"]) for r in csv.DictReader(f) if r.get("id", "").lstrip("-").isdigit()}

    def lookup(f):
        a = PE.FORMATIONS + 15 * f
        if f >= 576 or mod[a:a + 15] == van[a:a + 15]:
            return False
        made = PE.party_ids(f, rows)
        return made[0] if made else None
    return lookup


EVENT_BATTLES = ("battle", "battle_nogameover")


def event_parties(rom_path, name, encounters, log=print, dialect="us"):
    """{"monster_party": ids}: a party for each formation the mod's own event battles fight (4D/4C packs in its
    walked event code) that the mod changed and no random set needed, made by the encounter porter
    (EncounterPorter.party_for: first_party_id, 2000 + f, on vanilla's party's look and battle script). The porter
    runs it before writing its tables; battle_parties then points the bound scenes at these parties."""
    import idmap
    import ff6snes as S
    import port_chests as C
    import port_encounters as PE
    import prdata as P
    prefix = re.sub(r"[^a-z0-9]", "", name.lower()) or "mod"
    rom = load_rom(rom_path, f"{prefix}_events", dialect)
    prog = E.Program(rom).walk_all()
    formations = set()
    for ins in prog.code.values():
        if ins.name in EVENT_BATTLES and isinstance(ins.args, dict) and "pack" in ins.args:
            a = C.PACK2 + 4 * ins.args["pack"]
            formations.add((rom.data[a] | rom.data[a + 1] << 8) & 0x7FFF)
    mod, van = S.rom_bytes(rom_path), S.rom_bytes(P.VANILLA_ROM)
    made, why = set(), collections.Counter()
    for f in sorted(formations):
        a = PE.FORMATIONS + 15 * f
        if f >= 576 or mod[a:a + 15] == van[a:a + 15]:
            continue
        if PE.party_ids(f, encounters.mp.rows):
            why["a random set's party"] += 1
            continue
        template = encounters.vmp.rows.get(idmap.party(f))
        if template is None or not PE.formation(encounters.mod, f):
            why["no vanilla party or no monsters"] += 1
            continue
        made.add(encounters.party_for(f, template))
    log(f"event battles: {len(formations)} formations; {len(made)} changed ones get a party of their own"
        + "".join(f"; {n} {w}" for w, n in sorted(why.items())))
    return {"monster_party": made}


def dialog_hook(path):
    """The porter's dialogue index as the translator's dialog hook (event_translate.index_dialog_hook)."""
    return T.index_dialog_hook(path)


def mod_translator(base, rooms):
    """`base` placing tiles of the mod's own rooms by their offsets (ModRooms), not vanilla's pairs, with the PR's own
    50% roll for BD (native_random_jump)."""
    class ModTranslator(base):
        native_random_jump = True

        def room_offset(self, m, pr_map):
            if m in rooms.new:
                return rooms.offset(m, pr_map)
            return super().room_offset(m, pr_map)

        def same_room_ok(self, m):
            return m not in rooms.new and super().same_room_ok(m)

        def local(self, x, y):
            if self.snes_map in rooms.new and self.pr_map is not None:
                off = rooms.offset(self.snes_map, self.pr_map)
                if off is not None:
                    return x + off[0], y + off[1]
            return super().local(x, y)
    return ModTranslator


# --- deciding -------------------------------------------------------------------------------------------------------
def _plain(room):
    return not room["lookalike"] and not room["cross"]


def claims(rows):
    """{PR target key: [(distance, source key)]}: every changed trigger proposing that PR trigger."""
    out = collections.defaultdict(list)
    for row in rows:
        for c in row["candidates"]:
            out[EB._target_key(c["target"])].append((c.get("distance", 0), EB._source_key(row["source"])))
    return out


def confident(row, claimed=None):
    """([PR target], None) for the triggers the row can be bound to with confidence, else (None, why). One room of the
    mod can be several of the PR's (a train's car before and after a scene): the trigger at the same spot of each. A PR
    trigger other triggers propose too goes to the one standing nearest it (`claimed`: claims()), if just one does."""
    status = row["status"]
    if status in ("removed", "undecoded"):
        return None, status
    plain = {r["room"] for r in row["rooms"] if _plain(r)}
    if not plain:
        return None, "no PR room (only lookalikes or another world's)" if row["rooms"] else "no PR room"
    cands = [c for c in row["candidates"] if c["target"]["room"] in plain]
    if row["source"]["kind"] != "entrance" and len(cands) > 1:
        best = min(c.get("distance", 0) for c in cands)
        cands = [c for c in cands if c.get("distance", 0) == best]
    if not cands:
        return None, "no PR trigger at its spot" + (" (only in lookalike rooms)" if row["candidates"] else "")
    if len(cands) > 1 and (row["source"]["kind"] == "entrance" or len({c["target"]["room"] for c in cands}) < len(cands)):
        return None, f"{len(cands)} PR triggers fit ({', '.join(sorted({c['target']['room'] for c in cands}))})"
    out = []
    for c in cands:
        target = c["target"]
        if any(EB._target_key(o["target"]) == EB._target_key(target) for o in row["conflicts"]):
            others = [d for d, k in (claimed or {}).get(EB._target_key(target), ())
                      if k != EB._source_key(row["source"])]
            if claimed is None or not others or min(others) <= c.get("distance", 0):
                continue
        out.append(target)
    return (out, None) if out else (None, "its PR trigger is claimed by another trigger too")


def confident_arrivals(row):
    """([approved arrival], None) when every warp the scene makes has one PR point, else (None, why)."""
    out = []
    for a in row["arrivals"]:
        cands = a["candidates"]
        paired = [c for c in cands if c["paired_scene"]]
        plain = [c for c in cands if _plain(c["map"])]
        there = [c for c in plain if c["distance"] == 0]
        first = [c for c in there if c["target"]["room"] == there[0]["target"]["room"]]     # (of twin rooms the first: best match first)
        pick = (paired if len(paired) == 1 else cands if len(cands) == 1
                else first if len(first) == 1
                else plain if len(plain) == 1 else [])
        if len(pick) != 1:
            return None, f"warp to SNES {tuple(a['source'])}: {len(cands)} PR points fit" if cands else \
                f"warp to SNES {tuple(a['source'])}: no PR arrival point"
        c = pick[0]
        out.append({"source": a["source"], "target": c["target"]})
    return out, None


def script_name(prefix, source, twin=None):
    """The scene of a trigger; `twin`: the further PR room it is bound in too."""
    sel = source["selector"]
    tail = "e" if source["kind"] == "entrance" else source["kind"][0] + "_".join(map(str, (sel or [])[:2]))
    return f"sc_{prefix}_m{source['map']}_{tail}{'_' + twin.removeprefix('Map_') if twin else ''}".lower()


def _removal_targets(rows, index, rooms, vanilla_prog):
    """{source key: [PR trigger]} for the triggers the mod removed: the one PR trigger of the vanilla trigger's spot in
    each room the mod still uses, claimed by no other."""
    spots = {(m, kind, tuple(d.values()) if isinstance(d, dict) else d): d
             for _, kind, m, d in vanilla_prog.entries}
    out, why = {}, {}
    map_rows = index.map_rows()
    for row in rows:
        if row["status"] != "removed" or row["source"]["kind"] == "entrance":
            continue
        s = row["source"]
        sel = s["selector"]
        detail = {"x": sel[0], "y": sel[1]} if s["kind"] == "npc" else list(sel)
        src = {"kind": s["kind"], "source_detail": detail}
        found = []
        for match in rooms.matches(s["map"]):
            if match.pr not in index.rooms or match.lookalike or match.cross:
                continue
            try:
                found += [c for c in EB._triggers(src, match, index, map_rows) if c.get("distance", 0) == 0]
            except FileNotFoundError:
                continue
        key = EB._source_key(s)
        if found and len({c["target"]["room"] for c in found}) == len(found):
            out[key] = [c["target"] for c in found]
        else:
            why[key] = "no PR trigger at its spot" if not found else f"{len(found)} PR triggers at its spot"
    return out, why


# --- entities the PR room lacks --------------------------------------------------------------------------------------
STANDIN_LOOK = 51            # a PR townsperson (the guard) for an SNES sprite the PR has no look for
FIRST_ENTITY_ID = 5000       # entity / Tiled object ids of added objects (the PR's own stay far below)
SPAWN_NPC, SPAWN_TILE = "KitNPC_%d_%d", "KitTile_%d_%d_%d"
EMPTY = frozenset({"PointIn", "MapRange", "MoveArea", "TileAnimRegion"})   # objects a step-on trigger may share a cell with


def npc_records(rom, m):
    """{NPC index: its record (x, y, sprite, direction, no_face, show bit)} of SNES map m (the decoder's tables)."""
    t, d = rom.tables, rom.data
    w = lambda o: d[o] | d[o + 1] << 8
    out = {}
    for n, o in enumerate(range(w(t.npc_ptrs + 2 * m), w(t.npc_ptrs + 2 * m + 2), 9)):
        r = d[t.npc_data + o:t.npc_data + o + 9]
        out[n] = {"x": r[4] & 0x7F, "y": r[5] & 0x3F, "sprite": r[6], "direction": r[8] & 3, "no_face": r[4] >> 7,
                  "bit": 0x300 + ((r[3] >> 1) << 3 | (r[2] >> 6) | (r[3] & 1) << 2)}
    return out


def show_bits(rom, prog):
    """(bits on at a new game, bits some reachable event sets, bits some reachable event clears) of the NPC range."""
    init = {0x300 + 8 * i + k for i in range(0x80) for k in range(8) if rom.data[E.NPC_INIT_TABLE + i] >> k & 1}
    sets, clears = set(), set()
    for ins in prog.code.values():
        if ins.name in ("bit_set", "bit_clear") and isinstance(ins.args.get("bit"), tuple):
            (sets if ins.args["bit"][1] else clears).add(ins.args["bit"][0])
    return init, sets, clears


class Spawner:
    """NPCs and step-on tiles a mod's changed triggers and bound scenes need that their PR room lacks, added to the
    room's entity_default (staged on the MagiciteMod, so event_bindings sees them as the room's own). An NPC goes in
    each PR room of its SNES map (not another place's lookalike or another world's) where its spot can be walked
    on; it is shown as its SNES show bit says (hide_ops). The translator finds it through `created`."""

    def __init__(self, rom, prog, rooms, mod, index_factory, looks):
        self.rom, self.prog, self.rooms, self.mod = rom, prog, rooms, mod
        self.index_factory = index_factory
        self.looks = looks
        self.created = {}                 # (PR room, SNES map, NPC) -> entity id
        self.tiles = {}                   # (PR room, SNES map, x, y) -> entity id
        self.items = collections.defaultdict(list)   # PR room -> [(SNES map, NPC, show bit, entity id)]
        self.used = collections.defaultdict(set)     # PR room -> ids its entity files use
        self.init, self.sets, self.clears = show_bits(rom, prog)
        self.skipped = collections.Counter()
        self._records = {}

    def records(self, m):
        if m not in self._records:
            self._records[m] = npc_records(self.rom, m)
        return self._records[m]

    def index(self):
        return self.index_factory()

    def rooms_for(self, index, m, x, y):
        """([(PR room, its tile)], None) of SNES map m's tile: its one plain PR room (not another place's lookalike or
        another world's), or of several those drawing the tile walkable (a split SNES map has one, a room the PR keeps
        once per scene each of them); else (None, why)."""
        found = []
        for match in self.rooms.matches(m):
            if match.pr in index.rooms and not match.lookalike and not match.cross:
                found.append((match.pr, (x + match.dx, y + match.dy)))
        found = list(dict.fromkeys(found))
        if len(found) > 1:
            found = [(r, (sx, sy)) for r, (sx, sy) in found
                     if any((sx + a, sy + b) in SM.pr_walkable(r) for a in (-1, 0, 1) for b in (-1, 0, 1))]
        if found and len({r for r, _ in found}) == len(found):
            return found, None
        return None, ("no PR room" if not found else f"{len(found)} PR rooms")

    def _ids(self, index, room):
        if room not in self.used:
            for asset in index.entity_files(room):
                for _, o in index.objects(room, asset):
                    self.used[room].add(o.get("id"))
                    self.used[room].add(EB._properties(o).get("entity_id"))
        return self.used[room]

    def _occupied(self, index, room, spot, near, entities=True):
        """Whether an object of the room (an entity with an id, or with entities=False any object that isn't an
        area: EMPTY) stands within `near` tiles of `spot`."""
        for asset in index.entity_files(room):
            for _, o in index.objects(room, asset):
                if o.get("name") in EMPTY or (entities and not EB._properties(o).get("entity_id")):
                    continue
                if EB._distance(EB._tile(o), spot) <= near:
                    return True
        return False

    def _add(self, index, room, obj):
        path = index.path(room, "entity_default")
        doc = json.loads(self.mod.assets[path][1]) if path in self.mod.assets else index.load(path)
        groups = [g for g in doc.get("layers", []) if g.get("type") == "objectgroup"]
        kind = next(q["value"] for q in obj["properties"] if q["name"] == "object_type")
        g = next((g for g in groups if any(q["name"] == "object_type" and q["value"] == kind
                                          for o in g.get("objects") or [] for q in o.get("properties", []))),
                 groups[0] if groups else None)
        if g is None:
            raise ValueError(f"{room}: entity_default has no object layer")
        g.setdefault("objects", []).append(obj)
        if "nextobjectid" in doc:
            doc["nextobjectid"] = max(doc["nextobjectid"], obj["id"] + 1)
        key = self.mod.assets[path][0] if path in self.mod.assets else None
        if key is None and not os.path.exists(self.mod.data.asset_path(*path)):
            key = f"{room}/entity_default"
        self.mod.asset(*path, doc, key=key)
        index.entities.pop(path, None)

    def _free(self, index, room):
        used = self._ids(index, room)
        eid = next(i for i in range(FIRST_ENTITY_ID, FIRST_ENTITY_ID + 10000) if i not in used)
        used.add(eid)
        return eid

    def npc(self, index, m, n, room=None, spot=None):
        """Add SNES map m's NPC n (in `room` at `spot`, else the rooms rooms_for names) -> its entity id (the first
        room's), or None with the reason counted in `skipped`."""
        rec = self.records(m).get(n)
        if rec is None:
            self.skipped["no NPC record"] += 1
            return None
        if room is None:
            found, why = self.rooms_for(index, m, rec["x"], rec["y"])
            if found is None:
                self.skipped["NPC: " + why] += 1
                return None
            return next((e for e in [self.npc(index, m, n, *there) for there in found] if e is not None), None)
        if (room, m, n) in self.created:
            return self.created[(room, m, n)]
        if (rec["x"], rec["y"]) == (0, 0) or rec["no_face"]:
            self.skipped["NPC a scene places itself (0, 0) or a decoration"] += 1
            return None
        bit = rec["bit"]
        if bit not in self.init and bit not in self.sets:
            self.skipped["NPC never shown (its show bit is never set)"] += 1
            return None
        if self._occupied(index, room, spot, 0):
            self.skipped["NPC: another entity on its spot"] += 1
            return None
        eid = self._free(index, room)
        looks = self.looks.get(rec["sprite"]) or (STANDIN_LOOK,)
        self._add(index, room, EB.npc_object(spot[0], spot[1], eid, looks[0], EB.SNES_DIRECTION[rec["direction"]], 0,
                                             SPAWN_NPC % (m, n)))
        self.created[(room, m, n)] = eid
        # shown from the start unless its bit starts clear (a bit a scene clears later can't start set on a PR flag)
        if bit not in self.init:
            self.items[room].append((m, n, bit, eid))
        return eid

    def tile(self, index, m, x, y, entry):
        """A trigger (no script yet) for SNES map m's event tile (x, y) running `entry`, where its PR rooms have none: to
        step on, or to examine (event_bindings.tile_object) -> [(PR room, entity id)] or [(None, why)]."""
        found, why = self.rooms_for(index, m, x, y)
        return [self._tile(index, m, x, y, entry, *there) for there in found] if found else [(None, why)]

    def _tile(self, index, m, x, y, entry, room, spot):
        if (room, m, x, y) in self.tiles:
            return room, self.tiles[(room, m, x, y)]
        if self._occupied(index, room, spot, 0, entities=False):
            return None, "another object on its spot"
        eid = self._free(index, room)
        self._add(index, room, EB.tile_object(self.prog, entry, x, y, *spot, eid, 0, SPAWN_TILE % (m, x, y)))
        self.tiles[(room, m, x, y)] = eid
        return room, eid

    def scene_npcs(self, index, translator_class, m, room, layer, entry, mode):
        """Add the NPCs of SNES map m a scene starting at `entry` moves, shows or hides that `room` has no entity
        for (bound or not, the scene needs them) -> how many were added."""
        probe = translator_class(self.rom, "probe", snes_map=m, prog=self.prog, pr_map=room)
        probe.layers = layer
        added = 0
        for n in sorted({i.args["obj"] - 0x10 for i in T.scene(self.prog, entry, mode)
                         if isinstance(i.args.get("obj"), int) and 0x10 <= i.args["obj"] < 0x30}):
            if (room, m, n) in self.created or probe.npc_entity(n) is not None:
                continue
            rec = self.records(m).get(n)
            off = self.rooms.offset(m, room) if m in self.rooms.new else probe.room_offset(m, room)
            if rec is None or off is None:
                continue
            if self.npc(index, m, n, room, (rec["x"] + off[0], rec["y"] + off[1])) is not None:
                added += 1
        return added

    def drop_unbound_tiles(self, index, bound):
        """Take the added step-on triggers no scene was bound to back out of their rooms."""
        gone = {(room, eid) for (room, *_), eid in self.tiles.items() if (room, eid) not in bound}
        for room in sorted({r for r, _ in gone}):
            path = index.path(room, "entity_default")
            doc = json.loads(self.mod.assets[path][1])
            for g in doc.get("layers", []):
                if g.get("objects"):
                    g["objects"] = [o for o in g["objects"] if (room, o.get("id")) not in gone]
            self.mod.asset(*path, doc, key=self.mod.assets[path][0])
            index.entities.pop(path, None)
        self.tiles = {k: v for k, v in self.tiles.items() if (k[0], v) not in gone}
        return len(gone)

    def hide_ops(self, index, base, alloc):
        """Wrap each room's load script with the hides of its added NPCs whose show bit starts clear (hidden while
        it is clear: event_bindings.visibility_ops) -> {room: why not} for rooms with no load script."""
        problems = {}
        map_rows = index.map_rows()
        for room, items in sorted(self.items.items()):
            row = map_rows.get(room)
            try:
                native = index.entrance(room, row[1]) if row else None
            except FileNotFoundError:
                native = None
            if not native:       # its NPCs stay shown
                problems[room] = "no load script in the room's folder"
                continue
            name = native["asset"]
            path = index.path(room, name)
            current = json.loads(self.mod.assets[path][1]) if path in self.mod.assets else index.load(path, staged=False)
            t = base(self.rom, name, snes_map=items[0][0], alloc=alloc, prog=self.prog, pr_map=room)
            try:
                ops, hidden = EB.visibility_ops(t, items, untied_shown=False)   # its bit starts clear: shown once set
            except ValueError as error:          # no PR flag left for a show bit
                problems[room] = str(error)
                continue
            if not ops:
                continue
            label = t.graft(current, callable_=True)
            sc = t.assemble(name, [T.lab("Main")] + ops + [T.op("Call", i=["@" + label], comment="the room's own load")]
                            + [T.op("Exit")], t.blocks)
            sc.update({k: current[k] for k in ("SystemFlag", "Title") if k in current})
            errors = T.check(sc)
            if errors and any(e.endswith(" operands") for e in T.check(current)):
                errors = [e for e in errors if not e.endswith(" operands")]   # the room's own short operand lists
            if errors:
                problems[room] = ", ".join(errors)
                continue
            key = self.mod.assets[path][0] if path in self.mod.assets else None
            if key is None and not os.path.exists(self.mod.data.asset_path(*path)):
                key = f"{room}/{name}"
            self.mod.asset(*path, sc, key=key)
        return problems


# --- staging --------------------------------------------------------------------------------------------------------
def nop_cosmetic(draft, allow=COSMETIC):
    """A draft whose only blockers are stubs of `allow`'s classes -> (the draft with those stubs as Nops, [notes]);
    else (None, [the blockers that keep it out])."""
    keep, notes = [], []
    for b in draft.blockers:
        m = re.match(r"(\w+): stub:(\w+)", b)
        if m and (m[1] in allow or m[2] in COSMETIC_COMMANDS):
            notes.append(b)
            continue
        m = re.search(r": SNES:(\w+)", b)
        if m and (SYSCALL_CLASS.get(m[1]) in allow or m[1] in COSMETIC_COMMANDS):
            continue
        keep.append(b)
    if keep:
        return None, keep
    scripts = []
    for room, name, script in draft.scripts:
        out = dict(script)
        ops = []
        for o in script["Mnemonics"]:
            vals = o.get("operands", {}).get("sValues") or ()
            if o["mnemonic"] == "SysCall" and vals and str(vals[0]).startswith("SNES:"):
                o = dict(o, mnemonic="Nop", comment=f"{vals[0]} {o.get('comment', '')}".strip())
                o["operands"] = dict(o["operands"], sValues=[""] + list(vals[1:]))
            ops.append(o)
        out["Mnemonics"] = ops
        scripts.append((room, name, out))
    return EP.SceneDraft(scripts, [], draft.review + [f"Nop: {n}" for n in notes]), notes


def cosmetic_nops(draft):
    """event_bindings.stage's `drafts` hook: the draft with its cosmetic stubs as Nops (nop_cosmetic), or as it was
    with only its other blockers left when those keep it out."""
    out, kept = nop_cosmetic(draft)
    return out if out is not None else EP.SceneDraft(draft.scripts, kept, draft.review)


def _with_rows(game_data, out, names):
    """TableEdits of `names` holding the port folder's own rows (its new maps' map / map_script / script rows), so
    the binder sees the mod's rooms; rows read from the folder are not written again."""
    import csv
    tables = {}
    for name in names:
        t = magicite.TableEdit(game_data.table(name))
        path = os.path.join(out, "master", *data.MASTER_PATH.split("/"), name + ".csv")
        if os.path.exists(path):
            with open(path, encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    t.rows[int(r[t.columns[0]])] = {c: r.get(c, "") for c in t.columns}
        tables[name] = t
    return tables


def _flush(mod, out, keys_name="event_bindings"):
    """Write the staged assets into the port's folder: files in place, and a key only for an asset no keys file of
    its group lists yet; new script rows merged into its script.csv."""
    import snes_rooms as R
    listed = {}
    for (group, container), (key, content) in sorted(mod.assets.items()):
        path = os.path.join(out, group, *container.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        if group not in listed:
            listed[group] = set()
            kdir = os.path.join(out, group, "keys")
            for fn in os.listdir(kdir) if os.path.isdir(kdir) else ():
                listed[group].update(T.read_json(os.path.join(kdir, fn)).get("values", []))
        stem = os.path.splitext(container)[0]
        if stem not in listed[group]:
            R.add_keys(out, group, keys_name, [(key, stem)])
            listed[group].add(stem)
    t = mod.tables.get("script")
    if t is not None and t.changed:
        R.add_rows(out, "script", [t.rows[i] for i in sorted(t.changed)])


def _disable(index, target):
    """Switch a PR trigger's scene off (it no longer starts anything): the path of its edited entity file."""
    room, asset = target["room"], target["asset"]
    objs = [(layer, o) for layer, o in index.objects(room, asset) if o.get("id") == target["object_id"]]
    if len(objs) != 1:
        raise ValueError(f"{room}/{asset}: object {target['object_id']} not found once")
    for prop in objs[0][1]["properties"]:
        if prop["name"] == "script_id":
            prop["value"] = 0
        elif prop["name"] == "action_id":
            prop["value"] = 0
    return index.path(room, asset)


def bind(rom_path, out, name, *, dialect="us", log=print, dialogue=None, songs=None, vanilla="us", prev_dir=None,
         native_events=()):
    """Bind the mod's triggers in the port folder `out` (its maps already there). `prev_dir`: the last port's folder,
    whose report and flag table keep script ids and flags (default: `out` itself). -> the report."""
    prefix = re.sub(r"[^a-z0-9]", "", name.lower()) or "mod"
    prev_dir = prev_dir or out
    rom = load_rom(rom_path, f"{prefix}_events", dialect)
    prog = E.Program(rom).walk_all()
    base_rom = E.load(vanilla)
    base_prog = E.Program(base_rom).walk_all()
    inventory = EP.inventory(base_rom, rom, programs=(base_prog, prog))
    rooms = ModRooms(out)
    T.add_map_root(out)
    if songs and os.path.isdir(songs):
        T.use_mod_songs(songs)
    game = data.GameData()
    tables = _with_rows(game, out, ("map", "map_script", "script"))
    prev_path = os.path.join(prev_dir, REPORT)
    prev = T.read_json(prev_path) if os.path.exists(prev_path) else {}
    if os.path.exists(os.path.join(out, REPORT)) and os.path.abspath(prev_dir) == os.path.abspath(out):
        raise ValueError(f"{out} is bound already: port the mod again (port.py) and bind the fresh folder")
    ids = {k: v for k, v in prev.get("script_ids", {}).items()}
    alloc = T.FlagAlloc(flags_file(out, prev_dir), ranges=flag_ranges(out))
    hook = dialog_hook(dialogue)
    mod = magicite.MagiciteMod(out, game, keys_name="event_bindings")
    mod.tables.update(tables)
    for t in tables.values():
        t.changed = set()

    def index_now():
        return EB.RoomAssets(game, rooms.rooms, out, mod.assets, mod.tables)

    spawner = Spawner(rom, prog, rooms, mod, index_now, T.sprite_assets(base_rom))
    Base = mod_translator(T.Translator, rooms)
    Base.created = spawner.created
    Base.party_lookup = staticmethod(battle_parties(rom_path, out))
    # the NPCs and event tiles of changed triggers their PR room lacks: added, so the review finds them
    index = index_now()
    native_events = set(native_events)
    native = [source for source in inventory["triggers"]
              if (source["map"], source["source_entry"]) in native_events]
    inventory["triggers"] = [source for source in inventory["triggers"] if source not in native]
    first = EB.suggest(inventory, prog, index, map_matches=rooms.matches)
    spawn_why = collections.Counter()
    for row in first["entries"]:
        s = row["source"]
        if row["status"] in ("removed", "undecoded") or row["candidates"] or s["kind"] == "entrance":
            continue
        if s["kind"] == "npc":
            spawner.npc(index, s["map"], s["source_detail"]["npc"])
        else:
            for room, why in spawner.tile(index, s["map"], *s["source_detail"], E.parse_addr(s["source_entry"])):
                if room is None:
                    spawn_why["tile: " + why] += 1
    spawn_why.update(spawner.skipped)
    log(f"events: added {len(spawner.created)} NPCs and {len(spawner.tiles)} event tiles their PR rooms lack")
    index = index_now()
    review = EB.suggest(inventory, prog, index, map_matches=rooms.matches)
    bound, left, notes = [], [], {}

    def make(program, source, decision):
        return Base(rom, decision["script_name"], snes_map=source["map"], alloc=alloc, dialog=hook, prog=program,
                    pr_map=decision["target"]["room"])

    used_ids = set(ids.values())
    actors = 0
    claimed = claims(review["entries"])
    for row in review["entries"]:
        key = EB._source_key(row["source"])
        targets, why = confident(row, claimed)
        if targets is None:
            if row["status"] != "removed":
                left.append({"source": row["source"], "why": why})
            continue
        arrivals, why = confident_arrivals(row)
        if arrivals is None:
            left.append({"source": row["source"], "why": why})
            continue
        for target in targets:
            twin = target["room"] if target is not targets[0] else None
            decision = {"target": target, "script_name": script_name(prefix, row["source"], twin), "arrivals": arrivals}
            if row["source"]["kind"] != "entrance":
                if (own := f"{key} {twin}" if twin else key) not in ids:
                    ids[own] = next(i for i in range(FIRST_SCRIPT_ID, FIRST_SCRIPT_ID + 100000) if i not in used_ids)
                    used_ids.add(ids[own])
                decision["script_id"] = ids[own]
            manifest = {"schema": EB.SCHEMA, "rom_sha256": inventory["rom_sha256"],
                        "base_sha256": inventory["base_sha256"], "entries": [{"source": row["source"], "decision": decision}]}
            s = row["source"]
            # the scene's actors the room lacks (NPCs it moves, shows or hides)
            actors += spawner.scene_npcs(index_now(), Base, s["map"], target["room"],
                                         target.get("asset", "entity_default") if s["kind"] != "entrance"
                                         else "entity_default", E.parse_addr(s["source_entry"]), s["mode"])
            try:
                review_notes = EB.stage(mod, inventory, manifest, prog, rooms=rooms.rooms, package_root=out,
                                        make_translator=make, drafts=cosmetic_nops)
            except (ValueError, KeyError, StopIteration) as error:
                left.append({"source": row["source"], "why": "translation: " + str(error).split("\n", 1)[-1][:300]})
                continue
            notes.update(review_notes)
            bound.append({"source": row["source"], "decision": decision})
    taken = {EB._target_key(b["decision"]["target"]) for b in bound}
    dropped = spawner.drop_unbound_tiles(index_now(), {(t[0], t[2]) for t in taken})
    # triggers the mod removed: the PR's vanilla scene there switched off (unless a bound trigger took the object)
    removals, unremoved = _removal_targets(review["entries"], index_now(), rooms, base_prog)
    off = []
    edits = set()
    idx2 = index_now()
    for key, target in ((k, t) for k, ts in sorted(removals.items()) for t in ts):
        if EB._target_key(target) in taken:
            continue
        edits.add(_disable(idx2, target))
        off.append({"source": json.loads(key), "target": target})
    for path in sorted(edits):
        mod.asset(*path, idx2.entities[path], key="/".join(path[1].removesuffix(".json").split("/")[-2:]))
    hide_problems = spawner.hide_ops(index_now(), Base, alloc)
    _flush(mod, out)
    alloc.save()
    reasons = collections.Counter(re.sub(r"\d+|\(.*\)|SNES .*", "#", x["why"])[:80] for x in left)
    report = {"_about": __doc__.split("\n\n")[0], "rom_sha256": inventory["rom_sha256"],
              "base_sha256": inventory["base_sha256"], "schema": EB.SCHEMA,
              "counts": {"triggers": len(review["entries"]), "bound": len({EB._source_key(b["source"]) for b in bound}), "switched_off": len(off),
                         "left": len(left), "removed_left": len(unremoved), "npcs_added": len(spawner.created),
                         "scene_actors_added": actors, "tiles_added": len(spawner.tiles),
                         "tiles_dropped_unbound": dropped, "npcs_hidden_by_show_bit":
                             sum(len(v) for v in spawner.items.values()),
                         "flags_allocated": len(alloc.table)},
              "reasons": dict(reasons.most_common()), "spawn_skipped": dict(spawn_why.most_common()),
              "hide_problems": hide_problems, "entries": bound, "native": native, "switched_off": off, "left": left,
              "removed_left": [{"source": json.loads(k), "why": w} for k, w in sorted(unremoved.items())],
              "added_npcs": [{"room": r, "snes_map": m, "npc": n, "entity": e}
                             for (r, m, n), e in sorted(spawner.created.items())],
              "added_tiles": [{"room": r, "snes_map": m, "x": x, "y": y, "entity": e}
                              for (r, m, x, y), e in sorted(spawner.tiles.items())],
              "notes": notes, "script_ids": ids}
    with open(os.path.join(out, REPORT), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    log(f"events: {report['counts']['bound']} of {len(review['entries'])} changed triggers bound, {len(off)} removed ones switched "
        f"off; {len(left)} left ({os.path.join(out, REPORT)})")
    for why, n in reasons.most_common(8):
        log(f"  left: {n} {why}")
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("--out", required=True, help="the port's Magicite folder (its maps already built)")
    ap.add_argument("--name", required=True)
    ap.add_argument("--dialect", default="us")
    ap.add_argument("--dialogue", help="the porter's dialogue index (build/port_checks/<Mod>_dialogue.json)")
    ap.add_argument("--songs", help="the port's music folder")
    ap.add_argument("--prev", help="the last port's folder (its script ids and flags are kept)")
    a = ap.parse_args(argv)
    bind(a.rom, a.out, a.name, dialect=a.dialect, dialogue=a.dialogue, songs=a.songs, prev_dir=a.prev)
    return 0


if __name__ == "__main__":
    sys.exit(main())
