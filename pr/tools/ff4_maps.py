"""An FF IV ROM's maps as its field code reads them, and what a mod changed on them (the FF IV counterpart of tools/mod_maps.py).

    .venv/Scripts/python tools/ff4_maps.py MOD.sfc                    # what changed, per map

Map properties (13 bytes: layout 1 = byte 1, layout 2 = byte 8, tileset = byte 2 & 0x0F, fill tile = byte 4 & 0x7F), layouts
(32 x 32 cells; ff4_layout.MapLayouts runs the ROM's own loader: maps 256 and up, and maps whose byte 10 bit 0 is set, use the
second 256 layouts) and the tileset's tile properties (128 x 2 bytes: passability, flags): addresses from the disassembly's
asset list, found where the mod's field code reads them (ff4_events.relocated).

The rooms a mod's maps get in the remaster: ff4_map_port.py (the stage), ff4_rooms.py (their drawing), ff4_ways.py (the ways in
and out) and ff4_map_check.py (walks them offline).
"""
import argparse
import collections
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff4_events as E  # noqa: E402
import ff4_layout as FL  # noqa: E402
import ff4snes as F4  # noqa: E402

MAPS = E.MAP_COUNT
LAYERS = ("BottomLayer", "BottomWater", "GroundLayer", "UpperLayer", "CeilLayer")     # back to front, as the game stacks them
PROPS, TILEPROPS = 0x159C84, 0x148E00


def use_ff4():
    """Point the PR-side helpers (prdata, snes_maps, snes_rooms) at FF IV's vanilla PR data."""
    import prdata as P
    import snes_maps as SM
    import snes_rooms as R
    if getattr(P, "VANILLA", None) != E.GAME_DIR:
        from prkit import games
        P.VANILLA = E.GAME_DIR
        R.LAYERS, R.WATER = LAYERS, ("BottomWater",)
        R.GAME = games.get("ff4").install or ""         # (not installed: no pictures, snes_rooms.group_atlas)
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
        self.tileprops_at = E.lorom(E.relocated(data, van, TILEPROPS))
        self.layouts = FL.MapLayouts(data)

    def props(self, m):
        return bytes(self.data[self.props_at + 13 * m:self.props_at + 13 * m + 13])

    def tile_props(self, tileset):
        d, at = self.data, self.tileprops_at + 256 * tileset
        return [(d[at + 2 * k], d[at + 2 * k + 1]) for k in range(128)]

    def map(self, m):
        """(tileset, BG1 rows, BG2 rows or None, properties)."""
        p = self.props(m)
        bg1 = self.layouts.cells(p[1], p[10] & 1, m >= 256)
        bg2 = self.layouts.cells(p[8], p[10] & 1, m >= 256) if p[8] else None
        return p[2] & 0x0F, bg1, bg2, p


def diff(mod, van):
    """{map: (how, changed cells [(x, y)])}: "same", "cells" (some cells on the same tileset) or "room" (another tileset or most
    of the cells)."""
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


def main(argv=None):
    ap = argparse.ArgumentParser(description="What an FF IV mod changed on the game's maps.")
    ap.add_argument("mod")
    args = ap.parse_args(argv)
    with open(F4.vanilla_rom_path(), "rb") as f:
        van = f.read()
    with open(args.mod, "rb") as f:
        mod = f.read()
    found = diff(Maps(mod, van), Maps(van))
    for m, (how, cells) in found.items():
        if how != "same":
            print(f"map {m:3} {how:5} {len(cells):4} cells")
    print(dict(collections.Counter(how for how, _cells in found.values())))


if __name__ == "__main__":
    main()
