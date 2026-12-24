"""Copies of the game's rooms on map ids of their own, and rooms whose doors a mod moved, from the mod's SNES tables.

A SNES mod that builds a dungeon out of the game's rooms does two things: it copies a room onto a map number the game
doesn't use, with doors of its own, and it points a room's doors somewhere else. Cloner does both on the Pixel
Remaster's own rooms, which it reads from the player's copy of the game:

  c = Cloner(vanilla, mod, {new SNES map: the SNES map it copies}, rewired={SNES map: None or {(x, y), ...}})
  c.rooms          the PR rooms to make, planned: ids, names, source rooms (own_rooms() hands them to the porter)
  c.write(out)     their files and the changed files of rewired rooms under out/<map group>/..., with their key lists
  c.map_rows, c.script_rows, c.boxes, c.problems, c.report()     what the caller adds to the seed or the mod

What a copy keeps: the tiles, collision, layer changes, animated tiles, lights and camera bounds. What it doesn't:
people, events, save points and anything else that runs a script, as a copied SNES map has none. Its doors are the
ones the mod's table has for the new map; its chests are the mod's, on the source room's treasure flag where the mod
kept the event bit (one of the two chests can be opened) and on a new flag where it didn't.

Where a door leads: to where one stands having come in by the entrance nearest the landing spot (room_doors' index),
which is the arrival point the Pixel Remaster made for that door, else to a new point.

Which rooms a mod copies, what their map row says (song, area name, encounters) and what a monster box fights are the
mod's to give. Everything read here is in data/snes_room_doors.json, the mod's own tables and the PR's map files, so a
generator without a ROM can run it.
"""
import collections
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mod_maps as MM  # noqa: E402
import prdata as P  # noqa: E402
import room_doors as D  # noqa: E402
import snes_maps as SM  # noqa: E402
import snes_rooms as R  # noqa: E402
from prkit import room_walk as W  # noqa: E402

TILE_ANIMATION, OPEN_TRIGGER, ANIM_ENTITY, EFFECT = 1, 8, 10, 11
CHEST, MINIMAP_ICON, IGNORE_ROUTE, MAP_RANGE, ANIMATION_KEY_AREA = 7, 18, 22, 27, 29
KEPT = (TILE_ANIMATION, W.TO_LAYER, EFFECT, IGNORE_ROUTE, MAP_RANGE, ANIMATION_KEY_AREA)
STAIRS = 2                    # a minimap icon's kind: stairs (the others name a shop, the inn, the world map)
BESIDE = 2                    # cells between a door and the opening door tile or icon that belongs to it
NAME_FROM = 101               # a copy's room number in its folder: Map_<folder>_101 on, clear of the game's


def shorts(rom, m):
    """A map's short entrances, one per spot (the game takes the first it finds)."""
    seen, out = set(), []
    for e in SM.exits(rom, m):
        if e["kind"] == "short" and e["tiles"][0] not in seen:
            seen.add(e["tiles"][0])
            out.append(e)
    return out


def leads(e):
    return (e["dest"], e["dest_x"], e["dest_y"])


