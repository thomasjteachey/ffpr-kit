"""An FF IV mod's maps on the Pixel Remaster (the FF IV counterpart of tools/mod_maps.py): what it changed on vanilla's
maps, and its changed rooms redrawn with the PR's own tiles (docs/porter.md "Maps").

    .venv/Scripts/python tools/ff4_maps.py MOD.sfc                    # what changed, per map
    .venv/Scripts/python tools/ff4_maps.py MOD.sfc --build OUT        # also patch the PR rooms into a Magicite folder
    .venv/Scripts/python tools/ff4_maps.py eval                        # how well vanilla's own rooms come back

port_ff4.py runs the same step (port_maps).

1. Reading (FF IV's own formats; addresses from the disassembly's asset list, found where the mod's field code reads
   them, ff4_events.relocated): map properties (13 bytes: layout 1 = byte 1, layout 2 = byte 8, both + 256 when
   byte 10 bit 0 is set, tileset = byte 2 & 0x0F, fill tile = byte 4 & 0x7F), layouts (32 x 32 cells, RLE: a byte
   with bit 7 set repeats its low 7 bits next byte + 1 times; maps' layouts 256+ in the next bank) and the tileset's
   tile properties (128 x 2 bytes: passability, flags).
2. `diff`: per map 0-382, `same`, `cells` (some cells redrawn on the same tileset) or `room` (another tileset or
   layout). Records (NPCs, triggers) are the event VM's (ff4_events).
3. Learning: every vanilla SNES map the alignment ties to a PR room (data/snes_tile_alignment_ff4.json) teaches which
   PR tile stack (Bottom, Ground, Upper, Ceil) and collision the PR drew for each SNES cell: by (tileset, BG1 cell)
   with its four neighbours, then with BG2, then alone (snes_rooms.Tiles, the FF6 builder's learner: the PR side is
   the same engine's).
4. Building: a changed map keeps its PR room (the PR's redraw: its art, not SNES art) and gets the changed cells'
   stacks and collision (snes_rooms.patch_map: tilemap and collision under the port's Magicite folder). A cell with
   no learned stack keeps the PR's and is counted as unknown. A room with no PR counterpart is listed, not built.
Nothing of the ROM is stored: the patched files are the PR's own JSON with PR tile references.
"""
import argparse
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff4_events as E  # noqa: E402
import ff4snes as F4  # noqa: E402

PR = os.path.dirname(HERE)
MAPS = 383
PROPS, LAYOUTS, TILEPROPS = 0x159C84, 0x178000, 0x148E00


def use_ff4():
    """Point the PR-side helpers (prdata, snes_maps, snes_rooms) at FF IV's vanilla PR data."""
    import prdata as P
    import snes_maps as SM
    import snes_rooms as R
    if getattr(P, "VANILLA", None) != E.GAME_DIR:
        P.VANILLA = E.GAME_DIR
        SM._tilemaps = None
        R._cells_cache.clear()
        R._samples.clear()
        R._textures.clear()
        getattr(SM, "_walkable", {}).clear()
    return SM, R


class Maps:
    """One FF IV ROM's maps."""

    def __init__(self, data, vanilla=None):
        van = vanilla if vanilla is not None else data
        self.data = data
        self.props_at = E.lorom(E.relocated(data, van, PROPS))
        self.layouts_at = E.lorom(E.relocated(data, van, LAYOUTS))
        self.tileprops_at = E.lorom(E.relocated(data, van, TILEPROPS))
        self._layouts = {}

    def props(self, m):
        return bytes(self.data[self.props_at + 13 * m:self.props_at + 13 * m + 13])

    def layout(self, index):
        if index not in self._layouts:
            d = self.data
            table = self.layouts_at
            base = table if index < 256 else table + 0x8000
            at = base + int.from_bytes(d[table + 2 * index:table + 2 * index + 2], "little")
            cells = []
            while len(cells) < 1024 and at < len(d):
                v = d[at]
                at += 1
                if v & 0x80:
                    cells.extend([v & 0x7F] * (d[at] + 1))
                    at += 1
                else:
                    cells.append(v)
            cells = cells[:1024] + [0] * (1024 - len(cells))
            self._layouts[index] = [cells[r * 32:(r + 1) * 32] for r in range(32)]
        return self._layouts[index]

    def tile_props(self, tileset):
        d, at = self.data, self.tileprops_at + 256 * tileset
        return [(d[at + 2 * k], d[at + 2 * k + 1]) for k in range(128)]

    def map(self, m):
        """(tileset, BG1 rows, BG2 rows or None, properties)."""
        p = self.props(m)
        hi = 256 if p[10] & 1 else 0
        bg1 = self.layout(p[1] + hi)
        bg2 = self.layout(p[8] + hi) if p[8] else None
        return p[2] & 0x0F, bg1, bg2, p


