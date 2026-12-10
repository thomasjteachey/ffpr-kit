"""Build FF4/FF5 SNES character art for Battle Options from the user's ROM archives.

The offsets and pose tables come from the FF4 and FF5 disassemblies (everything8215).
Only generated PNGs and ArtSwap's address map leave this tool; no ROM goes in a package.
"""
import argparse
import csv
import glob
import json
from pathlib import Path
import re
import struct
import sys
import zipfile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS = Path.home() / "Downloads"
INSTALL = Path(r"C:\Program Files (x86)\Steam\steamapps\common")

SNES_JOB_TO_GROUP = (
    "j00", "j03", "j02", "j16", "j08", "j24", "j23", "j13", "j29", "j05", "j06",
    "j25", "j21", "j31", "j04", "j30", "j26", "j15", "j18", "j27", "j28", "j07",
)
# The PR's party asset order differs from the SNES character sheet order after Kain.
# Verified against all fourteen PR Default_00 sprites and the ROM's battle poses.
FF4_PR_TO_SNES = (0, 1, 5, 2, 10, 3, 4, 6, 7, 8, 12, 13, 9, 11)
BATTLE_FRAMES = {
    "Default_00": 0, "Ready_00": 1, "SkillReady_00": 10,
    "SkillReady_01": 1, "SkillActivate_00": 4,
    "LeftAttack_00": 6, "LeftAttack_01": 5,
    "RightAttack_00": 4, "RightAttack_01": 5,
    "Damage_00": 7, "Dying_00": 3, "Down_00": 9, "Win_00": 8,
}
FIELD_FRAMES = {
    "Default_00": 0, "Default_01": 1, "LookDown_00": 0,
    "StandB_00": 2, "WalkB_00": 2, "WalkB_01": 3,
    "LookLeft_00": 4, "WalkL_00": 4, "WalkL_01": 5,
    "HandUp_00": 6, "HandUp_01": 6, "Down_00": 7,
}
# FF5's field sheet is laid out differently (checked in the emulator, 2026-12-03): tiles 0-3 down stand,
# 4-7 up stand, 8-11 left stand, 12-15 left stride. The down and up strides are no pictures of their own:
# the SNES draws the stand with its bottom two tiles swapped and h-flipped. (tile, h-flip) per 8x8 cell,
# top left, top right, bottom left, bottom right.
FF5_FIELD_TILES = {
    "Default_00": ((0, 0), (1, 0), (2, 0), (3, 0)), "Default_01": ((0, 0), (1, 0), (3, 1), (2, 1)),
    "LookDown_00": ((0, 0), (1, 0), (2, 0), (3, 0)),
    "StandB_00": ((4, 0), (5, 0), (6, 0), (7, 0)), "WalkB_00": ((4, 0), (5, 0), (6, 0), (7, 0)),
    "WalkB_01": ((4, 0), (5, 0), (7, 1), (6, 1)),
    "LookLeft_00": ((8, 0), (9, 0), (10, 0), (11, 0)), "WalkL_00": ((8, 0), (9, 0), (10, 0), (11, 0)),
    "WalkL_01": ((12, 0), (13, 0), (14, 0), (15, 0)),
}


def rom_bytes(game, source=None):
    source = Path(source) if source else DOWNLOADS / f"Final Fantasy {'IV' if game == 4 else 'V'}.zip"
    if source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as z:
            names = [n for n in z.namelist() if n.lower().endswith((".sfc", ".smc"))]
            if len(names) != 1:
                raise ValueError(f"{source}: expected one SNES ROM, found {names}")
            raw = z.read(names[0])
    else:
        raw = source.read_bytes()
    if len(raw) % 0x8000 == 0x200:
        raw = raw[0x200:]
    minimum = {4: 0x180000, 5: 0x280000}[game]
    if len(raw) < minimum:
        raise ValueError(f"{source}: ROM too small for FF{game}")
    return raw


def rgb(word):
    c = [(word >> s) & 31 for s in (0, 5, 10)]
    return tuple((x << 3) | (x >> 2) for x in c)


def palette(rom, at, count):
    return [rgb(struct.unpack_from("<H", rom, at + 2 * i)[0]) for i in range(count)]


def tile(rom, at, bpp):
    px = [0] * 64
    for y in range(8):
        a, b = rom[at + 2 * y:at + 2 * y + 2]
        c = rom[at + 16 + y] if bpp == 3 else rom[at + 16 + 2 * y]
        d = 0 if bpp == 3 else rom[at + 16 + 2 * y + 1]
        for x in range(8):
            bit = 7 - x
            px[y * 8 + x] = ((a >> bit) & 1) | (((b >> bit) & 1) << 1) | (((c >> bit) & 1) << 2) | (((d >> bit) & 1) << 3)
    return px


