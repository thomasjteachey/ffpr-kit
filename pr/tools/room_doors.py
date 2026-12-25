"""Which door of which Pixel Remaster room each SNES entrance is, for tools that rewire or copy rooms.

  python tools/room_doors.py build     writes data/snes_room_doors.json (needs the US ROM and the PR extract)
  python tools/room_doors.py show 334  one SNES map's rooms and doors

A SNES map is often several rooms side by side; the PR keeps those as maps of their own, or keeps two versions of one
(World of Balance and Ruin). For each SNES map the index lists its PR rooms, best first, and in each:

  dx, dy   PR cell = SNES cell + (dx, dy)
  doors    {entrance index: {"at": the PR's GotoMap objects there (object ids of the Tiled file) or "spot": [layer, x, y]
           where one can stand and no object is, "story": [[file, object id]] of its GotoMaps in story layers (ev_*.json,
           which the room's script puts in by the story), "script": [[file, object id, script, PR map id, PointIn id]] of
           events there that take the party to another room, "in": the id of the PointIn one arrives at through that
           door, or "land": [layer, x, y, facing] for a PointIn to add (neither: nowhere to stand by it), "to": [PR map id, PointIn id] its objects lead to,
           where that agrees with the SNES}}
  long     {long entrance index: its GotoMap objects}
  world    "WoB" / "WoR": the world whose map is nearest this room by the PR's doors, where one is nearer. A town's inside
           is one SNES map for both worlds (an event picks the town one comes out into) and two PR rooms
  cross    the room is the other world's by its doors: a town has a SNES map for each world, and where the PR has a room
           for each, each map is its own world's
  agree    how many of its doors lead where the SNES entrance does. A room whose doors mostly don't is a lookalike: good
           to copy, but not the room the SNES map is (own_rooms)
  stand_in the room only stands in for one a copy needs and the PR lacks (the overrides file's "only")
  own      another SNES map ranks the room higher, and it is this one's too: its doors land where this map's do
  lookalike  another place's room, by snes_maps
  other    GotoMap objects that stand for no SNES entrance (a door the PR added inside a room)

An entrance is matched to the nearest PR door within two cells. The entrance's index is its place in the map's vanilla
table (duplicates count). Room pairs come from snes_maps.pr_maps; snes_pr_maps_overrides.json's "door_rooms" adds pairs
only this index uses (a room the PR joined from halves of several SNES maps) and its "not_door_rooms" leaves some out (a
room whose door the PR kept and whose room it didn't), so no other tool's result changes. A SNES map the PR left out has
lookalikes and no own_rooms. A SNES map without entrances of its own (an event is its way out) has rooms with no doors:
where one lands there is all there is to know.

The index holds positions and object ids, never the games' content. room_clones.py uses it.
"""
import collections
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prdata as P  # noqa: E402
import snes_maps as SM  # noqa: E402
from prkit import room_walk as W  # noqa: E402

DATA_FILE = os.path.join(HERE, "..", "data", "snes_room_doors.json")
OVERRIDES_FILE = os.path.join(HERE, "..", "data", "snes_pr_maps_overrides.json")
MAPS = 415
WORLDS = (0, 1, 2)
PARENT = 0x1FF      # an entrance's destination: back to the world map
NEAR = 2            # cells between a SNES entrance and its PR door
EVENT = 2           # an object one steps on that runs a script
LANDING = 3         # cells between an entrance and the spot its other side lands on
FACING = {0: "up", 1: "right", 2: "down", 3: "left"}


def door_rooms():
    """{SNES map: [(PR room, dx, dy, the entrances it is for or None: any)]}: the overrides file's pairs for this index."""
    with open(OVERRIDES_FILE, encoding="utf-8") as f:
        return {int(m): [(e["pr"], e["dx"], e["dy"], e.get("only")) for e in es]
                for m, es in json.load(f).get("door_rooms", {}).items()}


def not_rooms():
    """{SNES map: PR rooms}: pairs this index leaves out (the overrides file's "not_door_rooms")."""
    with open(OVERRIDES_FILE, encoding="utf-8") as f:
        return {int(m): set(prs) for m, prs in json.load(f).get("not_door_rooms", {}).items()}