def diff(mod, van):
    """{map: (class, changed cells [(x, y)])}."""
    out = {}
    for m in range(MAPS):
        ts, a1, a2, p = mod.map(m)
        vts, b1, b2, vp = van.map(m)
        if ts != vts:
            out[m] = ("room", [])
            continue
        cells = [(x, y) for y in range(32) for x in range(32)
                 if a1[y][x] != b1[y][x] or (a2 or b2) and (a2 and a2[y][x]) != (b2 and b2[y][x])]
        if not cells:
            out[m] = ("same", [])
        elif len(cells) > 512:
            out[m] = ("room", cells)
        else:
            out[m] = ("cells", cells)
    return out


def _around(rows, x, y):
    get = lambda xx, yy: rows[yy][xx] if 0 <= yy < 32 and 0 <= xx < 32 else -1
    return (get(x, y - 1), get(x, y + 1), get(x - 1, y), get(x + 1, y))


def learn(van, al=None):
    """snes_rooms.Tiles from every aligned vanilla pair. Keys: BG1 = tileset << 8 | cell, BG2 likewise, the tile's
    properties as the collision key."""
    SM, R = use_ff4()
    al = al or E.alignment()
    tiles = R.Tiles()
    tm = SM.pr_tilemaps()
    for m, rooms in sorted(al.items()):
        if m >= MAPS:
            continue
        ts, bg1, bg2, _p = van.map(m)
        tp = van.tile_props(ts)
        for pid, rname, dx, dy, aligned in rooms:
            if not aligned or rname not in tm:
                continue
            cells, _ = R._cells(rname)
            for (x, y) in R.active(cells):
                refs, coll = cells[y][x]
                sx, sy = x - dx, y - dy
                if not (0 <= sx < 32 and 0 <= sy < 32) or not any(refs):
                    continue
                a = ts << 8 | bg1[sy][sx]
                b = (ts << 8 | bg2[sy][sx]) if bg2 else None
                around = tuple((ts << 8 | v) if v >= 0 else -1 for v in _around(bg1, sx, sy))
                tiles.add(a, b, around, tp[bg1[sy][sx]], refs, coll, R.group_of(rname))
    return tiles


def atlas_ok(tm):
    """A stack the PR room can draw: every tile from an atlas its tilemap loads."""
    import prdata as P
    names = {P.atlas_of(ts) for ts in tm["tilesets"]}
    return lambda stack: all(not r or r[0] in names for r in stack)


def patch_for(mod, m, cells, tiles, dx, dy, ok=None):
    """{(PR x, y): (stack, collision)} for map m's changed cells, and how many had no learned stack."""
    ts, bg1, bg2, _p = mod.map(m)
    tp = mod.tile_props(ts)
    out, unknown = {}, 0
    for x, y in cells:
        a = ts << 8 | bg1[y][x]
        b = (ts << 8 | bg2[y][x]) if bg2 else None
        around = tuple((ts << 8 | v) if v >= 0 else -1 for v in _around(bg1, x, y))
        stack, _how = tiles.stack(a, b, around, ok=ok)
        coll = tiles.collision(a, b, tp[bg1[y][x]])
        if stack is None:
            unknown += 1
            continue
        out[(x + dx, y + dy)] = (stack, 1 if coll is None else coll)
    return out, unknown