def image_from_tiles(rom, at, ids, pal, bpp, cols, width=16, height=24):
    out = Image.new("RGBA", (width, height))
    for n, ident in enumerate(ids):
        if ident < 0 or ident == 255:
            continue
        t = tile(rom, at + ident * (8 * bpp), bpp)
        ox, oy = (n % cols) * 8, (n // cols) * 8
        for y in range(8):
            for x in range(8):
                c = t[y * 8 + x]
                if c and ox + x < width and oy + y < height:
                    out.putpixel((ox + x, oy + y), (*pal[c], 255))
    return out


FF4_POSES = [
    (0, 1, 2, 3, 4, 5), (6, 7, 8, 9, 10, 11), (0, 1, 2, 3, 12, 13),
    (14, 15, 16, 17, 18, 19), (0, 1, 20, 3, 21, 13), (0, 1, 22, 23, 24, 25),
    (0, 26, 2, 27, 28, 29), (30, 31, 32, 33, 34, 35),
    (36, 37, 38, 39, 40, 41), (42, 43, 44, 45, 46, 47),
    (57, 58, 59, 60, 61, 62), (57, 58, 63, 60, 61, 62),
]
FF5_POSES = [
    (0, 1, 2, 3, 4, 5), (6, 7, 8, 9, 10, 11), (0, 1, 2, 3, 12, 13),
    (14, 15, 16, 17, 18, 19), (0, 1, 20, 3, 21, 13), (0, 1, 22, 23, 24, 25),
    (0, 26, 2, 27, 28, 29), (30, 31, 32, 33, 34, 35),
    (36, 37, 38, 39, 40, 41), (42, 43, 44, 45, 10, 11),
    (42, 43, 46, 47, 10, 11),
]


def battle_pose(rom, game, char, job, pose):
    if game == 4:
        offsets = (0xD0000, 0xD0800, 0xD1000, 0xD1800, 0xD2000, 0xD2800,
                   0xD3000, 0xD3800, 0xD4000, 0xD4800, 0xD5000, 0xD5800,
                   0xD6000, 0xD6800, 0xD7000, 0xD7600, 0xD7960)
        at = offsets[char]
        pal = palette(rom, 0xE7D00 + 32 * char, 16)
        ids = FF4_POSES[pose]
    else:
        at = 0x120000 + (char * 22 + job) * 0x600
        pal = palette(rom, 0x14A3C0 + (char * 22 + job) * 32, 16)
        ids = FF5_POSES[pose]
    canvas = Image.new("RGBA", (32, 32))
    if game == 4 and pose == 9:
        # FF IV's fallen sprite is three tiles across and two high. Drawing its
        # six tiles as an upright 2x3 pose separates the head from the body.
        img = image_from_tiles(rom, at, ids, pal, 4, 3, 24, 16)
        canvas.alpha_composite(img, (4, 16))
    else:
        img = image_from_tiles(rom, at, ids, pal, 4, 2)
        canvas.alpha_composite(img, (8, 8))
    return canvas


def field_pose(rom, game, char, pose, pal_id=None):
    if game == 4:
        at = 0xD8000 + char * 0x300
        pal_id = rom[0xAB2FA + char] if pal_id is None else pal_id
        pal = palette(rom, 0x68000 + 16 * pal_id, 8)
        bpp = 3
    else:
        at = 0x1AD800 + char * 0x800
        pal = palette(rom, 0x1FFC00 + 32 * (char if pal_id is None else pal_id), 16)
        bpp = 4
    if isinstance(pose, int):
        return image_from_tiles(rom, at, range(pose * 4, pose * 4 + 4), pal, bpp, 2, 16, 16)
    # (tile, h-flip) per cell, as FF5_FIELD_TILES
    out = Image.new("RGBA", (16, 16))
    for n, (ident, flip) in enumerate(pose):
        cell = image_from_tiles(rom, at + ident * (8 * bpp), (0,), pal, bpp, 1, 8, 8)
        if flip:
            cell = cell.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        out.alpha_composite(cell, ((n % 2) * 8, (n // 2) * 8))
    return out


def ff4_monster(rom, monster_id):
    """The ordinary FF4 monster graphic and size from its four byte graphics property."""
    a, pal_id, lo, hi = rom[0x7CA00 + (monster_id - 1) * 4:0x7CA04 + (monster_id - 1) * 4]
    if a & 0xC0:  # boss and character graphics use separate composition tables
        return None
    size_at = 0x6FF5E + (a & 0x3F) * 2
    w, h = rom[size_at:size_at + 2]
    if not (1 <= w <= 18 and 1 <= h <= 18):
        return None
    bank = (hi >> 4) & 7
    bpp = 3 if hi & 0x80 else 4
    at = 0x48000 + bank * 0x8000 + (((hi & 0x0F) << 8) | lo) * 8
    if at + w * h * (8 * bpp) > len(rom):
        return None
    pal = palette(rom, 0xE6E00 + pal_id * 16, 8)
    return image_from_tiles(rom, at, range(w * h), pal, bpp, w, w * 8, h * 8)


def ff5_monster(rom, monster_id):
    """FF5's small/large stencil gives the tile positions; property points to its packed tiles."""
    prop = rom[0x14B180 + monster_id * 5:0x14B185 + monster_id * 5]
    if len(prop) != 5 or prop == bytes(5):
        return None
    bpp = 3 if prop[0] & 0x80 else 4
    at = 0x150000 + (((prop[0] & 0x7F) << 8) | prop[1]) * 8
    pal_id = ((prop[2] & 3) << 8) | prop[3]
    pal = palette(rom, 0xED000 + pal_id * 16, 8 if bpp == 3 else 16)
    large = bool(prop[2] & 0x80)
    w = 16 if large else 8
    stencil_at = (0x10D334 if large else 0x10D004) + prop[4] * (32 if large else 8)
    mask = rom[stencil_at:stencil_at + (32 if large else 8)]
    if len(mask) != (32 if large else 8):
        return None
    out = Image.new("RGBA", (w * 8, w * 8))
    ident = 0
    for y in range(w):
        for x in range(w):
            b = mask[y * (w // 8) + x // 8]
            if not b & (0x80 >> (x % 8)):
                continue
            t = image_from_tiles(rom, at, [ident], pal, bpp, 1, 8, 8)
            out.alpha_composite(t, (x * 8, y * 8))
            ident += 1
    return out if ident else None


def ff5_lz(rom, at):
    """The FF5 0x800-byte ring LZ stream used by battle background graphics."""
    length = rom[at] | (rom[at + 1] << 8)
    at += 2
    ring = bytearray(0x800)
    cursor = 0x7DE
    out = bytearray()
    while len(out) < length:
        flags = rom[at]
        at += 1
        for bit in range(8):
            if flags & (1 << bit):
                value = rom[at]
                at += 1
                out.append(value)
                ring[cursor] = value
                cursor = (cursor + 1) & 0x7FF
            else:
                a, b = rom[at:at + 2]
                at += 2
                start = a | ((b & 0xE0) << 3)
                for n in range((b & 31) + 3):
                    value = ring[(start + n) & 0x7FF]
                    out.append(value)
                    ring[cursor] = value
                    cursor = (cursor + 1) & 0x7FF
            if len(out) >= length:
                break
    return bytes(out[:length])


def ff5_bg_layout(rom, at):
    """Expand the 32 by 20 battle tilemap from its RLE stream."""
    result = []
    while len(result) < 640:
        value = rom[at]
        at += 1
        if value != 0xFF:
            result.append(value)
            continue
        control, first, step = rom[at:at + 3]
        at += 3
        count = control & 0x3F
        if control & 0x80:
            result.extend([v for _ in range(count) for v in (first, step)])
        elif control & 0x40:
            result.extend((first - n * step) & 255 for n in range(count))
        else:
            result.extend((first + n * step) & 255 for n in range(count))
    return result[:640]


def ff5_bg_flips(rom, index):
    """Read one tile flip bit per tile, in the same order as the layout."""
    if index == 0xFF:
        return [False] * 640
    offset = struct.unpack_from("<H", rom, 0x14C736 + index * 2)[0]
    at = 0x140000 + offset
    flips = []
    while len(flips) < 640:
        value = rom[at]
        at += 1
        if value == 0:
            flips.extend([False] * (8 * (rom[at] or 256)))
            at += 1
        else:
            flips.extend(bool(value & (0x80 >> bit)) for bit in range(8))
    return flips[:640]


def ff5_background(rom, index):
    prop = rom[0x14BA21 + index * 8:0x14BA29 + index * 8]
    if len(prop) != 8 or prop[0] >= 21:
        return None
    ptr_bytes = rom[0x184196 + prop[0] * 3:0x184199 + prop[0] * 3]
    gfx_ptr = int.from_bytes(ptr_bytes, "little") - 0xC00000
    # Several backgrounds share one compressed block. The game's destination
    # pointer selects which part of the decompressed buffer becomes tile 0.
    dest = int.from_bytes(rom[0x184157 + prop[0] * 3:0x18415A + prop[0] * 3], "little")
    gfx = ff5_lz(rom, gfx_ptr)[dest - 0x7FC000:]
    pal1 = palette(rom, 0x14BB31 + prop[1] * 32, 16)
    pal2 = palette(rom, 0x14BB31 + prop[2] * 32, 16)
    ptr = struct.unpack_from("<H", rom, 0x14C86D + prop[3] * 2)[0]
    layout = ff5_bg_layout(rom, 0x140000 + ptr)
    hflip = ff5_bg_flips(rom, prop[4])
    vflip = ff5_bg_flips(rom, prop[5])
    if max(value & 0x7F for value in layout) * 32 + 32 > len(gfx):
        return None
    tiles = [tile(gfx, i * 32, 4) for i in range(min(128, len(gfx) // 32))]
    canvas = Image.new("RGB", (256, 160))
    for n, (value, flip_x, flip_y) in enumerate(zip(layout, hflip, vflip)):
        ident = value & 0x7F
        pal = pal2 if value & 0x80 else pal1
        pixels = tiles[ident]
        ox, oy = (n % 32) * 8, (n // 32) * 8
        for y in range(8):
            for x in range(8):
                tx = 7 - x if flip_x else x
                ty = 7 - y if flip_y else y
                canvas.putpixel((ox + x, oy + y), pal[pixels[ty * 8 + tx]])
    return canvas


def ff4_background(rom, index):
    prop = rom[0x6FCCB + index * 4:0x6FCCF + index * 4]
    if len(prop) != 4:
        return None
    ptr = struct.unpack_from("<H", rom, 0xB7DB4 + index * 2)[0]
    gfx = 0xE0000 + (ptr & 0x7FFF)
    pal = palette(rom, 0x7D200 + min(index, 22) * 32, 16)
    if prop[2] >= 7 or prop[0] >= 11:
        return None
    lower_at = 0xB7880 + prop[2] * 64
    lower = list(rom[lower_at:lower_at + 64])
    rows = lower * 9  # the SNES repeats this two-row strip across all 18 rows
    upper_at = 0xB6D80 + prop[0] * 256
    rows[:256] = rom[upper_at:upper_at + 256]
    if 0 < prop[1] < 11:
        middle_at = 0xB6D80 + prop[1] * 256
        rows[256:512] = rom[middle_at:middle_at + 256]
    canvas = Image.new("RGB", (256, 144), pal[0])
    for n, value in enumerate(rows):
        lower_row = n >= 256 and (prop[1] == 0 or n >= 512)
        ident = (value & 0x3F) + (prop[3] if lower_row else 0)
        if ident >= 40:
            continue
        pixels = tile(rom, gfx + ident * 24, 3)
        ox, oy = (n % 32) * 8, (n // 32) * 8
        for y in range(8):
            for x in range(8):
                ix = 7 - x if index == 16 else x
                iy = 7 - y if value & 0x80 else y
                color = pixels[iy * 8 + ix] + (8 if value & 0x40 else 0)
                canvas.putpixel((ox + x, oy + y), pal[color])
    return canvas


def stage_background(native):
    """Place native art in a centered 4:3 battle window, with square, crisp pixels."""
    stage_width, top = 288, 20
    scale = stage_width / native.width
    width, height = round(native.width * scale), round(native.height * scale)
    picture = native.resize((width, height), Image.Resampling.NEAREST)
    canvas = Image.new("RGB", (512, 256))
    canvas.paste(picture, ((512 - width) // 2, top))
    return canvas


# PR reorders FF IV's scenes, and FF V inserts/duplicates several scenes. These
# are asset-name numbers, not master-table row IDs. None means a scripted scene
# without a static SNES picture we can faithfully replace (keep the PR art).
BG_SOURCES = {
    4: {
        1: 1, 2: 5, 3: 10, 4: 8, 5: 2, 6: 3, 7: 9, 8: 16,
        9: 5, 10: 12, 11: 12, 12: 14, 13: 6, 14: 15,
        16: 7, 17: 4, 18: 17, 19: 13, 20: 13, 21: 11,
        22: 16, 23: None, 24: 5,
    },
    5: {
        1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 8: 8,
        9: 9, 10: 10, 11: 11, 12: 12, 13: 13, 14: 14,
        15: 16, 16: 17, 17: 18, 18: 19, 19: 20, 20: 21,
        21: 22, 22: 23, 23: 24, 24: 25, 25: 26, 26: 27,
        27: 28, 28: 29, 29: 30, 30: 31, 31: None, 32: 34,
        33: 12, 34: 16, 35: 21, 36: 14, 37: 20,
    },
}


def background_assets(game):
    table = (ROOT / "build" / f"ff{game}_extract" / "master" / "Assets" / "GameAssets" /
             "Serial" / "Data" / "Master" / "battle_background_asset.csv")
    with table.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def backgrounds(game, output=None, source=None):
    rom = rom_bytes(game, source)
    out = Path(output) if output else ROOT / "build" / f"snes_art_bundle_ff{game}"
    out.mkdir(parents=True, exist_ok=True)
    draw = ff4_background if game == 4 else ff5_background
    names = {int(row["asset_name"].rsplit("_", 1)[-1]) for row in background_assets(game)}
    mapping = BG_SOURCES[game]
    if names != set(mapping):
        raise ValueError(f"FF{game} background mapping needs review: missing {sorted(names - set(mapping))}, stale {sorted(set(mapping) - names)}")
    for old in out.glob(f"g_bg_ff{game}_*.png"):
        old.unlink()
    count = 0
    for pr_number, snes_number in sorted(mapping.items()):
        if snes_number is None:
            continue
        native = draw(rom, snes_number - 1)
        if native is None:
            raise ValueError(f"FF{game} PR background {pr_number} maps to undecodable SNES background {snes_number}")
        stage_background(native).save(out / f"g_bg_ff{game}_{pr_number:02d}.png")
        count += 1
    print(f"FF{game}: {count} battle backgrounds -> {out}")


def monster_assets(game):
    root = ROOT / "build" / f"ff{game}_extract" / "master" / "Assets" / "GameAssets" / "Serial" / "Data" / "Master"
    with (root / "monster_asset.csv").open(newline="", encoding="utf-8") as f:
        assets = {int(row["id"]): row for row in csv.DictReader(f)}
    with (root / "monster.csv").open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            asset = assets.get(int(row["monster_asset_id"]))
            if asset:
                match = re.search(r"_(\d+)$", row["mes_id_name"])
                if match:
                    yield int(match.group(1)), asset


def match_monsters(source, group="mn_ff5_001", variant="c00"):
    """Diagnostic: rank FF5 ROM monsters by the PR sprite's silhouette."""
    import numpy as np
    import pr_images
    rom = rom_bytes(5, source)
    path = next(bundles(5).glob(f"{group}_assets_all_*.bundle"))
    w, h, raw = pr_images.textures(str(path))[f"{group}_{variant}".upper()]
    target = Image.frombytes("RGBA", (w, h), raw)
    def mask(img):
        box = img.getbbox()
        if not box:
            return np.zeros((40, 40), dtype=bool)
        img = img.crop(box)
        # Keep the aspect ratio and center it, then compare occupied pixels.
        ratio = min(40 / img.width, 40 / img.height)
        size = (max(1, round(img.width * ratio)), max(1, round(img.height * ratio)))
        small = img.resize(size, Image.Resampling.NEAREST)
        canvas = Image.new("RGBA", (40, 40))
        canvas.alpha_composite(small, ((40 - size[0]) // 2, (40 - size[1]) // 2))
        return np.asarray(canvas)[:, :, 3] > 0
    tm = mask(target)
    ranked = []
    for i in range(1, 385):
        try:
            pic = ff5_monster(rom, i)
        except (IndexError, struct.error):
            continue
        if pic is None:
            continue
        pm = mask(pic)
        intersection = (pm & tm).sum()
        union = (pm | tm).sum()
        if union:
            ranked.append((intersection / union, i, pic.getbbox()))
    print(f"{group}_{variant}: " + ", ".join(f"{i}:{score:.3f}:{box}" for score, i, box in sorted(ranked, reverse=True)[:20]))


def ff5_matcher(rom):
    """Match PR redraws to their SNES originals using outline, size and palette."""
    import numpy as np
    import pr_images

    def normalized(img):
        box = img.getbbox()
        if not box:
            return None
        cropped = img.crop(box)
        ratio = min(40 / cropped.width, 40 / cropped.height)
        size = (max(1, round(cropped.width * ratio)), max(1, round(cropped.height * ratio)))
        small = cropped.resize(size, Image.Resampling.NEAREST)
        canvas = Image.new("RGBA", (40, 40))
        canvas.alpha_composite(small, ((40 - size[0]) // 2, (40 - size[1]) // 2))
        return np.asarray(canvas).astype(np.int16), cropped

    candidates = []
    for i in range(1, 385):
        try:
            pic = ff5_monster(rom, i)
        except (IndexError, struct.error):
            continue
        if pic is None:
            continue
        result = normalized(pic)
        if result:
            array, cropped = result
            candidates.append((i, array, cropped))
    masks = np.stack([(a[:, :, 3] > 0).reshape(-1).astype(np.float32) for _, a, _ in candidates])
    pixels = masks.sum(axis=1)
    cache = {}

    def find(group, variant):
        if group not in cache:
            path = next(bundles(5).glob(f"{group.lower()}_assets_all_*.bundle"))
            cache[group] = pr_images.textures(str(path))
        data = cache[group].get(f"{group}_{variant}")
        if data is None:
            return None
        w, h, raw = data
        result = normalized(Image.frombytes("RGBA", (w, h), raw))
        if not result:
            return None
        target, cropped = result
        tm = (target[:, :, 3] > 0).reshape(-1).astype(np.float32)
        intersection = masks @ tm
        union = pixels + tm.sum() - intersection
        iou = intersection / np.maximum(union, 1)
        ranked = np.argpartition(iou, -min(16, len(iou)))[-min(16, len(iou)):]
        best = None
        for j in ranked:
            ident, candidate, picture = candidates[j]
            both = (candidate[:, :, 3] > 0) & (target[:, :, 3] > 0)
            if not both.any():
                continue
            mse = np.mean((candidate[:, :, :3][both].astype(float) - target[:, :, :3][both].astype(float)) ** 2)
            size_err = abs(picture.width - cropped.width) / max(picture.width, cropped.width)
            size_err += abs(picture.height - cropped.height) / max(picture.height, cropped.height)
            score = float(iou[j]) - mse / 25000 - size_err * 0.12
            if best is None or score > best[0]:
                best = (score, float(iou[j]), ident, picture)
        return best if best and best[1] >= 0.55 else None
    return find


def sheet(game, source, out):
    rom = rom_bytes(game, source)
    n = 13 if game == 4 else 5
    canvas = Image.new("RGB", (1030, n * 76), (32, 32, 42))
    draw = ImageDraw.Draw(canvas)
    for char in range(n):
        draw.text((4, char * 76 + 10), f"{game} #{char + 1}", fill="white")
        for p in range(8 if game == 4 else 16):
            f = field_pose(rom, game, char, p)
            canvas.paste(f.resize((32, 32), Image.Resampling.NEAREST), (75 + p * 36, char * 76), f.resize((32, 32), Image.Resampling.NEAREST))
            if char == 0:
                draw.text((75 + p * 36, 40), str(p), fill="white")
        for p in range(11):
            b = battle_pose(rom, game, char, 0, p)
            canvas.paste(b, (665 + p * 32, char * 76), b)
            if char == 0:
                draw.text((665 + p * 32, 40), str(p), fill="white")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    print(out)


def jobs(source, out):
    import pr_images
    rom = rom_bytes(5, source)
    canvas = Image.new("RGB", (22 * 42, 120), (32, 32, 42))
    draw = ImageDraw.Draw(canvas)
    bundles = INSTALL / "FINAL FANTASY V PR" / "FINAL FANTASY V_Data" / "StreamingAssets" / "aa" / "StandaloneWindows64"
    groups = []
    for path in sorted(bundles.glob("bc_ff5_p001_j??_assets_all_*.bundle")):
        group = path.name.split("_assets_all_")[0]
        groups.append((group, path))
    for i in range(22):
        img = battle_pose(rom, 5, 0, i, 0)
        img = img.resize((42, 42), Image.Resampling.NEAREST)
        canvas.paste(img, (i * 42, 17), img)
        draw.text((i * 42 + 8, 0), str(i), fill="white")
    for i, (group, path) in enumerate(groups):
        frames = pr_images.textures(str(path))
        if "Default_00" not in frames:
            continue
        w, h, raw = frames["Default_00"]
        img = Image.frombytes("RGBA", (w, h), raw).resize((42, 42), Image.Resampling.NEAREST)
        canvas.paste(img, (i * 42, 78), img)
        draw.text((i * 42 + 5, 62), group[-3:], fill="white")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    print(out)


def match_jobs(source):
    import numpy as np
    import pr_images
    from scipy.optimize import linear_sum_assignment
    rom = rom_bytes(5, source)
    bundles = INSTALL / "FINAL FANTASY V PR" / "FINAL FANTASY V_Data" / "StreamingAssets" / "aa" / "StandaloneWindows64"
    groups = [(p.name.split("_assets_all_")[0], p) for p in sorted(bundles.glob("bc_ff5_p001_j??_assets_all_*.bundle"))]
    snes = [np.asarray(battle_pose(rom, 5, 0, i, 0)) for i in range(22)]
    pr = [np.frombuffer(pr_images.textures(str(path))["Default_00"][2], np.uint8).reshape(32, 32, 4)
          for _, path in groups]
    scores = np.zeros((22, 22))
    for i, a in enumerate(snes):
        am = a[:, :, 3] > 0
        for j, b in enumerate(pr):
            bm = b[:, :, 3] > 0
            best = 0
            for dy in range(-3, 4):
                for dx in range(-3, 4):
                    shifted = np.roll(np.roll(am, dy, 0), dx, 1)
                    both = (shifted & bm).sum()
                    union = (shifted | bm).sum()
                    best = max(best, both / union if union else 0)
            scores[i, j] = best
    ii, jj = linear_sum_assignment(-scores)
    for i, j in zip(ii, jj):
        alternatives = sorted(range(22), key=lambda k: -scores[i, k])[:3]
        print(f"SNES job {i:2d} -> {groups[j][0][-3:]} IoU {scores[i,j]:.3f}; best " +
              ", ".join(f"{groups[k][0][-3:]}:{scores[i,k]:.3f}" for k in alternatives))


def match_field_pal(source):
    import numpy as np
    import pr_atlas
    rom = rom_bytes(5, source)
    bundles = INSTALL / "FINAL FANTASY V PR" / "FINAL FANTASY V_Data" / "StreamingAssets" / "aa" / "StandaloneWindows64"
    for char in range(5):
        path = next(bundles.glob(f"mo_ff5_p{char + 1:03d}_c00_assets_all_*.bundle"))
        w, h, raw = pr_atlas.frames(str(path))["Default_00"]
        pr = np.frombuffer(raw, np.uint8).reshape(h, w, 4).astype(float)
        results = []
        for pal in range(32):
            sn = np.asarray(field_pose(rom, 5, char, 0, pal)).astype(float)
            mask = (sn[:, :, 3] > 0) & (pr[:, :, 3] > 0)
            if not mask.any():
                continue
            # Compare at the same pixel, but let the redraw differ by weighting prominent colours.
            err = ((sn[:, :, :3] - pr[:, :, :3]) ** 2).sum(axis=2)[mask].mean()
            results.append((err, pal))
        print(f"FF5 field p{char + 1}: " + ", ".join(f"pal {p}: {e:.0f}" for e, p in sorted(results)[:6]))


def bundles(game):
    numeral = {1: "", 2: " II", 3: " III", 4: " IV", 5: " V"}[game]
    return INSTALL / f"FINAL FANTASY{numeral} PR" / f"FINAL FANTASY{numeral}_Data" / "StreamingAssets" / "aa" / "StandaloneWindows64"


def pack(game, source, out):
    """Make a game-specific ArtSwap folder from the SNES ROM and the PR's frame metadata."""
    import snes_art  # the kit's Unity Sprite metadata reader
    import pr_atlas
    rom = rom_bytes(game, source)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    base = bundles(game)
    sprites, atlases = {}, {}
    sprite_sources, atlas_sources = {}, {}

    def entry(png, rect, pivot, preload=False):
        value = {"png": png, "rect": list(rect), "pivot": list(pivot)}
        if preload:
            value["preload"] = True
        return value

    if game == 4:
        groups = [(f"bc_ff4_p{i:03d}", FF4_PR_TO_SNES[i - 1], 0) for i in range(1, 15)]
    else:
        groups = []
        for p in range(1, 6):
            for job, suffix in enumerate(SNES_JOB_TO_GROUP):
                group = f"bc_ff5_p{p:03d}_{suffix}"
                if next(base.glob(f"{group}_assets_all_*.bundle"), None):
                    groups.append((group, p - 1, job))
    for group, char, job in groups:
        path = next(base.glob(f"{group}_assets_all_*.bundle"), None)
        if path is None:
            continue
        frames = snes_art._sprite_rects(str(path))
        for name, (w, h, pivot) in frames.items():
            pose = BATTLE_FRAMES.get(name)
            if pose is None or w != 32 or h != 32:
                continue
            pic = battle_pose(rom, game, char, job, pose)
            if pic.getbbox() is None:
                continue
            png = f"b_{group}_{name}.png".lower()
            pic.save(out / png)
            address = f"Assets/GameAssets/Serial/Res/Chara/Battle/{group.upper()}/{name}"
            sprites[address] = entry(png, (0, 0, 32, 32), pivot, True)
            sprite_sources[address] = {"kind": "party_battle", "snes_character": char, "snes_job": job, "snes_pose": pose}

    for i in range(1, 15 if game == 4 else 6):
        group = f"mo_ff{game}_p{i:03d}_c00"
        path = next(base.glob(f"{group}_assets_all_*.bundle"), None)
        if path is None:
            continue
        frames = pr_atlas.sprites(str(path))
        poses = FF5_FIELD_TILES if game == 5 else FIELD_FRAMES
        items = [(name, poses[name], info["pivot"]) for name, info in frames.items()
                 if name in poses and info["rect"][2:4] == [16, 16]]
        if not items:
            continue
        items.sort()
        rows = (len(items) + 7) // 8
        atlas = Image.new("RGBA", (128, rows * 16))
        entries = {}
        png = f"f_{group}.png"
        for n, (name, pose, pivot) in enumerate(items):
            x, y = (n % 8) * 16, (n // 8) * 16
            char = FF4_PR_TO_SNES[i - 1] if game == 4 else i - 1
            pic = field_pose(rom, game, char, pose, 0 if game == 5 else None)
            if pic.getbbox() is None:
                continue
            atlas.alpha_composite(pic, (x, y))
            entries[name] = entry(png, (x, y, 16, 16), pivot)
            atlas_sources[f"{group.upper()}/{name}"] = {"kind": "party_field", "snes_character": char,
                                                       "snes_pose": pose, "snes_palette": 0 if game == 5 else None}
        atlas.save(out / png)
        atlases[group.upper()] = entries

    # FF4's original had no separate menu portraits; use its battle sprite as the
    # menu portrait, as the SNES menus did. FF5 has no FA_FF5 portrait groups.
    if game == 4:
        for i in range(1, 15):
            group = f"fa_ff4_p{i:03d}"
            path = next(base.glob(f"{group}_assets_all_*.bundle"), None)
            if path is None:
                continue
            names = snes_art._sprite_rects(str(path))
            if "Default_00" not in names:
                continue
            char = FF4_PR_TO_SNES[i - 1]
            pic = battle_pose(rom, 4, char, 0, 0)
            png = f"p_{group}.png"
            pic.save(out / png)
            address = f"Assets/GameAssets/Serial/Res/Chara/Face/{group.upper()}/Default_00"
            sprites[address] = entry(png, (0, 0, 32, 32), names["Default_00"][2], True)
            sprite_sources[address] = {"kind": "menu_portrait", "snes_character": char,
                                       "snes_job": 0, "snes_pose": 0}

    # The PR master table retains each monster's original order and its chosen
    # color variant. Map that row to the SNES graphic property in the same order.
    drawn = 0
    matcher = ff5_matcher(rom) if game == 5 else None
    low = []
    for monster_id, asset in monster_assets(game):
        if game == 4 and monster_id > 256:
            continue
        group, variant = asset["group_name"].upper(), asset["asset_name"].upper()
        name = f"{group}_{variant}"
        address = f"Assets/GameAssets/Serial/Res/Battle/Monster/{group}/{name}"
        if address in sprites:
            continue
        path = next(base.glob(f"{group.lower()}_assets_all_*.bundle"), None)
        if path is None:
            continue
        metadata = snes_art._sprite_rects(str(path)).get(name)
        if metadata is None:
            continue
        if game == 4:
            try:
                pic = ff4_monster(rom, monster_id)
            except (IndexError, struct.error):
                continue
            source = {"kind": "enemy", "snes_monster": monster_id, "match": "master_order"}
        else:
            match = matcher(group, variant)
            if match is None:
                continue
            _, similarity, snes_id, pic = match
            if similarity < 0.70:
                low.append((name, snes_id, round(similarity, 2)))
                continue
            source = {"kind": "enemy", "snes_monster": snes_id, "match": "outline_color",
                      "similarity": round(float(similarity), 3)}
        if pic is None:
            continue
        png = f"m_{name.lower()}.png"
        pic.save(out / png)
        sprites[address] = entry(png, (0, 0, pic.width, pic.height), metadata[2], True)
        sprite_sources[address] = source
        drawn += 1

    art = {"sprites": sprites, "atlases": atlases}
    (out / "art.json").write_text(json.dumps(art, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    source_map = {"game": f"FF{game}", "sprites": sprite_sources, "atlases": atlas_sources,
                  "backgrounds": {f"BG_FF{game}_{n:02d}": b for n, b in BG_SOURCES[game].items()},
                  "background_fallbacks": ({"BG_FF4_23": "Zeromus scripted scene has no static PR texture"}
                                           if game == 4 else {"BG_FF5_31": "scripted scene has no static PR texture"}),
                  "enemy_fallbacks": [{"pr": name, "candidate": snes_id, "similarity": score}
                                      for name, snes_id, score in low],
                  "tiles": {"atlas_sources": "tile_source_map.json"}}
    if set(sprite_sources) != set(sprites) or len(atlas_sources) != sum(len(a) for a in atlases.values()):
        raise ValueError(f"FF{game} visual sources do not cover the generated art")
    (out / "source_map.json").write_text(json.dumps(source_map, separators=(", ", ":"), sort_keys=True),
                                         encoding="utf-8")
    print(f"FF{game}: {len(sprites)} sprites ({drawn} monsters), {len(atlases)} field atlases -> {out}")
    if low:
        print(f"FF{game}: {len(low)} weaker monster matches: {low[:30]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("game", type=int, choices=(4, 5))
    ap.add_argument("command", choices=("sheet", "jobs", "match-jobs", "match-field-pal", "match-monsters", "pack", "backgrounds"))
    ap.add_argument("output", nargs="?")
    ap.add_argument("--rom")
    args = ap.parse_args()
    if args.command == "pack":
        pack(args.game, args.rom, args.output)
    elif args.command == "backgrounds":
        backgrounds(args.game, args.output, args.rom)
    elif args.command == "match-field-pal":
        match_field_pal(args.rom)
    elif args.command == "match-jobs":
        match_jobs(args.rom)
    elif args.command == "match-monsters":
        match_monsters(args.rom, args.output or "mn_ff5_001")
    elif args.command == "jobs":
        if args.game != 5:
            raise ValueError("jobs is for FF5")
        jobs(args.rom, args.output)
    else:
        sheet(args.game, args.rom, args.output)


if __name__ == "__main__":
    main()