def _far(a, b):
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def landings(exits):
    """{SNES map: [(x, y, facing)]}: every spot vanilla's entrances land on."""
    out = collections.defaultdict(set)
    for es in exits.values():
        for e in es:
            if e["dest"] < MAPS:
                out[e["dest"]].add((e["dest_x"], e["dest_y"], e["flags"] >> 3 & 3))
    return {m: sorted(v) for m, v in out.items()}


def nearest_free(room, x, y, layers, area=None, radius=3):
    """The free cell nearest (x, y): (layer, x, y), in `area` where one is given."""
    best = None
    for n in layers:
        for a in range(-radius, radius + 1):
            for b in range(-radius, radius + 1):
                c = (n, x + a, y + b)
                if room.free(*c) and (area is None or c in area):
                    k = (abs(a) + abs(b), layers.index(n), b, a)
                    if best is None or k < best[0]:
                        best = (k, c)
    return best[1] if best else None


class Walks:
    """Which cells of a room each cell can walk to, kept."""

    def __init__(self, room):
        self.room, self.areas = room, {}

    def between(self, start, doors):
        """Whether one can walk from the cell `start` onto (or up against) one of the cells `doors`."""
        area = next((a for c, a in self.areas.items() if c == start), None)
        if area is None:
            area = self.areas[start] = self.room.reach([start])
        return any((n, x + a, y + b) in area for n, x, y in doors for a, b in ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0)))


class Rooms:
    """The PR's rooms as this index sees them: {name: Room}, and what their story layers hold."""

    def __init__(self):
        self.files, self.rooms, self.layers = SM.pr_tilemaps(), {}, {}

    def __getitem__(self, pr):
        if pr not in self.rooms:
            self.rooms[pr] = W.Room.load(os.path.dirname(self.files[pr]))
        return self.rooms[pr]

    def objects(self, pr):
        """[(file or None: the room's own, layer, object, its properties)]"""
        if pr not in self.layers:
            out = [(None,) + o for o in self[pr].objects]
            for path in sorted(glob.glob(os.path.join(os.path.dirname(self.files[pr]), "ev_*.json"))):
                with open(path, encoding="utf-8") as f:
                    out += [(os.path.basename(path),) + o for o in W.Room({}, json.load(f)).objects]
            self.layers[pr] = out
        return self.layers[pr]

    def ways(self, pr):
        """The events of a room one steps on that take the party to another: [(file, layer, object, script, target)]."""
        import port_chests as C
        import pr_script
        out = []
        for f, n, o, p in self.objects(pr):
            if p.get("object_type") == EVENT and p.get("script_id"):
                name = C.script_name(p["script_id"]) or ""
                out += [(f, n, o, name, t[:2]) for t in pr_script.journeys(name)]
        return out