def port(mod_data, van_data, out=None, keys_name="ff4_maps", log=print):
    """The map step: diff, and with `out` the patched PR rooms. Returns the report."""
    mod, van = Maps(mod_data, van_data), Maps(van_data)
    d = diff(mod, van)
    classes = collections.Counter(c for c, _ in d.values())
    rep = {"maps": {str(m): {"class": c, "cells": len(cells)} for m, (c, cells) in d.items() if c != "same"},
           "classes": dict(classes)}
    if out:
        SM, R = use_ff4()
        al = E.alignment()
        tiles = learn(van, al)
        built, unknown, rooms_only = 0, 0, []
        for m, (c, cells) in sorted(d.items()):
            if c == "same":
                continue
            if c == "room":
                rooms_only.append(m)
                cells = [(x, y) for y in range(32) for x in range(32)]
            for pid, rname, dx, dy, aligned in al.get(m, []):
                if rname not in SM.pr_tilemaps():
                    continue
                cells_pr, tm = R._cells(rname)
                H, W = len(cells_pr), len(cells_pr[0])
                inside = [(x, y) for x, y in cells if 0 <= x + dx < W and 0 <= y + dy < H]
                patch, unk = patch_for(mod, m, inside, tiles, dx, dy, atlas_ok(tm))
                unknown += unk
                if patch:
                    R.patch_map(out, rname, patch, keys_name)
                    built += 1
                    rep["maps"][str(m)].setdefault("rooms", []).append({"pr": rname, "cells": len(patch), "unknown": unk})
        rep["built_rooms"], rep["unknown_cells"], rep["whole_rooms"] = built, unknown, rooms_only
        log(f"maps: {dict(classes)}; {built} PR rooms patched, {unknown} cells with no learned stack; "
            f"{len(rooms_only)} maps redrawn whole on their PR rooms")
    else:
        log(f"maps: {dict(classes)}")
    return rep


def evaluate(log=print):
    """Leave-one-map-out over the aligned vanilla pairs: how often a cell's learned stack is the PR's own."""
    SM, R = use_ff4()
    van = Maps(open(F4.vanilla_rom_path(), "rb").read())
    al = E.alignment()
    full = learn(van, al)
    hit = tot = 0
    for m, rooms in sorted(al.items()):
        if m >= MAPS:
            continue
        one = learn(van, {m: rooms})
        ts, bg1, bg2, _p = van.map(m)
        for pid, rname, dx, dy, aligned in rooms:
            if not aligned or rname not in SM.pr_tilemaps():
                continue
            cells, tm = R._cells(rname)
            ok = atlas_ok(tm)
            for (x, y) in R.active(cells):
                refs, coll = cells[y][x]
                sx, sy = x - dx, y - dy
                if not (0 <= sx < 32 and 0 <= sy < 32) or not any(refs):
                    continue
                a = ts << 8 | bg1[sy][sx]
                b = (ts << 8 | bg2[sy][sx]) if bg2 else None
                around = tuple((ts << 8 | v) if v >= 0 else -1 for v in _around(bg1, sx, sy))
                s, _ = full.stack(a, b, around, ok=ok, exclude=one)
                tot += 1
                hit += s == refs
    log(f"eval: {hit}/{tot} cells ({100.0 * hit / max(1, tot):.1f}%) get the PR's own stack from the other rooms")
    return hit, tot


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom", help="the mod's ROM, or 'eval'")
    ap.add_argument("--build", metavar="OUT")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if a.rom == "eval":
        evaluate()
        return
    van = open(F4.vanilla_rom_path(), "rb").read()
    rep = port(open(a.rom, "rb").read(), van, a.build)
    if a.json:
        with open(a.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump(rep, f, indent=1)


if __name__ == "__main__":
    main()
