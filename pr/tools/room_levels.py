"""The levels of a room: which one the party walks on at a cell, and a mod's objects put there.

A Pixel Remaster room can have more than one level (the ground, a bridge or gallery above it, a floor below it): each has
its own collision layer (GroundCollision, UpperCollision, BottomCollision) and its own object layer (GroundObject,
UpperObject, BottomObject). An object only answers a party that is on its own level: a door on the other one never opens
and a person there can't be spoken to, though both are drawn. The party gets its level from the arrival point it comes in
by, and changes it on a ToLayer object.

`Room` walks a room from its arrivals and tells which levels reach a cell; `place` moves the objects a mod added to the
level the party reaches them on. An object the party reaches on its own level, or on none, is left alone. In a room with
one level or none (a world map keeps its walls elsewhere) that level is the one the room's arrivals are on.

  python tools/room_levels.py MOD_FOLDER VANILLA_FOLDER [--place]     list a built mod's misplaced objects (or move them)
"""
import collections
import glob
import json
import os
import re
import sys

LEVELS = {"GroundObject": "GroundCollision", "UpperObject": "UpperCollision", "BottomObject": "BottomCollision"}
POINT_IN, TRIGGER, GOTO_MAP, TO_LAYER = 0, 2, 3, 4      # object_type
STOOD_ON = {POINT_IN, TRIGGER, GOTO_MAP}                # the party stands on these; it stands beside the others
PLACED = STOOD_ON | {5, 6, 7}                           # with examine spots, people and chests: what `place` may move
BLOCKED = 1                                             # a collision cell no one walks on; every other value is floor
ROOMS = "/map_*/Assets/GameAssets/Serial/Res/Map/*/*/"
SIDES = ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))


def _layers(layers):
    for layer in layers or []:
        yield layer
        yield from _layers(layer.get("layers"))