def match_room(room, dx, dy, shorts, longs, lands, objects=None, ways=()):
    """One PR room's index entry for a SNES map's entrances, or None when none of them is in it and nothing lands in it."""
    walks = Walks(room)
    at, long_at, other = collections.defaultdict(list), collections.defaultdict(list), []
    door_cells, story, scripts = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)

    def claim(n, o, i):
        at[i].append(o["id"])
        door_cells[i] += [(n,) + c for c in W.cells(o)]

    def nearest(o):
        """(distance, entrance) of the entrance nearest an object."""
        return min(((_far((x - dx, y - dy), e["tiles"][0]), e["index"]) for e in shorts for x, y in W.cells(o)),
                   default=(99, None))
    for n, o, _ in room.of_type(W.GOTO_MAP):
        cs = [(x - dx, y - dy) for x, y in W.cells(o)]
        hit = min(((min(_far(c, e["tiles"][0]) for c in cs), e["index"]) for e in shorts), default=(99, None))
        far = min(((min(_far(c, t) for c in cs for t in e["tiles"]), e["index"]) for e in longs), default=(99, None))
        if hit[0] <= NEAR and hit[0] <= far[0]:
            claim(n, o, hit[1])
        elif far[0] <= NEAR:
            long_at[far[1]].append(o["id"])
        else:
            other.append((n, o))
    # a door the PR moved a cell further: the one entrance and the one door left over beside each other
    for n, o in list(other):
        near = [e["index"] for e in shorts if e["index"] not in at and
                min(_far((x - dx, y - dy), e["tiles"][0]) for x, y in W.cells(o)) == NEAR + 1]
        if len(near) == 1:
            claim(n, o, near[0])
            other.remove((n, o))
    for f, n, o, p in objects or ():
        d, i = nearest(o)
        if f and p.get("object_type") == W.GOTO_MAP and d <= NEAR:
            story[i].append([f, o["id"]])
            door_cells[i] += [(n,) + c for c in W.cells(o)]
    for f, n, o, name, to in ways:
        d, i = nearest(o)
        if d <= 1:
            if [f, o["id"], name, *to] not in scripts[i]:
                scripts[i].append([f, o["id"], name, *to])
            if i not in at and i not in story:
                door_cells[i] += [(n,) + c for c in W.cells(o)]
    points = [((n,) + W.cells(o)[0], p.get("object_id")) for n, o, p in room.of_type(W.POINT_IN)]
    used = {c[0] for cs in door_cells.values() for c in cs} | {c[0] for c, _ in points}
    layers = [n for n in (1, 2, 0) if n in used] + [n for n in (1, 2, 0) if n not in used]
    doors = {}
    for e in shorts:
        i, (x, y) = e["index"], e["tiles"][0]
        px, py = x + dx, y + dy
        rec = {k: v[i] for k, v in (("story", story), ("script", scripts)) if i in v}
        if i in at:
            rec["at"] = sorted(at[i])
        elif not rec:
            spot = next(filter(None, (nearest_free(room, px, py, [n], radius=1) for n in layers)), None)
            if spot is None:
                continue
            rec["spot"] = list(spot)
            door_cells[i] = [spot]
        # where one stands having come in by this door: where vanilla lands beside it, else beside the door, on ground
        # from which one can walk back out
        near = sorted((abs(lx - x) + abs(ly - y), lx, ly, f) for lx, ly, f in lands if abs(lx - x) + abs(ly - y) <= LANDING)
        lx, ly, facing = near[0][1:] if near else (x, y, 2)
        n0 = door_cells[i][0][0]
        found = sorted((_far(c[1:], (lx + dx, ly + dy)), _far(c[1:], door_cells[i][0][1:]), k) for c, k in points
                       if k is not None and c[0] == n0 and _far(c[1:], door_cells[i][0][1:]) <= LANDING
                       and walks.between(c, door_cells[i]))
        if found:
            rec["in"] = found[0][2]
        else:
            free = [c for r in range(4) for ox, oy in ((lx + dx, ly + dy), door_cells[i][0][1:])
                    for c in ((n0, ox + a, oy + b) for b in range(-r, r + 1) for a in range(-r, r + 1))
                    if room.free(*c) and c not in door_cells[i]]
            c = next((c for c in free if walks.between(c, door_cells[i])), None)
            if c is None and not is_there(rec):
                continue            # nowhere to stand: not a door here
            if c:
                rec["land"] = list(c) + [facing]
        doors[str(i)] = rec
    if not at and not doors and not any(nearest_free(room, x + dx, y + dy, layers, radius=1) for x, y, _ in lands):
        return None
    return {"dx": dx, "dy": dy, "doors": doors, "long": {str(k): sorted(v) for k, v in sorted(long_at.items())},
            "other": sorted(o["id"] for _, o in other), "agree": 0}


def is_there(d):
    """Whether an entrance's record says the PR has a door or an event there."""
    return "at" in d or "story" in d or "script" in d


def arrives(r, i):
    """Whether a room holds entrance i and one can stand by it."""
    d = r["doors"].get(str(i), {})
    return "in" in d or "land" in d


def owners(maps, by_world=True):
    """{PR room: the SNES maps it is}: those that rank it highest (floors of a tower look alike, and each floor's list
    holds the others'), of those the ones of its own world (by_world=False: a town's maps for either world)."""
    ranks, cross = collections.defaultdict(dict), set()
    for m, rs in maps.items():
        for k, r in enumerate(rs):
            ranks[r["pr"]].setdefault(int(m), k)
            if r.get("cross"):
                cross.add((r["pr"], int(m)))
    out = {}
    for pr, by in ranks.items():
        best = {m for m, k in by.items() if k == min(by.values())}
        out[pr] = by_world and {m for m in best if (pr, m) not in cross} or best
    return out


