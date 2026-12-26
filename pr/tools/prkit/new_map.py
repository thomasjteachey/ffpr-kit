"""A new Pixel Remaster map made from one of the game's rooms (every SNES-era PR: the same engine's map files).

A port needs a room the PR doesn't have (an SNES map with no PR counterpart) and stands it in an existing room of the
same shape. Pointing the SNES map at that room keeps everything of the room's own: its collision, exits, NPCs,
ambient sound, music, encounters and name. `new_map` copies the room under a new map instead:

    from prkit import new_map
    name, map_id = new_map.new_map(mm, gd, "Map_30061_6", keep=new_map.points_only,
                                   walkable={(11, 15), ...}, row={"bgm_id": 40, "environmental_se_id": 0})

  - the room's tilemap, collision, damage and entity_default (the port's own edited copy when it wrote one: objects it
    added come along), under the next free room name of the same map group (Map_30061_15) and a new map id;
  - `keep(obj)` decides which of the room's objects the new map has (default: arrival points only);
  - `size`: (width, height) in cells when the new map is bigger or smaller than the room (the room's tiles kept top
    left, the rest empty);
  - `walkable`: the cells (tile units) the party may stand on; every other cell is blocked (all collision layers);
    None keeps the room's collision;
  - the map group's package lists the new room; master rows: `map` (a copy of the room's row with `row`'s values:
    music, ambient sound, encounters, name) and nothing else (the room's map script row is shared).

`mm` is the port's prkit.magicite.MagiciteMod, `gd` its prkit.data.GameData. Returns (room name, map id).
"""
import json

RES = "Assets/GameAssets/Serial/Res/Map"
FILES = ("tilemap", "collision", "damage", "entity_default")
POINT_IN = 0        # object_type of an arrival point
SYSTEM_MAPS = 800   # map ids from here are the games' system maps (FF IV-VI alike)


def props(obj):
    return {p["name"]: p["value"] for p in obj.get("properties", [])}


def points_only(obj):
    """Arrival points (PointIn) only: no exits, NPCs, triggers or layer switches of the room it came from."""
    return props(obj).get("object_type") == POINT_IN


def _place(room):
    """Map_30061_6 -> ("map_30061", "Map_30061"), as is Map_30061 itself (a place of one room has no number)."""
    folder = "_".join(room.split("_")[:2])
    return folder.lower(), folder


def _read(mm, gd, group, container):
    """A JSON asset as the port has it now (its own copy) or as the game has it."""
    have = mm.assets.get((group, container))
    if have is not None:
        return json.loads(have[1])
    with open(gd.asset_path(group, container), encoding="utf-8") as f:
        return json.load(f)


def _filter(layers, keep):
    for lay in layers:
        if lay.get("type") == "objectgroup":
            lay["objects"] = [o for o in lay.get("objects") or [] if keep(o)]
        _filter(lay.get("layers", []), keep)


def _collide(layers, width, walkable):
    for lay in layers:
        if lay.get("type") == "tilelayer" and "data" in lay:
            w = lay.get("width", width)
            lay["data"] = [0 if (i % w, i // w) in walkable else 1 for i in range(len(lay["data"]))]
        _collide(lay.get("layers", []), width, walkable)


def _resize(doc, size):
    """Every tile layer of a tilemap / collision document at (width, height): the room's cells kept top left, new
    cells empty (0)."""
    W, H = size

    def walk(layers):
        for lay in layers:
            if lay.get("type") == "tilelayer" and "data" in lay:
                w, h = lay.get("width", W), lay.get("height", H)
                old = lay["data"]
                lay["data"] = [old[y * w + x] if x < w and y < h and y * w + x < len(old) else 0
                               for y in range(H) for x in range(W)]
                lay["width"], lay["height"] = W, H
            walk(lay.get("layers", []))
    walk(doc.get("layers", []))
    if "width" in doc:
        doc["width"], doc["height"] = W, H


def new_map(mm, gd, room, keep=points_only, walkable=None, row=None, name=None, map_id=None, size=None):
    group, folder = _place(room)
    pkg_path = f"{RES}/{folder}/package.json"
    pkg = _read(mm, gd, group, pkg_path)
    src = next(m for m in pkg["map"] if m["name"] == room)
    if name is None:
        name = f"{folder}_{1 + max(int((m['name'].split('_') + ['0'])[2]) for m in pkg['map'])}"
    docs = {}
    for f in FILES:
        if f in src:
            docs[f] = _read(mm, gd, group, f"{RES}/{folder}/{room}/{f}.json")
    if "entity_default" in docs:
        _filter(docs["entity_default"]["layers"], keep)
    if size is not None:
        for f in ("tilemap", "collision"):
            if f in docs:
                _resize(docs[f], size)
    if walkable is not None and "collision" in docs:
        width = docs.get("tilemap", {}).get("width", 0)
        _collide(docs["collision"]["layers"], width, set(walkable))
    for f, doc in docs.items():
        mm.asset(group, f"{RES}/{folder}/{name}/{f}.json", doc)
    entry = {k: (v.replace(room + "/", name + "/") if isinstance(v, str) else v) for k, v in src.items()}
    entry["name"] = name
    entry["entity"], entry["script"], entry["route_instruction"] = [], [], []
    pkg["map"] = [m for m in pkg["map"] if m["name"] != name] + [entry]
    mm.asset(group, pkg_path, pkg)
    maps = mm.table("map")
    src_id = next(i for i, r in maps.rows.items() if r["map_name"] == room)
    if map_id is None:
        # after the game's maps, before its system maps (800 on: the title's, the ending's...)
        map_id = 1 + max(i for i in maps.rows if i < SYSTEM_MAPS)
        if map_id >= SYSTEM_MAPS:
            raise ValueError("no map id left below the system maps")
    map_id = maps.add({"map_name": name, **{k: v for k, v in (row or {}).items()}}, copy_of=src_id, id=map_id)
    return name, map_id
