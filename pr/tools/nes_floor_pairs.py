"""Which NES map is a Pixel Remaster room of FF I-III, by where the party can stand. No art is compared.

    python tools/nes_floor_pairs.py 2          # writes data/nes_floor_pairs_ff2.json

The remasters of the NES games redrew every tile, some walls two cells high, and re-laid some rooms
out altogether (most of FF I, the towns of FF II). What they could not change without changing the
game is the floor: where a room is the NES room, the cells the party can stand on are the same
cells. So for every PR field layout (collision.json) and every NES map (the tiles' walk bits,
tools/nes_ff<N>.py) this slides one floor over the other and takes the place where they overlap
best: `iou` is the cells both stand on over the cells either stands on.

data/nes_floor_pairs_ff<N>.json: {"Map_x#id": {"floor": cells, "places": [[NES map, ox, oy, iou], ...],
"lead": iou of the best place less that of the best floor plan not listed}}; NES cell = PR cell + (ox, oy).
`places` lists every NES map with the best floor plan (the same room under another number: another
way in, other colours), those within NEAR of it, and after them the next best plan. tools/snes_tile_register.py looks at
every place listed (it measures them like any other) and, for these games, calls a room aligned
only where the floors agree (FLOOR in snes_tile_register.py): the pictures say which twin it is,
the floor says whether it is the room at all.
"""

import argparse
import importlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PAD = 64
NEAR = .05           # floor plans this close to the best are listed with it: the same room with a door open, a wall moved
KEEP = 6


def path(game):
    return ROOT / "data" / f"nes_floor_pairs_ff{game}.json"


def nes_floors(reader):
    """[(floor (h, w) bool, [map ids with it])] for the field maps, one entry per floor plan."""
    plans, drawn = {}, set()
    for mid, entry in sorted(reader.maps.items()):
        if mid >= 0x8000:
            continue
        # (the very same tiles in the same colours under another number, another way into the room, is
        # one picture: the lowest number stands for it)
        picture = (tuple(entry.look), np.asarray(entry.tiles).tobytes())
        if picture in drawn:
            continue
        drawn.add(picture)
        floor = np.asarray(reader.walkable(entry.look), bool)[np.asarray(entry.tiles)]
        if floor.sum() >= 4:
            plans.setdefault((floor.shape, floor.tobytes()), (floor, []))[1].append(mid)
    return list(plans.values())


def pr_floor(data, cells):
    floor = np.zeros((data["height"], data["width"]), np.float32)
    for x, y in cells or ():
        if x < data["width"] and y < data["height"]:
            floor[y, x] = 1
    return floor


def overlap(floor, other):
    """(iou, ox, oy) of the best place of a PR floor on a NES one."""
    count = floor.sum()
    wide = np.zeros((other.shape[0] + 2 * PAD, other.shape[1] + 2 * PAD), np.float32)
    wide[PAD:PAD + other.shape[0], PAD:PAD + other.shape[1]] = other
    shape = (floor.shape[0] + wide.shape[0], floor.shape[1] + wide.shape[1])
    turned = np.fft.rfft2(wide[::-1, ::-1], shape)
    both = np.fft.irfft2(np.fft.rfft2(floor, shape) * turned, shape)
    there = np.fft.irfft2(np.fft.rfft2(np.ones_like(floor), shape) * turned, shape)
    iou = both / np.maximum(count + there - both, 1)
    y, x = np.unravel_index(np.argmax(iou), iou.shape)
    return float(iou[y, x]), int(wide.shape[1] - 1 - x - PAD), int(wide.shape[0] - 1 - y - PAD)


def at(floor, other, ox, oy):
    """The iou of a PR floor on a NES one at a given place."""
    ys, xs = np.nonzero(floor)
    inside = (ys + oy >= 0) & (ys + oy < other.shape[0]) & (xs + ox >= 0) & (xs + ox < other.shape[1])
    both = int(other[ys[inside] + oy, xs[inside] + ox].sum())
    top, left = max(0, oy), max(0, ox)
    there = int(other[top:max(top, oy + floor.shape[0]), left:max(left, ox + floor.shape[1])].sum())
    return both / max(len(ys) + there - both, 1)


def pairs(game):
    sys.path.insert(0, str(ROOT / "tools"))
    from snes_tile_register import is_field, pr_fields, walkable_cells
    plans = nes_floors(importlib.import_module(f"nes_ff{game}").Game())
    layouts, _ = pr_fields(game)
    walk = walkable_cells(game)
    result = {}
    for mid, name, data in layouts:
        if not is_field(name):
            continue
        floor = pr_floor(data, walk.get(name))
        row = result[f"{name}#{mid}"] = {"floor": int(floor.sum()), "places": [], "lead": 0.0}
        if floor.sum() < 8:
            continue
        found = sorted(((*overlap(floor, plan), ids) for plan, ids in plans), key=lambda item: -item[0])
        best = found[0][0]
        near = [item for item in found if item[0] >= best - NEAR][:KEEP]
        rest = found[len(near)] if len(near) < len(found) else None
        row["places"] = [[n, ox, oy, round(iou, 4)] for iou, ox, oy, ids in near + ([rest] if rest else []) for n in ids]
        row["lead"] = round(best - rest[0], 4) if rest else round(best, 4)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game", type=int, choices=(1, 2, 3))
    args = parser.parse_args()
    result = pairs(args.game)
    path(args.game).write_text(json.dumps(result, indent=1), encoding="utf-8", newline="\n")
    best = [row["places"][0][3] for row in result.values() if row["places"]]
    print(f"FF{args.game}: {len(result)} layouts, {len(result) - len(best)} without a floor; best floor overlap "
          f"1.00: {sum(v > .995 for v in best)}, >= .95: {sum(.95 <= v <= .995 for v in best)}, "
          f">= .90: {sum(.9 <= v < .95 for v in best)}, >= .80: {sum(.8 <= v < .9 for v in best)}, "
          f"under: {sum(v < .8 for v in best)}")


if __name__ == "__main__":
    main()
