"""An FF IV mod's maps in the remaster: port_ff4's stage `port_rooms`.

Every map the party can come to (ff4_ways) gets a room:
  - its own PR room where the mod left the map alone or changed some cells of it: those are drawn anew in place;
  - a new PR map where the mod redrew it, where the remaster has no room for it or one too small, and where two maps that
    no longer look alike share one (ff4_rooms draws it).
Then what is in the rooms: the doors (every way out, with an arrival point where it lands), the chests, the save points, the
floors that hurt, the torches and doors that open (as the remaster has them on the same SNES tile), the names shown on
the way in, the monsters met and the colors.

The result goes through the port's Magicite folder (mm.asset, tables) and into `E.use_rooms`: from then on the event package
(ff4_events) finds the port's own rooms wherever it asks for a map's room.
"""
import atexit
import collections
import functools
import json
import os
import shutil
import tempfile

import ff4_events as E
import ff4_map_check as FC
import ff4_maps as FM
import ff4_passages as FH
import ff4_people as FP
import ff4_rooms as FR
import ff4_ways as FW
import ff4_worlds as WD
import one_sheet
import prdata as P
from ff4_map_menu import MapMenu
from prkit import room_walk as RW

RES = "Assets/GameAssets/Serial/Res/Map"
SIZE, CELL = FR.SIZE, 16
POINT, REGION, EVENT, DOOR, TO_LAYER, SPOT, PERSON, CHEST, OPENER, SAVE_POINT, EFFECT, COUNTER, ICON = \
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 16, 18
NAMES = {POINT: "PointIn", REGION: "TileAnimRegion", DOOR: "GotoMap", TO_LAYER: "ToLayer", CHEST: "TreasureBox", OPENER: "OpenTrigger",
         SAVE_POINT: "SavePoint", ICON: "Icon"}
GIDS = {POINT: 2021, EVENT: 2022, DOOR: 2020, TO_LAYER: 2018, CHEST: 2047, OPENER: 2023, SAVE_POINT: 2026, ICON: 1993}     # (Tiled's pictures)
LAYER_NO = {"Bottom": 0, "Ground": 1, "Upper": 2}       # MapConstants.ChangeLayer
DECOR = {REGION, OPENER, EFFECT, COUNTER}       # objects that belong to a tile of the room, whichever room it is
OWN_PROPS = ("entity_id", "object_id", "link_object_id")
AREA_MAP, AREA, SILENT = 1, 2, 3                # MapTitleType: place and room, the place; + 3: known, but not shown
STAIRS, OUTSIDE = 2, 3                          # a map icon's kind
CHEST_FLAGS = 480                               # the treasure flags of chests the remaster doesn't have start here (it uses 0-392)
GIL = 1                                         # content.csv: money
FOUND = {(True, False): "S0005_999_a_02", (False, False): "S0005_999_a_01", (True, True): "S0005_999_a_03", (False, True): "S0005_999_a_04"}
MONSTERS = "S0005_999_a_05"
BESIDE = 1              # cells between a trigger and the PR's door for it
OPEN, SHUT = 0, 1
MAGIC_OUT = {0: 0, 1: 2, 2: 1, 3: 1}        # spellFlags (1 Warp, 2 Exit): moving_availability (0 none, 2 a room back alone, 1 both)
SHUT_DOOR = {"accept_action_direction": 15, "action_id": 0, "affected": True, "asset_id": 0, "birdview_puppet": False, "collision": True,
             "confirm_landing": False, "direction": 0, "flight_altitude_ratio": 1, "gimmick": True, "interactive_icon_type": 0, "link_object_id": 0,
             "message_key": "", "script_id": 0, "se_id": 0, "visible_minimap": False}       # what stands in a secret door


def props(o):
    return {p["name"]: p.get("value") for p in o.get("properties") or []}


def typed(values):
    kind = lambda v: "bool" if isinstance(v, bool) else "string" if isinstance(v, str) else "float" if isinstance(v, float) else "int"  # noqa: E731
    return [{"name": k, "type": kind(v), "value": v} for k, v in sorted(values.items())]


def command(mnemonic, ints=(), floats=(), texts=(), label=""):
    """One instruction of a script of the game's."""
    fill = lambda v, zero: list(v) + [zero] * (8 - len(v))  # noqa: E731
    return {"label": label, "mnemonic": mnemonic, "operands": {"iValues": fill(ints, 0), "rValues": fill(floats, 0.0), "sValues": fill(texts, "")},
            "type": 1, "comment": ""}


def script_doc(name, *blocks):
    """A script file: `blocks` of commands, the first of each labelled; the main one, and those it calls."""
    starts = [sum(map(len, blocks[:k])) for k in range(len(blocks))]
    return {"Mnemonics": [c for block in blocks for c in block], "SystemFlag": {"SkipInitialize": 0},
            "Segments": [{"Label": block[0]["label"], "EntryPoint": at, "Count": len(block)} for at, block in zip(starts, blocks)],
            "ScriptLocal": [], "ScriptLocalValue": [], "Animations": [], "Name": name, "Title": {"main": "", "sub": ""}}


def walk(layers):
    for lay in layers or ():
        yield lay
        yield from walk(lay.get("layers"))


@functools.lru_cache(maxsize=None)
def swings(R, group):
    """{(atlas, tile): how it moves} for a map group's tiles: a room's own file says so only for those that move there."""
    out = {}
    for name, path in sorted(R.SM.pr_tilemaps().items()):
        if R.group_of(name) == group:
            with open(path, encoding="utf-8-sig") as f:
                for ts in json.load(f)["tilesets"]:
                    for t in ts.get("tiles") or ():
                        if t.get("animation"):
                            out.setdefault((P.atlas_of(ts), t["id"]), t)
    return out


def moves(tm, cells, how, room=None):
    """A tilemap's tiles on `cells` move as the game's other rooms (`how`: swings()) have them move."""
    for lay in walk(tm["layers"]):
        for x, y in cells if lay.get("type") == "tilelayer" else ():
            gid = lay["data"][y * lay["width"] + x] & 0x1FFFFFFF
            ts = max((t for t in tm["tilesets"] if t["firstgid"] <= gid), key=lambda t: t["firstgid"], default=None) if gid else None
            tile = gid - ts["firstgid"] if ts else None
            if ts and all(t["id"] != tile for t in ts.get("tiles") or ()) and (move := how.get((P.atlas_of(ts), tile))):
                ts["tiles"] = sorted([*(ts.get("tiles") or ()), json.loads(json.dumps(move))], key=lambda t: t["id"])
                if room:
                    room.touched.add("tilemap")


