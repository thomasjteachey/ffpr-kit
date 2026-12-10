"""Who a tile hides: a SNES Tiles table checked against the remaster's own layers.

    python tools/snes_tile_order.py GAME TABLE [--maps ID ...] [--json OUT] [--list N]

The remaster draws a character above the layer it stands on. A pixel of a layer above that hides
the whole character if its alpha is 255, and the body but not the head if it is fainter (252 on
bush tops, counter edges and tall grass: snes_tile_retile.py, Layers). A table is to change what a
cell shows and not who it hides. For every cell and every level a character can stand on, this
compares, pixel by pixel, how the layers above hide a character with the PR's own tiles and with
the table's:

    more    the table hides a pixel the PR shows, or the whole character where the PR hides only
            the body (a head cut off by a bush)
    less    the table shows 16 or more pixels of a cell that the PR hides (a few pixels are the
            SNES's own shape, a little narrower than the PR's), where someone can stand in the
            cell or just below it ("far": nobody can, so nothing is seen of it)
    shade   the PR's own faint pixels (alpha under 240: shade, glass) that the table leaves out;
            a count, not a fault
    in place  a tile an event swaps, which the table repaints in its own slot (the lands a world
            map's events change): it is the whole SNES tile whatever the PR's was. A count

A level counts for a map if its object group in entity_default.json holds anything (a room's
people and doors are on the ground or on the upper layer), or if no group holds anything (a
world map). In the SNES games a picture over characters with table.HIGH hides only where the SNES
draws over its sprites (0.4.75): there the remaster's hiding is cut to those pixels (and to the ones
the SNES leaves empty) before it is compared, so a character the SNES shows is not "less". Exit code
1 if a cell hides more on
such a level. The cells that hide less are the ones a full texture left without their pictures
over characters (tile_parity.json: "bare") and the SNES's own narrower shapes.
"""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

import numpy as np

import snes_tile_retile as R
import snes_tile_table as table
from snes_tile_atlases import native_tile
from snes_tile_register import object_cells

LEVELS = ("BottomObject", "GroundObject", "UpperObject", "CeilObject")
LESS = 16


def levels_in_use(game):
    """{layout name: {object group: cells with an object in it}} (snes_tile_register.object_cells)."""
    return {name: {group: len(cells) for group, cells in groups.items()} for name, groups in object_cells(game).items()}


def hides(tile):
    """Per pixel: 0 nothing, 1 the body only, 2 the whole character."""
    if tile.shape != (16, 16, 4):
        return np.zeros((16, 16), np.uint8)
    alpha = tile[..., 3]
    return np.where(alpha == 255, 2, np.where(alpha >= table.COVERS, 1, 0)).astype(np.uint8)


def snes_over(path, game, source):
    """{pack key: {slot: the pixels a table.HIGH picture may hide a character by: where the SNES draws over
    its sprites or draws nothing}}."""
    if not table.is_table(path):
        return {}
    data = table.read(path)
    by_key = {tuple(source.look_key(look)): look for look in source.looks()}
    out = {}
    for name, (_, _, pictures, _) in data["atlases"].items():
        for slot, (kind, look, upper, lower, slots, flags) in pictures.items():
            if kind == "outline" and flags & table.HIGH:
                low, high, _ = source.parts(by_key[tuple(data["looks"][look][0])], upper, lower)
                out.setdefault(name, {})[slot] = (high[..., 3] > 0) | ((low[..., 3] == 0) & (high[..., 3] == 0))
    return out


