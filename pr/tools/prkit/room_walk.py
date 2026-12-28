"""Where one can walk in a Pixel Remaster room, from its own files, without the game.

Every SNES-era Pixel Remaster keeps a room as `collision.json` (a tile layer of collision ids per walking layer) and
`entity_default.json` (its doors, arrival points and layer changes). This reads both and floods the room from a
point, so a tool that rewires rooms can prove offline that every door it made can be reached and leads somewhere.
World follows the doors from room to room.

A cell is cut into four 8-pixel quarters: the engine's half and corner collision ids block some of them. A wall that
an event moves away or a switch opens is a wall here: give the walk the cells it opens in `opened`.
"""
import collections
import json
import os

LAYERS = ("BottomObject", "GroundObject", "UpperObject")       # an object layer and, in ToLayer's own numbering ...
COLLISIONS = ("BottomCollision", "GroundCollision", "UpperCollision")     # ... the collision layer walked there
CELL = 16
# MapConstants.CollisionId -> the quarters it blocks: (0,0) left top, (1,0) right top, (0,1) left bottom, (1,1)
_ALL = frozenset(((0, 0), (1, 0), (0, 1), (1, 1)))
BLOCKED = {0: frozenset(), 1: _ALL,
           2: frozenset(((0, 0), (1, 0))), 3: frozenset(((1, 0), (1, 1))),
           4: frozenset(((0, 1), (1, 1))), 5: frozenset(((0, 0), (0, 1))),
           6: frozenset(), 7: frozenset(),
           8: frozenset(((1, 1),)), 9: frozenset(((0, 1),)), 10: frozenset(((0, 0),)), 11: frozenset(((1, 0),)),
           12: frozenset(), 13: frozenset()}
POINT_IN, GOTO_MAP, TO_LAYER, MAP_RANGE = 0, 3, 4, 27


def props(obj):
    return {p["name"]: p.get("value") for p in obj.get("properties") or []}


def _layers(node, kind):
    for lay in node.get("layers") or []:
        if lay.get("type") == kind:
            yield lay
        yield from _layers(lay, kind)


def object_layers(doc):
    """An entity file's layers of objects."""
    return list(_layers(doc, "objectgroup"))


def walked(name):
    """The walking layer an object layer belongs to, or None. The game's own files name one by the tiles' layer
    ("GroundLayer") and misspell another, and their objects work like the rest."""
    return next((n for n, x in enumerate(LAYERS) if (name or "").startswith(x.removesuffix("Object"))), None)


class Room:
    """One room folder's walkable quarters, doors and arrival points."""

    def __init__(self, collision, entities):
        self.grids = {}
        for lay in _layers(collision, "tilelayer"):
            if lay["name"] in COLLISIONS:
                self.grids[COLLISIONS.index(lay["name"])] = (lay["width"], lay["height"], lay["data"])
        self.objects, self.ranges = [], []      # (layer number, object, its properties); the parts the map shows
        for lay in entities.get("layers") or []:
            n, found = walked(lay.get("name")), [(o, props(o)) for o in lay.get("objects") or []]
            self.ranges += [cells(o) for o, p in found if p.get("object_type") == MAP_RANGE]     # some lie with the minimap
            if n is not None:
                self.objects += [(n, o, p) for o, p in found]
        self.steps = collections.defaultdict(set)              # (layer, x, y) of a layer change -> layers it leads to
        for n, o, p in self.objects:
            if p.get("object_type") == TO_LAYER:
                for c in cells(o):
                    self.steps[(n,) + c].add(p.get("layer"))

    @classmethod
    def load(cls, folder):
        with open(os.path.join(folder, "collision.json"), encoding="utf-8") as f:
            c = json.load(f)
        with open(os.path.join(folder, "entity_default.json"), encoding="utf-8") as f:
            return cls(c, json.load(f))

    def collision(self, layer, x, y):
        g = self.grids.get(layer)
        return g[2][y * g[0] + x] if g and 0 <= x < g[0] and 0 <= y < g[1] else 1

    def free(self, layer, x, y, opened=()):
        """The open quarters of a cell."""
        if (x, y) in opened or (layer, x, y) in opened:
            return _ALL
        return _ALL - BLOCKED.get(self.collision(layer, x, y), _ALL)

    def reach(self, starts, opened=(), shut=()):
        """{(layer, x, y)}: the cells one can walk to from `starts`, cells of the same form. shut: cells (x, y) nobody walks
        through (a chest stands there, a door takes one away)."""
        seen, todo, shut = set(), [], set(shut)
        for n, x, y in starts:
            for q in self.free(n, x, y, opened):
                todo.append((n, 2 * x + q[0], 2 * y + q[1]))
        seen.update(todo)
        while todo:
            n, qx, qy = todo.pop()
            for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                c = (n, qx + a, qy + b)
                if c not in seen and (c[1] >> 1, c[2] >> 1) not in shut and (c[1] & 1, c[2] & 1) in self.free(n, c[1] >> 1, c[2] >> 1, opened):
                    seen.add(c)
                    todo.append(c)
                # a layer change happens on touch: its cell may be a wall on either layer, and one walks out of it
                for m in self.steps.get((n, c[1] >> 1, c[2] >> 1), ()):
                    for q in _ALL if m is not None else ():
                        d = (m, c[1] & ~1 | q[0], c[2] & ~1 | q[1])
                        if d not in seen:
                            seen.add(d)
                            todo.append(d)
        return {(n, qx >> 1, qy >> 1) for n, qx, qy in seen}

    def of_type(self, kind):
        return [(n, o, p) for n, o, p in self.objects if p.get("object_type") == kind]

    def in_game(self, x, y):
        """A cell as the running game counts it: from the corner of the part of the map it shows (MapRange), not from
        the map's own. A tool that puts the party on a cell, or reads where it stands, needs this one."""
        for shown in self.ranges:
            (left, top), (right, bottom) = min(shown), max(shown)
            if left <= x <= right and top <= y <= bottom:
                return x - left, y - top
        return x, y


