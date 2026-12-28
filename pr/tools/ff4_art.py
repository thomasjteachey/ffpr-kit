"""FF IV: a SNES mod's own monster pictures as the Pixel Remaster's (kit; the FF IV side of port_sprites.py).

    python tools/ff4_art.py MOD.sfc sheet OUT.png     # what every changed slot becomes (dev PC)
    import ff4_art
    ff4_art.port(port), ff4_art.write(port, own)       # port_ff4's stages: the tables, then <port>/art (art_folder)

The PR's FF IV monsters are the SNES pictures redrawn at their size: one image pixel per SNES pixel, the image the
SNES picture's whole tile box, standing on its bottom edge. So a slot of the mod is
    same      its own vanilla picture in its own colors: nothing to do
    asset     another vanilla monster's picture in that one's colors: that monster's monster_asset
    recolor   a vanilla picture in other colors
    new       tiles vanilla doesn't have
The last two are drawn from the mod's own pixels (no game art is read or written), each an image group of its own
(mn_ff4_s<slot>, a monster_asset row 2000 + slot), served from <port>/art by the kit's ArtSwap. A group without a shadow
key has no shadow in battle; SNES pictures bring their own.

Where the tables are is asked of the ROM's code (SITES: the instructions of vanilla's battle graphics code that load
them), so a mod that moved its pictures into added banks reads right.
"""
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snes_disasm as D  # noqa: E402
from art_folder import ASSET_BASE, ArtFolder  # noqa: E402

# the loads of btlgfx/ppu.asm: LoadMonsterGfx, DrawBoss, LoadMonsterPal (and LoadCharPal for the enemy characters)
SITES = {"properties": 0x028F16, "boss": 0x028BE4, "size": 0x028FDB, "boss_map": 0x028C88, "palette": 0x02916B,
         "character_palette": 0x0291C4}
BANK = 0x02901B                         # ADC #bank of the first picture bank
SLOTS = 224                             # monster pictures; the rest of the 256 records are the summons' and enemy characters'
BOSS, CHARACTER = 0x80, 0x40
SIZES = 0x3F
KEY = "c00"


class PictureError(ValueError):
    pass


def rgb(word):
    """A SNES color as the PR's art has it: 5 bits widened to 8."""
    return tuple((word >> s & 31) << 3 | (word >> s & 31) >> 2 for s in (0, 5, 10))


def tile_pixels(t, bpp):
    """The 64 palette indexes of a 3 or 4bpp tile."""
    px = []
    for y in range(8):
        p = [t[2 * y], t[2 * y + 1]] + ([t[16 + 2 * y], t[17 + 2 * y]] if bpp == 4 else [t[16 + y], 0])
        px += [sum((p[k] >> b & 1) << k for k in range(4)) for b in range(7, -1, -1)]
    return px


class Picture:
    """A monster's picture: w x h pixels as palette indexes (0 = clear), its colors, and what identifies it."""

    def __init__(self, kind, w, h, px, colors, at):
        self.kind, self.w, self.h, self.px, self.colors, self.at = kind, w, h, px, colors, at

    def shape(self):
        return self.w, self.h, bytes(self.px)

    def used(self):
        return tuple(sorted(set(self.px) - {0}))

    def look(self):
        """The colors that are on it."""
        return tuple((k, self.colors[k]) for k in self.used())

    def rgba(self):
        table = [b"\0\0\0\0"] + [bytes(c) + b"\xff" for c in self.colors[1:]]
        return b"".join(table[v] for v in self.px)


