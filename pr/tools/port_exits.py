"""A mod's changed exits, event tiles and Warp maps on the PR's maps (kit tool; each part opt-in per mod).

The porter doesn't port a mod's exits in general: a mod that moves rooms to their twins (the Ancient Castle's
map 406 to 408) deletes and rewires exits the PR still needs as they are. So a mod's profile names them, as SNES
(map, x, y) of the exit's or event tile's tile; each becomes the PR map and spot (snes_maps.to_pr) and the PR
objects within a tile of it (the default entities and story layers, ev_*.json).

  * profile.dropped_exits: exits the mod deleted. The PR doors there leave their files, with each door's
    OpenTrigger on its tile (no door swinging open onto nothing); the drawn doorway stays, as on the SNES.
    E.g. (363, 10, 13): the Cultists' Tower's door to the Air Anchor's room.
  * profile.dropped_triggers: event tiles the mod deleted. The PR objects there that run a script (chests
    aside) go. E.g. (365, 8, 6): the hidden switch that shows that door (PR sc_e_0878).
  * profile.retargeted_exits: exits the mod leads elsewhere. The PR doors there take the mod's destination:
    its PR map (to_pr of the mod's dest map and tile) and the PR arrival point nearest that tile (vanilla's
    exits give back the PR's own doors this way: checked on six of Kefka's Tower's).
  * profile.warp_flags: SNES map property byte 1 bit 0x02 (Warp allowed: the PR's map.csv
    moving_availability) where the mod changed it, on the PR maps standing for those maps (warp_rows).

    port_exits.port(out_dir, log, profile)
"""
import csv
import json
import os
from collections import defaultdict

import prdata as P

PROPS = 0x2D8F00   # ED/8F00: 33 bytes per SNES map; byte 1 bit 0x02 = Warp allowed
WARP = 0x02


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


def _doors(m, x, y):
    pr, px, py, objs = _spot(m, x, y)
    doors = [(f, o, ox, oy) for f, o, p, ox, oy in objs if p.get("map_id") and abs(ox - px) <= 1 and abs(oy - py) <= 1]
    assert doors, f"SNES exit {m} ({x}, {y}): no PR door near {pr} ({px}, {py})"
    return doors, objs


def doors_for(exits):
    """{PR entity file (relative to P.VANILLA): {object ids}} of the PR doors standing for SNES exits
    [(map, x, y)], each with its OpenTrigger; an exit without a PR map or a door there is an error (the
    profile names a wrong spot)."""
    out = defaultdict(set)
    for m, x, y in exits:
        doors, objs = _doors(m, x, y)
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


def pr_target(rom, m, x, y):
    """(PR map id, arrival point id, PR map name) that SNES map m's exit on (x, y) leads to in `rom`: the PR map
    of its destination and the arrival point (PointIn) nearest the destination tile, within 2 tiles."""
    import snes_maps as SM
    e = next((e for e in SM.exits(rom, m) if tuple(e["tiles"][0]) == (x, y)), None)
    assert e, f"SNES map {m}: no exit on ({x}, {y})"
    at = SM.to_pr(e["dest"], e["dest_x"], e["dest_y"])
    assert at, f"SNES map {e['dest']}: no PR map"
    pr, px, py = at
    _, points = SM.pr_links(SM.pr_map_dirs()[pr], detail=True)
    pid, pt = min(points.items(), key=lambda kv: abs(kv[1]["x"] - px) + abs(kv[1]["y"] - py))
    assert abs(pt["x"] - px) + abs(pt["y"] - py) <= 2, f"{pr}: no arrival point near ({px}, {py})"
    return _map_ids()[pr], pid, pr


_ids = None


def _map_ids():
    global _ids
    if _ids is None:
        with open(os.path.join(P.MASTER, "map.csv"), encoding="utf-8-sig") as fh:
            _ids = {r["map_name"]: int(r["id"]) for r in csv.DictReader(fh)}
    return _ids


def retargets_for(rom, exits):
    """{PR entity file: {object id: {"map_id", "point_id"}}} for the PR doors of SNES exits [(map, x, y)] that
    the mod (`rom`) leads elsewhere."""
    out = defaultdict(dict)
    for m, x, y in exits:
        mid, pid, _ = pr_target(rom, m, x, y)
        for f, o, _, _ in _doors(m, x, y)[0]:
            out[f][o["id"]] = {"map_id": mid, "point_id": pid}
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


def _set(doc, props):
    """Sets properties {object id: {name: value}} on an entity document's objects; returns how many changed."""
    import snes_maps as SM
    n = 0
    for _, o in SM._pr_objects_nested(doc):
        want = props.get(o.get("id"))
        if want:
            for p in o.get("properties", []):
                if p["name"] in want:
                    p["value"] = want[p["name"]]
            n += 1
    return n