def count_same(maps, exits, rooms):
    """The rooms of a SNES map that another map ranks higher and that are its own all the same (`own`): they hold
    entrances none of its own rooms does, each with a door that lands where the SNES entrance lands. (One map's rooms
    can be three maps' in the other world.)"""
    names = {int(r["id"]): r["map_name"] for r in P.Table("map")}
    points = {}

    def point(pr, pid):
        if pr not in points:
            points[pr] = {p.get("object_id"): W.cells(o)[0] for _, o, p in rooms[pr].of_type(W.POINT_IN)}
        return points[pr].get(pid)
    own = owners(maps)
    for m, rs in maps.items():
        shorts = {e["index"]: e for e in exits[int(m)] if e["kind"] == "short"}
        mine = [r for r in rs if _is_own(r, int(m), own)]
        held = {i for r in mine for i, d in r["doors"].items() if is_there(d)}
        for r in rs:
            left = {i: d for i, d in r["doors"].items() if i not in held and is_there(d)}
            if r in mine or r.get("lookalike") or r.get("stand_in") or not left:
                continue
            for i, d in left.items():
                e = shorts[int(i)]
                offsets = {x["pr"]: (x["dx"], x["dy"]) for x in maps.get(str(e["dest"]), ())}
                ways = [w for w in _ways(d, r["pr"], rooms) if names.get(w[0]) in offsets]
                at = [(w, point(names[w[0]], w[1]), offsets[names[w[0]]]) for w in ways]
                good = [w for w, c, (dx, dy) in at if c and _far(c, (e["dest_x"] + dx, e["dest_y"] + dy)) <= NEAR]
                if not good:
                    break
                d["to"] = list(good[0])
            else:
                r["own"], r["agree"] = True, max(r["agree"], len(left))


def _ways(d, pr, rooms):
    """[(PR map id, PointIn id)]: where the PR's doors and events of an entrance's record lead."""
    to = {(f, o["id"]): (p.get("map_id"), p.get("point_id")) for f, _, o, p in rooms.objects(pr)
          if p.get("object_type") == W.GOTO_MAP}
    return [to[None, o] for o in d.get("at", ())] + [to[f, o] for f, o in d.get("story", ())] + \
        [(m, p) for *_, m, p in d.get("script", ())]


def count_agreeing(maps, exits, rooms):
    """Each room entry's `agree`."""
    names = {int(r["id"]): r["map_name"] for r in P.Table("map")}
    own = owners(maps, by_world=False)
    for m, rs in maps.items():
        shorts = {e["index"]: e["dest"] for e in exits[int(m)] if e["kind"] == "short"}
        for r in rs:
            for i, d in r["doors"].items():
                world = shorts[int(i)] in WORLDS + (PARENT,)
                good = [w for w in _ways(d, r["pr"], rooms) if (names.get(w[0], "").startswith("Map_10") if world else
                                                               shorts[int(i)] in own.get(names.get(w[0]), ()))]
                if good:
                    r["agree"] += 1
                    d["to"] = list(good[0])


def build(rom):
    """The index for vanilla's SNES image `rom` and the PR extract."""
    exits = {m: SM.exits(rom, m) for m in range(MAPS)}
    lands = landings(exits)
    extra, never, rooms = door_rooms(), not_rooms(), Rooms()
    snes_worlds, pr_worlds = SM.pair_worlds(rom)
    out = {}
    for m in range(MAPS):
        if m in WORLDS or not exits[m] and m not in lands:
            continue
        seen, shorts = set(), []
        for e in exits[m]:
            key = (e["tiles"][0], e["dest"], e["dest_x"], e["dest_y"])
            if e["kind"] == "short" and key not in seen:
                seen.add(key)
                shorts.append(e)
        longs = [e for e in exits[m] if e["kind"] == "long"]
        pairs = [(t.pr, t.dx, t.dy, t.lookalike, None) for t in SM.pr_maps(m) if shorts or not t.lookalike]
        pairs += [(pr, dx, dy, False, only) for pr, dx, dy, only in extra.get(m, [])]
        claimed = {i for *_, only in pairs for i in only or ()}      # a stand-in has them, for copies
        recs, have = [], set()
        for rank, (pr, dx, dy, lookalike, only) in enumerate(pairs):
            if pr not in rooms.files or (pr, dx, dy) in have or pr in never.get(m, ()):
                continue
            have.add((pr, dx, dy))
            mine = [e for e in shorts if not only or e["index"] in only]
            rec = match_room(rooms[pr], dx, dy, mine, [] if only else longs, lands.get(m, []), rooms.objects(pr),
                             rooms.ways(pr))
            if rec and not only:
                for i in claimed & {int(i) for i in rec["doors"]}:
                    rec["doors"][str(i)] = {k: v for k, v in rec["doors"][str(i)].items() if k in ("at", "story", "script")}
                rec["doors"] = {i: d for i, d in rec["doors"].items() if d}
            if rec:
                n = sum(map(is_there, rec["doors"].values()))
                _, cross = SM.world_tag(snes_worlds.get(m), pr_worlds.get(pr))
                world = {"world": min(pr_worlds[pr])} if len(pr_worlds.get(pr, ())) == 1 else {}
                recs.append(((lookalike, -n, rank), dict(pr=pr, **world, **({"cross": True} if cross else {}),
                                                              **({"stand_in": True} if only else {}),
                                                              **({"lookalike": True} if lookalike else {}), **rec)))
        if recs:
            out[str(m)] = [r for _, r in sorted(recs, key=lambda q: q[0])]
    count_agreeing(out, exits, rooms)
    count_same(out, exits, rooms)
    return {"_about": __doc__.split("\n")[0] + " Made by tools/room_doors.py build; its module text describes the fields.",
            "maps": out}


