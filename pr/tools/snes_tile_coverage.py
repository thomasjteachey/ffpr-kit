"""Measure visible terrain coverage using the atlas keys and redirects read by Battle Options."""

import argparse
import gzip
import json
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from struct import unpack

import numpy as np

from snes_tile_atlases import field_atlases, native_cells, native_tile, prdata, snes_maps
from snes_tile_atlases_45 import Remaster, WORLD_ATLASES
from snes_tile_seams import LAYER_ORDER, displayed_tile, water_renderer_slots


def read_pack(path):
    atlases = {}
    with gzip.open(path, "rb") as stream:
        assert stream.read(8) == b"SNESTILE"
        version, count = unpack("<BH", stream.read(3))
        assert version in (1, 2)
        for _ in range(count):
            name = stream.read(ord(stream.read(1))).decode()
            w, h, count = unpack("<HHH", stream.read(6))
            tiles = {}
            for _ in range(count):
                slot, = unpack("<H", stream.read(2))
                tiles[slot] = np.frombuffer(stream.read(1024), np.uint8).reshape(16, 16, 4)
            redirects = []
            if version == 2:
                for _ in range(2):
                    n, = unpack("<I", stream.read(4))
                    edits = np.frombuffer(stream.read(n * 6), "<u2").reshape(-1, 3)
                    redirects.append({(int(cell), int(old) - 1): int(new) - 1 for cell, old, new in edits})
            atlases[name] = ((w, h), tiles, redirects if redirects and redirects[0] else ({}, {}))
        assert not stream.read(1)
    return atlases


def coverage(layouts, bindings, atlases, pack, *, author_worlds=False):
    @lru_cache(maxsize=65536)
    def mask(atlas, slot, flip, key=None):
        replacement = pack[key][1].get(slot) if key else None
        tile = native_tile(atlases[atlas], slot) if replacement is None else replacement
        shown = displayed_tile(tile, flip)[..., 3] > 32
        return int.from_bytes(np.packbits(shown.ravel()).tobytes(), "little")

    @lru_cache(maxsize=32768)
    def flat_background(atlas, slot):
        tile = native_tile(atlases[atlas], slot)
        painted = tile[..., 3] > 32
        return painted.sum() >= 205 and np.ptp(tile[..., :3][painted], axis=0).max() <= 2

    for mid, name, data in layouts:
        layers = defaultdict(dict)
        protected = water_renderer_slots(data, native_cells)
        animations = {atlas['name']: {tile['id'] for tile in atlas.get('tiles', ()) if tile.get('animation')}
                      for atlas in data['tilesets']}
        used = Counter()
        unknown = Counter()
        for x, y, base, slot, flip, layer in native_cells(data, with_layer=True):
            atlas = bindings.get((mid, base))
            if atlas is None:
                unknown[base] += 1
                continue
            if layer not in LAYER_ORDER:
                unknown[f'{base}/{layer}'] += 1
                continue
            dimensions = atlases[atlas][:2]
            key = next((key for key in (f'{base}#{mid}', base)
                        if key in pack and pack[key][0] == dimensions), None)
            source = 'renderer' if (base, slot) in protected else 'pr'
            if author_worlds and base in ('wmap_chip_000', 'wmap_chip_001'):
                bits, source = mask(atlas, slot, flip), 'author_bundle'
            elif key is not None:
                _, tiles, edits = pack[key]
                target = slot
                if layer in ('BottomLayer', 'GroundLayer') and (slot not in animations[base] or mid == 1):
                    target = edits[layer == 'GroundLayer'].get((y * data['width'] + x, slot), slot)
                if target in tiles:
                    bits, source = mask(atlas, target, flip, key), 'snes'
                else:
                    bits = mask(atlas, target, flip)
            else:
                bits = mask(atlas, slot, flip)
            if source == 'pr' and flat_background(atlas, slot):
                source = 'flat_backdrop'
            if bits:
                layers[x, y][LAYER_ORDER[layer]] = (bits, source, base, slot)
            used[source] += 1
        visible = Counter()
        fallback = Counter()
        for stack in layers.values():
            seen = 0
            for _, (bits, source, base, slot) in sorted(stack.items(), reverse=True):
                count = (bits & ~seen).bit_count()
                seen |= bits
                visible[source] += count
                if count and source in ('pr', 'renderer'):
                    fallback[f'{base}:{slot}'] += count
                if seen.bit_count() == 256:
                    break
        kind = 'world' if name.startswith('Map_100') else 'scene' if name.startswith('Map_000') else 'field'
        yield {'id': mid, 'name': name, 'kind': kind,
               'visible': dict(visible), 'placements': dict(used), 'unknown': dict(unknown),
               'largest_fallbacks': fallback.most_common(24)}


def game_fields(game):
    if game == 6:
        tilemaps = snes_maps.pr_tilemaps()
        names = {mid: row['map_name'] for mid, row in prdata.Table('map').rows.items()
                 if row['map_name'] in tilemaps}
        paths = {mid: tilemaps[name] for mid, name in names.items()}
        bindings, atlases, _ = field_atlases(paths)
        layouts = [(mid, names[mid], json.loads(Path(path).read_bytes())) for mid, path in paths.items()]
    else:
        remaster = Remaster(game, None)
        layouts, bindings, atlases = (remaster.field_layouts, remaster.field_bindings, remaster.field_atlases)
        for name, data in remaster.worlds.items():
            mid = remaster.map_ids.get(name)
            if mid is None:
                continue
            layouts.append((mid, name, data))
            for tset in data['tilesets']:
                base = tset['name']
                texture = remaster.atlas(base)
                if texture:
                    bindings[mid, base], atlases[base] = base, texture
        # Cutscene maps can reuse the overworld texture under their own map ID.
        for mid, group, _, data in remaster.world_scenes:
            for tset in data['tilesets']:
                base = tset['name']
                if base in WORLD_ATLASES[game] and base in atlases:
                    actual = remaster.read_bundle(group).get(base)
                    key = f'{base}#{group}'
                    atlases[key] = actual or atlases[base]
                    bindings[mid, base] = key
    return layouts, bindings, atlases


def summarize(rows):
    result = {}
    for kind in ('field', 'world', 'scene'):
        visible, placements, unknown = Counter(), Counter(), Counter()
        for row in (row for row in rows if row['kind'] == kind):
            visible.update(row['visible'])
            placements.update(row['placements'])
            unknown.update(row['unknown'])
        result[kind] = dict(visible=visible, placements=placements, unknown=unknown)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('game', type=int, choices=(4, 5, 6))
    parser.add_argument('atlas', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--author-worlds', action='store_true', help='FFVI only, when the imported bundle profile is active')
    args = parser.parse_args()
    if args.author_worlds and args.game != 6:
        parser.error('--author-worlds applies only to FFVI')
    rows = list(coverage(*game_fields(args.game), read_pack(args.atlas), author_worlds=args.author_worlds))
    totals = summarize(rows)
    report = {'game': args.game, 'atlas': sha256(args.atlas.read_bytes()).hexdigest(),
              'author_worlds': args.author_worlds, 'totals': totals, 'maps': rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, separators=(',', ':')) + '\n', encoding='utf-8')
    print(f'FF{args.game}: {len(rows)} layouts {args.output}', flush=True)
    for area, data in totals.items():
        visible = data['visible']
        n = sum(visible.values())
        if n:
            print(area, {key: round(value * 100 / n, 3) for key, value in visible.items()}, sum(data['unknown'].values()))


if __name__ == '__main__':
    main()
