"""Build FFIV and FFV terrain atlas patches from local SNES and Pixel Remaster copies.

ROM tables follow everything8215's FFIV field and FFV field/gfx disassemblies.
The output maps PR texture slots to SNES terrain tiles. It contains no map layouts.
"""

import argparse
from collections import Counter, defaultdict
import csv
from functools import lru_cache
import json
from pathlib import Path
from struct import unpack_from

import numpy as np
from scipy.spatial import cKDTree

import pr_bundle
import pr_images
from snes_art_45 import bundles, ff5_lz, palette, rom_bytes, tile
from snes_tile_atlases import bind_field_atlases, native_cells, native_tile, similarity, tracked_layers, unflip, write_patches
from snes_field_alignment import OriginalField, register_field, registered_tiles, tile_signatures
from snes_tile_seams import displayed_tile, review_field_maps, water_renderer_slots


FLIP_H = 0x80000000
FLIP_V = 0x40000000
WORLD_ATLASES = {4: {"earth", "under", "lunar"},
                 5: {"wmap_chip_000", "wmap_chip_001", "wmap_chip_002"}}
FF4_FIELD_SHEETS = {
    "ship_sky": (0, 15), "castle_out": (3,), "castle_out_dwarf": (9,),
    "castle_room": (6,), "castle_room_dwarf": (6, 9),
    "town": (4,), "town_agult": (4,), "town_tomera": (9,),
    "town_mythril": (4,), "town_room": (5,), "town_room_tomera": (5, 9),
    "cave": (2, 14), "cave1": (2, 14), "cave_mist": (14,), "cave_eblana": (14,),
    "cave_eblana_room": (6,), "antlion": (14,), "sealed_cave": (2,),
    "cave_dark_elf": (2,), "cave_eidolons": (9,), "cave_sylphes": (9,),
    "mt_hobs": (13,), "crystal_room": (7,), "tower": (8, 10, 11),
    "giant_babil": (8, 10, 11), "core": (1, 12),
}


def lorom(address):
    return (address >> 16) * 0x8000 + (address & 0x7fff)


def planar(rom, address, count, bpp):
    return np.array([tile(rom, address + n * bpp * 8, bpp) for n in range(count)],
                    dtype=np.uint8).reshape(count, 8, 8)


def colors(rom, address, count):
    return np.array([(*rgb, 255) for rgb in palette(rom, address, count)], np.uint8)


def assemble(quadrants):
    return np.concatenate((np.concatenate((quadrants[:, 0], quadrants[:, 1]), axis=2),
                           np.concatenate((quadrants[:, 2], quadrants[:, 3]), axis=2)), axis=1)


def field_tiles(words, graphics, rgba):
    low = np.zeros((len(words), 4, 8, 8, 4), np.uint8)
    high = np.zeros_like(low)
    for index, form in enumerate(words):
        for corner, word in enumerate(form):
            indices = graphics[word & 0x3ff]
            if word & 0x4000:
                indices = indices[:, ::-1]
            if word & 0x8000:
                indices = indices[::-1]
            pixel = rgba[(word >> 10 & 7) * 16 + indices].copy()
            pixel[indices == 0] = 0
            (high if word & 0x2000 else low)[index, corner] = pixel
    combined = np.where(high[..., 3:] > 0, high, low)
    return (("both", assemble(combined)), ("low", assemble(low)), ("high", assemble(high)))


# FFIV's sixteen field tile sheets: where each one's characters start and end in the ROM.
FF4_SHEETS = (0x15DC00, 0x1EDFA8, 0x1E8020, 0x1DED40, 0x1E9568, 0x1EACC0, 0x1EB8C0, 0x1ECFE8,
              0x1F9500, 0x1F8000, 0x1F9500, 0x1F9500, 0x1EDFA8, 0x1FD208, 0x1FE888, 0x15DC00)
FF4_SHEET_ENDS = (0x160000, 0x1EFC28, 0x1E9568, 0x1E0000, 0x1EACC0, 0x1EB8C0,
                  0x1ECFE8, 0x1EDFA8, 0x1FB9C0, 0x1F9500, 0x1FB9C0, 0x1FB9C0, 0x1EFC28,
                  0x1FE888, 0x200000, 0x160000)


def ff4_sheet(rom, sheet):
    """(bits per pixel, characters in the ROM, the 128 tiles' four character words) of a field tile sheet."""
    bpp = 4 if sheet in (0, 15) else 3
    count = (lorom(FF4_SHEET_ENDS[sheet] - 1) + 1 - lorom(FF4_SHEETS[sheet])) // (bpp * 8)
    words = np.frombuffer(rom, "<u2", 512, lorom(0x149E00) + sheet * 1024).reshape(4, 128).T
    return bpp, count, words


def ff4_fields(rom):
    gfx = FF4_SHEETS
    props = lorom(0x159C84)
    groups = defaultdict(list)
    for mid in range(383):
        data = rom[props + mid * 13:props + (mid + 1) * 13]
        if data[2] < 16 and data[5] < 32:
            groups[data[2], data[5]].append(mid)
    for (sheet, pal), maps in sorted(groups.items()):
        bpp, count, words = ff4_sheet(rom, sheet)
        graphics = np.zeros((1024, 8, 8), np.uint8)
        graphics[:count] = planar(rom, lorom(gfx[sheet]), count, bpp)
        base = lorom(0x14DE00) + pal * 128
        rgba = np.zeros((8, 16, 4), np.uint8)
        rgba[:, :8] = colors(rom, base, 64).reshape(8, 8, 4)
        if bpp == 4:
            rgba[:, 8:] = colors(rom, base + 128, 64).reshape(8, 8, 4)
        yield (sheet, pal), maps, field_tiles(words, graphics, rgba.reshape(128, 4))