_index = _owners = None


def index():
    """{SNES map: [room entries]} from data/snes_room_doors.json."""
    global _index
    if _index is None:
        with open(DATA_FILE, encoding="utf-8") as f:
            _index = {int(m): rs for m, rs in json.load(f)["maps"].items()}
    return _index


def own_rooms(snes_map):
    """The PR rooms a SNES map is, without lookalikes: those no other SNES map ranks higher, whose doors lead where
    the SNES map's do. (Two story versions of one place are each their own SNES map's.)"""
    global _owners
    if _owners is None:
        _owners = owners(index())
    rooms = index().get(snes_map, [])
    if not any(is_there(d) for r in rooms for d in r["doors"].values()):      # the PR gave it no door: nothing to agree
        return [r for r in rooms if snes_map in _owners[r["pr"]] and not r.get("lookalike") and r["doors"]]
    return [r for r in rooms if _is_own(r, snes_map, _owners)]


def _is_own(r, snes_map, own):
    return r.get("own", False) or not r.get("stand_in") and snes_map in own[r["pr"]] and \
        r["agree"] * 2 >= sum(map(is_there, r["doors"].values())) > 0


def rooms_for(snes_map, groups):
    """The PR rooms that hold a SNES map's entrances: {entrance index: room entry}. `groups`: lists of entrances that
    must be in one room (one can walk between them). A room that holds more of what is asked goes first."""
    rooms, out = index().get(snes_map, []), {}
    wanted = {i for g in groups for i in g}

    def held(r, g):
        return sum((2 if is_there(r["doors"][str(i)]) else 1) for i in g if arrives(r, i))
    for g in sorted(groups, key=lambda g: (-len(g), g)):
        used = [r["pr"] for r in out.values()]
        best = max(((all(arrives(r, i) for i in g), held(r, g), r["pr"] in used, held(r, wanted), -k)
                    for k, r in enumerate(rooms) if held(r, g)), default=None)
        if best:
            for i in g:
                if arrives(rooms[-best[4]], i):
                    out[i] = rooms[-best[4]]
    return out


def main():
    if sys.argv[1:2] == ["build"]:
        import ff6snes as S
        doc = build(S.rom_bytes(P.VANILLA_ROM))
        with open(DATA_FILE, "w", encoding="utf-8", newline="\n") as f:
            f.write('{\n "_about": ' + json.dumps(doc["_about"]) + ',\n "maps": {\n')
            f.write(",\n".join(f'  "{m}": [\n' + ",\n".join("   " + json.dumps(r, separators=(",", ":")) for r in rs) + "]"
                               for m, rs in doc["maps"].items()))
            f.write("\n }\n}\n")
        print(f"{len(doc['maps'])} SNES maps, {sum(len(v) for v in doc['maps'].values())} rooms -> {DATA_FILE}")
    elif sys.argv[1:2] == ["show"]:
        for r in index().get(int(sys.argv[2]), []):
            print(json.dumps(r))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
