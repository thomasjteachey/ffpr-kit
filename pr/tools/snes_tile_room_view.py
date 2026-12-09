"""Draw a PR field layout beside the SNES map behind it, to check an alignment by eye.

    python tools/snes_tile_room_view.py 5 40 118 --out build/snes_tiles_v5/rooms

For each PR map id: the PR's own picture, then the SNES picture at the chosen alignment
(data/snes_tile_alignment_ff<N>.json), then at its rival if the alignment names one. --at tries
another one: --at SNES_MAP OX OY. Cells outside the SNES map are left dark; --crop X Y W H (in
cells) draws part of the room.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from snes_tile_register import ROOT, alignment_path, map_ranges, pr_fields, trigger_cells, walkable_cells
from snes_tile_retile import Layout, tileset_of
from snes_tile_sources import Source


def snes_picture(source, layout, snes, offset, bg2, box):
    field = source.fields[snes]
    height, width = field.layers[0].shape
    x0, y0, wide, high = box
    image = np.zeros((high * 16, wide * 16, 4), np.uint8)
    image[..., 3] = 255
    image[..., :3] = 24
    for (x, y) in layout.cells:
        sx, sy = x + offset[0], y + offset[1]
        if not (x0 <= x < x0 + wide and y0 <= y < y0 + high and 0 <= sx < width and 0 <= sy < height):
            continue
        upper, lower = source.cell(field, sx, sy)
        tile = source.picture(field.look, upper, lower if bg2 else None)
        area = image[(y - y0) * 16:(y - y0 + 1) * 16, (x - x0) * 16:(x - x0 + 1) * 16]
        area[...] = np.where(tile[..., 3:] > 0, tile, area)
        area[..., 3] = 255
    return image


def pr_picture(layout, box):
    x0, y0, wide, high = box
    image = np.zeros((high * 16, wide * 16, 4), np.uint8)
    image[..., 3] = 255
    image[..., :3] = 24
    for (x, y) in layout.cells:
        if x0 <= x < x0 + wide and y0 <= y < y0 + high:
            tile = layout.native((x, y))
            area = image[(y - y0) * 16:(y - y0 + 1) * 16, (x - x0) * 16:(x - x0 + 1) * 16]
            area[...] = np.where(tile[..., 3:] > 32, tile, area)
            area[..., 3] = 255
    return image


def main():
    from PIL import Image, ImageDraw
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game", type=int, choices=(1, 2, 3, 4, 5, 6))
    parser.add_argument("maps", type=int, nargs="+", help="PR map ids")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--at", type=int, nargs=3, metavar=("SNES_MAP", "OX", "OY"), help="also draw this alignment")
    parser.add_argument("--crop", type=int, nargs=4, metavar=("X", "Y", "W", "H"))
    parser.add_argument("--scale", type=float, default=1.0)
    args = parser.parse_args()
    source = Source(args.game)
    fields, atlas_of = pr_fields(args.game)
    alignment = json.loads(alignment_path(args.game).read_text(encoding="utf-8"))
    triggers = trigger_cells(args.game)
    ranges = map_ranges(args.game)
    floors = walkable_cells(args.game)
    args.out.mkdir(parents=True, exist_ok=True)
    for mid, name, data in fields:
        if mid not in args.maps or mid not in atlas_of or not tileset_of(data):
            continue
        row = alignment.get(f"{name}#{mid}") or {}
        layout = Layout(mid, name, data, atlas_of[mid], row, source, triggers.get(name, ((), ())), ranges.get(name), floors.get(name))
        if args.crop:
            box = tuple(args.crop)
        else:
            xs, ys = [x for x, _ in layout.cells], [y for _, y in layout.cells]
            box = (min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)
        panels = [("PR", pr_picture(layout, box))]
        if "snes" in row:
            panels.append((f"SNES {row['snes']} {row['offset']} {row.get('status')} fit {row.get('fit')}",
                           snes_picture(source, layout, row["snes"], row["offset"], row.get("bg2", True), box)))
        if row.get("rival"):
            snes, ox, oy = row["rival"][:3]
            panels.append((f"rival {snes} [{ox}, {oy}]", snes_picture(source, layout, snes, (ox, oy), row.get("bg2", True), box)))
        if args.at:
            panels.append((f"--at {args.at}", snes_picture(source, layout, args.at[0], args.at[1:], row.get("bg2", True), box)))
        height, width = panels[0][1].shape[:2]
        sheet = Image.new("RGB", (len(panels) * (width + 8), height + 14), (60, 0, 60))
        draw = ImageDraw.Draw(sheet)
        for n, (label, image) in enumerate(panels):
            sheet.paste(Image.fromarray(image, "RGBA").convert("RGB"), (n * (width + 8), 14))
            draw.text((n * (width + 8) + 2, 1), label, fill=(255, 255, 0))
        if args.scale != 1:
            sheet = sheet.resize((int(sheet.width * args.scale), int(sheet.height * args.scale)), Image.NEAREST)
        path = args.out / f"ff{args.game}_map{mid}.png"
        sheet.save(path)
        print(path, sheet.size, name, row.get("status"))


if __name__ == "__main__":
    main()