def check(layout, pack, over=None, source=None):
    """[(x, y, level, pixels hidden more, pixels hidden less, PR shade pixels left out, can someone stand in the
    cell or just below it, is it a tile repainted in place)] for the cells that differ. A level counts only if
    the map has its layer."""
    entry = pack.get(f"{layout.texture_name}#{layout.mid}") or pack.get(layout.texture_name)
    if entry and entry[:2] != layout.atlas[:2]:
        entry = None
    if not entry:
        return []
    tiles = entry[3]
    over = (over or {}).get(f"{layout.texture_name}#{layout.mid}") or (over or {}).get(layout.texture_name) or {}
    redirects = {layer: {(cell, old - 1): new - 1 for cell, old, new in rows} for layer, rows in entry[4].items()}
    kinds = {}

    def kind(slot, new):
        key = slot, new and slot in tiles
        if key not in kinds:
            tile = tiles[slot] if key[1] else native_tile(layout.atlas, slot)
            faint = (tile[..., 3] > 32) & (tile[..., 3] < table.COVERS) if tile.shape == (16, 16, 4) else np.zeros((16, 16), bool)
            kinds[key] = hides(tile), faint
        return kinds[key]

    seen = {}
    rows = []
    # A full foreground picture can share an atlas slot with an identical floor picture.
    # Its expected priority comes from the cell's plan, independent of the stored slot's kind.
    foreground = {}
    if source is not None and layout.row.get("foreground_bg2_tiles"):
        foreground = {xy: tuple(name for name, spec in cell.items() if spec[0] == "high")
                      for xy, cell in R.paint(layout, source).items()}
    near = layout.stand | {(x, y - 1) for x, y in layout.stand} if layout.floor else None      # a sprite's top lies over the cell above
    for (x, y), layers in layout.cells.items():
        before = tuple(layers[name][0] if name in layers else -1 for name in R.DRAWN)
        cell = layout.index(x, y)
        after = tuple(redirects.get(name, {}).get((cell, slot), slot) for name, slot in zip(R.DRAWN, before))
        foreground_layers = foreground.get((x, y), ())
        if before == after and not foreground_layers and not any(slot in tiles for slot in before):
            continue
        # a cell the table paints with table.HIGH pictures (or blanks, where the SNES draws nothing over sprites)
        target = layout.targets.get((x, y)) if source is not None and source.game in (4, 5, 6) else None
        keep = None
        if target is not None:
            low, high, _ = source.parts(*target)
            front = high[..., 3] > 0
            keep = front | (low[..., 3] == 0)
        key = (before, after, None if keep is None else keep.tobytes(),
               foreground_layers, front.tobytes() if foreground_layers else None)
        if key not in seen:
            result = []
            for level in range(len(LEVELS)):
                old = new = np.zeros((16, 16), np.uint8)
                shade = np.zeros((16, 16), bool)
                for name, first, second in zip(R.DRAWN[level + 1:], before[level + 1:], after[level + 1:]):
                    if first >= 0:
                        cover, faint = kind(first, False)
                        # the SNES hides a character only by its pixels over sprites: on a layer the table gave a
                        # table.HIGH picture, or a blank (that picture was empty: nothing over sprites here)
                        if name in foreground_layers:
                            cover = front.astype(np.uint8) * 2
                        else:
                            mask = over.get(second)
                            if mask is None and keep is not None and second in tiles and not tiles[second][..., 3].any():
                                mask = keep
                            if mask is not None:
                                cover = np.where(mask, cover, 0)
                        old = np.maximum(old, cover)
                        shade |= faint
                    if second >= 0:
                        new = np.maximum(new, kind(second, True)[0])
                result.append((int((new > old).sum()), int((new < old).sum()), int((shade & (new == 0)).sum())))
            seen[key] = result
        for level, (more, less, shade) in enumerate(seen[key]):
            if (more or less or shade) and R.DRAWN[level] in layout.layers:
                rows.append((x, y, LEVELS[level], more, less, shade, near is None or (x, y) in near,
                             before == after))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("game", type=int, choices=(1, 2, 3, 4, 5, 6))
    parser.add_argument("table", type=Path)
    parser.add_argument("--maps", type=int, nargs="+", help="only these PR map ids")
    parser.add_argument("--json", type=Path, help="write every differing cell here")
    parser.add_argument("--list", type=int, default=0, metavar="N", help="print the first N cells that hide more or less")
    args = parser.parse_args()
    source, layouts = R.load(args.game)
    pack = R.read_any(args.table, args.game)
    used = levels_in_use(args.game)
    over = snes_over(args.table, args.game, source)
    totals = defaultdict(Counter)
    maps = defaultdict(Counter)
    detail = {}
    listed = 0
    for layout in layouts:
        if args.maps and layout.mid not in args.maps:
            continue
        rows = check(layout, pack, over, source)
        if rows:
            detail[layout.mid] = {"map": layout.name, "levels": dict(used.get(layout.name, {})), "cells": rows}
        for x, y, level, more, less, shade, near, placed in rows:
            # (a map with no objects at all, a world map, is walked on some level: every one counts)
            levels = used.get(layout.name, {})
            live = "used" if levels.get(level) or not any(levels.values()) else "unused"
            count = totals[level, live]
            count["cells"] += 1
            if placed:
                count["in place"] += 1
                continue
            count["more"] += bool(more)
            count["less"] += less >= LESS and near
            count["far"] += less >= LESS and not near
            count["shade"] += bool(shade)
            if live == "used":
                maps[layout.mid, layout.name]["more"] += bool(more)
                maps[layout.mid, layout.name]["less"] += less >= LESS and near
                if listed < args.list and (more or less >= LESS and near):
                    listed += 1
                    print(f"  map {layout.mid} {layout.name} cell ({x},{y}) {level}: {more} px more, {less} px less")
    bad = 0
    for level in LEVELS:
        for live in ("used", "unused"):
            count = totals[level, live]
            if count["cells"]:
                print(f"{level:12} {live:6}: {count['cells']} cells differ; hides more in {count['more']}, "
                      f"less ({LESS}+ px) in {count['less']} (far: {count['far']}); PR shade left out in {count['shade']}; "
                      f"repainted in place {count['in place']}")
            if live == "used":
                bad += count["more"]
    worst = sorted(maps.items(), key=lambda item: (-item[1]["more"], -item[1]["less"]))[:12]
    for (mid, name), count in worst:
        if count["more"] or count["less"]:
            print(f"  map {mid} {name}: more {count['more']}, less {count['less']}")
    if args.json:
        args.json.write_text(json.dumps(detail), encoding="utf-8")
    print("PASS" if not bad else f"FAIL: {bad} cells hide more of a character than the remaster's tiles do")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
