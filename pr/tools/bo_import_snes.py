"""Prepare locally downloaded SNES graphics packs for Battle Options."""

import argparse
import hashlib
import json
from functools import lru_cache
from pathlib import Path
import re
import shutil

import pr_images
import pr_atlas
import pr_bundle
from prkit import games


WORLD_MAPS = {
    "ff4": {"map_10010": 1, "map_10020": 2, "map_10030": 3},
    "ff5": {"map_10010": 1, "map_10010_1": 2, "map_10020": 12,
            "map_10030": 18, "map_10040": 19, "map_10050": 29},
    "ff6": {"map_10010": 1, "map_10020": 2, "map_10010_1": 575},
}
FIELD_GROUP = re.compile(r"mo_ff[456]_[a-z]\d+_c\d+", re.I)
ASSETS = "Assets/GameAssets/"
STAMP = ".battle-options-external"
FF6_TILE_PROFILE = {"map_00000", "map_10010", "map_10020", "map_far_world", "mo_ff6_b061_c00", "world1", "world2"}
OCEAN_DISPLAY = {"ocean_surface_add_color", "ocean_surface_base_color", "ocean_subsolar_point_y",
                 "ocean_subsolar_radius", "ocean_whitecap_intensity"}


def addresses(group):
    for keyfile in sorted((group / "keys").glob("*.json")):
        yield from json.loads(keyfile.read_text(encoding="utf-8-sig"))["values"]


def import_magicite(source, output):
    roots = [source] if source.name.casefold() == "magicite" else source.rglob("Magicite")
    for root in roots:
        if not root.is_dir():
            continue
        for mod in sorted(root.iterdir()):
            if not mod.is_dir():
                continue
            for group in sorted(mod.iterdir()):
                targets = list(addresses(group))
                if not targets:
                    continue
                categories = {"enemies" if "/battle/monster/" in address.lower() else
                              "party" if any(part in address.lower() for part in ("/chara/", "/res/opera/"))
                              else None for address in targets}
                if len(categories) != 1 or None in categories:
                    print(f"Skipped {group.name}: contains other types of assets")
                    continue
                category = categories.pop()
                shutil.copytree(group, output / f"{category}-magicite" / group.name, dirs_exist_ok=True)


def stage_legacy_atlas(bundle, group, current, output):
    frames = pr_atlas.sprites(bundle)
    if not frames or not frames.keys() <= pr_atlas.sprites(current).keys():
        return
    begin = group.upper()
    destination = output / "party-magicite" / group
    keys = destination / "keys"
    keys.mkdir(parents=True, exist_ok=True)
    address = f"{ASSETS}Serial/Res/Chara/Map/{begin}/{begin}"
    (keys / "atlas.json").write_text(json.dumps({"keys": [begin], "values": [address]}), encoding="utf-8")
    texture_prefix = address.rsplit("/", 1)[0] + "/textures"
    frame_prefix = address.rsplit("/", 1)[0] + "/frames"
    (destination / texture_prefix).mkdir(parents=True, exist_ok=True)
    (destination / frame_prefix).mkdir(parents=True, exist_ok=True)
    textures = pr_images.textures(bundle)
    texture_paths = {}
    for index, name in enumerate(sorted({frame["texture"] for frame in frames.values()})):
        w, h, rgba = textures[name]
        path = texture_prefix + f"/sheet{index}"
        (destination / (path + ".png")).write_bytes(pr_images.png(w, h, rgba))
        texture_paths[name] = path, h
    atlas = []
    for index, (name, frame) in enumerate(sorted(frames.items())):
        texture, height = texture_paths[frame["texture"]]
        path = frame_prefix + f"/frame{index}"
        x, y, w, h = frame["rect"]
        (destination / (path + ".spritedata")).write_text(
            f"TextureOverride = {texture}\nRect = {json.dumps([x, height - y - h, w, h])}\n"
            f"Pivot = {json.dumps(frame['pivot'])}\n", encoding="utf-8")
        atlas.append(f"{name};{path}")
    (destination / (address + ".atlas")).write_text("\n".join(atlas) + "\n", encoding="utf-8")


