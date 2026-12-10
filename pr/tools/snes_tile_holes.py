"""Where would SNES Tiles leave a hole? Every planned cell of a game: the pixels the PR's own tiles cover
and the plan's pictures leave empty (the sky through the wall of the tower FFVI opens on).

    python tools/snes_tile_holes.py GAME OUT.json [--views DIR MAP...]

The parity totals of snes_tile_retile.py look only at the pixels the SNES draws, so they do not see
these. The plan fills them with the PR's pixels (snes_tile_table.FILL) where they are many or the PR
covers the whole cell; what this lists afterwards are the slivers the rule leaves (snes_tile_retile.HOLES)
and the cells of the PR's water layers. Run it after a change to the plan or the readers, before a game run.
--views writes DIR/views_<map>.png for the maps named: the PR's tiles beside what the plan shows, empty
pixels magenta.

--water-table checks the packed shoreline masks against the remaster's own water footprint.
"""
import argparse
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path

import numpy as np

import snes_tile_retile as retile
import snes_tile_table as table
from snes_tile_atlases import native_tile
from snes_tile_seams import LAYER_ORDER, displayed_tile

ORDER = tuple(LAYER_ORDER)


def survey(layouts, source):
    """({"cells", "hole cells", "hole px"}, [a row per map with holes, the worst first])."""
    rows, totals = [], Counter()
    for layout in layouts:
        if layout.row.get("wraps") or not layout.targets:
            continue
        plan = retile.paint(layout, source)
        drawn, covers = {}, {}
        worst = []
        for xy, cell in plan.items():
            stack = tuple(slot for _, (slot, _) in sorted(layout.cells[xy].items()))
            if stack not in covers:
                covers[stack] = layout.cover(stack)
            shown = np.zeros((16, 16), bool)
            for spec in cell.values():
                if spec[0] == "blank":
                    continue
                if spec not in drawn:
                    drawn[spec] = table.draw(spec, layout.atlas, source)[..., 3] > 0
                shown |= drawn[spec]
            empty = int((covers[stack] & ~shown).sum())
            if empty:
                worst.append((empty, xy))
        totals["cells"] += len(plan)
        totals["hole cells"] += len(worst)
        totals["hole px"] += sum(empty for empty, _ in worst)
        if worst:
            worst.sort(reverse=True)
            rows.append({"map": layout.mid, "name": layout.name, "cells": len(plan), "hole_cells": len(worst),
                         "hole_px": sum(empty for empty, _ in worst),
                         "nearly_whole_cells": sum(1 for empty, _ in worst if empty >= 200),
                         "worst": [[empty, list(xy)] for empty, xy in worst[:5]]})
    rows.sort(key=lambda row: -row["hole_px"])
    return dict(totals), rows


def survey_water(layouts, pack):
    """Find pixels where the packed terrain exposes remaster water once covered by land."""
    totals, maps = Counter(), []
    for layout in layouts:
        if not layout.layers.intersection(retile.WATER):
            continue
        entry = pack.get(f"{layout.texture_name}#{layout.mid}")
        if entry is None:
            continue
        tiles = entry[3]
        redirects = {layer: {cell: new - 1 for cell, _, new in rows} for layer, rows in entry[4].items()}

        @lru_cache(None)
        def tile(slot, flip, patched):
            if slot < 0:
                return table.BLANK
            pixels = tiles.get(slot) if patched else None
            if pixels is None:
                pixels = native_tile(layout.atlas, slot)
            return displayed_tile(pixels, flip) if pixels.shape == table.BLANK.shape else table.BLANK

        counts, spills = Counter(), []
        for (x, y), layers in layout.cells.items():
            if not any(layer in layers for layer in retile.WATER):
                continue
            cell = layout.index(x, y)
            native_cover = np.zeros((16, 16), bool)
            patched_cover = native_cover.copy()
            for layer in reversed(ORDER):
                old, flip = layers.get(layer, (-1, 0))
                new = redirects.get(layer, {}).get(cell, old)
                if old < 0 and new < 0:
                    continue
                native = tile(old, flip, False)
                patched = tile(new, flip, True)
                if layer in retile.WATER:
                    water = patched[..., 3] > 32
                    native_water = native[..., 3] > 32
                    if water.any() or (old == new and native_water.any()):
                        counts["retained_water_tiles"] += 1
                        if not np.array_equal(patched, native):
                            counts["modified_water_tiles"] += 1
                        spill = int((water & ~patched_cover & (native_cover | ~native_water)).sum())
                        if spill:
                            counts["spill_pixels"] += spill
                            spills.append((spill, x, y, layer))
                else:
                    native_cover |= native[..., 3] >= table.COVERS
                    patched_cover |= patched[..., 3] >= table.COVERS
        if counts:
            totals.update(counts)
            maps.append({"map": layout.mid, "name": layout.name, **counts,
                         "worst": sorted(spills, reverse=True)[:5]})
    return dict(totals), maps