def _objects(doc):
    """(object layer, object, its cell, its properties) for every object of an entity file"""
    for layer in _layers(doc.get("layers")):
        for o in layer.get("objects") or []:
            props = {p["name"]: p.get("value") for p in o.get("properties") or []}
            # Tiled keeps the bottom left corner of an object with a picture, the top left one of any other
            yield layer, o, (int(o["x"] // 16), int(o["y"] // 16) - (1 if o.get("gid") else 0)), props


class Room:
    """entity, collision: the room's files; vanilla: the ids of the game's own objects, as {(layer name, id)} (empty for a
    room of the mod's own); opened: cells the room's scripts open."""

    def __init__(self, entity, collision, vanilla=(), opened=()):
        self.grids = {}
        for layer in _layers(collision.get("layers")):
            if layer.get("data"):
                self.grids[layer["name"]] = (layer.get("width") or collision.get("width"), layer["data"])
        self.levels = [name for name, grid in LEVELS.items() if grid in self.grids]
        self.vanilla, self.opened = set(vanilla), set(opened)
        self.objects = [(layer, o, cell, props) for layer, o, cell, props in _objects(entity) if layer.get("name") in LEVELS]
        self.switches = {cell for _, _, cell, props in self.objects if props.get("object_type") == TO_LAYER}
        self.seen = set()
        self.arrivals = [(layer["name"], cell, (layer["name"], o["id"]) in self.vanilla)
                         for layer, o, cell, props in self.objects if props.get("object_type") == POINT_IN]
        for level, cell, own in self.arrivals:
            if own or not self.vanilla:
                self._walk(level, cell)
        for level, cell, own in self.arrivals:       # an arrival the mod added where the game's own lead nowhere near
            if self.vanilla and not own and not self.reached(cell):
                self._walk(level if self.floor(level, cell) else
                           next((n for n in self.levels if self.floor(n, cell)), level), cell)

    def floor(self, level, cell):
        width, data = self.grids.get(LEVELS[level], (0, ()))
        x, y = cell
        return 0 <= x < width and 0 <= y * width + x < len(data) and (data[y * width + x] != BLOCKED or cell in self.opened)

    def _walk(self, level, cell):
        todo = collections.deque([(level, cell)])
        while todo:
            at = todo.popleft()
            if at in self.seen:
                continue
            self.seen.add(at)
            level, (x, y) = at
            todo.extend((level, (x + dx, y + dy)) for dx, dy in SIDES[1:] if self.floor(level, (x + dx, y + dy)))
            if (x, y) in self.switches:
                todo.extend((other, (x, y)) for other in self.levels if other != level)

    def reached(self, cell, beside=False):
        """The levels the party can stand on `cell` on (beside: on it or next to it)."""
        return [n for n in self.levels
                if any((n, (cell[0] + dx, cell[1] + dy)) in self.seen for dx, dy in (SIDES if beside else SIDES[:1]))]

    def misplaced(self):
        """[(layer, object, cell, the layer name it belongs on)] of the objects the game doesn't have"""
        out, home = [], None
        if len(self.levels) < 2:
            home = {level for level, _, own in self.arrivals if own or not self.vanilla}
            if len(home) != 1:
                return out
        for layer, o, cell, props in self.objects:
            kind = props.get("object_type")
            if kind not in PLACED or (layer["name"], o["id"]) in self.vanilla:
                continue
            levels = list(home or kind in STOOD_ON and self.reached(cell) or self.reached(cell, beside=True))
            if levels and layer["name"] not in levels:
                out.append((layer, o, cell, levels[0]))
        return out


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def opened_cells(folder):
    """The cells a room's scripts open (KIT:tiles "x,y=...:0")."""
    cells = set()
    for path in glob.glob(os.path.join(glob.escape(folder), "sc_*.json")):
        with open(path, encoding="utf-8") as f:
            cells.update((int(x), int(y)) for x, y in re.findall(r'(\d+),(\d+)=[^ "]*?:0\b', f.read()))
    return cells


def load(folder, vanilla_folder):
    """(the entity file's document, Room) of a built room, None for one without an entity file"""
    entity = os.path.join(folder, "entity_default.json")
    theirs = os.path.join(vanilla_folder, "entity_default.json")
    collision = next((p for p in (os.path.join(d, "collision.json") for d in (folder, vanilla_folder)) if os.path.exists(p)),
                     None)
    if not os.path.exists(entity):
        return None
    doc = _read(entity)
    vanilla = {(layer.get("name"), o["id"]) for layer, o, _, _ in _objects(_read(theirs))} if os.path.exists(theirs) else ()
    return doc, Room(doc, _read(collision) if collision else {}, vanilla, opened_cells(folder))


def place(mod, vanilla, write=True, log=print):
    """Moves every object the mod in folder `mod` added to the level the party reaches it on (write: False only lists).
    -> [(room, object id, name, cell, from, to)]"""
    moved = []
    for folder in sorted(glob.glob(glob.escape(mod.rstrip("/\\")) + ROOMS)):
        found = load(folder, os.path.join(vanilla, os.path.relpath(folder, mod)))
        wrong = found and found[1].misplaced()
        if not wrong:
            continue
        doc, _ = found
        layers = {layer.get("name"): layer for layer in _layers(doc["layers"]) if "objects" in layer}
        room = os.path.basename(os.path.normpath(folder))
        for layer, o, cell, to in wrong:
            moved.append((room, o["id"], o.get("name", ""), cell, layer["name"], to))
            if to not in layers:                # no object of the game's is on that level: a layer like the others
                new = {k: v for k, v in layer.items() if k != "objects"}
                new.update(id=1 + max(la.get("id", 0) for la in _layers(doc["layers"])), name=to, objects=[])
                parent = next((la for la in _layers(doc["layers"]) if any(c is layer for c in la.get("layers") or [])), doc)
                parent["layers"].append(new)
                layers[to] = new
            layer["objects"] = [x for x in layer["objects"] if x is not o]
            layers[to]["objects"] = (layers[to].get("objects") or []) + [o]
        if write:
            with open(os.path.join(folder, "entity_default.json"), "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False)
    log(f"room levels: {len(moved)} objects {'moved to' if write else 'not on'} the level the party reaches them on"
        + "".join(f"\n  {room} {i} {name} {cell}: {a} -> {b}" for room, i, name, cell, a, b in moved))
    return moved


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--place"]
    if len(args) != 2:
        sys.exit(__doc__)
    sys.exit(1 if place(args[0], args[1], write="--place" in sys.argv) and "--place" not in sys.argv else 0)
