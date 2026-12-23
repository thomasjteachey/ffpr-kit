"""Drop the PR doors of exits a mod deleted (kit tool; opt-in per mod: profile.dropped_exits).

A mod can delete an exit and leave the door drawn: BNW took the Cultists' Tower's door to the Air Anchor's
room off SNES map 363 at (10, 13), so the room can't be entered, and the PR kept its door (it gave the room's
old chest, BNW's Mana Battery). The porter doesn't port a mod's exits in general (a mod that moves rooms to
their twins, BNW's Ancient Castle 406 -> 408, deletes exits the PR still needs), so a mod lists the ones to
drop: [(SNES map, x, y)] of the exit's tile. Each becomes the PR map and spot (snes_maps.to_pr), and every
PR door within a tile of it (the default entities and story layers, ev_*.json) leaves its file, with the
door's OpenTrigger on its tile (no door swinging open onto nothing). The drawn doorway stays, as on the SNES.

Event tiles a mod deleted likewise (profile.dropped_triggers): the PR objects within a tile of the spot that
run a script (chests aside) go. BNW deleted the Cultists' Tower's hidden switch that shows that door (SNES map
365 at (8, 6)): the PR's (Map_30711_1, sc_e_0878) goes, so the door never appears.

    port_exits.drop(out_dir, [(363, 10, 13)], log, triggers=[(365, 8, 6)])
"""
import json
import os
from collections import defaultdict

import prdata as P


def _objects(map_dir):
    """[(file relative to P.VANILLA, object, its properties, x, y)] of a PR map's entity files."""
    import glob
    import snes_maps as SM
    out = []
    for path in [os.path.join(map_dir, "entity_default.json")] + sorted(glob.glob(os.path.join(map_dir, "ev_*.json"))):
        if not os.path.exists(path):
            continue
        rel = os.path.relpath(path, P.VANILLA).replace(os.sep, "/")
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        for _, o in SM._pr_objects_nested(doc):
            p = {x["name"]: x["value"] for x in o.get("properties", [])}
            out.append((rel, o, p, int(o["x"] // 16), int(o["y"] // 16) - (1 if "gid" in o else 0)))
    return out


def _spot(m, x, y):
    import snes_maps as SM
    at = SM.to_pr(m, x, y)
    assert at, f"SNES map {m}: no PR map"
    pr, px, py = at
    return pr, px, py, _objects(SM.pr_map_dirs()[pr])


def doors_for(exits):
    """{PR entity file (relative to P.VANILLA): {object ids}} of the PR doors standing for SNES exits
    [(map, x, y)], each with its OpenTrigger; an exit without a PR map or a door there is an error (the
    profile names a wrong spot)."""
    out = defaultdict(set)
    for m, x, y in exits:
        pr, px, py, objs = _spot(m, x, y)
        doors = [(f, o, ox, oy) for f, o, p, ox, oy in objs if p.get("map_id") and abs(ox - px) <= 1 and abs(oy - py) <= 1]
        assert doors, f"SNES exit {m} ({x}, {y}): no PR door near {pr} ({px}, {py})"
        for f, o, ox, oy in doors:
            out[f].add(o["id"])
            out[f] |= {o2["id"] for f2, o2, p2, x2, y2 in objs
                       if f2 == f and o2.get("name") == "OpenTrigger" and (x2, y2) == (ox, oy)}
    return out


def triggers_for(tiles):
    """{PR entity file: {object ids}} of the PR objects that run a script within a tile of SNES event tiles
    [(map, x, y)] (chests aside); none there is an error."""
    out = defaultdict(set)
    for m, x, y in tiles:
        pr, px, py, objs = _spot(m, x, y)
        hit = [(f, o) for f, o, p, ox, oy in objs
               if p.get("script_id") and p.get("action_id") != 6 and abs(ox - px) <= 1 and abs(oy - py) <= 1]
        assert hit, f"SNES event tile {m} ({x}, {y}): no PR trigger near {pr} ({px}, {py})"
        for f, o in hit:
            out[f].add(o["id"])
    return out


def _drop(doc, ids):
    """Removes objects `ids` from an entity document (nested groups too); returns how many went."""
    n = 0
    for lay in doc.get("layers", []):
        objs = lay.get("objects")
        if objs:
            keep = [o for o in objs if o.get("id") not in ids]
            n += len(objs) - len(keep)
            lay["objects"] = keep
        n += _drop(lay, ids) if lay.get("layers") else 0
    return n


def drop(out_dir, exits, log, triggers=()):
    """Writes the mod's copies of the entity files without the doors of `exits` and the triggers of
    `triggers` (the port's own copy of a file when an earlier stage wrote one), and their asset keys
    (keys/<tag>_exits.json)."""
    if not exits and not triggers:
        return
    import port_chests as C
    akeys = C.asset_keys()
    keys = defaultdict(dict)
    dropped = 0
    files = doors_for(exits or [])
    for f, ids in triggers_for(triggers or []).items():
        files[f] |= ids
    for rel, ids in sorted(files.items()):
        group, path = rel.split("/", 1)
        dest = os.path.join(out_dir, group, *path.split("/"))
        src = dest if os.path.exists(dest) else os.path.join(P.VANILLA, *rel.split("/"))
        with open(src, encoding="utf-8") as fh:
            doc = json.load(fh)
        dropped += _drop(doc, ids)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
        stem = os.path.splitext(path)[0]
        keys[group][akeys.get((group, stem), stem.split("/")[-2] + "/" + stem.split("/")[-1])] = stem
    for group, kv in keys.items():
        os.makedirs(os.path.join(out_dir, group, "keys"), exist_ok=True)
        with open(os.path.join(out_dir, group, "keys", f"{P.file_tag()}_exits.json"), "w", encoding="utf-8") as fh:
            json.dump({"keys": list(kv), "values": list(kv.values())}, fh, indent=1)
    log(f"exits: {dropped} PR objects dropped for the mod's deleted exits {list(exits or [])} and event tiles "
        f"{list(triggers or [])}")