def view(layout, source, path):
    """The PR's tiles | what the plan shows, empty pixels magenta."""
    from PIL import Image
    plan = retile.paint(layout, source)
    xs, ys = zip(*layout.cells)
    left, top = min(xs), min(ys)
    high, wide = (max(ys) + 1 - top) * 16, (max(xs) + 1 - left) * 16
    native, shown = np.zeros((high, wide, 4), np.uint8), np.zeros((high, wide, 4), np.uint8)
    cache = {}

    def put(image, x, y, picture):
        part = image[(y - top) * 16:(y - top + 1) * 16, (x - left) * 16:(x - left + 1) * 16]
        part[...] = np.where(picture[..., 3:] > 0, picture, part)

    for (x, y), layers in layout.cells.items():
        names = [name for name in ORDER if name in layers] + [name for name in layers if name not in ORDER]
        tiles = [tile for tile in (native_tile(layout.atlas, layers[name][0]) for name in names) if tile.shape == (16, 16, 4)]
        for tile in tiles:
            put(native, x, y, tile)
        cell = plan.get((x, y))
        if cell is None:
            for tile in tiles:
                put(shown, x, y, tile)
            continue
        for name in [name for name in ORDER if name in cell] + [name for name in cell if name not in ORDER]:
            spec = cell[name]
            if spec[0] == "blank":
                continue
            if spec not in cache:
                cache[spec] = table.draw(spec, layout.atlas, source)
            put(shown, x, y, cache[spec])

    def flat(image):
        out = image.copy()
        out[image[..., 3] == 0] = (255, 0, 255, 255)
        return out[..., :3]

    both = np.concatenate([flat(native), np.full((high, 8, 3), 255, np.uint8), flat(shown)], axis=1)
    scale = max(1, min(3, 1500 // both.shape[1]))
    Image.fromarray(both).resize((both.shape[1] * scale, both.shape[0] * scale), Image.NEAREST).save(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game", type=int, choices=(1, 2, 3, 4, 5, 6))
    parser.add_argument("out", type=Path)
    parser.add_argument("--views", nargs="+", metavar=("DIR", "MAP"), help="a folder, then the PR map ids to draw")
    parser.add_argument("--water-table", type=Path, help="also check retained water in a built snes_tiles.bin")
    args = parser.parse_args()
    source, layouts = retile.load(args.game)
    totals, rows = survey(layouts, source)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    report = {"game": args.game, "totals": totals, "maps": rows}
    print(f"FF{args.game}: {totals}; maps with holes: {len(rows)}")
    for row in rows[:20]:
        print(f"  map {row['map']:4d} {row['name']:14s} cells {row['cells']:5d} with holes {row['hole_cells']:5d} "
              f"px {row['hole_px']:7d} nearly whole cells {row['nearly_whole_cells']}")
    if args.views:
        folder = Path(args.views[0])
        folder.mkdir(parents=True, exist_ok=True)
        for mid in map(int, args.views[1:]):
            view(next(layout for layout in layouts if layout.mid == mid), source, folder / f"views_{mid}.png")
            print(f"  {folder / f'views_{mid}.png'}")
    failed = False
    if args.water_table:
        atlases = {layout.mid: (layout.texture_name, layout.atlas) for layout in layouts}
        pack = table.as_pack(args.water_table, args.game, source, atlases)
        water, maps = survey_water(layouts, pack)
        report["water"] = {"totals": water, "maps": maps}
        failed = bool(water.get("spill_pixels") or water.get("modified_water_tiles"))
        print(f"Retained water {'FAIL' if failed else 'PASS'}: {len(maps)} maps, "
              f"{water.get('retained_water_tiles', 0)} tiles, {water.get('spill_pixels', 0)} spill pixels, "
              f"{water.get('modified_water_tiles', 0)} overwritten tiles")
    args.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