def write(out_dir, drops, sets):
    """The mod's copies of the entity files (the port's own copy of a file when an earlier stage wrote one)
    without objects `drops` {file: {ids}} and with properties `sets` {file: {id: {name: value}}}, and their
    asset keys (keys/<tag>_exits.json). Returns (objects dropped, objects changed)."""
    import port_chests as C
    akeys = C.asset_keys()
    keys = defaultdict(dict)
    dropped = changed = 0
    for rel in sorted(set(drops) | set(sets)):
        group, path = rel.split("/", 1)
        dest = os.path.join(out_dir, group, *path.split("/"))
        src = dest if os.path.exists(dest) else os.path.join(P.VANILLA, *rel.split("/"))
        with open(src, encoding="utf-8") as fh:
            doc = json.load(fh)
        dropped += _drop(doc, drops.get(rel, set()))
        changed += _set(doc, sets.get(rel, {}))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
        stem = os.path.splitext(path)[0]
        keys[group][akeys.get((group, stem), stem.split("/")[-2] + "/" + stem.split("/")[-1])] = stem
    for group, kv in keys.items():
        os.makedirs(os.path.join(out_dir, group, "keys"), exist_ok=True)
        with open(os.path.join(out_dir, group, "keys", f"{P.file_tag()}_exits.json"), "w", encoding="utf-8") as fh:
            json.dump({"keys": list(kv), "values": list(kv.values())}, fh, indent=1)
    return dropped, changed


def warp_rows(van, mod, log=None):
    """{PR map id: moving_availability} where the mod changed SNES maps' Warp bit: each SNES map's PR maps (its
    best match and those within 90% of its share in the same PR area: a tower's lookalike floors) take the mod's
    bit, unless SNES maps standing for one PR map disagree (left as the PR has it, and logged)."""
    import snes_maps as SM
    with open(os.path.join(P.MASTER, "map.csv"), encoding="utf-8-sig") as fh:
        rows = {r["map_name"]: r for r in csv.DictReader(fh)}
    bit = lambda rom, m: int(bool(rom[PROPS + 33 * m + 1] & WARP))
    want = defaultdict(dict)
    for m in range(415):
        ms = SM.pr_maps(m)
        if not ms or ms[0].pr not in rows:
            continue
        area = rows[ms[0].pr]["area_id"]
        for x in ms:
            if x.share >= 0.9 * ms[0].share and rows.get(x.pr, {}).get("area_id") == area:
                want[x.pr][m] = bit(mod, m)
    out, split = {}, []
    for pr, by in sorted(want.items()):
        if not any(bit(van, m) != v for m, v in by.items()):
            continue
        if len(set(by.values())) > 1:
            split.append(pr)
            continue
        v = next(iter(by.values()))
        if int(rows[pr]["moving_availability"]) != v:
            out[int(rows[pr]["id"])] = v
    if log and split:
        log(f"warp: left as the PR has them (their SNES maps disagree): {', '.join(split)}")
    return out


def port_warp(out_dir, van, mod, log):
    """The mod's Warp maps (warp_rows) as map.csv rows in the mod's master folder, on top of rows an earlier
    stage wrote (the encounter porter's)."""
    import snes_rooms
    rows = warp_rows(van, mod, log)
    if not rows:
        return
    have = {}
    path = os.path.join(out_dir, "master", *snes_rooms.MASTER.split("/"), "map.csv")
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as fh:
            have = {int(r["id"]): r for r in csv.DictReader(fh)}
    base = P.Table("map").rows
    snes_rooms.add_rows(out_dir, "map", [dict(have.get(i) or base[i], moving_availability=str(v)) for i, v in rows.items()])
    names = {int(r["id"]): r["map_name"] for r in base.values()}
    log(f"warp: {len(rows)} PR maps take the mod's Warp ({', '.join(f'{names[i]}={v}' for i, v in sorted(rows.items()))})")


def port(out_dir, log, profile):
    """Every part the profile turns on (the module's doc), from vanilla's ROM and the profile's; without any,
    nothing is read or written."""
    gone, tiles = getattr(profile, "dropped_exits", None) or [], getattr(profile, "dropped_triggers", None) or []
    moved, warp = getattr(profile, "retargeted_exits", None) or [], getattr(profile, "warp_flags", False)
    if not (gone or tiles or moved or warp):
        return
    import ff6snes as S
    van, mod = S.Rom(P.VANILLA_ROM).data, S.Rom(profile.rom).data
    if gone or tiles or moved:
        drops = doors_for(gone)
        for f, ids in triggers_for(tiles).items():
            drops[f] |= ids
        sets = retargets_for(mod, moved)
        dropped, changed = write(out_dir, drops, sets)
        log(f"exits: {dropped} PR objects dropped for the mod's deleted exits {gone} and event tiles {tiles}; "
            f"{changed} PR doors led where the mod's exits {moved} go")
    if warp:
        port_warp(out_dir, van, mod, log)
