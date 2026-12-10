"""Match FFVI SNES terrain art to its Pixel Remaster atlas slots.

Use aligned room cells and their display priority to find SNES source pixels. Keep
the PR footprint, layer, UVs and animation data. Output contains individual atlas
replacements and the corresponding ROM sources.
"""

import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct

import numpy as np

import prdata
import pr_images
import snes_art
import snes_maps
import snes_rooms
from snes_field_alignment import tile_distance
from snes_tile_seams import review_field_maps, water_renderer_slots


TILE = 16
MASK = 0x0FFFFFFF
FLIPS = 0xE0000000


def native_tile(atlas, slot):
    width, _, _ = atlas
    x, y = (slot % (width // TILE)) * TILE, (slot // (width // TILE)) * TILE
    return atlas_pixels(atlas)[y:y + TILE, x:x + TILE]


@lru_cache(maxsize=32)
def atlas_pixels(atlas):
    width, height, rgba = atlas
    # Map bundles store these atlases with Tiled's row order already applied; undo the
    # generic texture extractor's row flip for tile slot coordinates (as snes_rooms.render does).
    return np.frombuffer(rgba, np.uint8).reshape(height, width, 4)[::-1]


def unflip(pixels, flip):
    if flip & 0x40000000:
        pixels = pixels[::-1]
    if flip & 0x80000000:
        pixels = pixels[:, ::-1]
    return pixels.transpose(1, 0, 2) if flip & 0x20000000 else pixels


@lru_cache(maxsize=4096)
def layer_tiles(look, layer, tile):
    low = np.zeros((TILE, TILE, 4), np.uint8)
    high = np.zeros_like(low)
    form = look.forms[layer][tile]
    for quadrant in range(4):
        word = form[quadrant] | form[quadrant + 4] << 8
        indices = np.asarray(look._char(word & 0x3FF), dtype=np.uint8)
        if word & 0x8000:
            indices = indices[::-1]
        if word & 0x4000:
            indices = indices[:, ::-1]
        palette = look.pal[(word >> 10 & 7) * 16:][:16]
        rgba = np.array([(*c, 255) if c else (0, 0, 0, 0) for c in palette], np.uint8)
        y, x = quadrant // 2 * 8, quadrant % 2 * 8
        dest = high if word & 0x2000 else low
        dest[y:y+8, x:x+8] = rgba[indices]
    return low, high


def over(bottom, top):
    return np.where(top[..., 3:] > 0, top, bottom)


def field_variants(look, first, second):
    first_low, first_high = layer_tiles(look, 0, first)
    yield "BG1 low", first_low
    yield "BG1 high", first_high
    yield "BG1", over(first_low, first_high)
    if second is None:
        return
    second_low, second_high = layer_tiles(look, 1, second)
    low = over(second_low, first_low)
    high = over(second_high, first_high)
    yield "BG2 low", second_low
    yield "BG2 high", second_high
    yield "BG2", over(second_low, second_high)
    yield "low", low
    yield "high", high
    yield "both", over(low, high)


@lru_cache(maxsize=4096)
def candidates(look, first, second):
    return tuple(field_variants(look, first, second))


def tracked_layers(items):
    for layer in items:
        if layer["type"] == "tilelayer" and not layer["name"].startswith(("FarBG", "NearBG")):
            yield layer
        yield from tracked_layers(layer.get("layers", []))


def native_cells(tilemap, with_layer=False):
    tilesets = sorted(tilemap["tilesets"], key=lambda ts: ts["firstgid"], reverse=True)
    for layer in tracked_layers(tilemap["layers"]):
        for block in ([layer] if "data" in layer else layer.get("chunks", [])):
            width = block["width"]
            for i, gid in enumerate(block["data"]):
                if not gid:
                    continue
                slot = gid & MASK
                for ts in tilesets:
                    if slot >= ts["firstgid"]:
                        slot -= ts["firstgid"]
                        if ts["tilewidth"] == TILE and ts["tileheight"] == TILE and slot < ts["tilecount"]:
                            cell = (block.get("x", 0) + i % width, block.get("y", 0) + i // width,
                                    ts["name"], slot, gid & FLIPS)
                            yield (*cell, layer["name"]) if with_layer else cell
                        break


def field_cells(tilemap):
    """Read a replacement tile's display priority from the PR layer that uses it."""
    layers = {"BottomLayer": 1, "GroundLayer": 1, "BottomWater": 1, "GroundWater": 1,
              "UpperLayer": 2, "CeilLayer": 2, "UpperWater": 2}
    cells = {}
    for x, y, atlas, slot, flip, layer in native_cells(tilemap, with_layer=True):
        if layer in layers:
            key = x, y, atlas, slot, flip
            # The PR can repeat a roof in both layers at the same cell for draw ordering.
            cells[key] = max(cells.get(key, 0), layers[layer])
    for cell, priority in cells.items():
        yield *cell, priority


def field_atlases(tilemaps):
    """Bind each field to the actual texture in its asset group, including shared names."""
    groups = defaultdict(dict)
    for map_id, path in tilemaps.items():
        group = Path(path).relative_to(prdata.VANILLA).parts[0]
        data = json.loads(Path(path).read_bytes())
        groups[group][map_id] = {ts["name"] for ts in data["tilesets"] if ts["tilewidth"] == TILE}

    def read_group(group):
        try:
            return pr_images.textures(pr_images.bundle_for(snes_rooms.GAME, group))
        except FileNotFoundError:
            return {}

    return bind_field_atlases(groups, read_group)


def bind_field_atlases(groups, read_group):
    uses = defaultdict(lambda: defaultdict(set))
    pixels = {}
    missing = defaultdict(set)
    for group, maps in sorted(groups.items()):
        textures = read_group(group)
        for name in set().union(*maps.values()):
            ids = {map_id for map_id, names in maps.items() if name in names}
            if name not in textures:
                missing[name].update(ids)
                continue
            w, h, rgba = textures[name]
            identity = (w, h, sha256(rgba).digest())
            uses[name][identity].update(ids)
            pixels.setdefault((name, identity), textures[name])

    bindings, atlases, aliases = {}, {}, {}
    for name, variants in uses.items():
        shared = len(variants) == 1 and name not in missing
        for identity, ids in variants.items():
            key = name if shared else f"{name}#{min(ids)}"
            atlases[key] = pixels[name, identity]
            for map_id in ids:
                bindings[map_id, name] = key
                if not shared:
                    alias = f"{name}#{map_id}"
                    atlases[alias] = atlases[key]
                    if alias != key:
                        aliases[alias] = key
    print(f"{len(uses)} field texture names, {sum(len(v) > 1 for v in uses.values())} shared by different textures")
    return bindings, atlases, aliases


def field_sources(rom, paths, bindings):
    art = json.loads(Path(snes_art.OUT).read_text(encoding="utf-8"))["maps"]
    for key, (m, dx, dy, flags) in art.items():
        map_id = int(key)
        path = paths.get(map_id)
        if not path:
            continue
        props = snes_maps.properties(rom, m)
        first = snes_maps.layout_rows(rom, props["layouts"][0], *props["bg1_size"], pad=True)
        if not first:
            continue
        second = None if flags & 1 or not props["layouts"][1] else snes_maps.layout_rows(
            rom, props["layouts"][1], *props["bg2_size"], pad=True)
        sx, sy = struct.unpack("bb", props["raw"][18:20])
        look = snes_rooms.look_of(rom, m)
        for x, y, atlas, slot, flip, priority in field_cells(json.loads(Path(path).read_bytes())):
            texture = bindings.get((map_id, atlas))
            if texture is None:
                continue
            x, y = x - dx, y - dy
            if 0 <= y < len(first) and 0 <= x < len(first[0]):
                upper = first[y][x]
                lower = second[(y + sy) % len(second)][(x + sx) % len(second[0])] if second else None
                yield map_id, texture, slot, flip, look, m, upper, lower, priority


def similarity(original, candidate):
    native = original[..., 3] > 32
    source = candidate[..., 3] > 32
    shared = native & source
    common = shared.sum()
    if common < 8:
        return None
    overlap = common / (native | source).sum()
    if overlap < .67:
        return None
    a = original[..., :3][shared].astype(np.float32)
    b = candidate[..., :3][shared].astype(np.float32)
    distance = np.abs(a - b).mean() / 255
    if distance > .22:
        return None
    contrast = np.abs((a - a.mean(axis=0)) - (b - b.mean(axis=0))).mean() / 255
    return distance + .45 * contrast + .25 * (1 - overlap)


def choose_fields(rom, paths, bindings, atlases):
    votes = defaultdict(Counter)
    representatives = {}
    for _, atlas, slot, flip, look, m, upper, lower, priority in field_sources(rom, paths, bindings):
        representatives.setdefault(look, m)
        votes[atlas, slot][look, upper, lower, flip, priority] += 1
    patches = defaultdict(dict)
    sources = defaultdict(dict)
    for (atlas, slot), choices in votes.items():
        original = native_tile(atlases[atlas], slot)
        if original.shape != (TILE, TILE, 4):
            continue
        match = match_field_slot(original, choices, representatives)
        if match is not None:
            patches[atlas][slot], sources[atlas][slot] = match
    return patches, sources, votes


def recover_local_fields(rom, paths, bindings, atlases, patches, sources, protected):
    """Recover a slot when different maps using one PR atlas need different ROM art."""
    scope_count = Counter(bindings.values())
    local_names = {(mid, atlas): f'{base}#{mid}' for (mid, base), atlas in bindings.items()}
    votes = defaultdict(Counter)
    representatives = {}
    for mid, atlas, slot, flip, look, m, upper, lower, priority in field_sources(rom, paths, bindings):
        if scope_count[atlas] < 2 or (atlas, slot) in protected:
            continue
        local = local_names[mid, atlas]
        if slot in patches.get(local, patches.get(atlas, {})):
            continue
        representatives.setdefault(look, m)
        votes[local, atlas, slot][look, upper, lower, flip, priority] += 1
    recovered = 0
    for (local, atlas, slot), choices in votes.items():
        if choices.total() < 2:
            continue
        tile = native_tile(atlases[atlas], slot)
        if tile.shape != (TILE, TILE, 4):
            continue
        match = match_field_slot(tile, choices, representatives)
        if match is None:
            continue
        if local not in patches:
            patches[local] = dict(patches.get(atlas, {}))
            sources[local] = dict(sources.get(atlas, {}))
        patches[local][slot], origin = match
        sources[local][slot] = origin
        recovered += 1
    return recovered


def match_field_slot(original, placements, representatives):
    """Require matching geometry and a common source for every observed display priority."""
    mask = original[..., 3] > 32
    priorities = defaultdict(Counter)
    for (*placement, priority), count in placements.items():
        priorities[priority][tuple(placement)] = count
    choices = []
    for priority, group in sorted(priorities.items()):
        suffix = "low" if priority == 1 else "high"
        matches = {}
        evidence = Counter()
        for (look, first, second, flip), count in group.most_common(12):
            visible = set()
            for label, pixels in candidates(look, first, second):
                # The PR can bake the visible SNES layers into a single lower
                # tile. A raised PR tile still requires raised SNES source art.
                if not label.endswith(suffix) and not (priority == 1 and label == "both"):
                    continue
                tile = unflip(pixels, flip)
                unsupported = mask & (tile[..., 3] <= 32)
                if unsupported.sum() > min(12, .08 * mask.sum()):
                    continue
                score = similarity(original, tile)
                structural = False
                if score is None or score > .22:
                    # A remaster palette can differ substantially from the original.
                    # Use the aligned ROM art only when the complete footprint and
                    # the source tile's internal structure also agree.
                    if count < 2 or unsupported.any() or not np.array_equal(mask, tile[..., 3] > 32):
                        continue
                    error = tile_distance(original, tile)
                    if error > .018:
                        continue
                    score = .17 + 2 * error
                    structural = True
                # A PR layer can crop an original roof or wall. Keep its exact alpha
                # and ignore the SNES pixels that would fall outside the PR footprint.
                tile = tile.copy()
                preserve = ~mask | unsupported
                tile[preserve] = original[preserve]
                tile[..., 3] = original[..., 3]
                key = tile.tobytes()
                visible.add(key)
                if key not in matches or (matches[key][3] and not structural):
                    matches[key] = score, tile, [representatives[look], first, second, label, flip], structural
            # BG1 can vary underneath identical BG2 roof pieces. Count each visible
            # source once per placement even when several composites yield its pixels.
            for key in visible:
                evidence[key] += count
        choices.append({key: (score - min(np.log2(evidence[key]), 6) * .0075,
                              tile, [*source, evidence[key]])
                        for key, (score, tile, source, structural) in matches.items()
                        if (evidence[key] >= max(2, .80 * group.total()) if structural
                            else evidence[key] > 1 or score <= .15)})
    common = set(choices[0]).intersection(*choices[1:])
    if not common:
        return None
    key = min(common, key=lambda option: (sum(group[option][0] for group in choices), option))
    _, tile, source = choices[-1][key]
    return tile, [*source, sum(priorities)]


def correct_narshe_roofs(rom, patches, sources, key="map019", atlas=None, layout=None):
    """Use the SNES upper layer for the corresponding roof pieces in Narshe town."""
    look = snes_rooms.look_of(rom, 0x14)
    atlas = atlas or snes_rooms.atlas("map019")
    roof_tiles = {
        # Shaded roof faces and gables. The street underneath is in BG1.
        42: 164, 165: 148, 186: 67, 187: 83, 482: 180, 486: 163,
        # Snow-covered variants in PR use the same outline as the standard SNES roof pieces.
        764: 145, 766: 161, 797: 176, 798: 114, 831: 131,
        859: 97, 862: 130, 958: 98, 987: 81, 988: 81, 991: 81,
        1019: 97, 1020: 97, 1021: 97, 1022: 97, 1023: 97,
    }
    for slot, source in roof_tiles.items():
        replacement = layer_tiles(look, 1, source)[1]
        if not np.array_equal(native_tile(atlas, slot)[..., 3] > 0, replacement[..., 3] > 0):
            raise ValueError(f"Narshe roof slot {slot} no longer matches the SNES roof outline")
        replacement = replacement.copy()
        replacement[..., 3] = native_tile(atlas, slot)[..., 3]
        patches[key][slot] = replacement
        sources[key][slot] = [0x14, None, source, "BG2 high", 0, "Narshe roof review"]
    if layout is None:
        return {(key, slot) for slot in roof_tiles}

    # The town kept the roof positions but added extra shaded and snow-covered
    # atlas slots. Recover those variants from their original BG2 roof cells.
    roof_pieces = {65, 66, 67, 68, 69, 70, 81, 82, 83, 84, 97, 98, 99, 113, 114, 115,
                   129, 130, 131, 144, 145, 146, 147, 148, 160, 161, 163, 164, 176, 180}
    props = snes_maps.properties(rom, 0x14)
    sx, sy = struct.unpack("bb", props["raw"][18:20])
    bg = snes_maps.layout_rows(rom, props["layouts"][1], *props["bg2_size"], pad=True)
    uses, candidates = Counter(), defaultdict(Counter)
    for x, y, name, slot, flip, priority in field_cells(layout):
        if name != "map019" or priority != 2 or slot in roof_tiles:
            continue
        uses[slot] += 1
        source = bg[(y + sy) % len(bg)][(x + sx) % len(bg[0])]
        if source not in roof_pieces:
            continue
        native = native_tile(atlas, slot)
        image = unflip(layer_tiles(look, 1, source)[1], flip)
        score = similarity(native, image)
        if score is not None and score <= .30 and np.array_equal(native[..., 3] > 32, image[..., 3] > 32):
            candidates[slot][source, flip] += 1
    for slot, votes in candidates.items():
        (source, flip), count = votes.most_common(1)[0]
        if count < .90 * votes.total() or count < .65 * uses[slot]:
            continue
        native = native_tile(atlas, slot)
        image = unflip(layer_tiles(look, 1, source)[1], flip).copy()
        image[..., 3] = native[..., 3]
        patches[key][slot] = image
        sources[key][slot] = [0x14, None, source, "BG2 high", flip, "aligned Narshe roof"]
        roof_tiles[slot] = source
    return {(key, slot) for slot in roof_tiles}


def preserve_unmatched_field_animations(patches, sources):
    """Keep a reviewed effect coherent if only part of its animation maps to SNES art."""
    paths = snes_maps.pr_tilemaps()
    for map_name, map_id in (("Map_30410", 350), ("Map_30600", 631)):
        data = json.loads(Path(paths[map_name]).read_bytes())
        used = {(atlas, slot) for _, _, atlas, slot, _ in native_cells(data)}
        for ts in data["tilesets"]:
            atlas = ts["name"]
            key = f"{atlas}#{map_id}"
            old_key = key if key in patches else atlas
            mapped = patches.get(old_key)
            if not mapped:
                continue
            sequences = [{frame["tileid"] for frame in tile["animation"]}
                         for tile in ts.get("tiles", ())
                         if "animation" in tile and (atlas, tile["id"]) in used]
            keep_pr = set()
            while True:
                exposed = mapped.keys() - keep_pr
                incomplete = set().union(*(seq for seq in sequences if seq & exposed and seq - exposed))
                if incomplete <= keep_pr:
                    break
                keep_pr.update(incomplete)
            if keep_pr:
                patches[key] = {slot: pixels for slot, pixels in mapped.items() if slot not in keep_pr}
                sources[key] = {str(slot): origin for slot, origin in sources[old_key].items()
                                if int(slot) not in keep_pr}
                sources[key]["retained_pr_animation_frames"] = sorted(keep_pr)


def reuse_identical_slots(patches, sources, observed, paths, bindings, atlases):
    """Share a correspondence across atlases only when their PR tile pixels are identical."""
    donors = {}
    for atlas, tiles in patches.items():
        original = atlases[atlas]
        for slot, pixels in tiles.items():
            key = native_tile(original, slot).tobytes()
            priority = sources[atlas][slot][-1]
            if key not in donors:
                donors[key] = (atlas, slot, pixels, priority)
            else:
                other = donors[key]
                if other is not None and not np.array_equal(pixels, other[2]):
                    donors[key] = None  # same PR art, different SNES sources
                elif other is not None:
                    donors[key] = (*other[:3], other[3] | priority)

    needed = defaultdict(Counter)
    for map_id, path in paths.items():
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for _, _, atlas, slot, _, priority in field_cells(data):
            key = bindings.get((map_id, atlas))
            if key is not None:
                needed[key][slot] |= priority
        for ts in data["tilesets"]:
            key = bindings.get((map_id, ts["name"]))
            if key is not None and ts["tilewidth"] == TILE and ts["tileheight"] == TILE:
                for tile in ts.get("tiles", []):
                    slots = needed[key]
                    for frame in tile.get("animation", []):
                        slots[frame["tileid"]] |= slots[tile["id"]]

    reused = 0
    for atlas, slots in needed.items():
        original = atlases[atlas]
        for slot in slots.keys() - patches.get(atlas, {}).keys():
            if not slots[slot] or (atlas, slot) in observed:
                continue
            match = donors.get(native_tile(original, slot).tobytes())
            if match is None or match[3] & slots[slot] != slots[slot]:
                continue
            source_atlas, source_slot, pixels, _ = match
            patches[atlas][slot] = pixels
            sources[atlas][slot] = {"same_pr_tile": [source_atlas, source_slot]}
            reused += 1
    return reused


def verify_field_opacity(patches, atlases):
    """Keep the game's layer boundaries even after copying a tile or reviewing a match."""
    for name, tiles in patches.items():
        atlas = atlases.get(name) or atlases[name.split("#", 1)[0]]
        for slot, tile in tiles.items():
            if not np.array_equal(tile[..., 3], native_tile(atlas, slot)[..., 3]):
                raise ValueError(f"{name} slot {slot} changes the Pixel Remaster opacity")


def original_field(rom, mid, dx=0, dy=0):
    """The ROM's visible tile, at the already-aligned Pixel Remaster coordinates."""
    look = snes_rooms.look_of(rom, mid)
    props = snes_maps.properties(rom, mid)
    sx, sy = struct.unpack("bb", props["raw"][18:20])
    front = snes_maps.layout_rows(rom, props["layouts"][0], *props["bg1_size"], pad=True)
    back = snes_maps.layout_rows(rom, props["layouts"][1], *props["bg2_size"], pad=True)
    empty = np.zeros((TILE, TILE, 4), np.uint8)

    @lru_cache(maxsize=8192)
    def tile(x, y):
        x, y = x - dx, y - dy
        if not (0 <= y < len(front) and 0 <= x < len(front[0])):
            return empty
        upper = front[y][x]
        if not back:
            return over(*layer_tiles(look, 0, upper))
        lower = back[(y + sy) % len(back)][(x + sx) % len(back[0])]
        return candidates(look, upper, lower)[-1][1]

    return tile


def world_tiles(rom, world):
    # Original texture format used by TfrWorldMapGfx: a 16x16 formation table, then packed
    # 8x8 indexed pixels and a 4-bit palette number per 8x8 tile (two numbers per byte).
    gfx_at = (0x2F114F, 0x2F4A46)[world]
    tiles_at = (0x2ED434, 0x2F6A56)[world]
    gfx = np.frombuffer(snes_maps.lzss(rom[gfx_at:]), np.uint8)
    layout = np.frombuffer(snes_maps.lzss(rom[tiles_at:]), np.uint8).reshape(256, 256)
    colors = np.frombuffer(rom[0x12EC00 + world * 256:0x12ED00 + world * 256], "<u2")
    palette = np.stack(((colors & 31) << 3, (colors >> 5 & 31) << 3, (colors >> 10 & 31) << 3,
                        np.full_like(colors, 255)), axis=1).astype(np.uint8)
    pal_pair = gfx[0x2400:]
    palettes = np.stack((pal_pair & 15, pal_pair >> 4), axis=1).reshape(256, 1, 1)
    packed = gfx[0x400:0x2400].reshape(256, 8, 4)
    indices = np.stack((packed & 15, packed >> 4), axis=-1).reshape(256, 8, 8)
    pixels = palette[(indices + 16 * palettes) & 127]
    forms = gfx[:0x400].reshape(256, 4)
    return layout, np.concatenate((np.concatenate((pixels[forms[:, 0]], pixels[forms[:, 1]]), axis=2),
                                   np.concatenate((pixels[forms[:, 2]], pixels[forms[:, 3]]), axis=2)), axis=1)


def world_event_tiles(rom, world):
    """Return the alternate SNES tile and event flag at each changed world cell."""
    base = 0xEF600
    # The ROM stores 15 World of Balance records followed by 3 World of Ruin records.
    start, end = ((0, 15), (15, 18))[world]
    changes = defaultdict(set)
    for record in range(start, end):
        flag, offset = struct.unpack_from("<HH", rom, base + record * 4)
        x, y, size = rom[base + offset:base + offset + 3]
        width, height = size >> 4, size & 15
        for i, tile in enumerate(rom[base + offset + 3:base + offset + 3 + width * height]):
            changes[x + i % width, y + i // width].add((flag, tile))
    return changes


def choose_worlds(rom, patches, sources):
    paths = snes_maps.pr_tilemaps()
    world_cells = {}
    for world, map_name in enumerate(("Map_10010", "Map_10020")):
        layout, pixels = world_tiles(rom, world)
        variants = [map_name, "Map_10010_1"] if world == 0 else [map_name]
        votes = defaultdict(Counter)
        frame_uses = Counter()
        frame_votes = defaultdict(Counter)
        event_tiles = world_event_tiles(rom, world)
        for name in variants:
            mapdata = json.loads(Path(paths[name]).read_text(encoding="utf-8"))
            frames = {
                (ts["name"], tile["id"]): {frame["tileid"] for frame in tile["animation"]} - {tile["id"]}
                for ts in mapdata["tilesets"]
                for tile in ts.get("tiles", ())
                if "animation" in tile
            }
            for x, y, atlas, slot, flip in native_cells(mapdata):
                if 0 <= x < 256 and 0 <= y < 256:
                    base_tile = int(layout[y, x])
                    votes[atlas, slot][base_tile, flip] += 1
                    alternate_frames = frames.get((atlas, slot))
                    if not alternate_frames:
                        continue
                    alternatives = {value for _, value in event_tiles.get((x, y), ()) if value != base_tile}
                    for frame in alternate_frames:
                        key = atlas, frame
                        frame_uses[key] += 1
                        if len(alternate_frames) == 1 and len(alternatives) == 1:
                            (tile,) = alternatives
                            frame_votes[key][tile, flip] += 1
        for (atlas, slot), choices in votes.items():
            texture = snes_rooms.atlas(atlas)
            if texture is None:
                continue
            original = native_tile(texture, slot)
            best = None
            for (tile, flip), samples in choices.most_common(6):
                candidate = unflip(pixels[tile], flip)
                fraction = samples / choices.total()
                # Both overworlds retain the same grid. A consistently paired slot has an
                # exact terrain correspondence even if the remaster uses a brighter palette.
                if fraction >= .90:
                    best = 0, candidate, [map_name, tile, flip, samples]
                    break
                score = similarity(original, candidate)
                if fraction < .05 or score is None or score > .28:
                    continue
                rank = score - .07 * fraction
                if best is None or rank < best[0]:
                    best = rank, candidate, [map_name, tile, flip, samples]
            if best is None and len(choices) > 1:
                # Different ROM tile numbers can draw identical art. Verify every
                # occurrence, including its flip, before resolving a split vote.
                (tile, flip), _ = choices.most_common(1)[0]
                candidate = unflip(pixels[tile], flip)
                if all(np.array_equal(candidate, unflip(pixels[source], flags)) for source, flags in choices):
                    best = 0, candidate, [map_name, tile, flip, choices.total(),
                                          "identical sources", [list(pair) for pair in sorted(choices)]]
            if best is not None:
                patches[atlas][slot] = best[1]
                sources[atlas][slot] = best[2]
        print(f"{map_name}: {sum(slot in patches[atlas] for atlas, slot in votes)} / {len(votes)} world atlas slots")
        # TileAnimRegion switches to the alternate PR atlas frame when the story changes.
        # Only populate an alternate-only slot when every use agrees on its SNES art.
        for (atlas, slot), choices in frame_votes.items():
            if (atlas, slot) in votes or len(choices) != 1:
                continue
            (tile, flip), samples = choices.most_common(1)[0]
            if samples == frame_uses[atlas, slot]:
                patches[atlas][slot] = unflip(pixels[tile], flip)
                sources[atlas][slot] = [map_name, tile, flip, samples, "world event frame"]
        if world == 0:
            atlas = "wmap_chip_000"
            # The intact Nikeah road shares one PR mountain frame across two cells.
            # Give each its own base frame and keep the game's cleared-road frame.
            data = json.loads(Path(paths[map_name]).read_bytes())
            positions = {(x, y): (slot, flip) for x, y, name, slot, flip in native_cells(data) if name == atlas}
            used = {slot for name, slot in votes if name == atlas}
            used.update(slot for name, slot in frame_uses if name == atlas)
            width, height, _ = snes_rooms.atlas(atlas)
            free = (slot for slot in range(width * height // (TILE * TILE) - 1, -1, -1)
                    if slot not in used and slot not in patches[atlas])
            edits = []
            for x, y in ((117, 48), (118, 48)):
                native, flip = positions[x, y]
                if native != 437:
                    raise ValueError("Nikeah's PR mountain source moved")
                slot = next(free)
                source = int(layout[y, x])
                patches[atlas][slot] = unflip(pixels[source], flip)
                sources[atlas][slot] = [map_name, source, flip, 1, "intact Nikeah road", [x, y]]
                edits.append((y * 256 + x, native + 1, slot + 1))
            world_cells[atlas] = (edits, ())
        print(f"{map_name}: {sum(slot in patches[atlas] for atlas, slot in frame_uses)} / "
              f"{len(frame_uses)} alternate world frames")
    return world_cells


def write_patches(path, patches, atlas_for=snes_rooms.atlas, world_cells=None):
    with gzip.GzipFile(filename=path, mode="wb", mtime=0) as out:
        out.write(b"SNESTILE" + (b"\x02" if world_cells else b"\x01"))
        out.write(struct.pack("<H", len(patches)))
        for name, tiles in sorted(patches.items()):
            key = name.encode("utf-8")
            width, height, _ = atlas_for(name)
            out.write(struct.pack("<B", len(key)) + key)
            out.write(struct.pack("<HHH", width, height, len(tiles)))
            for index, pixels in sorted(tiles.items()):
                out.write(struct.pack("<H", index) + pixels.tobytes())
            if world_cells:
                bottom, ground = world_cells.get(name, ((), ()))
                for cells in (bottom, ground):
                    out.write(struct.pack("<I", len(cells)))
                    out.write(np.asarray(cells, dtype="<u2").tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rom = snes_art.rom()
    tilemaps = snes_maps.pr_tilemaps()
    paths = {map_id: tilemaps[name] for map_id, row in prdata.Table("map").rows.items()
             if (name := row["map_name"]) in tilemaps and not name.startswith("Map_100")}
    bindings, atlases, aliases = field_atlases(paths)
    patches, sources, votes = choose_fields(rom, paths, bindings, atlases)
    print(f"{sum(len(tiles) for tiles in patches.values())} / {len(votes)} seen PR field slots across {len(patches)} atlases")
    reused = reuse_identical_slots(patches, sources, votes, paths, bindings, atlases)
    print(f"{reused} additional field slots use identical PR tiles")
    narshe = bindings[3, "map019"]
    roofs = correct_narshe_roofs(rom, patches, sources, narshe, atlases[narshe],
                                json.loads(Path(paths[3]).read_bytes()))
    layouts = {mid: json.loads(Path(path).read_bytes()) for mid, path in paths.items()}
    protected = set()
    for mid, data in layouts.items():
        for atlas, slot in water_renderer_slots(data, native_cells):
            key = bindings.get((mid, atlas))
            protected.add((key, slot))
            if key in patches:
                patches[key].pop(slot, None)
                sources[key].pop(slot, None)
                sources[key].pop(str(slot), None)
                roofs.discard((key, slot))
    for alias, key in aliases.items():
        if key in patches:
            patches[alias] = dict(patches[key])
            sources[alias] = dict(sources[key])
    recovered = recover_local_fields(rom, paths, bindings, atlases, patches, sources, protected)
    print(f"{recovered} field slots recover art from their own map's ROM placements", flush=True)
    preserve_unmatched_field_animations(patches, sources)
    rows = prdata.Table("map").rows
    fields = [(mid, rows[mid]["map_name"], data) for mid, data in layouts.items()]
    seam_report, _ = review_field_maps(fields, patches, sources, bindings, atlases, native_tile, native_cells,
                                       exact=roofs, reference={3: original_field(rom, 0x14)})
    before = sum(row["introduced_before"] for row in seam_report)
    print(f"FF6 fields: {len(seam_report)} layouts, {before:,} discontinuous borders corrected")
    verify_field_opacity(patches, atlases)
    world_cells = choose_worlds(rom, patches, sources)
    write_patches(args.out / "tile_atlases.bin", patches,
                  lambda name: atlases.get(name) or atlases.get(name.split("#", 1)[0])
                  or snes_rooms.atlas(name.split("#", 1)[0]),
                  world_cells)
    (args.out / "tile_atlas_sources.json").write_text(json.dumps(sources, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    (args.out / "tile_seam_audit.json").write_text(json.dumps(seam_report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
