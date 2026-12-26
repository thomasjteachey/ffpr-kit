"""The picture of an SNES map for a port's room backdrop (PrKit RoomBackdrops), from the game's own ROM.

    python tools/snes_room_backdrop.py <game 4|5|6> <map> [<map> ...] --out <folder>

Writes <folder>/snes_<map>.png: the map as the SNES shows it with no sprite on it, 16 px a cell, cut down to the smallest
piece that repeats (the SNES's tilemaps wrap, and so does the plugin's picture). Clear pixels are black, as the
screen's backdrop is behind them.
"""
import argparse
import os

import numpy as np

CELL = 16


def period(cells, axis):
    """How many cells along an axis repeat over the whole map (a power of two less than its size, else all of them)."""
    n = cells.shape[axis]
    k = 1
    while k < n:
        if n % k == 0 and np.array_equal(cells, np.roll(cells, k, axis)):
            return k
        k *= 2
    return n


def backdrop(source, mid):
    """RGB pixels of map `mid`'s smallest repeating piece."""
    grid = source.picture_grid(source.fields[mid])
    h, w = period(grid, 0), period(grid, 1)
    rgba = source.map_picture(mid)[:h * CELL, :w * CELL]
    return np.where(rgba[..., 3:] > 0, rgba[..., :3], 0).astype(np.uint8)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game", type=int)
    ap.add_argument("maps", type=int, nargs="+")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    from PIL import Image
    from snes_tile_sources import Source
    source = Source(a.game)
    for m in a.maps:
        px = backdrop(source, m)
        path = os.path.join(a.out, f"snes_{m:03d}.png")
        Image.fromarray(px).save(path, optimize=True)
        print(f"{path}: {px.shape[1]}x{px.shape[0]}")


if __name__ == "__main__":
    main()