def cell_of(o):
    return int(o["x"] // CELL), int(o["y"] // CELL) - ("gid" in o)


class RoomFile:
    """A room of the port: its files as documents, changed here. new: a map the game doesn't have."""

    PARTS = ("tilemap", "collision", "entity_default", "damage")

    def __init__(self, name, pid, group, source, new=False):
        self.name, self.pid, self.group, self.new = name, pid, group, new
        self.folder = "_".join(name.split("_")[:2])
        self.source = source            # the game's folder its files come from
        self.docs, self.scripts, self.touched = {}, {}, set()
        self.levels = None              # {"Ground"/"Bottom"/"Upper": open cells}, when a room of ours says so
        self.entry_only = {}            # cells open only to let the player step onto a layer change
        self._objects = None            # objects()'s, kept up by add, set and remove
        self.cleared = False            # without the remaster's story: none of its layers (ff4_people.clear)

    def doc(self, part, change=True):
        if part not in self.docs:
            path = os.path.join(self.source, part + ".json")
            if not os.path.exists(path):
                return None
            with open(path, encoding="utf-8-sig") as f:
                self.docs[part] = json.load(f)
        if change:
            self.touched.add(part)
        return self.docs[part]

    def as_was(self, part):
        """A document that ended up as the game's own file has it: it needs no copy in the mod."""
        path = os.path.join(self.source, part + ".json")
        if self.new or not os.path.exists(path):
            return False
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f) == self.docs[part]

    # objects

    def layers(self):
        return [lay for lay in walk(self.doc("entity_default", False)["layers"]) if lay.get("type") == "objectgroup"]

    def objects(self, *kinds):
        """[(layer name, object, its properties, its cell)]."""
        if self._objects is None:
            self._objects = [(lay["name"], o, props(o), cell_of(o)) for lay in self.layers() for o in lay.get("objects") or ()]
        return [row for row in self._objects if row[2].get("object_type") in kinds] if kinds else list(self._objects)

    def layer(self, name):
        found = next((lay for lay in self.layers() if lay["name"] == name), None)
        if found is None:
            doc = self.doc("entity_default")
            found = {"draworder": "topdown", "id": 1 + max([lay.get("id", 0) for lay in walk(doc["layers"])] + [doc.get("id", 0)]), "name": name,
                     "objects": [], "opacity": 1, "type": "objectgroup", "visible": True, "x": 0, "y": 0}
            doc["layers"].insert(sum(lay["name"] < name and lay["name"] != "MinimapObject" for lay in doc["layers"]), found)
        found["objects"] = found.get("objects") or []
        return found

    def next_id(self, kinds=None, key="object_id"):
        return 1 + max([int(p.get(key) or 0) for _l, _o, p, _c in self.objects(*(kinds or ()))] + [0])

    def add(self, kind, at, values, layer=None, name=None, px=None):
        """An object on a cell. px: (x, y, width, height) in pixels for one that isn't a plain cell. Returns its properties."""
        lay = self.layer(layer or self.object_layer(at))
        self.touched.add("entity_default")
        o = {"height": CELL, "id": 1 + max([o["id"] for _l, o, _p, _c in self.objects()] + [0]), "name": name or NAMES[kind], "rotation": 0,
             "type": "", "visible": True, "width": CELL, "x": at[0] * CELL, "y": at[1] * CELL}
        gid = GIDS.get(kind)
        if px:
            o.update(x=px[0], y=px[1], width=px[2], height=px[3])
            gid = px[4] if len(px) > 4 else None
        elif gid:
            o["y"] += CELL
        if gid:
            o["gid"] = gid
        values = {"object_type": kind, "object_id": 0, **values}
        values.setdefault("entity_id", self.next_id(key="entity_id"))
        o["properties"] = typed(values)
        self.objects()
        self._objects.append((lay["name"], o, props(o), cell_of(o)))
        lay["objects"].append(o)
        return values

    def set(self, o, **values):
        have = {p["name"]: p for p in o["properties"]}
        for k, v in values.items():
            if k in have and have[k]["value"] != v:
                have[k]["value"] = v
                self.touched.add("entity_default")
            elif k not in have:
                o["properties"] += typed({k: v})
                self.touched.add("entity_default")
        next(row for row in self.objects() if row[1] is o)[2].update(values)

    def remove(self, *gone):
        ids = {id(o) for o in gone}
        for lay in self.layers():
            if any(id(o) in ids for o in lay.get("objects") or ()):
                lay["objects"] = [o for o in lay["objects"] if id(o) not in ids]
                self.touched.add("entity_default")
                self._objects = None

    # walking

    def grids(self):
        doc = self.doc("collision", False)
        return {lay["name"].removesuffix("Collision"): lay for lay in walk(doc["layers"]) if lay.get("data")} if doc else {}

    def is_open(self, layer, at):
        lay = self.grids().get(layer)
        return bool(lay) and 0 <= at[0] < lay["width"] and 0 <= at[1] < lay["height"] and lay["data"][at[1] * lay["width"] + at[0]] != SHUT

    def standing_layers(self):
        """The grids for people and arrival points. A step onto a different floor ends on that floor."""
        layers = []
        for name, grid in self.grids().items():
            data, width = grid["data"][:], grid["width"]
            for x, y in self.entry_only.get(name, ()):
                if 0 <= x < width and 0 <= y < grid["height"]:
                    data[y * width + x] = SHUT
            layers.append((name + "Object", width, data))
        return layers

    def object_layer(self, at):
        """The object layer something on a cell belongs to: the one its cell, else one beside it, is walked on."""
        if self.levels:
            return self.levels(at) + "Object"
        grids = [n for n in ("Bottom", "Ground", "Upper") if n in self.grids()]
        if len(grids) == 1:
            return grids[0] + "Object"
        for near in [(0, 0), (0, 1), (0, -1), (1, 0), (-1, 0)]:
            n = next((n for n in grids if self.is_open(n, (at[0] + near[0], at[1] + near[1]))), None)
            if n:
                return n + "Object"
        doors = collections.Counter(lay for lay, _o, _p, _c in self.objects(POINT, DOOR))
        return doors.most_common(1)[0][0] if doors else "GroundObject"

    def object_layers(self, at):
        """The object layers something one walks onto belongs to: a cell open on both levels is stepped on in either."""
        return [n + "Object" for n in ("Bottom", "Ground") if self.is_open(n, at)] or [self.object_layer(at)]

    def size(self):
        tm = self.doc("tilemap", False)
        return tm["width"], tm["height"]


class Decor:
    """What the remaster puts on an SNES tile wherever it stands: torches, doors that open, counters one speaks over, and how
    a chest on it looks. By (tileset, vanilla's tile), from the rooms ff4_rooms.Learned knows."""

    def __init__(self, learned):
        self.on, self.chests, self.cells = collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter), collections.Counter()
        self.icons = collections.Counter()
        van, R = learned.van, learned.R
        for m, rows in sorted(learned.pairs.items()):
            ts, _pal = van.key(m)
            bg1 = van.cells(m)[0]
            for room, dx, dy in rows:
                at = collections.defaultdict(list)
                with open(os.path.join(E.room_dir(room), "entity_default.json"), encoding="utf-8-sig") as f:
                    doc = json.load(f)
                chests = {}
                for lay in walk(doc["layers"]):
                    for o in lay.get("objects") or ():
                        p, c = props(o), cell_of(o)
                        if p.get("object_type") in DECOR:
                            at[c].append(self.pattern(o, p, c))
                        elif p.get("object_type") == CHEST:
                            chests[c] = p
                for x, y in R.active(R._cells(room)[0]):
                    sx, sy = x - dx, y - dy
                    if 0 <= sx < SIZE and 0 <= sy < SIZE:
                        tile = ts, bg1[sy][sx]
                        self.cells[tile] += 1
                        self.on[tile][tuple(sorted(p for p in at[x, y] if (x, y) not in chests or p[0] != REGION))] += 1
                        if (x, y) in chests:
                            p = chests[x, y]
                            region = next((q for q in at[x, y] if q[0] == REGION), None)
                            self.chests[tile][p["message_key"] in (FOUND[True, False], FOUND[True, True]), p["se_id"], bool(p.get("pick_up")), region] += 1

    @staticmethod
    def pattern(o, p, c):
        top = c[1] * CELL + (CELL if "gid" in o else 0)
        return (p["object_type"], o["name"], o["x"] - c[0] * CELL, o["y"] - top, o["width"], o["height"], o.get("gid", 0),
                json.dumps({k: v for k, v in p.items() if k not in (*OWN_PROPS, "object_type")}, sort_keys=True))

    def of(self, ts, tile):
        """[pattern] most cells with the tile have, [] where most have none."""
        found = self.on.get((ts, tile))
        return list(found.most_common(1)[0][0]) if found else []

    def chest(self, ts, tile):
        """(a chest and no pot, its sound, whether one bends for it, the pattern of its tile that opens or None)."""
        found = self.chests.get((ts, tile)) or collections.Counter({k: v for c in self.chests.values() for k, v in c.items()})
        return found.most_common(1)[0][0]

    @staticmethod
    def put(room, at, patterns, layer=None):
        """The patterns' objects on a cell of a room; a door that opens and the step that opens it tied to each other."""
        tie = room.next_id((REGION, OPENER)) if any(p[0] in (REGION, OPENER) for p in patterns) else 0
        for kind, name, x, y, w, h, gid, values in patterns:
            own = {REGION: {"object_id": tie}, OPENER: {"object_id": tie, "link_object_id": tie}}.get(kind, {})
            if kind not in (REGION, COUNTER):
                own.setdefault("link_object_id", 0)
            top = at[1] * CELL + (CELL if gid else 0)
            room.add(kind, at, {**json.loads(values), **own}, layer=layer, name=name, px=(at[0] * CELL + x, top + y, w, h, gid))
        return tie


class Walked(FC.Check):
    """ff4_map_check's walks over the rooms as they are in the port just now."""

    def __init__(self, port):
        was = functools.lru_cache(maxsize=None)(FC.Check(port.old, {m: [r[:4] for r in rows] for m, rows in E.alignment().items()}, E.room_dir).differences)
        super().__init__(port.world, port.place, None, FC.Check(port.old, {m: [r[:4] for r in rows] for m, rows in E.alignment().items()}, E.room_dir))
        self.vanilla.differences, self.files = was, port.room

    def room(self, name):
        room = self.files(name)
        return RW.Room(room.doc("collision", False) or {"layers": []}, room.doc("entity_default", False))


