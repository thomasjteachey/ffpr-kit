"""Draw a PR field layout offline: as the PR ships it, under one or more SNES Tiles packs, and as the ROM has it.

    python tools/snes_tile_preview.py 4 Map_20010_1 out.png --pack old=a/tile_atlases.bin --pack new=b/tile_atlases.bin

Panels left to right: PR, each pack, SNES. The SNES panel is drawn straight from the ROM at the
layout's registered offset; cells outside the SNES map are left dark. Layers are flattened, so
this shows tile art and placement, not sprite ordering, animation or water effects.
"""

import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from snes_tile_retile import load, read_pack, shown_pictures


def panel(layout, pictures):
    width, height = layout.data["width"], layout.data["height"]
    image = np.zeros((height * 16, width * 16, 4), np.uint8)
    image[..., 3] = 255
    image[..., :3] = 24
    for (x, y), tile in pictures:
        area = image[y * 16:y * 16 + 16, x * 16:x * 16 + 16]
        area[:] = np.where(tile[..., 3:] > 32, tile, area)
        area[..., 3] = 255
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game", type=int, choices=(4, 5, 6))
    parser.add_argument("layout", help="layout name, e.g. Map_20010_1 (or name#id)")
    parser.add_argument("out", type=Path)
    parser.add_argument("--pack", action="append", default=[], help="label=path to a tile_atlases.bin")
    parser.add_argument("--scale", type=int, default=1)
    args = parser.parse_args()
    source, layouts = load(args.game)
    layout = next(l for l in layouts if args.layout in (l.name, f"{l.name}#{l.mid}"))
    panels = [("Pixel Remaster", panel(layout, shown_pictures(layout, {})))]
    for item in args.pack:
        label, _, path = item.partition("=")
        panels.append((label, panel(layout, shown_pictures(layout, read_pack(path)))))
    original = []
    if layout.field is not None:
        for xy in layout.cells:
            target, inside = layout.snes_cell(source, xy)
            if inside:
                original.append((xy, source.picture(*target)))
    panels.append((f"SNES map {layout.row.get('snes')} (ROM)", panel(layout, original)))
    height, width = panels[0][1].shape[:2]
    sheet = Image.new("RGBA", ((width + 8) * len(panels) - 8, height + 14), (0, 0, 0, 255))
    draw = ImageDraw.Draw(sheet)
    for n, (label, pixels) in enumerate(panels):
        sheet.paste(Image.fromarray(pixels, "RGBA"), (n * (width + 8), 14))
        draw.text((n * (width + 8) + 2, 1), label, fill=(255, 255, 255, 255))
    if args.scale > 1:
        sheet = sheet.resize((sheet.width * args.scale, sheet.height * args.scale), Image.NEAREST)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(args.out)
    print(args.out, layout.name, layout.row.get("status"), "snes", layout.row.get("snes"), layout.row.get("offset"))


if __name__ == "__main__":
    main()