def ff5_fields(rom):
    groups = defaultdict(list)
    for mid in range(5, 512):
        start = 0xE9C00 + mid * 26
        data = rom[start:start + 26]
        sheet1 = data[9] & 63
        sheet2 = unpack_from("<H", data, 9)[0] >> 6 & 63
        sheet3 = unpack_from("<H", data, 10)[0] >> 4 & 63
        if data[8] < 28 and data[22] < 44 and max(sheet1, sheet2, sheet3) < 39:
            groups[data[8], sheet1, sheet2, sheet3, data[22]].append(mid)
    pointers = unpack_from("<40I", rom, 0x1C2D84)

    @lru_cache(maxsize=None)
    def sheet_graphics(sheet):
        start = 0x1C2E24 + pointers[sheet]
        count = min(256, (pointers[sheet + 1] - pointers[sheet]) // 32)
        return planar(rom, start, count, 4)

    @lru_cache(maxsize=None)
    def forms(sheet):
        start = 0xF0000 + unpack_from("<H", rom, 0xF0000 + sheet * 2)[0]
        data = ff5_lz(rom, start)
        if len(data) != 2048:
            raise ValueError(f"Unexpected FFV tileset length for tileset {sheet}: {len(data)}")
        return np.frombuffer(data, "<u2").reshape(4, 256).T

    for (tileset, a, b, c, pal), maps in sorted(groups.items()):
        graphics = np.zeros((1024, 8, 8), np.uint8)
        for page, sheet in enumerate((a, b, c)):
            data = sheet_graphics(sheet)
            graphics[page * 256:page * 256 + len(data)] = data
        rgba = colors(rom, 0x3BB00 + pal * 256, 128)
        yield (tileset, a, b, c, pal), maps, field_tiles(forms(tileset), graphics, rgba)


def expand_world(rom, pointer_base, data_base, index, width, game, mountain):
    offset = unpack_from("<H", rom, pointer_base + 2 * index)[0]
    if game == 5 and index >= 1024 and offset < 0x8000:
        offset += 0x10000
    cursor = data_base + offset
    cells = []
    threshold = 0x80 if game == 4 else 0xC0
    while len(cells) < width:
        value = rom[cursor]
        cursor += 1
        if value >= threshold:
            count = rom[cursor] + 1 if game == 4 else value - threshold + 1
            cells.extend([value & 0x7f if game == 4 else rom[cursor]] * count)
            cursor += 1
        elif mountain and game == 4 and value in (0, 0x10, 0x20, 0x30):
            peak = 0x70 + (value >> 4) * 3
            cells.extend((value, peak, peak + 1, peak + 2))
        elif mountain and game == 5 and value in (0x0c, 0x1c, 0x2c):
            cells.extend((value, value + 1, value + 2))
        else:
            cells.append(value)
    if len(cells) != width:
        raise ValueError(f"Invalid FF{game} world row {index}: {len(cells)} cells")
    return cells


def world_data(rom, game):
    if game == 4:
        for world, (pointers, data, width) in enumerate(zip((0x168000, 0x168200, 0x168400),
                                                            (0x168480, 0x16C480, 0x16E180),
                                                            (256, 256, 64))):
            layout = np.array([expand_world(rom, lorom(pointers), lorom(data), y, width, 4, world == 0)
                               for y in range(width)], np.uint8)
            raw = rom[lorom(0x1D8000) + world * 8192:lorom(0x1D8000) + (world + 1) * 8192]
            assignments = lorom(0x148600) + world * 256
            pal = lorom(0x148900) + world * 128
            forms = np.frombuffer(rom, np.uint8, 512, lorom(0x148000) + world * 512)
            yield layout, world_pixels(rom, raw, assignments, pal, 64, forms.reshape(4, 128).T)
    else:
        for world, graphics in enumerate((0, 1, 0, 2, 2)):
            layout = np.array([expand_world(rom, 0xFE000, 0x70000, world * 256 + y, 256, 5, True)
                               for y in range(256)], np.uint8)
            start = 0x1B8000 + graphics * 8192
            forms = np.frombuffer(rom, np.uint8, 768, 0xFF0C0 + graphics * 768)
            yield layout, world_pixels(rom, rom[start:start + 8192], 0xFF9C0 + graphics * 256,
                                       0xFFCC0 + graphics * 256, 128, forms.reshape(4, 192).T)


def world_pixels(rom, raw, assignments, pal, ncolors, forms):
    packed = np.frombuffer(raw, np.uint8).reshape(256, 8, 4)
    pixels = np.stack((packed & 15, packed >> 4), axis=-1).reshape(256, 8, 8)
    banks = np.frombuffer(rom, np.uint8, 256, assignments)
    rgba = colors(rom, pal, ncolors)[(pixels + banks[:, None, None]) & (ncolors - 1)]
    return assemble(rgba[forms])


class Remaster:
    def __init__(self, game, extracted):
        self.bundles = {p.name.split("_assets_all_")[0]: p for p in bundles(game).glob("map_*_assets_all_*.bundle")}
        self.maps = defaultdict(list)
        self.usage = defaultdict(Counter)
        self.renderer_slots = defaultdict(set)
        self.field_maps = defaultdict(lambda: defaultdict(Counter))
        self.reviewed_fields = {}
        self.atlas_groups = defaultdict(Counter)
        self.worlds = {}
        self.world_scenes = []
        self.tule = None
        self.atlases = {}
        master = next(bundles(game).glob("master_assets_all_*.bundle"))
        table = next(raw for path, raw in pr_bundle.text_assets(master) if path.lower().endswith("/map.csv"))
        self.map_ids = {row["map_name"]: int(row["id"]) for row in csv.DictReader(table.decode("utf-8-sig").splitlines())}
        records = [(group, name, json.loads(raw)) for group, name, raw in self.tilemaps(extracted)]
        self.field_layouts = []
        groups = defaultdict(dict)
        for group, name, data in records:
            if name.startswith("Map_100") or name not in self.map_ids:
                continue
            mid = self.map_ids[name]
            self.field_layouts.append((mid, name, data))
            groups[group][mid] = {entry["name"] for entry in data["tilesets"]
                                  if entry["tilewidth"] == 16 and entry["name"] not in WORLD_ATLASES[game]}
        self.field_bindings, self.field_atlases, self.aliases = bind_field_atlases(groups, self.read_bundle)
        for group, map_name, data in records:
            mid = self.map_ids.get(map_name)
            world = map_name.startswith("Map_100")
            counts = defaultdict(Counter)
            if not world:
                for atlas, slot in water_renderer_slots(data, native_cells):
                    if (key := self.field_bindings.get((mid, atlas))) is not None:
                        self.renderer_slots[key].add(slot)
            for layer in tracked_layers(data["layers"]):
                for x, y, atlas_name, slot, flip in native_cells({**data, "layers": [layer]}):
                    name = atlas_name if world else self.field_bindings.get((mid, atlas_name))
                    if name is None:
                        continue
                    counts[name][slot] += 1
            for name, slots in counts.items():
                self.usage[name].update(slots)
                self.atlas_groups[name][group] += 1
                self.maps[name].append(map_name)
                if name not in WORLD_ATLASES[game]:
                    self.field_maps[map_name][name].update(slots)
            if map_name.startswith("Map_100"):
                self.worlds[map_name] = data
            elif map_name.startswith("Map_000") and mid is not None:
                self.world_scenes.append((mid, group, map_name, data))
            if game == 5 and map_name == "Map_20010":
                self.tule = data
            if (game, map_name) in ((4, "Map_30131_6"), (5, "Map_30151_3")):
                self.reviewed_fields[map_name] = data

    def tilemaps(self, extracted):
        if extracted is not None:
            for path in sorted(extracted.glob("map_*/**/tilemap.json")):
                yield path.relative_to(extracted).parts[0], path.parent.name, path.read_bytes()
            return
        for group, bundle in sorted(self.bundles.items()):
            for path, raw in pr_bundle.text_assets(bundle):
                if path.endswith("/tilemap.json"):
                    yield group, path.split("/")[-2], raw

    @lru_cache(maxsize=12)
    def read_bundle(self, group):
        path = self.bundles.get(group)
        return pr_images.textures(path) if path else {}

    def atlas(self, name):
        if name in self.field_atlases:
            return self.field_atlases[name]
        if "#" in name:
            base, map_id = name.rsplit("#", 1)
            key = self.field_bindings.get((int(map_id), base))
            return self.field_atlases[key] if key is not None else self.atlas(base)
        if name not in self.atlases:
            for group, _ in self.atlas_groups[name].most_common():
                texture = self.read_bundle(group).get(name)
                if texture:
                    self.atlases[name] = texture
                    break
        return self.atlases.get(name)


def features(pixels):
    pixels = pixels.astype(np.float32) / 255
    pixels[..., :3] *= pixels[..., 3:]
    pixels[..., 3] *= .85
    return pixels.reshape(len(pixels), 4, 4, 4, 4, 4).mean(axis=(2, 4)).reshape(len(pixels), 64)


def edge_profiles(pixels):
    gray = pixels[..., :3].astype(np.float32).mean(axis=3) / 255
    gray *= pixels[..., 3] / 255
    across = np.diff(gray.mean(axis=1), axis=1)
    down = np.diff(gray.mean(axis=2), axis=1)
    return np.stack((across, down), axis=1)


class FieldCatalog:
    def __init__(self, fields):
        self.pixels = []
        self.origins = []
        self.groups = {}
        self.map_groups = {}
        self.combined = {}
        self.field_layers = {}
        for group, maps, layers in fields:
            self.groups[group] = maps
            self.map_groups.update((mid, group) for mid in maps)
            self.combined[group] = layers[0][1]
            self.field_layers[group] = dict(layers)
            unique = set()
            for layer, tiles in layers:
                for index, image in enumerate(tiles):
                    key = image.tobytes()
                    if key in unique or (image[..., 3] != 0).sum() < 8:
                        continue
                    unique.add(key)
                    for flip in (0, FLIP_H, FLIP_V, FLIP_H | FLIP_V):
                        self.pixels.append(unflip(image, flip))
                        self.origins.append((group, index, layer, flip))
        self.pixels = np.asarray(self.pixels)
        self.features = features(self.pixels)
        self.edges = edge_profiles(self.pixels)
        self.edge_energy = np.abs(self.edges).mean(axis=2)

    @lru_cache(maxsize=None)
    def index(self, sheets):
        ids = np.array([i for i, (group, *_) in enumerate(self.origins) if not sheets or group[0] in sheets])
        return ids, cKDTree(self.features[ids])

    @lru_cache(maxsize=None)
    def group_index(self, group):
        ids = np.array([i for i, (key, *_) in enumerate(self.origins) if key == group])
        return ids, cKDTree(self.features[ids])

    def match(self, native, sheets, source_map=None):
        source_group = self.map_groups.get(source_map)
        ids, tree = self.group_index(source_group) if source_group is not None else self.index(sheets)
        if not len(ids):
            yield from (None for _ in native)
            return
        signatures = features(native)
        _, nearest = tree.query(signatures, k=min(20, len(ids)), eps=.32, workers=2)
        nearest = nearest.reshape(len(native), -1)
        edges = edge_profiles(native)
        matches = []
        votes = Counter()
        for image, edge, guesses in zip(native, edges, ids[nearest]):
            options = self.options(image, edge, guesses)
            matches.append(options)
            if options:
                for group, score in {self.origins[i][0]: score for score, i in reversed(sorted(options))}.items():
                    if score < .16:
                        votes[group] += (.17 - score) ** 2
        peak = max(votes.values(), default=1)
        preferred = {source_group} if source_group is not None else {
            key for key, score in votes.most_common(3) if score >= peak * .29
        }
        for key in sorted(preferred - {source_group}):
            ids, tree = self.group_index(key)
            _, nearest = tree.query(signatures, k=min(6, len(ids)), eps=.25, workers=2)
            for image, edge, options, guesses in zip(native, edges, matches, ids[nearest.reshape(len(native), -1)]):
                options.extend(self.options(image, edge, guesses))
        for options in matches:
            if not options:
                yield None
                continue
            score, candidate = min(options, key=lambda pair: pair[0] -
                                   .065 * votes[self.origins[pair[1]][0]] / peak)
            group, tile_id, layer, flip = self.origins[candidate]
            limit = .185 if source_group is not None else .175
            if score > (limit if group in preferred else .102):
                yield None
                continue
            yield self.pixels[candidate], {"tileset": group, "tile": tile_id, "layer": layer,
                                           "flip": flip, "example_snes_map": source_map if source_map in self.map_groups
                                           else self.groups[group][0],
                                           "score": round(score, 4)}

    def options(self, image, edge, guesses):
        # Row and column profiles distinguish horizontal walls from floor textures
        # with similar colors. Enforce structure even when the preferred palette agrees.
        energy = np.abs(edge).mean(axis=1)
        difference = np.abs(self.edges[guesses] - edge).mean(axis=(1, 2))
        flat = np.any((energy > .04) & (self.edge_energy[guesses] < energy * .40), axis=1)
        keep = ~flat & (difference < .105)
        alternatives = []
        for candidate, error in zip(guesses[keep], difference[keep]):
            score = similarity(image, self.pixels[candidate])
            if score is not None:
                alternatives.append((float(score + .65 * error), candidate))
        return alternatives


def world_votes(remaster, name, layout, dx, dy):
    data = remaster.worlds[name]
    world_atlas = data["tilesets"][0]["name"]
    layout_h, layout_w = layout.shape
    texture = remaster.atlas(world_atlas)
    votes = defaultdict(Counter)
    bottom = Counter()
    for layer in tracked_layers(data["layers"]):
        for x, y, atlas, slot, flip in native_cells({**data, "layers": [layer]}):
            if atlas == world_atlas:
                votes[slot][int(layout[(y + dy) % layout_h, (x + dx) % layout_w]), flip] += 1
                if layer["name"] == "BottomLayer":
                    bottom[slot] += 1
    return world_atlas, texture, votes, bottom


def ff5_world_cells(data, atlas, texture, used, layout, pixels, patch, events, stable_tiles):
    tileset = data["tilesets"][0]
    animations = {item["id"] for item in tileset.get("tiles", []) if item.get("animation")}
    frames = {frame["tileid"] for item in tileset.get("tiles", []) for frame in item.get("animation", [])}
    spare = [slot for slot in range(tileset["tilecount"]) if slot not in used and slot not in frames]
    clear = next((slot for slot in spare if not native_tile(texture, slot)[..., 3].any()), None)
    if clear is None:
        raise ValueError(f"Missing empty world tile in {atlas}")
    terrain = set(map(int, layout.flat))
    terrain.update(tile_id for variants in events.values() for tile_id in variants)
    slots = dict(zip(sorted(terrain), (slot for slot in spare if slot != clear), strict=False))
    if len(slots) != len(terrain):
        raise ValueError(f"Not enough unused world atlas slots in {atlas}")
    for index, slot in slots.items():
        patch[slot] = pixels[index]

    layers = {}
    for layer in tracked_layers(data["layers"]):
        if layer["name"] in ("BottomLayer", "GroundLayer"):
            layers[layer["name"]] = {y * 256 + x: (slot, flip) for x, y, name, slot, flip in
                                     native_cells({**data, "layers": [layer]}) if name == atlas}
    ground = layers.get("GroundLayer", {})
    bottom = []
    for cell, (slot, flip) in sorted(layers["BottomLayer"].items()):
        if slot in animations or flip:
            continue
        source = int(layout.flat[cell])
        variants = events.get(cell, set()) - {source}
        if variants:
            preferred = stable_tiles.get(slot)
            if preferred != source and preferred not in variants:
                continue
            source = preferred
        bottom.append((cell, slot + 1, slots[source] + 1))
    covered = {cell for cell, _, _ in bottom}
    ground_slots = {slot for slot, _ in ground.values()}
    drawn = {slot for slot in ground_slots if slot != clear and native_tile(texture, slot)[..., 3].any()}
    # The native animated overlay stays live even though the terrain beneath it
    # now uses the original art. Torna Canal has transparent and drawn phases.
    upper = [(cell, slot + 1, clear + 1) for cell, (slot, flip) in sorted(ground.items())
             if cell in covered and slot in drawn and slot not in animations and not flip]
    return (bottom, upper), layers["BottomLayer"]


def ff5_world_event_tiles(rom, world):
    """Collect alternate terrain at every cell modified by a SNES event."""
    start, end = unpack_from("<HH", rom, 0x6ABD + world * 2)
    result = defaultdict(set)
    for offset in range(start, end, 6):
        y, x, width, _, address = unpack_from("<BBBBH", rom, offset)
        for dx, tile_id in enumerate(rom[address:address + width]):
            result[y * 256 + (x + dx) % 256].add(tile_id)
    return result


def ff5_event_frames(data, cells, layout, pixels, events, patch):
    animations = {tile["id"]: tile["animation"] for tile in data["tilesets"][0].get("tiles", [])
                  if tile.get("animation")}
    candidates = defaultdict(set)
    unresolved = set()
    for cell, (slot, flip) in cells.items():
        frames = animations.get(slot, ())
        if not frames:
            continue
        before = int(layout.flat[cell])
        after = events.get(cell, set()) - {before}
        # A two-state PR tile can retain its script-controlled transition when
        # the original map provides one unambiguous alternate at that cell.
        if not flip and len(after) == 1 and len(frames) == 2 and all(f["duration"] == 1 for f in frames):
            candidates[frames[0]["tileid"]].add(before)
            candidates[frames[1]["tileid"]].update(after)
        else:
            unresolved.update(f["tileid"] for f in frames)
    matches = {slot: next(iter(ids)) for slot, ids in candidates.items() if len(ids) == 1 and slot not in unresolved}
    for slot, source in matches.items():
        patch[slot] = pixels[source]
    return matches


def patch_worlds(game, remaster, worlds, patches, sources, world_cells=None, rom=None):
    # FFIV's maps keep the original geography at different wraparound origins.
    # FFV shares atlas names across worlds, including the underwater and intro maps.
    pairs = {
        4: ((1, "Map_10010", 0, -5, 13), (2, "Map_10020", 1, -10, -6), (3, "Map_10030", 2, 6, -12)),
        5: ((1, "Map_10010", 0, 0, 0), (2, "Map_10010_1", 0, 0, 0), (12, "Map_10020", 1, 0, 0),
            (18, "Map_10030", 3, 0, 0), (19, "Map_10040", 2, 0, 0), (29, "Map_10050", 4, 0, 0)),
    }
    report = {}
    for map_id, name, world, dx, dy in pairs[game]:
        layout, pixels = worlds[world]
        atlas, texture, slots, bottom = world_votes(remaster, name, layout, dx, dy)
        key = atlas if game == 4 else f"{atlas}#{map_id}"
        remaining = {}
        for slot, votes in slots.items():
            original = native_tile(texture, slot)
            mask = original[..., 3] > 0
            transparent = mask.sum() < 8
            if slot not in bottom and transparent:
                continue
            best = None
            for (index, flip), count in votes.most_common(8):
                if index >= len(pixels):
                    continue
                image = unflip(pixels[index], flip).copy()
                majority = count / votes.total()
                # A verified bottom-layer coast or lava tile includes the region the
                # remaster leaves transparent for its animated water backdrop.
                opaque_bottom = bottom[slot] == votes.total() and majority >= .55 and count >= 4
                if not transparent:
                    image[..., 3] = original[..., 3]
                score = similarity(original, image)
                if majority >= .55 and count >= 4 and (slot in bottom or score is not None):
                    rank = -.30 * majority
                elif majority >= .06 and score is not None and score < .21:
                    rank = score - .14 * majority
                else:
                    continue
                if opaque_bottom:
                    image[..., 3] = 255
                if best is None or rank < best[0]:
                    best = (rank, image, {"tile": index, "flip": flip, "matching_cells": count,
                                          "fraction": round(majority, 4)})
            if best is None:
                remaining[slot] = votes.total()
            else:
                _, patches[key][slot], sources[key][slot] = best
        if not patches[key]:
            raise ValueError(f"World map {name} has no verified tile replacements")
        report[map_id] = {"name": name, "atlas": atlas, "snes_world": world, "offset": [dx, dy],
                          "mapped": sources[key], "unmapped": remaining,
                          "mapped_placements": sum(slots[slot].total() for slot in sources[key]),
                          "placements": sum(slots[slot].total() for slot in sources[key]) + sum(remaining.values())}
        if game == 5 and world >= 3:
            # Both seafloors share their art and tile IDs. Use the current PR
            # tiles, so the opened passages keep their in-game shape.
            if world == 4:
                canonical = f"{atlas}#18"
                for slot, image in patches[canonical].items():
                    if slot in slots:
                        patches[key][slot] = image
            report[map_id]["placement_mode"] = "native_seafloor_atlas"
        elif game == 5 and world_cells is not None:
            # Keep native art in cells whose runtime tile ID no longer matches the
            # recorded layout. Only reserved slots hold the position-based artwork.
            patches[key].clear()
            events = ff5_world_event_tiles(rom, world)
            stable = {}
            for slot, votes in slots.items():
                (source, flip), count = votes.most_common(1)[0]
                if not flip and count >= 4 and count / votes.total() >= .85:
                    stable[slot] = source
            redirects, bottom_cells = ff5_world_cells(
                remaster.worlds[name], atlas, texture, remaster.usage[atlas], layout, pixels, patches[key], events, stable)
            world_cells[key] = redirects
            report[map_id]["cell_redirects"] = {"bottom": len(redirects[0]), "ground": len(redirects[1])}
            report[map_id]["event_cells"] = len(events)
            report[map_id]["event_frames"] = ff5_event_frames(
                remaster.worlds[name], bottom_cells, layout, pixels, events, patches[key])
    if game == 5:
        # The field renderer can use the regular first-world texture for the intro variant.
        patches["wmap_chip_001#2"] = patches["wmap_chip_001#1"]
        if world_cells is not None:
            world_cells["wmap_chip_001#2"] = world_cells["wmap_chip_001#1"]
        report[2]["alternate_texture"] = "wmap_chip_001"
    return report


def ff5_world_scenes(remaster, worlds, patches, redirects):
    """Carry the verified overworld art into matching cinematic layouts."""
    def layers(data):
        return {layer['name']: np.asarray(layer['data'], dtype=np.uint32)
                for layer in tracked_layers(data['layers']) if layer['name'] in ('BottomLayer', 'GroundLayer')
                and len(layer.get('data', ())) == 256 * 256}

    references = []
    for mid, world in worlds.items():
        base = world['atlas']
        key = f'{base}#{mid}'
        if key in redirects:
            references.append((base, key, layers(remaster.worlds[world['name']])))

    report = {}
    for mid, group, name, data in remaster.world_scenes:
        bases = {entry['name'] for entry in data['tilesets']}
        if len(bases) != 1 or (data['width'], data['height']) != (256, 256):
            continue
        base, = bases
        scene = layers(data)
        bottom = scene.get('BottomLayer')
        if bottom is None:
            continue
        actual = remaster.read_bundle(group).get(base)
        canonical = remaster.atlas(base)
        if actual is None or canonical is None or actual[:2] != canonical[:2]:
            continue
        scores = sorted(((float(np.mean(bottom == original['BottomLayer'])), key, original)
                         for other, key, original in references if other == base), reverse=True, key=lambda row: row[:2])
        if not scores:
            continue
        score, reference, original = scores[0]
        if score < .98 or (len(scores) > 1 and score - scores[1][0] < .02):
            continue
        # A slot reserved on the playable world can still be used by a scene's
        # unique cells or animation. Preserve those pixels and all native frames.
        used = {slot for _, _, _, slot, _ in native_cells(data)}
        used.update(frame['tileid'] for tileset in data['tilesets'] for tile in tileset.get('tiles', ())
                    for frame in tile.get('animation', ()))
        compatible = set()
        for slot in used:
            a, b = native_tile(actual, slot), native_tile(canonical, slot)
            painted = a[..., 3] > 32
            if np.array_equal(painted, b[..., 3] > 32) and (
                    not painted.any() or np.abs(a[..., :3][painted].astype(np.int16) - b[..., :3][painted]).mean() <= 18):
                compatible.add(slot)
        edits = []
        safe_targets = patches[reference].keys() - used
        blank_targets = set()
        for channel in redirects[reference]:
            for target in {new - 1 for _, _, new in channel} - safe_targets - used:
                if not native_tile(actual, target)[..., 3].any():
                    blank_targets.add(target)
        for layer, cells in zip(('BottomLayer', 'GroundLayer'), redirects[reference], strict=True):
            stock, current = original.get(layer), scene.get(layer)
            edits.append([row for row in cells if current[row[0]] == stock[row[0]]
                          and row[1] - 1 in compatible and (row[2] - 1 in safe_targets or row[2] - 1 in blank_targets)]
                         if stock is not None and current is not None else [])
        if edits[0]:
            key = f'{base}#{mid}'
            targets = {target - 1 for channel in edits for _, _, target in channel}
            patches[key] = {slot: patches[reference][slot] for slot in targets & safe_targets}
            redirects[key] = tuple(edits)
            report[mid] = {'name': name, 'reference': reference, 'matching_bottom': round(score, 5),
                           'redirects': [len(channel) for channel in edits]}
    return report


def ff4_field_layout(rom, index):
    table = lorom(0x178000)
    address = table + unpack_from("<H", rom, table + 2 * index)[0]
    cells = []
    while len(cells) < 32 * 32:
        tile_id = rom[address]
        address += 1
        if tile_id & 0x80:
            cells.extend([tile_id & 0x7f] * (rom[address] + 1))
            address += 1
        else:
            cells.append(tile_id)
    return np.array(cells[:32 * 32], dtype=np.uint8).reshape(32, 32)


def ff4_aligned_cave(rom, catalog, data, source_map, dx, dy, protected):
    # PR draws the floor and cliff edge together. On SNES, the cliff is BG1
    # and the exposed cave floor underneath it is BG2.
    props = lorom(0x159C84) + source_map * 13
    foreground = ff4_field_layout(rom, rom[props + 1])
    background = ff4_field_layout(rom, rom[props + 8])
    images = catalog.combined[catalog.map_groups[source_map]]
    layer = next(layer for layer in tracked_layers(data["layers"]) if layer["name"] == "BottomLayer")
    candidates = defaultdict(Counter)
    origins_by_art = {}
    for x, y, name, slot, flip in native_cells({**data, "layers": [layer]}):
        if name == "cave_dark_elf" and slot not in protected:
            x, y = (x + dx) % 32, (y + dy) % 32
            front, back = int(foreground[y, x]), int(background[y, x])
            top = images[front]
            art = unflip(np.where(top[..., 3:] > 0, top, images[back]), flip)
            key = art.tobytes()
            origins_by_art.setdefault(key, (front, back, art))
            candidates[slot][key] += 1
    patch, origins = {}, {}
    for slot, evidence in candidates.items():
        key, count = evidence.most_common(1)[0]
        if count < .90 * evidence.total():
            continue
        front, back, patch[slot] = origins_by_art[key]
        origins[slot] = {"front": front, "back": back, "matching_cells": count}
    return patch, origins


def ff5_field_layout(rom, map_id, layer=0):
    props = 0xE9C00 + map_id * 26 + 12 + layer
    layout_id = (unpack_from("<H", rom, props)[0] >> (layer * 2) & 0x3ff) - 1
    if not 0 <= layout_id < 323:
        return None
    pointers = unpack_from(f"<{layout_id + 1}H", rom, 0xB0000)
    bank = sum(nxt < prev for prev, nxt in zip(pointers, pointers[1:]))
    start = 0xB0000 + bank * 0x10000 + pointers[-1]
    if unpack_from("<H", rom, start)[0] != 64 * 64:
        return None
    return np.frombuffer(ff5_lz(rom, start), np.uint8).reshape(64, 64)


def ff5_engine_room(rom, catalog, data, texture, protected, source_map, dx, dy):
    """Register the Engine Room using its entrance, walls, and pipe junctions."""
    layout = ff5_field_layout(rom, source_map)
    group = catalog.map_groups[source_map]
    # The SNES keeps its plates and overhead pipes in one BG with tile priority.
    # In the matching PR layout the floor and foreground pipes are separate layers.
    art = catalog.field_layers[group]
    blocks = {layer["name"]: {(x, y): (slot, flip)
                             for x, y, _, slot, flip in native_cells({**data, "layers": [layer]})}
              for layer in tracked_layers(data["layers"]) if layer["name"] in {"BottomLayer", "UpperLayer"}}
    animated = {frame["tileid"] for ts in data["tilesets"] for tile in ts.get("tiles", ())
                for frame in tile.get("animation", ())}
    skip = protected | animated | {1}  # PR's filler outside the room
    candidates = defaultdict(list)
    for layer, other, priority in (("BottomLayer", "UpperLayer", "low"), ("UpperLayer", "BottomLayer", "high")):
        for (x, y), (slot, flip) in blocks[layer].items():
            if slot in skip:
                continue
            source = int(layout[y + dy, x + dx])
            draw = priority if (x, y) in blocks[other] and art["high"][source][..., 3].any() else "both"
            candidate = unflip(art[draw][source], flip)
            native_alpha = native_tile(texture, slot)[..., 3] > 32
            shared = (native_alpha & (candidate[..., 3] > 32)).sum()
            candidates[slot].append((source, draw, flip, candidate, shared >= max(8, .65 * native_alpha.sum()),
                                     layer, x, y))
    used = {slot for _, _, _, slot, _ in native_cells(data)} | animated
    free = (slot for slot in range(texture[0] * texture[1] // 256 - 1, -1, -1) if slot not in used)
    patch, origins, redirects = {}, {}, []
    for slot, choices in candidates.items():
        if not all(choice[4] for choice in choices):
            continue
        source, draw, flip, image, _, _, _, _ = choices[0]
        if all(np.array_equal(choice[3], image) for choice in choices[1:]):
            patch[slot] = image
            origins[slot] = {"tile": source, "layer": draw, "flip": flip, "matching_cells": len(choices)}
        elif all(choice[5] == "BottomLayer" for choice in choices):
            # Shared PR floor slots sometimes have different SNES plates at their uses.
            # Each occupied cell keeps its own aligned source and the native flip.
            remapped = {}
            for source, draw, flip, image, _, _, x, y in choices:
                key = image.tobytes()
                if key not in remapped:
                    replacement = next(free)
                    remapped[key] = replacement
                    patch[replacement] = image
                    origins[replacement] = {"tile": source, "layer": draw, "flip": flip, "matching_cells": 0}
                replacement = remapped[key]
                origins[replacement]["matching_cells"] += 1
                redirects.append((y * data["width"] + x, slot + 1, replacement + 1))
    return patch, origins, redirects


def aligned_fields(game, remaster, catalog, rom):
    """Match each field using its own PR layout and the original game's map data."""
    @lru_cache(maxsize=None)
    def read_original(mid):
        if game == 4:
            props = lorom(0x159C84) + mid * 13
            front, back = (ff4_field_layout(rom, rom[props + index]) for index in (1, 8))
        else:
            front, back = (ff5_field_layout(rom, mid, layer) for layer in range(2))
        if front is None:
            return None
        pairs = np.stack((front, back if back is not None else np.zeros_like(front)), axis=-1)
        pair_ids, layout = np.unique(pairs.reshape(-1, 2), axis=0, return_inverse=True)
        if len(pair_ids) < 8:
            return None
        tiles = catalog.combined[catalog.map_groups[mid]]
        top = tiles[pair_ids[:, 0]]
        art = top if back is None else np.where(top[..., 3:] > 0, top, tiles[pair_ids[:, 1]])
        return OriginalField(mid, layout.reshape(front.shape), art, pair_ids)

    @lru_cache(maxsize=None)
    def index(original):
        return cKDTree(original.features)

    def shortlist(features):
        probes = np.asarray(list(features.values()))
        probes = probes[::max(1, len(probes) // 48)]
        sources = (read_original(mid) for mid in catalog.map_groups)
        scores = []
        for original in sources:
            if original is None:
                continue
            distances = index(original).query(probes, eps=.25)[0]
            scores.append((float(np.median(distances)), original.map_id, original))
        return [original for _, _, original in sorted(scores, key=lambda row: row[:2])[:28]]

    def register_regions(samples, features, sources):
        """An expanded PR map may preserve a room even when its full outline changed."""
        regions = defaultdict(list)
        for x, y, key in samples:
            regions[x // 20, y // 20].append((x, y, key))
        records = []
        for (col, row), sample in sorted(regions.items()):
            signatures = {key: features[key] for _, _, key in sample}
            if len(sample) < 36 or len(signatures) < 16:
                continue
            result = register_field(sample, signatures, sources)
            if result and result[3] <= .025:
                records.append((result[3], col, row, result, sample))
        if records:
            _, col, row, result, samples = min(records, key=lambda record: record[:3])
            return result, samples, [20 * col, 20 * row, 20, 20]
        return None, (), None

    for mid, name, data in remaster.field_layouts:
        layers = defaultdict(dict)
        for x, y, base, slot, flip, layer in native_cells(data, with_layer=True):
            if layer in ("BottomLayer", "GroundLayer"):
                layers[base][x, y, layer] = slot, flip
        for base, positions in layers.items():
            binding = remaster.field_bindings.get((mid, base))
            if binding is None:
                continue
            if game == 4:
                sheets = FF4_FIELD_SHEETS.get(base, ())
                candidates = [source for source, group in catalog.map_groups.items() if group[0] in sheets]
                size = 32
            else:
                suffix = base.removeprefix("map_chip_")
                candidates = [int(suffix)] if suffix.isdigit() and int(suffix) in catalog.map_groups else []
                size = 64
            discover = game == 5 and base == 'tileset'
            if not candidates and not discover:
                continue
            texture = remaster.field_atlases[binding]
            protected = remaster.renderer_slots[binding]
            x0, y0 = (max(0, (data[axis] - size) // 2) for axis in ("width", "height"))
            stock, observations = {}, []
            for (x, y, layer), key in positions.items():
                slot, flip = key
                if layer == "BottomLayer" and (x, y, "GroundLayer") in positions:
                    continue
                if slot in protected or (game != 4 and not (x0 <= x < x0 + size and y0 <= y < y0 + size)):
                    continue
                pixels = native_tile(texture, slot)
                if (pixels[..., 3] > 32).sum() < 205:
                    continue
                stock[key] = displayed_tile(pixels, flip)
                observations.append((x, y, key))
            if len(stock) < 12:
                continue
            features = dict(zip(stock, tile_signatures(np.array(list(stock.values()))), strict=True))
            sources = (shortlist(features) if discover else
                       [original for source in candidates if (original := read_original(source)) is not None])
            center = [(x, y, key) for x, y, key in observations if x0 <= x < x0 + size and y0 <= y < y0 + size]
            result = register_field(center, {key: features[key] for _, _, key in center}, sources)
            region = None
            if result is None and game == 4:
                result, center, region = register_regions(observations, features, sources)
            if result is None:
                continue
            original, dx, dy, cost = result
            if discover and cost > .025:
                continue
            matches = {}
            for slot, art, ids, flip, count, score in registered_tiles(
                    center, features, original, dx, dy, lambda slot: native_tile(texture, slot), unflip):
                if region and count < 2:
                    continue
                matches[slot] = art, {"example_snes_map": original.map_id, "tile": int(ids[0]),
                                      "background_tile": int(ids[1]), "flip": flip,
                                      "matching_cells": count, "score": round(score, 5)}
            if matches and (region is None or len(matches) >= 12) and (not discover or len(matches) >= max(12, .22 * len(stock))):
                yield mid, base, name, original.map_id, (dx, dy), cost, region, matches


def tule_forest(rom, map_data, catalog):
    # The same forest is laid out at the same coordinates in the SNES map and
    # the PR. The PR randomizes a family of tree variations across those cells.
    map_id = 0x20
    layout = ff5_field_layout(rom, map_id)
    if layout is None or (map_data["width"], map_data["height"]) != (64, 64):
        return {}
    lower = next(layer for layer in tracked_layers(map_data["layers"]) if layer["name"] == "BottomLayer")
    votes = defaultdict(Counter)
    for x, y, name, slot, flip in native_cells({**map_data, "layers": [lower]}):
        if name == "map_chip_032" and 0 <= x < 64 and 0 <= y < 64:
            votes[slot][int(layout[y, x]), flip] += 1
    group = catalog.map_groups[map_id]
    evidence = {}
    for slot, choices in votes.items():
        forest = Counter({key: count for key, count in choices.items() if key[0] in (121, 149)})
        if forest.total() >= max(3, .94 * choices.total()):
            (tile_id, flip), count = forest.most_common(1)[0]
            evidence[slot] = (group, tile_id, flip, count)
    matched = {}
    ids, _ = catalog.group_index(group)
    targets = {(tile_id, flip): catalog.pixels[i] for i in ids
               for _, tile_id, layer, flip in (catalog.origins[i],) if layer == "both"}
    for slot, (group, tile_id, flip, count) in evidence.items():
        pixels = targets.get((tile_id, flip))
        if pixels is not None:
            matched[slot] = (pixels, {"example_snes_map": map_id, "tileset": group, "tile": tile_id,
                                      "layer": "both", "flip": flip, "matching_cells": count})
    return matched


def field_patch_key(remaster, patches, map_name, name):
    base = name.split("#", 1)[0]
    local = f"{base}#{remaster.map_ids[map_name]}"
    return local if local in patches else base


def field_review_queue(remaster, audit, patches, seam_report):
    seam_counts = {row["map"]: row["introduced_before"] for row in seam_report}
    rows = []
    for map_name, atlases in remaster.field_maps.items():
        placements, native = 0, 0
        for name, counts in atlases.items():
            terrain = audit[name]
            changes = patches.get(field_patch_key(remaster, patches, map_name, name), {})
            eligible = counts.keys() - set(terrain["protected_renderer_slots"])
            placements += sum(counts[slot] for slot in eligible)
            native += sum(counts[slot] for slot in eligible - changes.keys())
        if native:
            rows.append({"pr_map": map_name, "unmatched_placements": native,
                         "seam_rejections": seam_counts.get(map_name, 0), "terrain_placements": placements})
    return sorted(rows, key=lambda row: (-row["seam_rejections"], -row["unmatched_placements"], row["pr_map"]))


def build(game, out, source=None, extracted=None):
    remaster = Remaster(game, extracted)
    if not remaster.usage:
        raise ValueError(f"Could not read FF{game} Pixel Remaster tilemaps")
    rom = rom_bytes(game, source)
    patches = defaultdict(dict)
    sources = defaultdict(dict)
    world_cells = {}
    world_report = patch_worlds(game, remaster, tuple(world_data(rom, game)), patches, sources, world_cells, rom)
    world_scenes = ff5_world_scenes(remaster, world_report, patches, world_cells) if game == 5 else {}
    catalog = FieldCatalog(ff4_fields(rom) if game == 4 else ff5_fields(rom))
    forest = tule_forest(rom, remaster.tule, catalog) if remaster.tule is not None else {}
    report = {}
    for name, counts in sorted(remaster.usage.items()):
        if name not in remaster.field_atlases:
            continue
        base = name.split("#", 1)[0]
        texture = remaster.atlas(name)
        protected = remaster.renderer_slots[name]
        rejected = set()
        if texture:
            slots = [(slot, native_tile(texture, slot)) for slot in counts]
            slots = [(slot, image) for slot, image in slots if image.shape == (16, 16, 4) and
                     (image[..., 3] > 32).sum() >= 8]
            counts = Counter({slot: counts[slot] for slot, _ in slots})
            if slots and (game == 4 or base.startswith("map_chip_")):
                sheets = FF4_FIELD_SHEETS.get(base, ()) if game == 4 else ()
                # FFV's map_chip_### keeps the source SNES map ID. Its tileset,
                # graphics pages and palette come from that map's original properties.
                native_map = int(base.removeprefix("map_chip_")) if game == 5 else None
                if game == 5 and native_map not in catalog.map_groups:
                    native_map = None
                eligible = [(slot, image) for slot, image in slots if slot not in protected]
                if eligible:
                    images = np.array([image for _, image in eligible])
                    for (slot, _), match in zip(eligible, catalog.match(images, sheets, native_map)):
                        if match is not None:
                            patches[name][slot], sources[name][slot] = match
                if name == remaster.field_bindings.get((remaster.map_ids.get("Map_20010"), "map_chip_032")):
                    for slot, (image, source_match) in forest.items():
                        patches[name][slot], sources[name][slot] = image, source_match
                if base == "map_chip_011":
                    # Remaster-only outside-room filler in Greenhorn's Club.
                    patches[name].pop(1, None)
                    sources[name].pop(1, None)
        remaining = [slot for slot in counts if slot not in patches[name]]
        report[name] = {"dimensions": list(texture[:2]) if texture else None,
                        "maps": sorted(set(remaster.maps[name])),
                        "slots": len(counts), "placements": counts.total(),
                        "protected_renderer_slots": sorted(protected),
                        "rejected_seams": sorted(rejected),
                        "mapped_placements": counts.total() - sum(counts[slot] for slot in remaining),
                        "mapped": sources[name], "unmapped": sorted(remaining)}
    audit = {"game": game, "atlases": report, "world_maps": world_report, "world_scenes": world_scenes}
    for alias, key in remaster.aliases.items():
        if key in patches:
            patches[alias] = dict(patches[key])
            sources[alias] = dict(sources[key])
    alignments = audit["registered_fields"] = {}
    verified_slots = set()
    for mid, base, name, source, offset, cost, region, matches in aligned_fields(game, remaster, catalog, rom):
        if name in remaster.reviewed_fields:
            continue
        key = f"{base}#{mid}"
        bound = remaster.field_bindings[mid, base]
        patches[key] = dict(patches.get(key, patches.get(bound, {})))
        sources[key] = dict(sources.get(key, sources.get(bound, {})))
        for slot, (tile, evidence) in matches.items():
            patches[key][slot], sources[key][slot] = tile, evidence
            # A room fragment verifies the source art there, while the same slot
            # can appear elsewhere in the expanded map on a different surface.
            if region is None:
                verified_slots.add((key, slot))
        alignments[key] = {"map": name, "snes_map": source, "offset": offset, "cost": round(cost, 5), "region": region,
                           "tiles": {slot: evidence for slot, (_, evidence) in matches.items()}}
    print(f"FF{game}: registered {len(alignments)} field atlas layouts against the ROM", flush=True)
    if "Map_30131_6" in remaster.reviewed_fields:
        name, atlas, source_map, dx, dy = "Map_30131_6", "cave_dark_elf", 144, -5, 1
        patches[f"{atlas}#197"], exact = ff4_aligned_cave(
            rom, catalog, remaster.reviewed_fields[name], source_map, dx, dy,
            remaster.renderer_slots[remaster.field_bindings[197, atlas]])
        audit.setdefault("map_overrides", {})[197] = {"name": name, "atlas": atlas, "snes_map": source_map,
                                                     "offset": [dx, dy], "exact_tiles": exact}
    if "Map_30151_3" in remaster.reviewed_fields:
        name, atlas, source_map, dx, dy = "Map_30151_3", "map_chip_158", 0x9e, 31, 27
        key = f"{atlas}#253"
        patches[key], exact, redirects = ff5_engine_room(
            rom, catalog, remaster.reviewed_fields[name], remaster.atlas(key),
            remaster.renderer_slots[remaster.field_bindings[253, atlas]],
            source_map, dx, dy)
        audit.setdefault("map_overrides", {})[253] = {"name": name, "atlas": atlas, "snes_map": source_map,
                                                     "offset": [dx, dy], "exact_tiles": exact,
                                                     "cell_redirects": redirects}
        world_cells[key] = (redirects, ())
    field_patches = {name: tiles for name, tiles in patches.items() if name.split("#", 1)[0] not in WORLD_ATLASES[game]}
    verified_slots.update((f"{source['atlas']}#{mid}", slot)
                          for mid, source in audit.get("map_overrides", {}).items() for slot in source["exact_tiles"])
    exact_footprints = set()
    for name, tiles in field_patches.items():
        texture = remaster.atlas(name)
        redirect_sources = defaultdict(set)
        for layer in world_cells.get(name, ()):
            for _, old, new in layer:
                redirect_sources[new - 1].add(old - 1)
        for slot, tile in list(tiles.items()):
            native = [native_tile(texture, old) for old in sorted(redirect_sources.get(slot, {slot}))]
            original = native[0]
            if any(not np.array_equal(original[..., 3], other[..., 3]) for other in native[1:]):
                tiles.pop(slot)
                continue
            if (name, slot) in verified_slots and not np.any((original[..., 3] > 32) & (tile[..., 3] <= 32)):
                exact_footprints.add((name, slot))
            # Preserve the PR footprint, including plates allocated to a redirected slot.
            pixels = np.where(tile[..., 3:] > 32, tile, original)
            pixels[..., 3] = original[..., 3]
            tiles[slot] = pixels
    seam_report, dropped = review_field_maps(remaster.field_layouts, field_patches, sources, remaster.field_bindings,
                                             remaster.field_atlases, native_tile, native_cells, world_cells,
                                             exact=exact_footprints)
    patches.update(field_patches)
    for key, slot in dropped:
        if key in report:
            report[key]["rejected_seams"].append(slot)
            report[key]["unmapped"].append(slot)
    for key in world_cells.keys() & field_patches.keys():
        world_cells[key] = tuple([row for row in layer if row[2] - 1 in patches[key]] for layer in world_cells[key])
    for entry in report.values():
        entry["mapped_placements"] = 0
    for map_name, atlas_uses in remaster.field_maps.items():
        for name, counts in atlas_uses.items():
            key = field_patch_key(remaster, patches, map_name, name)
            report[name]["mapped_placements"] += sum(counts[slot] for slot in patches.get(key, {}))
    audit["seams"] = seam_report
    for key, alignment in alignments.items():
        alignment["retained_slots"] = sorted(alignment["tiles"].keys() & patches[key].keys())
    for mid, source in audit.get("map_overrides", {}).items():
        key = f"{source['atlas']}#{mid}"
        source["retained_exact_slots"] = sorted(source["exact_tiles"].keys() & patches[key].keys())
        if key in world_cells:
            source["cell_redirects"] = world_cells[key][0]
    audit["manual_field_review"] = field_review_queue(remaster, report, patches, seam_report)
    audit_text = json.dumps(audit, indent=2) + "\n"
    out.mkdir(parents=True, exist_ok=True)
    nonempty = {name: slots for name, slots in patches.items()
                if slots or ("#" in name and patches.get(name.split("#", 1)[0]))}
    write_patches(out / "tile_atlases.bin", nonempty, remaster.atlas, world_cells)
    (out / "tile_source_map.json").write_text(audit_text, encoding="utf-8")
    for kind, data in (("field", report), ("world", world_report)):
        print(f"FF{game} {kind}: {sum(row['mapped_placements'] for row in data.values()):,} / "
              f"{sum(row['placements'] for row in data.values()):,} placements", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=int, choices=(4, 5))
    parser.add_argument("output", type=Path)
    parser.add_argument("--rom", type=Path)
    parser.add_argument("--extracted", type=Path)
    args = parser.parse_args()
    build(args.game, args.output, args.rom, args.extracted)


if __name__ == "__main__":
    main()