class Pictures:
    """The monster pictures of an FF IV ROM (US), read where its battle code reads them."""

    def __init__(self, data):
        self.rom = D.Rom(data, "lorom")
        self.data = self.rom.data
        self.at = {}
        for name, site in SITES.items():
            o = self.rom.offset(site)
            if self.data[o] != 0xBF:
                raise PictureError(f"{name}: the instruction at {site:06X} is {self.data[o]:02X}, not a load")
            self.at[name] = int.from_bytes(self.data[o + 1:o + 4], "little")
        o = self.rom.offset(BANK)
        if self.data[o] != 0x69:
            raise PictureError(f"the picture bank: the instruction at {BANK:06X} is {self.data[o]:02X}, not ADC #")
        self.bank = self.data[o + 1]

    def bytes(self, addr, n):
        o = self.rom.offset(addr)
        if o is None:
            raise PictureError(f"{addr:06X} is not in the ROM")
        return self.data[o:o + n]

    def colors(self, table, index, size, count):
        raw = self.bytes(self.at[table] + index * size, count * 2)
        return [rgb(int.from_bytes(raw[2 * k:2 * k + 2], "little")) for k in range(count)]

    def tiles(self, addr, bpp, numbers):
        """{tile number: 64 palette indexes}"""
        out, o = {}, self.rom.offset(addr)
        for n in numbers:
            at = o + n * 8 * bpp
            t = self.data[at:at + 8 * bpp]
            if len(t) < 8 * bpp:
                raise PictureError(f"tile {n} of the picture at {addr:06X} is past the ROM's end")
            out[n] = tile_pixels(t, bpp)
        return out

    def boss_cells(self, index, count):
        """Which tile each of a boss picture's cells shows (None: clear), as DrawBoss unpacks it: FF a clear cell,
        FE n a run of n."""
        raw = self.at["boss_map"]
        ptr = int.from_bytes(self.bytes(raw + 2 * index, 2), "little")
        at, cells, run = raw & 0xFF0000 | ptr, [], 0
        while len(cells) < count:
            if run:
                run -= 1
                cells.append(None)
                continue
            v = self.bytes(at, 1)[0]
            at += 1
            if v == 0xFE:
                run = (self.bytes(at, 1)[0] - 1) & 0xFF
                at += 1
                cells.append(None)
            else:
                cells.append(None if v == 0xFF else v)
        return cells

    def picture(self, i):
        """Slot i's Picture, or None for an enemy character (a party member's battle sprite)."""
        a, pal, lo, hi = self.bytes(self.at["properties"] + 4 * i, 4)
        if a & CHARACTER:
            return None
        bpp = 3 if hi & 0x80 else 4
        addr = (self.bank + (hi >> 4 & 7)) << 16 | 0x8000 + ((hi & 0x0F) << 8 | lo) * 8
        if a & BOSS:
            rec = self.bytes(self.at["boss"] + 5 * (a & 0x3F), 5)
            w, h = self.bytes(self.at["size"] + 2 * (rec[1] & SIZES), 2)
            pal, cells = rec[2], self.boss_cells(rec[4], w * h)
        else:
            w, h = self.bytes(self.at["size"] + 2 * (a & SIZES), 2)
            cells = list(range(w * h))
        tiles = self.tiles(addr, bpp, sorted({c for c in cells if c is not None}))
        px = bytearray(w * h * 64)
        for k, c in enumerate(cells):
            if c is None:
                continue
            x0, y0, t = k % w * 8, k // w * 8, tiles[c]
            for y in range(8):
                row = (y0 + y) * w * 8 + x0
                px[row:row + 8] = bytes(t[8 * y:8 * y + 8])
        return Picture("boss" if a & BOSS else "normal", w * 8, h * 8, bytes(px),
                       self.colors("palette", pal, 16, 16), addr)