def apart(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


MAP_PROPS, PROPS_SIZE, FLAGS, SONG = 0x2D8F00, 33, 1, 28      # a SNES map's settings; the bytes of its flags and song
WARP = 2                      # flags: Warp and a Warp Stone work here


def map_props(rom, m):
    return rom[MAP_PROPS + PROPS_SIZE * m:MAP_PROPS + PROPS_SIZE * (m + 1)]


def settings(vanilla, rom, m):
    """What a map's SNES settings say in a map.csv row: its song (the PR's for it, from the game's own maps with that
    song; "0", the song that plays goes on, where none has it) and whether one can warp out. Not in the settings: the
    area name on the menu and in saves (area_id), which the caller takes from a room of the same place."""
    songs = collections.Counter()
    rows = {r["map_name"]: r for r in reversed(list(P.Table("map")))}
    for other in D.index():
        if map_props(vanilla, other)[SONG] == map_props(rom, m)[SONG]:
            songs.update(rows[r["pr"]]["bgm_id"] for r in D.own_rooms(other))
    warp = "1" if map_props(rom, m)[FLAGS] & WARP else "0"
    return {"bgm_id": songs.most_common(1)[0][0] if songs else "0", "moving_availability": warp, "floor": warp}


def battles(row, monster_set):
    """A map.csv row's columns for a room with this monster set (0: none). subtract_steps, what a step adds to the
    danger, is 0 in the game's rooms without battles: those take the most common value of the rooms with some."""
    steps = row["subtract_steps"]
    if monster_set and steps == "0":
        steps = collections.Counter(r["subtract_steps"] for r in P.Table("map") if int(r["monster_set_id"]) > 0).most_common(1)[0][0]
    return {"monster_set_id": str(monster_set or 0), "subtract_steps": steps if monster_set else "0"}


def root(copies, m):
    """The game's own map a copy goes back to (a copy may be made from a copy)."""
    seen = set()
    while m in copies and m not in seen:
        seen.add(m)
        m = copies[m]
    return m


class Copy:
    """One PR room to make: SNES map `snes`'s part in the PR room `entry["pr"]`."""

    def __init__(self, snes, source, entry, map_id, script_id, name):
        self.snes, self.source, self.entry = snes, source, entry
        self.map_id, self.script_id, self.name = map_id, script_id, name
        self.exits = {}        # {the source map's entrance index: the mod's entrance}
        self.points = []       # PointIn objects to add
        self.targets = {}      # {entrance index: (PR map id, point id)}, set by write

    @property
    def pr(self):
        return self.entry["pr"]


class Cloner:
    def __init__(self, vanilla, mod, copies, rewired=None, groups=None, map_row=None, log=print,
                 first_map=MM.FIRST_MAP_ID, first_script=MM.FIRST_SCRIPT_ID, first_flag=MM.CHEST_FLAGS[0]):
        """vanilla, mod: SNES images (bytes). copies: {new SNES map: the map it copies}. rewired: {SNES map: the
        spots of the entrances the mod changed, or None: every one that differs}. groups: {new SNES map: lists of
        entrance spots one can walk between}, when the caller knows them (a room is then chosen that holds them all).
        map_row: a function (Copy) -> {column: value} for map.csv, over the source room's row."""
        self.vanilla, self.mod, self.log = vanilla, mod, log
        self.copies = {m: root(copies, m) for m in copies if copies[m] != m}
        self.rewired = {m: w for m, w in (rewired or {}).items() if m not in self.copies}
        # a room the PR left out (its door goes straight on to the next one): made from the lookalike it does have
        self.copies.update({m: m for m in self.rewired if not D.own_rooms(m) and D.index().get(m)})
        for m in self.copies:
            self.rewired.pop(m, None)
        self.map_row = map_row or (lambda c: {})
        self.next_flag, self.flags = first_flag, {}      # {event bit: the new treasure flag}
        self.problems, self.boxes = [], {}               # boxes: {PR map id: {treasure flag: event battle pack}}
        self.files, self.docs = SM.pr_tilemaps(), {}     # docs: {(room, file): a vanilla room's JSON being changed}
        self.ids = {r["map_name"]: int(r["id"]) for r in reversed(list(P.Table("map")))}     # a name's first row
        self.map_rows, self.script_rows, self.changes = [], [], collections.defaultdict(dict)
        self._walked, self._spots, self._van, self._van_flags = {}, {}, None, None
        self.added = collections.defaultdict(list)       # {PR room: PointIn objects to add to it}
        self.rooms = []
        for new in sorted(self.copies):
            self._plan(new, (groups or {}).get(new), first_map, first_script)
        self.of = collections.defaultdict(list)
        for c in self.rooms:
            self.of[c.snes].append(c)
        left_out = {t.pr for m, source in self.copies.items() if m == source for t in SM.pr_maps(m) if not t.lookalike}
        self.freed = {m: r["pr"] for m in D.index() if m not in self.copies for r in D.own_rooms(m) if r["pr"] in left_out}
        taken = {int(r["id"]) for r in P.Table("map")} & {c.map_id for c in self.rooms}
        if taken:
            raise ValueError(f"room copies would overwrite the game's map ids {sorted(taken)}")

    # --- planning -------------------------------------------------------------------------------------------------
    def _plan(self, new, groups, first_map, first_script):
        source = self.copies[new]
        at = {}
        for e in shorts(self.vanilla, source):
            at[e["tiles"][0]] = e["index"]
        mine = {}
        for e in shorts(self.mod, new):
            i = at.get(e["tiles"][0])
            if i is None:
                self.problems.append(f"copy {new} of {source}: no entrance of the source at {e['tiles'][0]}")
            else:
                mine[i] = e
        gs = [[at[tuple(xy)] for xy in g if at.get(tuple(xy)) in mine] for g in groups or ()]
        known = {i for g in gs for i in g}
        chosen = D.rooms_for(source, [g for g in gs if g] + [[i] for i in sorted(mine) if i not in known])
        by_room = {}
        for i in sorted(mine):
            if i in chosen:
                by_room.setdefault(chosen[i]["pr"], (chosen[i], {}))[1][i] = mine[i]
            elif not self._twin(mine[i], mine, chosen):
                self.problems.append(f"copy {new} of {source}: no PR door for the entrance at {mine[i]['tiles'][0]}")
        for pr in sorted(by_room):
            entry, exits = by_room[pr]
            n = len(self.rooms)
            folder = pr if pr.count("_") == 1 else pr.rsplit("_", 1)[0]
            k = sum(c.name.rsplit("_", 1)[0] == folder for c in self.rooms)
            c = Copy(new, source, entry, first_map + n, first_script + n, f"{folder}_{NAME_FROM + k}")
            c.exits = exits
            self.rooms.append(c)

    @staticmethod
    def _twin(e, others, have):
        """Whether an entrance is the second half of a wide door: beside one that is there and leads the same way."""
        return any(i in have and apart(o["tiles"][0], e["tiles"][0]) == 1 and o["dest"] == e["dest"] and
                   apart(leads(o)[1:], leads(e)[1:]) <= 1 for i, o in others.items() if o is not e)

    def own_rooms(self):
        """{SNES map: {"source": the game's map, "pr": [(PR map id, the PR room it is a copy of, None for a
        lookalike)]}}: what ff6snes.extend's "own_rooms" wants, so that the porter gives each room its own battles and
        none to the game's room that had the map number (port_encounters.EncounterPorter.room_sets). With them, the
        PR rooms that stood for a room the PR left out as well as their own: theirs alone now."""
        out = {m: {"source": self.copies[m], "pr": [(c.map_id, c.pr if self._is_own(c) else None) for c in self.of[m]]}
               for m in self.copies}
        for m, r in self.freed.items():
            out[m] = {"source": m, "pr": [(self.ids[r], r)]}
        return out

    @staticmethod
    def _is_own(c):
        return any(r["pr"] == c.pr for r in D.own_rooms(c.source))

    # --- the game's own rooms -------------------------------------------------------------------------------------
    def doc(self, pr, fname="entity_default.json", out=None):
        """A vanilla room's file, from an earlier step's copy in `out` when there is one."""
        if (pr, fname) not in self.docs:
            src = os.path.join(os.path.dirname(self.files[pr]), fname)
            mine = os.path.join(out, os.path.relpath(src, P.VANILLA)) if out else src
            with open(mine if os.path.exists(mine) else src, encoding="utf-8") as f:
                self.docs[(pr, fname)] = json.load(f)
        return self.docs[(pr, fname)]

    def _point_in(self, room, x, y, layer, facing, points):
        """A new arrival point at a PR cell; its id."""
        have = [p.get("object_id") or 0 for _, _, p in room.of_type(W.POINT_IN)] + \
               [p["properties"]["object_id"] for p in points]
        for p in points:
            if (p["x"], p["y"], p["object_layer"]) == (x, y, W.LAYERS[layer]):
                return p["properties"]["object_id"]
        pid = 1 + max(have + [0])
        points.append({"name": "PointIn", "x": x, "y": y, "gid": MM.POINT_GID, "object_layer": W.LAYERS[layer],
                       "properties": {"direction": MM.DIRECTION.get(facing, 4), "entity_id": 0, "link_object_id": 0,
                                      "object_id": pid, "object_type": W.POINT_IN, "title_id": "", "title_type": 0}})
        return pid

    def _arrival(self, entry, i, points):
        """The PointIn of a room one comes in at by entrance i."""
        rec = entry["doors"][str(i)]
        if "in" in rec:
            return rec["in"]
        layer, x, y, facing = rec["land"]
        return self._point_in(self._room(entry["pr"]), x, y, layer, facing, points)

    def _room(self, pr):
        if pr not in self._walked:
            self._walked[pr] = W.Room.load(os.path.dirname(self.files[pr]))
        return self._walked[pr]

    def _spot(self, entry, x, y, beside=()):
        """The free PR cell of a room nearest a SNES spot, one that can be walked to from `beside` where given."""
        room = self._room(entry["pr"])
        layers = sorted({c[0] for c in beside}) or [n for n in (1, 2, 0) if n in room.grids]
        area = room.reach(beside) if beside else None
        return D.nearest_free(room, x + entry["dx"], y + entry["dy"], layers, area)

    def landing_cells(self, entry, used):
        """Where one stands in a room having come in by its doors `used`."""
        room, out = self._room(entry["pr"]), []
        points = {p.get("object_id"): (n,) + W.cells(o)[0] for n, o, p in room.of_type(W.POINT_IN)}
        for i in used:
            rec = entry["doors"][str(i)]
            out.append(points[rec["in"]] if "in" in rec else tuple(rec["land"][:3]))
        return out

    def arrive(self, dest, x, y, facing=2):
        """(PR map id, PointIn id) of a landing on SNES map dest at (x, y), or None."""
        if dest in self.copies:
            near = sorted((apart(self._at(c.source, i), (x, y)), k, i) for k, c in enumerate(self.of[dest])
                          for i in c.exits)
            if near and near[0][0] <= D.LANDING:
                c = self.of[dest][near[0][1]]
                return c.map_id, self._arrival(c.entry, near[0][2], c.points)
            for c in self.of[dest]:
                at = self._spot(c.entry, x, y, self.landing_cells(c.entry, c.exits))
                if at:
                    return c.map_id, self._point_in(self._room(c.pr), at[1], at[2], at[0], facing, c.points)
            return None
        if (dest, x, y) in self._vanilla_doors():       # a landing the game has: where its door leads
            return self._vanilla_doors()[(dest, x, y)]
        entries = D.own_rooms(dest)
        entries = entries + [r for r in D.index().get(dest, []) if r not in entries and (r["agree"] or not entries)]
        near = sorted((apart(self._at(dest, int(i)), (x, y)), k, int(i)) for k, r in enumerate(entries)
                      for i in r["doors"])
        if near and near[0][0] <= D.LANDING:
            r = entries[near[0][1]]
            return self.ids[r["pr"]], self._arrival(r, near[0][2], self.added[r["pr"]])
        for r in entries:
            at = self._spot(r, x, y)
            if at:
                return self.ids[r["pr"]], self._point_in(self._room(r["pr"]), at[1], at[2], at[0], facing,
                                                         self.added[r["pr"]])
        return None

    def _at(self, m, i):
        if m not in self._spots:
            self._spots[m] = {e["index"]: e["tiles"][0] for e in SM.exits(self.vanilla, m) if e["kind"] == "short"}
        return self._spots[m][i]

    def _vanilla_doors(self):
        """{(SNES map, x, y): (PR map id, PointIn id)}: where the game's own doors to that spot lead."""
        if self._van is None:
            self._van = {}
            for m in D.index():
                es = {e["index"]: e for e in SM.exits(self.vanilla, m) if e["kind"] == "short"}
                for r in D.own_rooms(m):
                    for i, rec in r["doors"].items():
                        if "to" in rec:
                            self._van.setdefault(leads(es[int(i)]), tuple(rec["to"]))
        return self._van

    # --- writing --------------------------------------------------------------------------------------------------
    def write(self, out, monster_sets=None):
        """The rooms' files under `out`. monster_sets: {PR map id: monster_set id} (port_encounters.ROOM_SETS).
        -> {relative path} of every file written."""
        self.out, self.written = out, set()
        for c in self.rooms:
            for i, e in sorted(c.exits.items()):
                to = self.arrive(*leads(e), facing=e["flags"] >> 3 & 3)
                if to is None:
                    self.problems.append(f"copy {c.snes} of {c.source}: nowhere to arrive at {leads(e)}")
                else:
                    c.targets[i] = to
        edits = self._plan_rewired()
        sets = monster_sets or {}
        for c in self.rooms:
            self._write_copy(c, sets.get(c.map_id))
        if monster_sets is not None:
            for r in P.Table("map"):
                if r["map_name"] in self.freed.values() and int(r["monster_set_id"]) != sets.get(int(r["id"]), 0):
                    self.map_rows.append(dict(r, **battles(r, sets.get(int(r["id"]), 0))))
        for pr, todo in sorted(edits.items()):
            self._rewire(pr, todo)
        for pr in sorted(self.added):
            if self.added[pr]:
                self._add(self.doc(pr, out=out), self.added[pr])
        for (pr, fname), doc in sorted(self.docs.items()):
            self._save(pr, fname, doc)
        return self.written

    def _save(self, pr, fname, doc):
        src = os.path.join(os.path.dirname(self.files[pr]), fname)
        rel = os.path.relpath(src, P.VANILLA)
        dest = os.path.join(self.out, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        group, stem = rel.replace("\\", "/").rsplit(".", 1)[0].split("/", 1)
        R.add_keys(self.out, group, "room_clones", [("/".join(stem.split("/")[-2:]), stem)])
        self.written |= {rel.replace("\\", "/"), f"{group}/keys/room_clones.json"}

    @staticmethod
    def _add(doc, objects):
        """Objects (tile units) into a room's object layers."""
        next_id = 1 + max([o["id"] for lay in W.object_layers(doc) for o in lay.get("objects") or []] + [0])
        for obj, tiled in zip(objects, R._objects(objects, next_id)):
            R.put_objects(doc, obj["object_layer"], [tiled])

    def _door(self, layer, x, y, target):
        return dict(MM.Builder.goto(x, y, target, None), object_layer=W.LAYERS[layer])

    # a copy
    def _write_copy(self, c, monster_set):
        doors, new, room = {}, [], self._room(c.pr)
        door_cells = set()
        by_id = {o["id"]: o for _, o, _ in room.objects}
        for i, to in c.targets.items():
            rec = c.entry["doors"][str(i)]
            if "at" in rec:
                for oid in rec["at"]:
                    doors[oid] = to
                    door_cells |= set(W.cells(by_id[oid]))
            elif not self._twin(c.exits[i], c.exits, {j for j in c.targets if "at" in c.entry["doors"][str(j)]}):
                layer, x, y = rec["spot"]
                new.append(self._door(layer, x, y, to))
                door_cells.add((x, y))
        longs = {e["tiles"][0]: e["index"] for e in SM.exits(self.vanilla, c.source) if e["kind"] == "long"}
        for e in SM.exits(self.mod, c.snes):
            i = longs.get(e["tiles"][0]) if e["kind"] == "long" else None
            if i is not None and str(i) in c.entry["long"]:
                to = self.arrive(*leads(e), facing=e["flags"] >> 3 & 3)
                if to:
                    doors.update({oid: to for oid in c.entry["long"][str(i)]})
        chests, more = self._chests(c)
        new += more
        points = {rec["in"] for i in c.exits for rec in [c.entry["doors"][str(i)]] if "in" in rec}

        def keep(o):
            p = W.props(o)
            kind = p.get("object_type")
            near = any(D._far(a, b) <= BESIDE for a in W.cells(o) for b in door_cells)
            if kind == W.GOTO_MAP:
                return _with(o, map_id=doors[o["id"]][0], point_id=doors[o["id"]][1], script_id=0) \
                    if o["id"] in doors else False
            if kind == W.POINT_IN:
                return p.get("object_id") in points and _with(o, title_id="", title_type=0)
            if kind == CHEST:
                return o["id"] in chests and _with(o, **chests.pop(o["id"]))
            if kind == OPEN_TRIGGER or kind == MINIMAP_ICON and p.get("minimap_icon_type") == STAIRS:
                return near
            if kind == ANIM_ENTITY:
                return not p.get("script_id") and not p.get("action_id") and not p.get("collision") and \
                    p.get("play_on_awake") and o.get("name") != "savepoint"
            return kind in KEPT and not p.get("script_id")
        row = battles(P.Table("map")[self.ids[c.pr]], monster_set)
        row.update(self.map_row(c))
        rows = {}
        assets = R.clone_map(self.out, c.pr, c.name, c.map_id, c.script_id, new + c.points, map_row=row, keep=keep, rows=rows)
        group = R.group_of(c.pr)
        self.map_rows += rows["map"]
        self.script_rows += rows["map_script"]
        self.written |= {f"{group}/{a}.json" for _, a in assets} | {f"{group}/keys/new_maps.json"}
        for oid in chests:
            self.problems.append(f"copy {c.snes} of {c.source}: chest object {oid} not found in {c.pr}")

    def _chests(self, c):
        """The mod's chests for the new map in this PR room: {the source room's chest object: its new properties}, and
        the objects of those the PR's room has no chest for (it moved a few to other rooms), where one can walk up to
        them."""
        import idmap as M
        import port_chests as C
        room = self._room(c.pr)
        boxes = [(o, p) for _, o, p in room.of_type(CHEST)]
        kept = {(k["x"], k["y"]): k["bit"] for k in SM.chests(self.vanilla, c.source)}
        out, more, area = {}, [], room.reach(self.landing_cells(c.entry, c.exits))
        for k in SM.chests(self.mod, c.snes):
            at = (k["x"] + c.entry["dx"], k["y"] + c.entry["dy"])
            near = min(((D._far(cell, at), o["id"], p) for o, p in boxes for cell in W.cells(o) if o["id"] not in out),
                       default=(99, None, None), key=lambda t: t[:2])
            _, oid, p = near if near[0] <= 1 else (None, None, None)
            layer = next((n for n in sorted({a[0] for a in area}) for a, b in ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0))
                          if (n, at[0] + a, at[1] + b) in area), None)
            if p is None and layer is None:
                continue             # in another part of the SNES map, which this copy doesn't reach
            flag = None
            if k["bit"] == kept.get((k["x"], k["y"])):
                flag = p.get("flag_id") if p and self._is_own(c) else self._vanilla_flag(k["bit"])
            if not flag:
                if k["bit"] not in self.flags:
                    self.flags[k["bit"]] = self.next_flag
                    self.next_flag += 1
                    if self.next_flag > MM.CHEST_FLAGS[1] + 1:
                        raise ValueError(f"more chests than the new treasure flags {MM.CHEST_FLAGS}")
                flag = self.flags[k["bit"]]
            if k["type"] == "monster":
                self.boxes.setdefault(c.map_id, {})[flag] = k["contents"]
            num = k["contents"] * 100 if k["type"] == "gil" else 1 if k["type"] == "item" else 0
            cid = M.item_content(k["contents"]) if k["type"] == "item" else 1
            values = {"flag_id": flag, "content_id": cid, "content_num": num, "script_id": 0,
                      "message_key": C.chest_message(cid, num)}
            if p is not None:
                out[oid] = values
            else:
                more.append({"name": MM.Builder.chest_object_name, "x": at[0], "y": at[1], "gid": MM.CHEST_GID,
                             "object_layer": W.LAYERS[layer],
                             "properties": dict(MM.CHEST_PROPS, **values)})
        return out, more

    def _vanilla_flag(self, bit):
        """The PR treasure flag of one of the game's event bits, or None."""
        if self._van_flags is None:
            import types
            import port_chests as C
            vc = C.snes_chests(types.SimpleNamespace(data=self.vanilla))
            self._van_flags = {}
            for key, ents in sorted(C.match_flags(vc).items()):
                for e in ents:
                    if e.get("flag"):
                        self._van_flags.setdefault(vc[key]["bit"], e["flag"])
        return self._van_flags.get(bit)

    # a room whose doors changed
    def _plan_rewired(self):
        """{PR room: [(entrance index entry or None, new target or None, SNES spot)]} and the points they need."""
        todo = collections.defaultdict(list)
        for m, only in sorted(self.rewired.items()):
            old = {e["tiles"][0]: e for e in shorts(self.vanilla, m)}
            new = {e["tiles"][0]: e for e in shorts(self.mod, m)}
            for xy in sorted(set(old) | set(new)):
                a, b = old.get(xy), new.get(xy)
                if not (b and b["dest"] in self.copies) and (only is not None and xy not in only or
                                                             a and b and leads(a) == leads(b)):
                    continue
                to = self.arrive(*leads(b), facing=b["flags"] >> 3 & 3) if b else None
                if b and to is None:
                    self.problems.append(f"map {m}: nowhere to arrive at {leads(b)}")
                    continue
                self.changes[m][xy] = to
                rooms = self._rooms_with(m, a["index"]) if a else []
                if b and not any("at" in r["doors"][str(a["index"])] for r in rooms):
                    beside = {old[p]["index"]: e for p, e in new.items() if p in old and p != xy}
                    if self._twin(b, beside, {i for i in beside for r in self._rooms_with(m, i)
                                              if "at" in r["doors"][str(i)]}):
                        continue         # the wide door beside it is one object on the PR, changed with it
                for r in rooms:
                    todo[r["pr"]].append((r["doors"][str(a["index"])], to, xy, r))
                if not rooms and b:
                    own = D.own_rooms(m)
                    here = [r for r in own if self._spot(r, *xy)] or own
                    if not here:
                        self.problems.append(f"map {m}: no PR room for the new door at {xy}")
                    for r in here[:1]:
                        todo[r["pr"]].append((None, to, xy, r))
        return todo

    @staticmethod
    def _rooms_with(m, i):
        """The room entries of SNES map m in which its entrance i is a door to change."""
        own = [r for r in D.own_rooms(m) if str(i) in r["doors"]]
        at = [r for r in own if "at" in r["doors"][str(i)]]
        return at or [r for r in D.index().get(m, []) if r["agree"] and "at" in r["doors"].get(str(i), {})][:1] or own[:1]

    def _rewire(self, pr, todo):
        room = self._room(pr)
        doc = self.doc(pr, out=self.out)
        by_id = {o["id"]: o for _, o, _ in room.objects}
        gone, stay, add = [], set(), []
        changed = {oid for rec, *_ in todo if rec for oid in rec.get("at", ())}
        for _, o, _ in room.of_type(W.GOTO_MAP):
            if o["id"] not in changed:
                stay |= set(W.cells(o))
        targets, layered = {}, []
        for rec, to, xy, r in todo:
            cell = (xy[0] + r["dx"], xy[1] + r["dy"])
            if rec and "at" in rec:
                for oid in rec["at"]:
                    targets[oid] = to
                    (stay.update if to else gone.extend)(W.cells(by_id[oid]))
                self._rewire_story_door(pr, cell, to)
                continue
            if self._rewire_story_door(pr, cell, to):
                continue
            if to is None:
                continue
            spot = rec["spot"] if rec and "spot" in rec else self._new_door_spot(r, xy)
            if spot is None:
                self.problems.append(f"{pr}: no free cell for the new door at {xy}")
                continue
            add.append(self._door(*spot, to))
            stay.add(tuple(spot[1:]))
        for lay in W.object_layers(doc):
            kept = []
            for o in lay.get("objects") or []:
                p = W.props(o)
                kind = p.get("object_type")
                if o["id"] in targets and kind == W.GOTO_MAP:
                    if targets[o["id"]] is None:
                        continue
                    o = _with(o, map_id=targets[o["id"]][0], point_id=targets[o["id"]][1])
                elif kind == OPEN_TRIGGER or kind == MINIMAP_ICON and p.get("minimap_icon_type") == STAIRS:
                    cs = W.cells(o)
                    near = lambda ds: min([D._far(a, b) for a in cs for b in ds] + [99])   # noqa: E731
                    if near(gone) <= BESIDE and near(gone) < near(stay):
                        continue               # a door that is gone stays shut
                kept.append(o)
            lay["objects"] = kept
        self._add(doc, add)

    def _new_door_spot(self, r, xy):
        """Where a door goes that no entrance of the game's is at: the free cell nearest its SNES spot that one can
        walk to from the room's own doors."""
        at = self._spot(r, *xy, beside=self.landing_cells(r, [int(i) for i in r["doors"]]))
        return at and list(at)

    def _rewire_story_door(self, pr, cell, to):
        """A door only a story layer holds (ev_*.json: a wall an event opens): the same change there."""
        import glob
        hit = False
        for path in sorted(glob.glob(os.path.join(os.path.dirname(self.files[pr]), "ev_*.json"))):
            fname = os.path.basename(path)
            with open(path, encoding="utf-8") as f:
                if not any(_is_door(o, cell) for lay in W.object_layers(json.load(f)) for o in lay.get("objects") or []):
                    continue
            for lay in W.object_layers(self.doc(pr, fname, self.out)):
                objects = lay.get("objects") or []
                hit = hit or any(_is_door(o, cell) for o in objects)
                lay["objects"] = [_with(o, map_id=to[0], point_id=to[1]) if to and _is_door(o, cell) else o
                                  for o in objects if to or not _is_door(o, cell)]
        return hit

    def report(self):
        """What was made, for a test that walks it, a spoiler or a guide."""
        return {"rooms": [{"snes": c.snes, "source": c.source, "pr": c.pr, "name": c.name, "map_id": c.map_id,
                           "doors": {str(i): {"spot": list(e["tiles"][0]), "leads": list(leads(e)),
                                              "to": list(c.targets.get(i, ()))} for i, e in sorted(c.exits.items())}}
                          for c in self.rooms],
                "rewired": {str(m): {f"{x},{y}": to and list(to) for (x, y), to in sorted(ch.items())}
                            for m, ch in sorted(self.changes.items())},
                "boxes": {str(m): {str(f): p for f, p in b.items()} for m, b in sorted(self.boxes.items())},
                "chest_flags": {str(b): f for b, f in sorted(self.flags.items())}, "problems": self.problems}