class MapPort:
    def __init__(self, port):
        self.port, self.mm, self.gd, self.log = port, port.mm, port.gd, port.log
        self.mod, self.van = bytes(port.mod.img.data), bytes(port.van.img.data)
        self.learned = FR.Learned(self.van)
        self.R = self.learned.R
        self.rooms = FR.Rooms(self.mod, self.learned)
        self.hidden = FH.Passages(self.rooms.maps, self.learned.van.maps)
        self.world, self.old = FW.World(self.mod, self.van), FW.World(self.van)
        self.decor = Decor(self.learned)
        self.files, self.packages = {}, {}
        self.ids = E.FE.room_ids()
        self.place = {}             # {SNES map: [(PR id, room, dx, dy)]}, the rooms of a map with copies one for each way in
        self.copy_for = {}          # {(SNES map, the map one comes from): index in place[map]}
        self.fresh = {}             # {SNES map: the cells the party gets to only in the mod}
        self.grades = []
        self.stats = collections.Counter()
        self.notes = []

    # --- which room a map has ---

    def plan(self):
        """{SNES map: ("same" | "cells" | "build", [(PR id, room, dx, dy)], changed cells)} for the maps one can come to."""
        now = {m: rows for m, rows in E.FE.rooms_in_use(self.world.rom, E.alignment()).items()}
        diff, out, shared = FM.diff(self.rooms.maps, self.learned.van.maps), {}, collections.defaultdict(list)
        self.changed = {m for m, (how, _cells) in diff.items() if how != "same"}
        for m in sorted(m for m in self.world.reached if m < FM.MAPS):
            how, cells = diff[m]
            rows = [r[:4] for r in now.get(m, ()) if E.room_size(r[1])[0]]
            cells = set(cells) | self._opened(m, rows)
            if how == "room" or not rows or self._outside(m, rows, cells) or self.world.copies(m) != self.old.copies(m) \
                    or self._unwalled(m, rows, cells):
                how = "build"
            elif cells:
                how = "cells"
            out[m] = how, rows, cells
            for r in rows if how != "build" else ():
                shared[r[1]].append((not next(a for *q, a in now[m] if q[1] == r[1]), m))
        for maps in shared.values():        # the map the room is tied to surely keeps it, and those just like it
            keeps = min(maps)[1]
            for _loose, m in sorted(maps)[1:]:
                changed = any(self._signature(k) != self._signature(k, True) for k in (m, keeps))
                if changed and self._signature(m) != self._signature(keeps):
                    out[m] = "build", out[m][1], out[m][2]
        return out

    def _opened(self, m, rows):
        """The cells the mod left as they were but lets the party come to, where the remaster has a wall or nothing; the way to
        an exit the remaster walled off, if what lies behind it is the mod's."""
        def seen(at):       # (where a scene only hides the party the remaster has a wall)
            return any(room.is_open(n, (at[0] + dx, at[1] + dy)) for _i, name, dx, dy in rows for room in [self.room(name)] for n in room.grids())
        out, mine, theirs = set(), self.world.arrivals[m], self.old.arrivals[m]
        self.fresh[m] = self.world._floor(m, {a for a in mine if a not in theirs or seen(a)}) - self.old._floor(m, set(filter(seen, theirs)))
        for way in self.world.ways(m):
            if way.to[0] in self.changed and not any(way.at == (c[0] - dx, c[1] - dy) for _i, name, dx, dy in rows
                                                     for _l, _o, _p, c in self.room(name).objects(DOOR)):
                path = FC.snes_path(self.world.levels(m), self.world.arrivals[m], way.at)
                self.fresh[m] |= {c for c in path if not seen(c)}
        for c in self.fresh[m]:
            for _i, name, dx, dy in rows:
                room, at = self.room(name), (c[0] + dx, c[1] + dy)
                pr = self.R._cells(name)[0]
                inside = 0 <= at[1] < len(pr) and 0 <= at[0] < len(pr[0])
                if inside and room.grids() and (not any(pr[at[1]][at[0]][0]) or not any(room.is_open(n, at) for n in room.grids())):
                    out.add(c)
        return out

    def _unwalled(self, m, rows, cells):
        """Whether the party walks out of a map the remaster only shows in scenes (its room has no walls)."""
        return bool(cells) and bool(self.world.ways(m)) and any(not self.room(r[1]).grids() for r in rows)

    @functools.lru_cache(maxsize=None)
    def _signature(self, m, vanilla=False):
        """What a room of map m must be like: maps that share one of the game's need the same."""
        world, maps = (self.old, self.learned.van.maps) if vanilla else (self.world, self.rooms.maps)
        ways = sorted((w.at, w.to) for w in world.ways(m)) if m in world.reached else []
        return world.tiles(m), ways, self.chests(m, vanilla), maps.props(m)[5]

    def _outside(self, m, rows, cells):
        """Whether the mod has the party walk where the map's PR rooms have no cell for it, and the game didn't, or a chest of
        its own there within the party's reach (the remaster left some of the game's hidden passages out)."""
        sizes = {r[1]: E.room_size(r[1]) for r in rows}
        changed, before = set(cells), self.old.floor.get(m, ())
        inside = lambda x, y: any(0 <= x + dx < sizes[r][0] and 0 <= y + dy < sizes[r][1] for _i, r, dx, dy in rows)  # noqa: E731
        floor, was = self.world.floor[m], set(self.chests(m, True))
        return any((c in changed or c not in before) and not inside(*c) for c in floor) or \
            any(c not in was and not inside(*c[:2]) and floor & {(c[0] + i, c[1] + j) for i, j in ((0, 1), (1, 0), (0, -1), (-1, 0))}
                for c in self.chests(m))

    def chests(self, m, vanilla=False):
        return sorted((c["x"], c["y"], c.get("item"), c.get("gp"), c.get("battle"), c["switch"])
                      for (mm, _n), c in self._chests(vanilla).items() if mm == m)

    @functools.lru_cache(maxsize=None)
    def _chests(self, vanilla=False):
        return (self.port.van if vanilla else self.port.mod).chests()

    # --- files ---

    def room(self, name):
        if name not in self.files:
            self.files[name] = RoomFile(name, self.ids[name], self.R.group_of(name), E.room_dir(name))
        return self.files[name]

    def package(self, room):
        path = f"{RES}/{room.folder}/package.json"
        if (room.group, path) not in self.packages:
            with open(self.gd.asset_path(room.group, path), encoding="utf-8-sig") as f:
                self.packages[room.group, path] = json.load(f)
        return self.packages[room.group, path]

    def script(self, room, name, doc, row=False):
        """A script file of a room (its package entry, and a row in script.csv for one an object starts): the row's id."""
        room.scripts[name] = doc
        entry = next(e for e in self.package(room)["map"] if e["name"] == room.name)
        entry["script"] = [s for s in entry.get("script") or [] if s["name"] != name] + [{"name": name, "asset": f"{room.name}/{name}"}]
        if row:
            t = self.mm.table("script")
            have = next((i for i, r in t.rows.items() if r["script_name"] == name), None)
            return have if have is not None else t.add({"script_name": name})
        return None

    def new_room(self, m, like, tail=""):
        """A PR map of its own for SNES map m, in the group of the PR room `like`."""
        host = self.room(like)
        pkg = self.package(host)
        n = 1 + max(int((e["name"].split("_") + ["0"])[2]) for e in pkg["map"])
        name = f"{host.folder}_{n}"
        pkg["map"].append({"name": name, "tilemap": f"{name}/tilemap", "collision": f"{name}/collision",
                           "entity_default": f"{name}/entity_default", "entity": [], "script": [], "route_instruction": []})
        maps, scripts = self.mm.table("map"), self.mm.table("map_script")
        pid = 1 + max(i for i in maps.rows if i < 800)          # (the games' system maps are from 800 up)
        sc = f"sc_map_{name[4:]}"
        sid = scripts.add({"script_name": sc})
        maps.add({"map_name": name, "script_id": sid, "environmental_se_id": 0, "floor": 0}, copy_of=self.ids[like], id=pid)
        out = RoomFile(name, pid, host.group, host.source, new=True)
        self.files[name], self.ids[name] = out, pid
        self.script(out, sc, self.R._map_script(host.source, like, name))
        return out

    # --- drawing ---

    def build(self, m):
        """Map m drawn whole: its rooms (one, or one for each place that leads into it)."""
        built = self.learned.build(self.rooms, m, keep=[at for at, last in self.world.backs(m) if at != last] +
                                   [at for at in self.world.arrivals[m] if max(at) < FR.SIZE])       # (a scene's party on a wall too)
        copies, rows = self.world.copies(m), []
        for k, source in enumerate(copies):
            room = self.new_room(m, built.like)
            self.rows(m, room)
            tm = room.doc("tilemap")
            room.docs["tilemap"] = self.R.drawn_map(tm, built.room, far=built.far, water=built.water)
            room.touched |= {"collision", "entity_default"}
            w, h = built.room.width, built.room.height
            levels = {n: {(x + built.dx, y + built.dy) for x, y in built.levels.collision_cells(n)}
                      for n in ("Ground", "Bottom")}
            for at, last in self.world.backs(m):          # the step off the map
                if at != last:
                    levels["Ground"].add((at[0] + built.dx, at[1] + built.dy))
            room.entry_only = {n: {(x + built.dx, y + built.dy) for x, y in changes.keys() - built.levels.open[n]}
                               for n, changes in built.levels.switch.items() if changes}
            room.docs["collision"] = {"id": 6, "name": "CollisionGroup", "opacity": .44, "type": "group", "visible": True, "x": 0, "y": 0, "layers": [
                {"data": [OPEN if (x, y) in cells else SHUT for y in range(h) for x in range(w)], "height": h, "id": 7 + i, "name": n + "Collision",
                 "opacity": 1, "type": "tilelayer", "visible": True, "width": w, "x": 0, "y": 0}
                for i, (n, cells) in enumerate([("Bottom", levels["Bottom"]), ("Ground", levels["Ground"])]) if cells or n == "Ground"]}
            room.docs["entity_default"] = {"height": h, "id": 16, "layers": [], "name": "DefaultObjectGroup", "opacity": 1, "type": "group",
                                           "visible": True, "width": w, "x": 0, "y": 0}
            room.docs.pop("damage", None)
            room.levels = lambda at, b=built: b.levels.grid((at[0] - b.dx, at[1] - b.dy))
            room.layer("GroundObject")
            for grid, cells in built.levels.switch.items():
                for (x, y), to in sorted(cells.items()):
                    room.add(TO_LAYER, (x + built.dx, y + built.dy), {"action_id": 1, "direction": 0, "layer": LAYER_NO[to], "link_object_id": 0,
                                                                      "script_id": 0}, layer=grid + "Object")
            rows.append((room.pid, room.name, built.dx, built.dy))
            if source is not None:
                self.copy_for[m, source] = k
            self.damage(room, m, built.dx, built.dy)
            self.colors(m, room, built.model.group, [[tuple(built.room.layers[n][y][x] for n in self.R.LAYERS) for x in range(w)] for y in range(h)],
                        built.dx, built.dy)
        self.place[m] = rows
        self.stats["built"] += 1
        self.stats["unknown cells"] += built.room.unknown
        self.stats["floors in two tiles"] += built.lost
        return built

    def damage(self, room, m, dx, dy):
        """The floors that hurt: a layer like the remaster's (tile_damage.csv's row in the hurting cells)."""
        cells = {(x + dx, y + dy) for y, row in enumerate(self.world.tiles(m)) for x, p in enumerate(row) if p[1] & FR.DAMAGE and p[0] & 7}
        if not cells:
            return
        w, h = room.size()
        entry = next(e for e in self.package(room)["map"] if e["name"] == room.name)
        entry["damage"] = f"{room.name}/damage"
        room.docs["damage"] = {"id": 900, "name": "DamageGroup", "opacity": 1, "type": "group", "visible": True, "x": 0, "y": 0, "layers": [
            {"data": [int((x, y) in cells) for y in range(h) for x in range(w)], "height": h, "id": 901, "name": "GroundDamage", "opacity": 1,
             "type": "tilelayer", "visible": True, "width": w, "x": 0, "y": 0}]}
        room.touched.add("damage")
        self.stats["rooms with a floor that hurts"] += 1

    def colors(self, m, room, group, cells, dx, dy):
        pairs = FR.grade(self.learned, self.rooms, m, cells, group, dx, dy)
        if pairs:
            self.grades.append((room.pid, room.name, f"map {m}", pairs))

    def patch(self, m, rows, cells):
        """The cells the mod changed drawn anew in the map's own PR rooms."""
        recolored = self.rooms.maps.props(m)[5] != self.learned.van.maps.props(m)[5]
        for pid, name, dx, dy in rows:
            room = self.room(name)
            pr, tm = self.R._cells(name)
            w, h = len(pr[0]), len(pr)
            low, grids = FR.low_cells(name), room.grids()
            mdl = self.learned.model(self.rooms, m, group=room.group)
            new, old = mdl.sees(self.rooms, m), mdl.sees(self.learned.van, m)
            put, lv, was = {}, self.world.levels(m), self.old.levels(m)
            redrawn = self._redrawn(m)

            def laid(stack, levels, c):     # (a wall that stands in water keeps the bed and the water: nobody walks there)
                return stack if stack[1] and stack[2] and not levels.p[c[1]][c[0]] & 7 else FR.under_head(stack)
            inside = {(x, y) for x in range(-1, SIZE + 1) for y in range(-1, SIZE + 1) if 0 <= x + dx < w and 0 <= y + dy < h and 0 <= x < SIZE and 0 <= y < SIZE}
            for x, y in sorted(inside):
                at = x + dx, y + dy
                under = at in low
                if not redrawn & {(x, y), (x, y - 1), (x, y + 1), (x - 1, y), (x + 1, y)}:
                    continue        # (the SNES shows what it did, whatever one does there: so does the remaster)
                if new[x, y] is None:
                    self.stats["cells left as they were"] += (x, y) in cells
                    continue
                mine = laid(new[x, y], lv, (x, y)) if under else new[x, y]
                if (x, y) not in cells:         # a cell that only looks different beside the changed ones
                    have = pr[at[1]][at[0]][0]
                    theirs = old[x, y] and (laid(old[x, y], was, (x, y)) if under else old[x, y])
                    if new[x, y] == old[x, y] or have != theirs:
                        continue
                put[at] = mine
            shut = {}
            kind = lambda v, c: v.p[c[1]][c[0]] & 7  # noqa: E731
            for x, y in sorted(inside & set(cells)):
                at = x + dx, y + dy
                have = {n: room.is_open(n, at) for n in grids}
                if kind(lv, (x, y)) == kind(was, (x, y)) and any(have.values()) == ((x, y) in lv.states):
                    continue
                want = self.like_near(room, lv, was, cells, (x, y), dx, dy)
                for n in grids:
                    if want[n] != have[n]:
                        shut[(n, *at)] = OPEN if want[n] else SHUT
            if put:
                self.R._put_patch(room.doc("tilemap"), {"layers": [], "id": 0}, {at: (st, SHUT) for at, st in put.items()}, room.group,
                                  water=self.learned.water(self.rooms, m, [(x - dx, y - dy) for (x, y), st in put.items() if st[1]]))
            for (n, x, y), v in shut.items():
                lay = grids[n]
                if x < lay["width"] and y < lay["height"]:
                    lay["data"][y * lay["width"] + x] = v
                    room.touched.add("collision")
            self.switches(room, m, cells, dx, dy)
            self.stats["patched rooms"] += 1
            self.stats["patched cells"] += len(put)
            if recolored:
                final = [[put.get((x, y), pr[y][x][0]) for x in range(w)] for y in range(h)]
                self.colors(m, room, room.group, final, dx, dy)
        self.place[m] = rows

    def _redrawn(self, m):
        """The cells of map m that don't look as in the game: another picture, or another part of it over the walkers."""
        import numpy as np
        out, sides = set(), [(rooms.look(m), *rooms.cells(m)[:2]) for rooms in (self.learned.van, self.rooms)]
        known = {}
        for y in range(SIZE):
            for x in range(SIZE):
                was, now = ((look, bg1[y][x], bg2[y][x] if bg2 else None) for look, bg1, bg2 in sides)
                if (was[1:], now[1:]) not in known:
                    parts = [look.tile(n) for look, *tiles in (was, now) for n in tiles if n is not None]
                    half = len(parts) // 2
                    known[was[1:], now[1:]] = was[1:] == now[1:] or np.array_equal(now[0].pixels(*now[1:]), was[0].pixels(*was[1:])) and \
                        (was[2] is None) == (now[2] is None) and \
                        all(np.array_equal(p[..., 3] > 0, q[..., 3] > 0) for a, b in zip(parts[:half], parts[half:]) for p, q in zip(a, b))
                if not known[was[1:], now[1:]]:
                    out.add((x, y))
        return out

    def redraw(self, m):
        """Map m drawn whole after all: its patched room can't be walked as the SNES's."""
        for r in self.place[m]:
            if not any(r[1] == q[1] for o, rows in self.place.items() if o != m for q in rows):
                self.files.pop(r[1], None)
        self.how[m] = "build", self.how[m][1], self.how[m][2]
        self.grades = [g for g in self.grades if g[2] != f"map {m}"]
        self.stats["patched rooms drawn anew"] += 1
        self.build(m)

    @staticmethod
    def like_near(room, now, was, cells, at, dx, dy):
        """{walking layer: open} of a changed cell in a room of the game's: as on the nearest cell the mod left alone that lets
        the same levels pass (the remaster's layers aren't always the SNES's levels)."""
        kind, grids = now.p[at[1]][at[0]] & 7, room.grids()
        if at not in now.states:
            return dict.fromkeys(grids, False)
        near = [(abs(x - at[0]) + abs(y - at[1]), n) for x, y in was.states if (x, y) not in cells and was.p[y][x] & 7 == kind
                for n in [tuple(room.is_open(g, (x + dx, y + dy)) for g in grids)] if any(n)]
        if near:
            return dict(zip(grids, min(near)[1]))
        return {n: at in (now.open[n] if len(grids) > 1 and now.two and n in now.open else now.states) for n in grids}

    def settle(self, m):
        """Walks a patched map's rooms and opens what only the SNES lets one walk to, shuts what only the room does. False: that
        isn't enough (levels its layers can't tell apart)."""
        now, was = self.world.levels(m), self.old.levels(m)
        for k, (_pid, name, dx, dy) in enumerate(self.place[m]):
            room, grids = self.room(name), self.room(name).grids()
            doors = {(c[0] - dx, c[1] - dy) for _l, _o, _p, c in room.objects(DOOR)}
            for _round in range(4) if grids else ():
                short, over, walls = set(), set(), set()
                for at in self.walked.real(m, k):
                    s, o = self.walked.differences(m, k, at)
                    short, over = short | s, over | o
                    walls |= {c for c in self.walked.area(m, k, at)[0] if c not in now.states and 0 <= c[0] < SIZE and 0 <= c[1] < SIZE}
                over -= doors
                if not short and not over:
                    break
                shut = {c for c in over if c not in now.states} or walls - doors
                want = {c: self.like_near(room, now, was, short, c, dx, dy) for c in short
                        if not any(room.is_open(n, (c[0] + dx, c[1] + dy)) for n in grids)}
                want.update({c: dict.fromkeys(grids, False) for c in (shut if over else ())})
                if not want:
                    return False
                for (x, y), how in want.items():
                    for n, a in how.items():
                        if x + dx < grids[n]["width"] and y + dy < grids[n]["height"]:
                            grids[n]["data"][(y + dy) * grids[n]["width"] + x + dx] = OPEN if a else SHUT
                room.touched.add("collision")
                self.stats["cells settled"] += len(want)
            else:
                if grids:
                    return False
        return True

    @staticmethod
    def layer_near(room, was, cells, level, at, dx, dy):
        """The walking layer a level of the SNES's ("Ground": upper, "Bottom": lower) has in a room of the game's near a cell."""
        kind = {"Ground": 1, "Bottom": 2}[level]
        near = [(abs(x - at[0]) + abs(y - at[1]), n) for x, y in was.states if (x, y) not in cells and was.p[y][x] & 7 == kind
                for n in room.grids() if room.is_open(n, (x + dx, y + dy))]
        return min(near)[1] if near else level

    def switches(self, room, m, cells, dx, dy):
        """The layer changes of a room with two levels, where the mod moved the cells they are on."""
        now, was = self.world.levels(m), self.old.levels(m)
        if len(room.grids()) < 2 or now.switch == was.switch:
            return
        now_at, was_at = ({c for at in v.switch.values() for c in at} for v in (now, was))
        room.remove(*(o for _l, o, _p, (x, y) in room.objects(TO_LAYER) if (x - dx, y - dy) in was_at - now_at))
        for grid, ats in now.switch.items():
            for (x, y), to in ats.items():
                here, there = (self.layer_near(room, was, cells, v, (x, y), dx, dy) for v in (grid, to))
                if (x, y) not in was.switch[grid] and here != there:
                    room.add(TO_LAYER, (x + dx, y + dy), {"action_id": 1, "direction": 0, "layer": LAYER_NO[there], "link_object_id": 0,
                                                          "script_id": 0}, layer=here + "Object")

    # --- what is in them ---

    def cells_of(self, m, at, source=None):
        """[(room, PR cell)] of an SNES cell: in the map's own rooms, for a map with copies in the one for `source`."""
        rows = self.place[m]
        if source is not None and (m, source) in self.copy_for:
            rows = [rows[self.copy_for[m, source]]]
        out = []
        for _pid, name, dx, dy in rows:
            room = self.room(name)
            w, h = room.size()
            x, y = self.around(m, at[0] + dx, at[1] + dy)
            if 0 <= x < w and 0 <= y < h:
                out.append((room, (x, y)))
        return out

    @staticmethod
    def around(m, x, y):
        """A cell of a PR map; the worlds go round."""
        return (x % WD.SIZES[m - E.WORLD_MAP], y % WD.SIZES[m - E.WORLD_MAP]) if E.is_world(m) else (x, y)

    def decorate(self, m, before=None):
        """The torches, opening doors and counters of a map's tiles. before: the cells the mod changed, in a room of the game's."""
        ts = self.rooms.key(m)[0]
        bg1 = self.rooms.cells(m)[0]
        chests = {(c[0], c[1]) for c in self.chests(m)}
        for x, y in sorted(before if before is not None else ((x, y) for y in range(SIZE) for x in range(SIZE))):
            found = [p for p in self.decor.of(ts, bg1[y][x]) if (x, y) not in chests or p[0] != REGION]
            for k in range(len(self.place[m])):
                _pid, name, dx, dy = self.place[m][k]
                room, at = self.room(name), (x + dx, y + dy)
                w, h = room.size()
                if not (0 <= at[0] < w and 0 <= at[1] < h):
                    continue
                if before is not None:
                    room.remove(*(o for _l, o, _p, c in room.objects(*DECOR) if c == at))
                if found:
                    self.decor.put(room, at, found)
                    self.stats["decorations"] += len(found)

    def doors(self, m):
        """Every way out of a map as the remaster's doors: its own object there sent where the mod sends it, else a new one. A
        door of the remaster's on no way the mod has goes, unless the original had none there either; one that stands for an
        event of the original's goes with it, and so does one into a room no map of the mod is shown as."""
        shown = {r[0] for rows in self.place.values() for r in rows}
        sources = [s for (mm, s) in self.copy_for if mm == m] or [None]
        events = {t[:2] for t in self.old.triggers.get(m, ()) if t[2] == "event"} - {t[:2] for t in self.world.triggers.get(m, ())}
        was = {}
        if m in self.old.reached:
            for w in self.old.ways(m):
                was.setdefault(w.at, w.to)
        for source in sources:
            rows = self.place[m] if source is None else [self.place[m][self.copy_for[m, source]]]
            ways = self.world.ways(m, source)
            for pid, name, dx, dy in rows:
                room = self.room(name)
                w, h = room.size()
                theirs, before = {} if room.new else self.theirs(m, room, was, {w.at for w in ways}, dx, dy), room.objects(DOOR)
                used = set()
                for way in ways:
                    at = self.around(m, way.at[0] + dx, way.at[1] + dy)
                    objs = theirs.get(way.at, [])
                    if not objs and not (0 <= at[0] < w and 0 <= at[1] < h):
                        continue
                    if objs and was.get(way.at) == way.to and self.same_place(way.to[0]):
                        used.update(map(id, objs))
                        self.stats["doors kept"] += len(objs)
                        continue
                    if not objs and was.get(way.at) == way.to and self.same_place(way.to[0]) and not room.new and not (
                            {way.at, (min(max(way.at[0], 0), SIZE - 1), min(max(way.at[1], 0), SIZE - 1))} & self.fresh.get(m, set())):
                        self.stats["ways the remaster has no door for either"] += 1
                        continue
                    land = self.land(way, m)
                    if land is None:
                        self.notes.append(f"map {m} {way.at}: nowhere to land for {way.to}")
                        continue
                    for o in objs:
                        room.set(o, map_id=land[0], point_id=land[1])
                        used.add(id(o))
                    self.stats["doors sent on" if objs else "doors added"] += max(len(objs), 1)
                    if not objs:
                        for lay in room.object_layers(at):
                            room.add(DOOR, at, {"action_id": 3, "direction": 0, "link_object_id": 0, "map_id": land[0], "point_id": land[1],
                                                "script_id": 0}, layer=lay)
                        if room.new:
                            room.add(ICON, at, {"direction": 4, "minimap_icon_type": OUTSIDE if E.is_world(way.to[0]) else STAIRS}, layer="MinimapObject")
                    if room.new and way.source is not None and not room.is_open("Ground", at) and not room.is_open("Bottom", at):
                        self.stats["doors in a wall"] += 1
                if room.new:
                    continue
                for o in [o for _lay, o, _p, _c in before if id(o) not in used]:
                    at = self.around(m, cell_of(o)[0] - dx, cell_of(o)[1] - dy)
                    tied = any(id(o) in map(id, objs) for objs in theirs.values())
                    if tied or at in was or at in events or props(o).get("map_id") not in shown:
                        room.remove(o)
                        self.stats["doors gone"] += 1
                    else:
                        self.stats["doors of the remaster's own"] += 1
                        self.notes.append(f"{name} (map {m}): the remaster's door at {at} to {props(o).get('map_id')} stands for no way of the SNES's")

    def theirs(self, m, room, ways, now, dx, dy):
        """{SNES cell of a way: the PR's doors for it}: on the cell (of the original's ways, or one of the mod's: `now`, where the
        original has an event), else beside it where no other way is nearer."""
        out, free = collections.defaultdict(list), []
        for _lay, o, _p, c in room.objects(DOOR):
            at = self.around(m, c[0] - dx, c[1] - dy)
            (out[at].append(o) if at in ways or at in now else free.append((at, o)))
        for at, o in free:
            near = sorted((abs(x - at[0]) + abs(y - at[1]), (x, y)) for x, y in ways if max(abs(x - at[0]), abs(y - at[1])) <= BESIDE)
            if near:
                out[near[0][1]].append(o)
        return out

    def same_place(self, m):
        """Whether the doors the game has into a map still lead to it: it has its own room, and the mod left it in place."""
        return m >= FM.MAPS or self.how.get(m, ("build",))[0] != "build"

    def land(self, way, m):
        """(PR map id, arrival point) of a way's landing cell; a point is added where the room has none there, facing so."""
        to, x, y, face = way.to
        found = self.cells_of(to, (x, y), m) if to in self.place else []
        if not found:
            return None
        if len(found) > 1:                      # (the remaster's own copies of a map: the one that leads back here)
            mine = {r[0] for r in self.place[m]}
            found.sort(key=lambda f: not any(p.get("map_id") in mine for _l, _o, p, _c in f[0].objects(DOOR)))
        room, at = found[0]
        if way.source is not None:
            if any(c == at for _l, _o, _p, c in room.objects(OPENER)):
                at = self.door_arrival(room, at, face)
            elif not E.is_world(to):
                people = {(a - x + at[0], b - y + at[1]) for _, _, a, b in self.world.rom.npcs().get(to, ())}
                at, face = self.npc_door_arrival(room, at, face, people)
        at = self.stand(room, at)
        if way.source is not None:
            at = self.stair_arrival(room, at, {r[0] for r in self.place[m]})
        direction = 1 << face
        for _lay, o, p, c in room.objects(POINT):
            if c == at and p.get("direction") == direction:
                return room.pid, p["object_id"]
        new = room.next_id((POINT,))
        titles = {"title_id": "", "title_type": 0} if E.is_world(to) else self.title(room, way.source is not None)
        room.add(POINT, at, {"direction": direction, "link_object_id": 0, "object_id": new, **titles})
        self.stats["arrival points added"] += 1
        return room.pid, new

    @staticmethod
    def npc_door_arrival(room, at, face, people):
        """A door that fights the party can be back when the room reloads.
        Use the room's own landing one step clear, facing away from the door."""
        if at not in people:
            return at, face
        gates = {c for _l, _o, _p, c in room.objects(DOOR)}
        if at not in gates:
            return at, face
        points = {(c, p.get("direction")) for _l, _o, p, c in room.objects(POINT)}
        for d in dict.fromkeys((face, *FW.STEPS)):
            dx, dy = FW.STEPS[d]
            cell = (at[0] + dx, at[1] + dy)
            if (cell, 1 << d) not in points or cell in gates or cell in people:
                continue
            if any(room.is_open(layer, at) and room.is_open(layer, cell) for layer in room.grids()):
                return cell, d
        return at, face

    @staticmethod
    def stair_arrival(room, at, source_ids):
        """A return stair can sit one tile farther into the room than in the original.
        If the only step goes straight back, land across it on the same floor."""
        x, y = at
        exits = room.objects(DOOR)
        if not exits or any(c == at for _l, _o, _p, c in exits):
            return at
        floors = [l for l in room.grids() if room.is_open(l, at)]
        steps = {(dx, dy) for dx, dy in FW.STEPS.values()
                 if any(room.is_open(l, (x + dx, y + dy)) for l in floors)}
        if len(steps) != 1:
            return at
        dx, dy = next(iter(steps))
        door, inside = (x + dx, y + dy), (x + 2 * dx, y + 2 * dy)
        destinations = {p.get("map_id") for _l, _o, p, c in exits if c == door}
        if not destinations or any(c == inside for _l, _o, _p, c in exits):
            return at
        # A remapped floor's door may still name its old destination when we
        # get here. The original arrival point marks the stairs in that case.
        if not destinations.intersection(source_ids) and not any(c == door for _l, _o, _p, c in room.objects(POINT)):
            return at
        gates = {c for _l, _o, _p, c in exits}
        for layer in floors:
            if room.is_open(layer, door) and room.is_open(layer, inside):
                if any((c := (inside[0] + a, inside[1] + b)) not in gates and room.is_open(layer, c)
                       for a, b in FW.STEPS.values()):
                    return inside
        return at

    @staticmethod
    def door_arrival(room, door, face):
        """Normally the party stands below an opening door. On a return through a south exit
        that can leave only one step, straight back out of the room (both wings of Troia)."""
        x, y = door
        below = x, y + 1
        if face != FW.UP:
            return below

        def leads_inside(at):
            a, b = at
            beside = [(a + dx, b + dy) for dx, dy in FW.STEPS.values() if (a + dx, b + dy) != door]
            return any(room.is_open(layer, at) and any(room.is_open(layer, c) for c in beside) for layer in room.grids())

        above = x, y - 1
        return above if not leads_inside(below) and leads_inside(above) else below

    @staticmethod
    def stand(room, at):
        """The cell itself where one can stand on it or no one can near it, else the nearest open one."""
        grids = room.grids()
        if not grids or any(room.is_open(n, at) for n in grids):
            return at
        near = sorted((abs(x) + abs(y), x, y) for x in range(-2, 3) for y in range(-2, 3) if any(room.is_open(n, (at[0] + x, at[1] + y)) for n in grids))
        return (at[0] + near[0][1], at[1] + near[0][2]) if near else at

    def put_chests(self, m):
        """The mod's chests: the remaster's own on the same cells hold what the mod's do; others come and go."""
        ts, bg1 = self.rooms.key(m)[0], self.rooms.cells(m)[0]
        want = {(c[0], c[1]): c for c in self.chests(m)}
        was = {(c[0], c[1]): c for c in self.chests(m, True)}
        for pid, name, dx, dy in self.place[m]:
            room = self.room(name)
            w, h = room.size()
            have = {} if room.new else {(c[0] - dx, c[1] - dy): (o, p) for _l, o, p, c in room.objects(CHEST)}
            for at, (o, p) in have.items():
                if at not in want and at in was:
                    room.remove(o, *(r for _l, r, q, _c in room.objects(REGION) if p.get("link_object_id") and q["object_id"] == p["link_object_id"]))
                    self.stats["chests gone"] += 1
            for (x, y), (_x, _y, item, gp, battle, switch) in sorted(want.items()):
                at = x + dx, y + dy
                if not (0 <= at[0] < w and 0 <= at[1] < h):
                    continue
                if not room.new and was.get((x, y)) == want[x, y] and ((x, y) in have or (x, y) not in self.fresh.get(m, ())):
                    self.stats["chests kept" if (x, y) in have else "chests the remaster hasn't either"] += 1
                    continue
                content = GIL if item is None else self.port.content_of_item(item)
                if not content:
                    self.notes.append(f"map {m} chest {(x, y)}: item {item} has no PR content")
                    content = 0
                boxed, sound, bend, region = self.decor.chest(ts, bg1[y][x])
                values = {"content_id": content, "content_num": 1 if item is not None else gp}
                if (x, y) in have:
                    o, p = have[x, y]
                    boxed = p["message_key"] in (FOUND[True, False], FOUND[True, True])
                    entity, script = p["entity_id"], p.get("script_id") or 0
                    room.set(o, **values, message_key=FOUND[boxed, item is None])
                    self.stats["chests kept"] += 1
                else:
                    link = self.decor.put(room, at, [region]) if region else 0
                    p = room.add(CHEST, at, {
                        **values, "accept_action_direction": 15, "action_id": 6, "asset_id": 0, "collision": True, "direction": 15,
                        "flag_id": CHEST_FLAGS + switch, "interactive_icon_type": 5, "interactive_icon_v_offset": 0, "link_object_id": link,
                        "message_key": FOUND[boxed, item is None], "pick_up": bend, "script_id": 0, "se_id": sound, "talk_target_transportation_ids": ""})
                    o = next(o for _l, o, q, _c in room.objects(CHEST) if q["entity_id"] == p["entity_id"])
                    entity, script = p["entity_id"], 0
                    self.new_chest(room, CHEST_FLAGS + switch, boxed)
                    self.stats["chests added"] += 1
                if battle is None:
                    room.set(o, script_id=0)
                else:
                    room.set(o, script_id=self.trap(room, entity, battle + 1, script))
                    self.stats["chests with monsters"] += 1

    def new_chest(self, room, flag, boxed):
        """The chest's row in treasure_box.csv: what the map screen and the ending count (chests, and what lies about)."""
        t = self.mm.table("treasure_box")
        area = self.mm.table("map").rows[room.pid]["area_id"]
        if not any(int(r["flag"]) == flag for r in t.rows.values()):
            t.add({"flag": flag, "gps_area_id": area, "treasure_type": 1 if boxed else 2, "count": 1})

    def trap(self, room, entity, party, script):
        """The script of a chest with monsters in it, as the remaster's: a word, the fight, and what the chest holds after."""
        name = self.mm.table("script").rows[script]["script_name"] if script else f"sc_t_{room.name[4:]}_{entity}"
        doc = lambda name, *commands: script_doc(name, [command("Nop", label="Main"), *commands, command("Exit")])  # noqa: E731
        first = doc(name, command("Msg", texts=[MONSTERS]), command("Encount", ints=[party], texts=[name + "_after"]))
        first["SystemFlag"]["KeepPlayerPuppet"] = 1
        self.script(room, name + "_after", doc(name + "_after", command("FadeIn", ints=[255], floats=[.7]), command("TreasureBox", ints=[entity, 1])))
        return self.script(room, name, first, row=True)

    def secret_doors(self, m, room, dx, dy):
        """The shut doors an event opens in a room of map m, as the remaster's: the cells of the door are walked on, an object
        shuts them (the remaster's own stays where it has one), and a script takes it away and swings the door's picture open
        (E.door_scripts finds that for the event). A door's script is always ours: the remaster's also hides switches that went
        with its story, and keeps the door open by a flag that nothing opens it by any more."""
        bg1 = self.rooms.cells(m)[0]
        for lay, o, p, (x, y) in room.objects(REGION):
            if not (0 <= x - dx < SIZE and 0 <= y - dy < SIZE) or bg1[y - dy][x - dx] & 0x7F != E.SECRET_DOOR:
                continue
            shut = [(s, at) for _l, s, q, at in room.objects(SPOT) if q.get("collision") and at[0] - x in (0, 1) and at[1] - y in (0, 1)]
            for s, _at in shut:
                room.set(s, entity_id=room.next_id(key="entity_id"))
            if not shut:
                at = x, y + 1
                room.add(SPOT, at, dict(SHUT_DOOR), layer=lay, name="Shut", px=(x * CELL, (y + 2) * CELL, CELL, CELL, 2025))
                shut = [next((s, at) for _l, s, _q, c in room.objects(SPOT) if s["name"] == "Shut" and c == at)]
            grid = room.grids()[lay.removesuffix("Object")]
            for at in {(c[0], y + k) for _s, c in shut for k in (0, 1)}:
                if grid["data"][at[1] * grid["width"] + at[0]] == SHUT:
                    grid["data"][at[1] * grid["width"] + at[0]] = OPEN
                    room.touched.add("collision")
            who = [props(s)["entity_id"] for s, _at in shut]
            script = f"sc_s_{room.name[4:]}_door{who[0]}"
            parts = [[command("Hide")] for _ in who] + [[command("PlayAnim")]]
            body = [command("Nop", label="open"), *(command("SetPuppet", [k, i, 0]) for k, i in enumerate([*who, p["entity_id"]])),
                    command("ExecPuppet"), command("Return")]
            # As the remaster's, or the door stays shut in the picture (tried in the game one by one): the sound's third value 0, a
            # command between the call and the exit, and a local variable. That command is the remaster's: map variable 1 is 1.
            calc = command("Calc", [1, 1], texts=["MapLocalVariable", "←"])
            main = [command("Nop", label="Main"), command("PlaySE", [E.DOOR_SE, 1, 0]), command("Call", [5]), calc, command("Exit")]
            for k, part in enumerate(parts):
                body[1 + k]["operands"]["iValues"][2] = len(main) + len(body)
                body += [command("Nop", label=f"open_{k}"), *part, command("Exit")]
            for c in body:
                c["type"] = 2                                   # what a puppet does
            doc = script_doc(script, main, body)
            # This standalone script returns straight to walking. Keeping the puppet would leave
            # the field player hidden and unable to walk through the open door.
            doc["SystemFlag"].update(KeepPlayerPuppet=0, KeepBadStatusVisual=1)
            doc.update(ScriptLocal=["0"], ScriptLocalValue=[0])
            self.script(room, script, doc, row=True)
            moves(room.doc("tilemap", False), {(x + i, y + k) for i in range(int(o["width"]) // CELL) for k in range(int(o["height"]) // CELL)},
                  swings(self.R, room.group), room)
            self.stats["secret doors"] += 1

    def saves(self, m):
        """A save point on every tile that is one."""
        want, was = ({(x, y) for y, row in enumerate(w.tiles(m)) for x, p in enumerate(row) if p[0] & FW.SAVE} for w in (self.world, self.old))
        for _pid, name, dx, dy in self.place[m]:
            room = self.room(name)
            w, h = room.size()
            have = {(c[0] - dx, c[1] - dy): o for _l, o, _p, c in room.objects(SAVE_POINT)}
            if not room.new:
                room.remove(*(o for at, o in have.items() if at not in want and at in was))
            for x, y in sorted(want - set(have) - (set() if room.new else was - self.fresh.get(m, set()))):
                if 0 <= x + dx < w and 0 <= y + dy < h:
                    room.add(SAVE_POINT, (x + dx, y + dy), {"action_id": 7, "direction": 0, "link_object_id": 0, "script_id": 0, "se_id": 0})
                    self.stats["save points added"] += 1

    def passages(self, m, built):
        """The secret ways one is seen in: the remaster's marks where the mod left the room alone, ours in what it drew."""
        for _pid, name, dx, dy in self.place[m]:
            room, have = self.files.get(name), None
            if room is None:
                continue
            if not built:
                doc = room.doc(FH.PART, False)
                have = FH.marks(doc) if doc else set()
            w, h = room.size()
            cells = self.hidden.cells(m, None if built else {(x - dx, y - dy) for x, y in have})
            cells = {(x + dx, y + dy) for x, y in cells if 0 <= x + dx < w and 0 <= y + dy < h}
            if cells == (have or set()):
                continue
            room.docs[FH.PART] = FH.document(w, h, cells)
            room.touched.add(FH.PART)
            next(e for e in self.package(room)["map"] if e["name"] == name)[FH.PART] = f"{name}/{FH.PART}"
            self.stats["rooms with other hidden passages"] += 1

    # --- the maps' rows ---

    def rows(self, m, room):
        """The map.csv row of a room drawn anew: its place and title, and the monsters met there."""
        table = self.mm.table("map")
        battles = getattr(self.port, "map_battles", self._like_vanilla)
        for k, v in {**self.port.map_names(m), **battles(m)}.items():
            table.set(room.pid, k, v)

    def moods(self):
        """What a map's record says of its music (or the sound of the place) and of the ways out by magic, for the rooms whose
        record the mod changed and those drawn anew."""
        import ff4_song_map as SM
        songs, table, old = SM.load()[0], self.mm.table("map"), self.gd.table("map").rows

        def record(maps, m):                                    # (the last number, 17F, can be a mod's own: no table names it)
            p = maps.props(m)
            return {"song": p[7], "spellFlags": p[0] >> 4 & 3}
        own, said = E.alignment(twins=False), {}
        for m in self.how:
            rec, before = record(self.rooms.maps, m), record(self.learned.van.maps, m)
            first = own.get(m) and old[own[m][0][0]]
            song = str(songs.get(rec["song"], SM.SILENCE)), str(SM.AMBIENCE.get(rec["song"], 0))
            vals = {"bgm_id": song[0], "environmental_se_id": song[1], "moving_availability": MAGIC_OUT[rec["spellFlags"]]}
            if first and rec["song"] == before["song"]:
                vals.update(bgm_id=first["bgm_id"], environmental_se_id=first["environmental_se_id"])
            if first and rec["spellFlags"] == before["spellFlags"]:
                vals["moving_availability"] = first["moving_availability"]
            for pid, name, *_ in self.place[m]:
                if not (name in self.files and self.files[name].new) and rec["song"] == before["song"] and rec["spellFlags"] == before["spellFlags"]:
                    continue
                if said.setdefault(pid, vals) != vals:
                    self.notes.append(f"map {m}: {name} has another map's music or ways out by magic")
                    continue
                for k, v in vals.items():
                    if str(table.rows[pid][k]) != str(v):
                        table.set(pid, k, v)
                        self.stats[{"bgm_id": "rooms with other music", "environmental_se_id": "rooms with another sound"}.get(
                            k, "rooms with other ways out by magic")] += 1

    def _like_vanilla(self, m):
        """The monsters of a map for a port that leaves the game's battle groups where they are: a vanilla map's with the same
        group that brings them as often."""
        groups = [list(zip(g.img.read("mapBattle"), g.img.read("mapBattleProbability"))) for g in (self.port.mod, self.port.van)]
        rows, keys = self.gd.table("map").rows, ("monster_set_id", "required_steps_min", "required_steps_max")
        for v, places in E.alignment(twins=False).items():
            if v < FM.MAPS and groups[1][v] == groups[0][m] and groups[0][m][1]:
                return {k: rows[places[0][0]][k] for k in keys}
        return dict.fromkeys(keys, 0)

    def title(self, room, back=False):
        """What an arrival point says of its room: the place and the room's title, the place alone, nothing on a world; back: a
        step back into it shows nothing."""
        row = self.mm.table("map").rows[room.pid]
        named = row["map_title"] not in ("None", "", 0)
        return {"title_id": row["map_title"] if named else "", "title_type": (AREA_MAP if named else AREA) + SILENT * back}

    def renamed(self, room):
        """The arrival points of one of the game's rooms say its new title."""
        now, was = (t.rows[room.pid]["map_title"] for t in (self.mm.table("map"), self.gd.table("map")))
        for _l, o, p, _c in room.objects(POINT) if now != was else ():
            kind = p.get("title_type") or 0
            if kind and p.get("title_id") in (was, "", None):
                room.set(o, **self.title(room, kind > SILENT))
                self.stats["arrival points with another title"] += 1

    # --- all of it ---

    def run(self):
        self.how = self.plan()
        for w in range(3):
            self.place[E.WORLD_MAP + w] = [r[:4] for r in E.alignment().get(E.WORLD_MAP + w, ())]
        self.worlds = WD.Worlds(self.port, self.room, self.log)
        self.stats.update(self.worlds.draw(self.place))
        for w in range(3):                      # (the ground's other maps are scenes': nobody walks out of them)
            self.place[E.WORLD_MAP + w] = self.place[E.WORLD_MAP + w][:1]
        for m, (how, rows, cells) in self.how.items():
            self.place[m] = rows
        self.walked = Walked(self)
        for m, (how, rows, cells) in list(self.how.items()):
            if how == "build":
                self.build(m)
            elif cells or self.rooms.maps.props(m)[5] != self.learned.van.maps.props(m)[5]:
                self.patch(m, rows, set(cells))
                if not self.settle(m):
                    self.redraw(m)
        done = set()
        for m, (how, rows, cells) in self.how.items():
            first = [r for r in self.place[m] if r[1] not in done]      # (maps that are alike share a room: once is enough)
            done |= {r[1] for r in first}
            if not first:
                continue
            self.decorate(m, None if how == "build" else cells)
            self.put_chests(m)
            self.saves(m)
            self.passages(m, how == "build")
        self.moods()
        for room in [f for f in self.files.values() if not f.new]:
            self.renamed(room)
        for m in list(self.how) + [w for w in range(E.WORLD_MAP, E.WORLD_MAP + 3) if self.place[w]]:
            self.doors(m)
        self.menu = MapMenu(self, self.log)
        self.menu.run()
        FP.clear(self)              # (the remaster's people and story: ff4_events puts the mod's in)
        import ff4_cinematics
        self.scenes = ff4_cinematics.Scenes(self)
        self.scenes.write()         # (its pictures and vehicles, as the mod's events use them)
        self.write()
        for line in self.notes:
            self.log("  rooms: " + line)
        self.log("rooms: " + ", ".join(f"{n} {what}" for what, n in sorted(self.stats.items())))
        return self.report()

    def report(self):
        return {"counts": dict(self.stats), "notes": self.notes,
                "maps": {str(m): {"how": self.how[m][0] if m in self.how else "same", "rooms": [list(r) for r in rows],
                                  "copies": [[s, k] for (mm, s), k in self.copy_for.items() if mm == m]} for m, rows in self.place.items() if rows}}

    def write(self):
        """The changed files into the port, and all of a touched room's files into a folder the event front end reads."""
        shelf = tempfile.mkdtemp(prefix=f"rooms_{self.port.name}_")         # (its own: two ports may run at once)
        atexit.register(shutil.rmtree, shelf, True)
        folders = {}
        for room in self.files.values():
            base = f"{RES}/{room.folder}/{room.name}"
            docs = {part: room.docs[part] for part in room.touched if part in room.docs and not room.as_was(part)}
            for name, doc in {**docs, **room.scripts}.items():
                text, theirs = json.dumps(doc, ensure_ascii=False, separators=(",", ":")), os.path.join(room.source or "", name + ".json")
                if room.new or not os.path.exists(theirs) or open(theirs, encoding="utf-8").read() != text:     # (never the game's own file)
                    self.mm.asset(room.group, f"{base}/{name}.json", text)
            if not (docs or room.scripts or room.cleared):      # (a cleared room has none of the remaster's story layers, its own file changed or not)
                continue
            folder = folders[room.name] = os.path.join(shelf, room.name)
            if room.new:
                os.makedirs(folder)
            else:
                shutil.copytree(room.source, folder, ignore=shutil.ignore_patterns("ev_*") if room.cleared else None)
            for name, doc in {**docs, **room.scripts}.items():
                with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False)
        for (group, path), doc in self.packages.items():
            self.mm.asset(group, path, doc)
        with open(os.path.join(shelf, "rooms.json"), "w", encoding="utf-8") as f:     # (for ff4_map_check)
            json.dump(self.report(), f, ensure_ascii=False, indent=1)
        E.use_rooms({m: [(*r, True) for r in self.place[m]] for m in self.how}, folders, {r.name: r.pid for r in self.files.values() if r.new})
        last = os.path.join(E.PR_ROOT, "build", "rooms", self.port.name)            # (the last port's, for ff4_map_check by hand)
        shutil.rmtree(last, True)
        shutil.copytree(shelf, last, dirs_exist_ok=True)

    def write_colors(self, out):
        """What the kit's plugin draws beside the port's folder: room_colors.json, the rooms whose palette the mod changed
        (PrKit/RoomColors.cs), world_pictures.json, the map menu's worlds (PrKit/WorldPictures.cs), and map_menu.json, which of
        its places a room makes known (PrKit/KnownPlaces.cs)."""
        import room_grades as RC
        self.worlds.write(out)
        self.worlds.write_art(out)
        self.menu.write(out)
        colors = os.path.join(out, "room_colors.json")
        RC.write(colors, [(pid, name, key, pairs, RC.NEAR) for pid, name, key, pairs in self.grades])
        one_sheet.lower(out, colors, {r.name: r.pid for r in self.files.values()}, log=self.log)


def port(p):
    """The stage: the port's maps. Returns the MapPort (its report() and write_colors())."""
    mp = MapPort(p)
    mp.run()
    return mp