def cells(obj):
    """The cells an object covers. Tiled keeps a tile object (one with a gid) by its bottom left corner."""
    w, h = max(int(obj.get("width") or CELL), 1), max(int(obj.get("height") or CELL), 1)
    left, top = int(obj["x"]), int(obj["y"]) - (h if "gid" in obj else 0)
    return [(x, y) for y in range(top // CELL, (top + h - 1) // CELL + 1)
            for x in range(left // CELL, (left + w - 1) // CELL + 1)]


def touches(area, layer, obj):
    """Whether a walk that reached `area` can step on an object: onto one of its cells, or against it from beside
    (a door may sit in the wall it opens)."""
    for x, y in cells(obj):
        for a, b in ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0)):
            if (layer, x + a, y + b) in area:
                return True
    return False


class World:
    """Rooms joined by their doors.

    folders: a function (map id) -> the folders that may hold the room's files, the changed copy first (a changed room
    often has only its own entity file). links: a function (object's properties) -> [(map id, PointIn id, moves)] an
    object's script may send the party to, for the places a script moves it between rooms instead of a door; moves:
    [("by", dx, dy) or ("to", x, y)] from that point on. layers: a function (map id) -> [documents] of objects that are in
    the room at some time (story layers), whose doors are followed too. Where that depends on the story, explore's `story` says so."""

    def __init__(self, folders, links=None, layers=None):
        self.folders, self.links, self.layers, self.rooms = folders, links or (lambda p: ()), layers or (lambda m: ()), {}

    def room(self, m):
        if m not in self.rooms:
            docs = []
            for fname in ("collision.json", "entity_default.json"):
                path = next((os.path.join(d, fname) for d in self.folders(m) if os.path.exists(os.path.join(d, fname))), None)
                if path is None:
                    docs = None
                    break
                with open(path, encoding="utf-8") as f:
                    docs.append(json.load(f))
            self.rooms[m] = room = Room(*docs) if docs else None
            for doc in self.layers(m) if room else ():
                room.objects += Room({}, doc).objects
        return self.rooms[m]

    def point(self, m, pid):
        """The cell (layer, x, y) of a room's arrival point, or None."""
        room = self.room(m)
        return next(((n,) + cells(o)[0] for n, o, p in room.of_type(POINT_IN) if p.get("object_id") == pid), None) \
            if room else None

    def explore(self, starts, opened=None, stop=(), story=None):
        """Walk from `starts` ([(map id, layer, x, y)]) through every door. opened: {map id: cells an event opens}. stop:
        map ids whose doors aren't followed. -> ({map id: cells reached}, [doors that lead nowhere: (map id, object id,
        target)]).

        story: what the scripts depend on (anything hashable). `links` is then called with it too and gives [(map id,
        PointIn id, moves, the story after)], and the first result is {(map id, story): cells reached}: a walk that goes
        through a door which changes the story finds the other doors as they are from then on."""
        todo, seen, reached, broken = collections.defaultdict(set), set(), {}, []
        areas = {}                                  # {(map id, cell one comes in at): cells reached}: many ways lead there
        for m, *c in starts:
            todo[m, story].add(tuple(c))
        while todo:
            (m, now), new = todo.popitem()
            room, before = self.room(m), reached.get((m, now), set())
            new = {c for c in new if c not in before}
            if room is None or not new:
                continue
            for c in new:
                if (m, c) not in areas:
                    areas[m, c] = room.reach([c], (opened or {}).get(m, ()))
            area = set().union(*(areas[m, c] for c in new))
            reached[m, now] = before | area | new
            if m in stop:
                continue
            for n, o, p in room.objects:
                kind = p.get("object_type")
                if not (kind == GOTO_MAP or p.get("script_id")) or (id(o), now) in seen or not touches(area, n, o):
                    continue
                seen.add((id(o), now))
                ways = [(p.get("map_id"), p.get("point_id"), (), now)] if kind == GOTO_MAP else \
                    [(*w, now) for w in self.links(p)] if story is None else self.links(p, now)
                for to, pid, moves, then in ways:
                    at = self.point(to, pid)
                    for how, x, y in moves if at else ():
                        at = (at[0], x, y) if how == "to" else (at[0], at[1] + x, at[2] + y)
                    if at is None or not self.room(to).free(*at):
                        broken.append((m, o["id"], (to, pid)))
                    if at:
                        todo[to, then].add(at)
        return ({m: cs for (m, _), cs in reached.items()} if story is None else reached), broken