def game_files(rewired=()):
    """The game's files a Cloner may read, relative to P.VANILLA, for a mod's generator that a player runs (it takes
    them from the player's game): every room the index knows and, for the SNES maps in `rewired`, their story
    layers."""
    paths, out = SM.pr_tilemaps(), set()
    names = ["entity_default.json", "tilemap.json", "collision.json"] + [x + ".json" for x in R.ROOM_EXTRAS]
    for m, rooms in D.index().items():
        for r in rooms:
            folder = os.path.dirname(paths[r["pr"]])
            here = os.listdir(folder)
            wanted = [n for n in names if n in here]
            if m in rewired:
                wanted += [n for n in here if n.startswith("ev_") and n.endswith(".json")]
            out |= {os.path.join(folder, n) for n in wanted} | {R.map_script_file(folder, r["pr"])}
            out.add(os.path.join(os.path.dirname(folder), "package.json"))
    return sorted(os.path.relpath(p, P.VANILLA).replace(os.sep, "/") for p in out if os.path.exists(p))


def world(files=None, rooms=(), within=None):
    """A room_walk.World of the game's rooms, or of what write() put in `files` over them (rooms: report()["rooms"]).
    Scripts that carry the party to another room are doors too (a duct, a lift: pr_script.journeys), where `within`
    (a function of the PR room's name) says that the room belongs to the place walked."""
    import port_chests as C
    import pr_script
    paths = SM.pr_tilemaps()
    names = {int(r["id"]): r["map_name"] for r in P.Table("map")}
    made = {r["map_id"]: (r["name"], R.group_of(r["pr"])) for r in rooms}
    known = {}

    def folders(m):
        if m in made:
            name, group = made[m]
            return [os.path.join(files, group, *R.RES.split("/"), name.rsplit("_", 1)[0], name)]
        if names.get(m) not in paths:
            return []
        game = os.path.dirname(paths[names[m]])
        return ([os.path.join(files, os.path.relpath(game, P.VANILLA))] if files else []) + [game]

    def links(props):
        sid = props.get("script_id")
        if sid not in known:
            known[sid] = [t for t in pr_script.journeys(C.script_name(sid) or "")
                          if within is None or within(names.get(t[0], ""))]
        return known[sid]
    return W.World(folders, links)


def _is_door(o, cell):
    return W.props(o).get("object_type") == W.GOTO_MAP and min(D._far(c, cell) for c in W.cells(o)) <= D.NEAR


def _with(o, **values):
    """A copy of an object with some properties changed."""
    o = copy.deepcopy(o)
    have = {p["name"]: p for p in o.setdefault("properties", [])}
    for k, v in values.items():
        if k in have:
            have[k]["value"] = v
        else:
            o["properties"].append({"name": k, "type": "string" if isinstance(v, str) else "int", "value": v})
    return o