def stamp_native(folder):
    if not folder.is_dir():
        return 0, 0
    sprites, atlases = set(), set()
    digest = hashlib.sha256()
    for group in sorted(p for p in folder.iterdir() if p.is_dir()):
        for address in addresses(group):
            if Path(group / (address + ".atlas")).is_file():
                atlases.add(address.rsplit("/", 1)[-1])
            elif any((group / (address + ext)).is_file() for ext in (".png", ".spritedata")):
                sprites.add(address)
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and p.name != STAMP):
        digest.update(path.relative_to(folder).as_posix().encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    (folder / STAMP).write_text(json.dumps({"sha256": digest.hexdigest(), "sprites": sorted(sprites),
                                          "atlases": sorted(atlases)}), encoding="utf-8")
    return len(sprites), len(atlases)


@lru_cache(maxsize=None)
def tilemaps(bundle):
    return {Path(key).parent.name.lower(): json.loads(data) for key, data in pr_bundle.text_assets(bundle)
            if key.lower().endswith("/tilemap.json")}


def layer_cells(layers):
    for layer in layers:
        if layer["type"] == "tilelayer":
            for block in layer.get("chunks", [layer]):
                if "data" in block:
                    yield (layer["name"], block.get("x", 0), block.get("y", 0), block["width"]), block["data"]
        yield from layer_cells(layer.get("layers", []))


def shared_world_slots(old, current, name):
    """Check the tile IDs against the current layout and keep changed cells and animations native."""
    def atlas(m):
        return next((t for t in m["tilesets"] if t["name"] == name), None)

    a, b = atlas(old), atlas(current)
    grid = ("firstgid", "tilewidth", "tileheight", "spacing", "margin", "columns", "tilecount")
    if a is None or b is None or any(a.get(k, 0) != b.get(k, 0) for k in grid):
        return None
    first, end = b["firstgid"], b["firstgid"] + b["tilecount"]
    def slots(m):
        return {key: [gid if first <= (gid & 0x0fffffff) < end else 0 for gid in data]
                for key, data in layer_cells(m["layers"])}

    old_cells, current_cells = slots(old), slots(current)
    preserved, same, total = set(), 0, 0
    for key, data in current_cells.items():
        previous = old_cells.get(key)
        if previous is None or len(previous) != len(data):
            previous = [0] * len(data)
        for before, now in zip(previous, data):
            if now:
                total += 1
                if before == now:
                    same += 1
                else:
                    preserved.add((now & 0x0fffffff) - first)
    if not total or same < total * 0.99:
        return None
    a_anim = {t["id"]: t["animation"] for t in a.get("tiles", []) if "animation" in t}
    b_anim = {t["id"]: t["animation"] for t in b.get("tiles", []) if "animation" in t}
    for slot in a_anim.keys() | b_anim.keys():
        if slot in preserved or a_anim.get(slot) != b_anim.get(slot):
            preserved.add(slot)
            preserved.update(f["tileid"] for f in b_anim.get(slot, ()))
    return same / total, preserved


def preserve_slots(image, original, width, height, preserve):
    rgba = bytearray(image)
    columns = width // 16
    for slot in preserve:
        x, y = slot % columns * 16, slot // columns * 16
        if 0 <= y <= height - 16:
            for row in range(y, y + 16):
                offset = (row * width + x) * 4
                rgba[offset:offset + 64] = original[offset:offset + 64]
    return bytes(rgba)


def import_bundles(game, source, stock, output):
    choices = {}
    for bundle in sorted(source.rglob("*.bundle")):
        group = bundle.name.split("_assets_all_", 1)[0]
        if group not in WORLD_MAPS[game] and not (FIELD_GROUP.fullmatch(group) and group.startswith(f"mo_{game}_")):
            continue
        current = next(stock.glob(f"{group}_assets_all_*.bundle"), None)
        if current is None:
            continue
        if FIELD_GROUP.fullmatch(group):
            stage_legacy_atlas(bundle, group, current, output)
            continue
        vanilla = pr_images.textures(current)
        replacement = pr_images.textures(bundle)
        for map_name, data in tilemaps(bundle).items():
            base = tilemaps(current).get(map_name)
            if map_name not in WORLD_MAPS[game] or base is None:
                continue
            for t in base["tilesets"]:
                name = t["name"]
                if not re.fullmatch(r"earth|under|lunar|wmap_chip_\d{3}", name):
                    continue
                new, old = replacement.get(name), vanilla.get(name)
                if new is None or old is None or new[:2] != old[:2] or new[2] == old[2]:
                    continue
                match = shared_world_slots(data, base, name)
                if match is None:
                    continue
                ratio, preserve = match
                confidence = (bundle.name == current.name, ratio, -len(preserve))
                key = f"{name}#{WORLD_MAPS[game][map_name]}"
                if key not in choices or confidence > choices[key][0]:
                    w, h, rgba = new
                    choices[key] = (confidence, w, h, preserve_slots(rgba, old[2], w, h, preserve))
    for key, (_, w, h, rgba) in choices.items():
        target = output / "world_tiles" / f"{key}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(pr_images.png(w, h, rgba))
    return len(choices)


def same_map_with_visual_changes(original, replacement):
    def without_ocean_values(data):
        tilemap = json.loads(data)
        for layer in tilemap["layers"]:
            for prop in layer.get("properties", ()):
                if prop["name"] in OCEAN_DISPLAY:
                    del prop["value"]
        return tilemap

    return without_ocean_values(original) == without_ocean_values(replacement)


def stage_ff6_tile_profile(source, stock, output):
    """The complete compatible Custom Tileset, with its authored ocean and map preview assets."""
    bundles = {}
    for path in sorted(source.rglob("*.bundle")):
        group = path.name.split("_assets_all_", 1)[0]
        if group in FF6_TILE_PROFILE and (stock / path.name).is_file():
            bundles[group] = path
    if bundles.keys() != FF6_TILE_PROFILE:
        return 0

    manifest = {}
    for bundle in bundles.values():
        installed = stock / bundle.name
        before, after = dict(pr_bundle.text_assets(installed)), dict(pr_bundle.text_assets(bundle))
        if before.keys() != after.keys() or any(before[key] != after[key] and (
                not key.lower().endswith("/tilemap.json") or not same_map_with_visual_changes(before[key], after[key]))
                for key in before):
            raise ValueError(f"{bundle.name}: replacement changes data beyond ocean rendering")
        manifest[bundle.name] = {"stock": hashlib.sha256(installed.read_bytes()).hexdigest(),
                                 "replacement": hashlib.sha256(bundle.read_bytes()).hexdigest()}
    dest = output / "tile_bundles"
    dest.mkdir(parents=True, exist_ok=True)
    for bundle in bundles.values():
        shutil.copyfile(bundle, dest / bundle.name)
    temporary = dest / "bundles.json.tmp"
    temporary.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    temporary.replace(dest / "bundles.json")
    return len(manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", choices=WORLD_MAPS)
    parser.add_argument("source", type=Path, nargs="+", help="unpacked Nexus mod folders")
    parser.add_argument("--game-dir", type=Path, help="Steam game folder, if Steam autodetection is unavailable")
    parser.add_argument("--output", type=Path, help="alternative output folder for staging or testing")
    args = parser.parse_args()
    install = games.get(args.game).install if args.game_dir is None else args.game_dir
    if not install:
        parser.error("game install not found; use --game-dir")
    game_dir = Path(install)
    stock = next(game_dir.glob("*_Data/StreamingAssets/aa/StandaloneWindows64"), None)
    if stock is None:
        parser.error(f"game bundles missing under {game_dir}")
    output = args.output or game_dir / "BepInEx" / "BattleOptions" / f"external_snes_{args.game}"
    world = native_tiles = 0
    for source in args.source:
        if not source.is_dir():
            parser.error(f"unpack the archive into a folder first: {source}")
        import_magicite(source.resolve(), output)
        matched = stage_ff6_tile_profile(source, stock, output) if args.game == "ff6" else 0
        if matched:
            native_tiles = matched
        else:
            world += import_bundles(args.game, source, stock, output)
    party, atlases = stamp_native(output / "party-magicite")
    enemies, _ = stamp_native(output / "enemies-magicite")
    print(f"{output}: {party} party sprites, {atlases} field atlases, {enemies} enemy sprites, "
          f"{native_tiles} author tile bundles, {world} world textures")
    return 0 if party or enemies or atlases or native_tiles or world else 1


if __name__ == "__main__":
    raise SystemExit(main())