def verdicts(mod, van, slots=SLOTS):
    """{slot: (what, vanilla slot or None, the mod's Picture)}: what as in the module's text. An enemy character is left
    out."""
    vans = {i: p for i in range(slots) if (p := van.picture(i))}
    by_shape = collections.defaultdict(list)
    for i, p in vans.items():
        by_shape[p.shape()].append(i)
    out = {}
    for i in range(slots):
        p = mod.picture(i)
        if p is None:
            continue
        like = by_shape.get(p.shape(), [])
        exact = [j for j in like if vans[j].look() == p.look()]
        if i in exact:
            out[i] = "same", i, p
        elif exact:
            out[i] = "asset", exact[0], p
        elif like:
            # its own shape first, then the one whose colors are nearest
            far = lambda j: sum(abs(a - b) for (_, c), (_, d) in zip(vans[j].look(), p.look()) for a, b in zip(c, d))  # noqa: E731
            out[i] = "recolor", min(like, key=lambda j: (far(j), j != i)), p
        else:
            out[i] = "new", None, p
    return out


def group_of(slot):
    return f"mn_ff4_s{slot:03d}"


def port(port):
    """port_ff4's stage: the monster and monster_asset rows that show the mod's pictures. Returns {slot: Picture} for
    write(), the ones drawn from the mod's own pixels."""
    base_mon, base_asset = port.gd.table("monster"), port.gd.table("monster_asset")
    mon, assets = port.mm.table("monster"), port.mm.table("monster_asset")
    own, done = {}, collections.Counter()

    def shows(j):
        """The PR's own monster_asset id of vanilla slot j, or None."""
        r = base_mon.rows.get(port.idm.monster(j))
        return int(r["monster_asset_id"]) if r else None
    for i, (what, j, p) in sorted(verdicts(Pictures(port.mod.img.data), Pictures(port.van.img.data)).items()):
        pid = port.monster_row(i)
        if pid is None:
            if what != "same":
                port.skip(f"monster {i}: no PR row for its picture ({what})")
        elif what in ("same", "asset") and shows(j) is not None:
            mon.set(pid, "monster_asset_id", shows(j))
            done["asset"] += what == "asset"
        else:
            aid = ASSET_BASE + i
            if aid in assets.rows:
                raise PictureError(f"monster_asset {aid} is taken")
            assets.add({"group_name": group_of(i), "asset_name": KEY}, copy_of=next(iter(base_asset.rows)), id=aid)
            mon.set(pid, "monster_asset_id", aid)
            own[i] = p
            done[what] += 1
    port.report["pictures"] = dict(done)
    port.log(f"monster pictures: {done['new']} new, {done['recolor']} in new colors, {done['asset']} another monster's")
    return own


def write(port, own):
    """The pictures port() gave rows, and their bestiary thumbnails, into <port>/art."""
    if not own:
        return
    out = ArtFolder(os.path.join(port.out, "art"), standalone_battle=True)
    for i, p in own.items():
        out.monster(i, group_of(i), {}, p.w, p.h, p.rgba(), key=f"{group_of(i)}_{KEY}".upper())
    out.save()


def sheet(mod, van, path):
    """A contact sheet of every changed slot, PIL only here."""
    from PIL import Image, ImageDraw
    found = [(i, v) for i, v in sorted(verdicts(mod, van).items()) if v[0] != "same"]
    cols, cell = 9, (160, 150)
    im = Image.new("RGB", (cols * cell[0], (len(found) + cols - 1) // cols * cell[1]), (70, 90, 110))
    draw = ImageDraw.Draw(im)
    for n, (i, (what, j, p)) in enumerate(found):
        x, y = n % cols * cell[0], n // cols * cell[1]
        pic = Image.frombytes("RGBA", (p.w, p.h), p.rgba())
        im.paste(pic, (x + 4, y + 14), pic)
        draw.text((x + 4, y), f"{i} {what} {j if j is not None else ''} {p.w}x{p.h}")
    im.save(path)


def main():
    import argparse
    import ff4snes as F4
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("rom")
    ap.add_argument("command", choices=("sheet",))
    ap.add_argument("out")
    a = ap.parse_args()
    sheet(Pictures(open(a.rom, "rb").read()), Pictures(open(F4.vanilla_rom_path(), "rb").read()), a.out)


if __name__ == "__main__":
    main()
