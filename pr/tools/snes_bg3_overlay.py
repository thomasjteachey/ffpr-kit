"""A mod's new SNES BG3 layers as pictures over the PR's rooms (kit step; PrKit's RoomOverlays draws them).

    python tools/snes_bg3_overlay.py MOD.sfc [--out DIR] [--maps 401 402] [--vanilla ROM]

The PR has no BG3: where vanilla FF VI draws water, mist or light on BG3, the remaster painted it into each map
group's own tiles (vanilla maps 42, 70, 73, 90, 175, 315 and 316 checked: no layer of its own, no shared water
atlas). A mod that gives a room a BG3 layer vanilla's room lacks (Brave New World floods the ladder room of the
Cave to the Ancient Castle, SNES maps 401/402) therefore loses it in a port: the map step (tools/mod_maps.py)
redraws BG1/BG2 cells only, and the room's atlas has no art for it.

So the SNES draws the layer itself. The game starts on the map at points across it (snes_tile_emu_ff6's new-game
script, sprites off) and each screen is taken four times with Snes9x's layer switches: everything, everything but
BG3, BG3 alone and nothing (the backdrop). A pixel BG3 changes on screen (the first two differ) is BG3's, at the
map pixel the BG1 scroll ($5C/$60) puts it; BG1 tiles the SNES draws in front of BG3 stay clear. The screens of a
map are stitched into one picture of the whole map, 16 px a cell, transparent where BG3 never shows.

How BG3 meets the layers under it is fitted per map against the screens: opaque (screen = BG3), half (screen =
(under + BG3) / 2, FF VI's water: Brave New World's pool fits to 0.16 colour levels in 31), add, sub or half sub.
The picture holds BG3's own colours with the alpha of that blend (opaque 255, the others 128: PrKit draws with
alpha blending, so add and sub are only approximated, and say so in the log).

Writes <out>/room_overlays/snes_<map>.png and <out>/room_overlays.json, one entry per PR room of each map (a SNES
map's rooms are separate PR maps that each draw the whole layout: tools/snes_maps.py pairs them, lookalikes left
out):
    {"overlays": [{"pr_map": 511, "pr_name": "Map_30801_4", "snes_map": 402, "png": "room_overlays/snes_402.png",
                   "x": 0, "y": 0, "blend": "half", "cells": [64, 64]}]}
x, y: the PR cell the picture's cell (0, 0) goes on (the pairing's dx, dy).

Only maps whose vanilla room had no BG3 are drawn: where vanilla had one, the PR's tiles already show vanilla's,
and a picture on top would double it (such maps are listed in the log, not drawn).
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import kitpath  # noqa: E402,F401
except ImportError:
    pass
import snes_maps as SM  # noqa: E402

PACKAGE = "room_overlays.json"    # PrKit.Events.RoomOverlays.PackageFile
FOLDER = "room_overlays"
CELL = 16
VANILLA_MAPS = 416                # mod_maps.VANILLA_MAPS
SCREEN_STEP = (12, 10)            # cells between start points (a screen is 16 x 14 cells): every cell seen twice
BLENDS = ("opaque", "half", "add", "sub", "halfsub")
ALPHA = {"opaque": 255, "half": 128, "add": 128, "sub": 128, "halfsub": 128}
SURE = ("manual", "chests", "exits", "door", "door-in", "layout")   # snes_pr_maps pairings trusted for a picture


class Ff6:
    """FF VI's field: the new-game script that starts on a map, and the BG scroll words."""
    script = 0x0A5E33   # CA/5E33: the script a new game runs (snes_tile_emu_ff6.SCRIPT)
    # Terra made (snes_tile_emu_ff6's START), then shown (41: show object, 45: refresh objects): covers_sprites
    # needs her on screen (BG3 is taken with sprites off)
    start = "7F001D 400000 3D00 3F0001 370000 430002 D4E0 D4F0 3C00FFFFFF 4601 4100 45"
    room = 117          # bytes before the script's return
    wait = 420          # frames from power on to the map faded in
    bg1_scroll = (0x5C, 0x60)
    bg3_scroll = (0x6C, 0x70)

    @classmethod
    def patched(cls, rom, m, x, y):
        s = bytes.fromhex(cls.start.replace(" ", ""))
        s += bytes([0x6B, m & 0xFF, m >> 8 | 0x20, x, y, 0x80, 0x96, 0xFE])   # load map m at (x, y); fade in; return
        if len(s) > cls.room:
            raise ValueError("start script too long")
        out = bytearray(rom)
        out[cls.script:cls.script + len(s)] = s
        return bytes(out)


def bg3_maps(mod, van, t=None, vt=None, maps=None):
    """(draw, skipped): vanilla map slots whose mod room has a BG3 layout vanilla's lacks, and those whose BG3 the
    mod changed where vanilla had one (the PR's tiles show vanilla's)."""
    draw, skipped = [], []
    for m in (maps if maps is not None else range(VANILLA_MAPS)):
        try:
            pm = SM.properties(mod, m, t.props) if t else SM.properties(mod, m)
            pv = SM.properties(van, m, vt.props) if vt else SM.properties(van, m)
        except (IndexError, ValueError):
            continue
        if not pm["layouts"][2]:
            continue
        if not pv["layouts"][2]:
            draw.append(m)
        elif (pm["layouts"][2], pm["graphic_sets"][3]) != (pv["layouts"][2], pv["graphic_sets"][3]):
            skipped.append(m)
    return draw, skipped


def _frame(snes):
    """The next frame as 5-bit RGB rows (int array h x w x 3)."""
    import numpy as np
    snes._want_frame = True
    snes.run(1)
    buf, w, h, pitch, fmt = snes.last_frame
    if fmt == 1:   # XRGB8888
        a = np.frombuffer(buf, np.uint8).reshape(h, pitch // 4, 4)[:, :w, 2::-1]
        return a.astype(int) >> 3
    v = np.frombuffer(buf, "<u2").reshape(h, pitch // 2)[:, :w].astype(int)
    if fmt == 2:   # RGB565
        return np.stack([v >> 11 & 31, (v >> 5 & 63) >> 1, v & 31], -1)
    return np.stack([v >> 10 & 31, v >> 5 & 31, v & 31], -1)


def _layers(snes, on):
    for i in range(1, 6):   # Snes9x: BG1-BG4, then sprites
        snes.set_option(f"snes9x_layer_{i}", "enabled" if i in on else "disabled")
    snes.run(2)


def blend_errors(screen, under, bg3, shown):
    """{blend: summed |screen - prediction| over the shown pixels} for each way BG3 can meet the layers under it
    (5-bit colour arrays h x w x 3; shown: h x w bools)."""
    import numpy as np
    preds = {"opaque": bg3, "half": (under + bg3) // 2, "add": np.minimum(31, under + bg3),
             "sub": np.maximum(0, under - bg3), "halfsub": np.maximum(0, under - bg3) // 2}
    return {b: float(np.abs(screen - p)[shown].sum()) for b, p in preds.items()}


def capture(rom, m, size, game=Ff6, log=print):
    """(RGBA picture of map m's BG3 as the SNES shows it, h*16 x w*16, uint8; blend; notes)."""
    import numpy as np
    from snes_harness import Snes
    w, h = size
    W, H = w * CELL, h * CELL
    colour = np.zeros((H, W, 3), int)
    seen = np.zeros((H, W), bool)
    errs = {b: [0.0, 0] for b in BLENDS}
    notes = []
    xs = sorted({min(w - 1, x) for x in range(8, w + 12, SCREEN_STEP[0])})
    ys = sorted({min(h - 1, y) for y in range(7, h + 10, SCREEN_STEP[1])})
    for y in ys:
        for x in xs:
            fd, path = tempfile.mkstemp(suffix=".sfc")
            os.write(fd, game.patched(rom, m, x, y))
            os.close(fd)
            snes = Snes(path)
            try:
                snes.run(game.wait)
                s1 = (snes.rd16(game.bg1_scroll[0]), snes.rd16(game.bg1_scroll[1]))
                s3 = (snes.rd16(game.bg3_scroll[0]), snes.rd16(game.bg3_scroll[1]))
                frames = {}
                for name, on in (("all", {1, 2, 3, 4}), ("under", {1, 2, 4}), ("bg3", {3}), ("none", set())):
                    _layers(snes, on)
                    frames[name] = _frame(snes)
            finally:
                snes.close()
                os.remove(path)
            if s1 != s3 and "parallax" not in notes:
                notes.append("parallax")   # BG3 scrolls apart from BG1: the picture is where it stood at each start
            A, N, B, Z = frames["all"], frames["under"], frames["bg3"], frames["none"]
            shown = (A != N).any(-1) & (B != Z).any(-1)
            if not shown.any():
                continue
            for b, e in blend_errors(A, N, B, shown).items():
                errs[b][0] += e
                errs[b][1] += int(shown.sum()) * 3
            sy, sx = np.nonzero(shown)
            my, mx = (sy + s1[1]) % H, (sx + s1[0]) % W
            new = ~seen[my, mx]   # the first screen that shows a pixel gives it (BG3 may animate)
            colour[my[new], mx[new]] = B[sy[new], sx[new]]
            seen[my[new], mx[new]] = True
    fit = {b: (e / n if n else 99.0) for b, (e, n) in errs.items()}
    blend = min(fit, key=fit.get)
    rgba = np.zeros((H, W, 4), np.uint8)
    rgba[..., :3] = (colour * 255 // 31).astype(np.uint8)
    rgba[..., 3] = np.where(seen, ALPHA[blend], 0)
    if blend in ("add", "sub", "halfsub"):
        notes.append(f"{blend} drawn as half alpha")
    notes.append("fit " + ", ".join(f"{b} {v:.2f}" for b, v in sorted(fit.items(), key=lambda kv: kv[1])))
    return rgba, blend, notes, int(seen.sum())


def sprite_order(screen, no_bg3, no_sprites_no_bg3, bg3, blank, blend="half"):
    """True when BG3 is drawn over the sprites, False when under them, None when no sprite pixel shows on BG3.
    Frames of one moment (h x w x 3, 5-bit): everything; everything but BG3; neither sprites nor BG3; BG3 alone;
    no layer (the backdrop)."""
    import numpy as np
    spr = (no_bg3 != no_sprites_no_bg3).any(-1) & (bg3 != blank).any(-1)
    if not spr.any():
        return None
    S, B, A = no_bg3[spr], bg3[spr], screen[spr]
    over = {"opaque": B, "half": (S + B) // 2, "add": np.minimum(31, S + B), "sub": np.maximum(0, S - B),
            "halfsub": np.maximum(0, S - B) // 2}.get(blend, (S + B) // 2)
    return float(np.abs(A - over).mean()) < float(np.abs(A - S).mean())


def covers_sprites(rom, m, cell, blend, game=Ff6):
    """sprite_order on map m with the party on `cell` (x, y)"""
    from snes_harness import Snes
    fd, path = tempfile.mkstemp(suffix=".sfc")
    os.write(fd, game.patched(rom, m, cell[0], cell[1]))
    os.close(fd)
    st = path + ".state"
    snes = Snes(path)
    try:
        snes.run(game.wait)
        snes.save_state(st)
        f = {}
        for name, on in (("all", {1, 2, 3, 4, 5}), ("nobg3", {1, 2, 4, 5}), ("none", {1, 2, 4}), ("bg3", {3}),
                         ("blank", set())):
            _layers(snes, on)
            snes.load_state(st)
            f[name] = _frame(snes)
    finally:
        snes.close()
        for p in (path, st):
            if os.path.exists(p):
                os.remove(p)
    return sprite_order(f["all"], f["nobg3"], f["none"], f["bg3"], f["blank"], blend)


def covered_cells(rgba, n=4):
    """[(x, y)] of up to n cells the picture covers whole, nearest its middle first, at least 3 cells apart"""
    import numpy as np
    h, w = rgba.shape[0] // CELL, rgba.shape[1] // CELL
    full = (rgba[:h * CELL, :w * CELL, 3] > 0).reshape(h, CELL, w, CELL).all(axis=(1, 3))
    ys, xs = np.nonzero(full)
    if not len(ys):
        return []
    cy, cx = ys.mean(), xs.mean()
    out = []
    for i in np.argsort((ys - cy) ** 2 + (xs - cx) ** 2):
        c = (int(xs[i]), int(ys[i]))
        if all(abs(c[0] - o[0]) + abs(c[1] - o[1]) >= 3 for o in out):
            out.append(c)
        if len(out) == n:
            break
    return out


def pr_rooms(m):
    """[(PR map name, PR map id, dx, dy, rank)] of SNES map m that the pairing is sure of (no lookalikes)."""
    out = []
    for i, mt in enumerate(SM.pr_maps(m)):
        if mt.lookalike or mt.how not in SURE:
            continue
        out.append((mt.pr, mt.pr_id, mt.dx, mt.dy, i))
    return out


def port(mod_path, out, log=print, vanilla_path=None, maps=None):
    """Write the mod's new BG3 layers into the Magicite folder `out` (room_overlays.json + pictures). Returns the
    entries written ([] and no files when there are none)."""
    from PIL import Image
    import prdata as P
    import mod_maps as MM
    mod, van = MM._bytes(mod_path), MM._bytes(vanilla_path or P.VANILLA_ROM)
    vt = MM.vanilla_tables()
    t, _ = MM.locate(mod, van, vt)
    draw, skipped = bg3_maps(mod, van, t, vt, maps)
    for m in skipped:
        log(f"room overlays: SNES map {m} changes a BG3 vanilla has: the PR's tiles show vanilla's (not drawn)")
    pkg = os.path.join(out, PACKAGE)
    if not draw:
        if os.path.exists(pkg):
            os.remove(pkg)
        log("room overlays: no new BG3 layers")
        return []
    ids = None
    best = {}   # PR map -> (rank, entry): a room claimed by several SNES maps takes the one it pairs best with
    os.makedirs(os.path.join(out, FOLDER), exist_ok=True)
    for m in draw:
        rooms = pr_rooms(m)
        if not rooms:
            log(f"room overlays: SNES map {m} has a new BG3 but no PR room the pairing is sure of: not drawn")
            continue
        p = SM.properties(mod, m, t.props)
        size = (p["bg1_size"][0], p["bg1_size"][1])
        rgba, blend, notes, px = capture(mod, m, size, log=log)
        if not px:
            log(f"room overlays: SNES map {m}: BG3 never shows on screen ({'; '.join(notes)}): not drawn")
            continue
        covers, cell = None, None
        for c in covered_cells(rgba):   # (the party may not show on a cell: an NPC or the start's effect in the way)
            try:
                covers, cell = covers_sprites(mod, m, c, blend), c
            except OSError as e:
                notes.append(f"sprite order unknown ({e})")
                break
            if covers is not None:
                break
        over = "sprites" if covers else "tiles"
        notes.append(f"over {over}" + (f" (party on {cell[0]},{cell[1]})" if cell else "") + ("" if covers is not None else ": no sprite on it, under assumed"))
        rel = f"{FOLDER}/snes_{m}.png"
        Image.fromarray(rgba, "RGBA").save(os.path.join(out, rel))
        log(f"room overlays: SNES map {m}: {px} px of BG3, {blend} ({'; '.join(notes)}) -> {', '.join(r[0] for r in rooms)}")
        for name, pid, dx, dy, rank in rooms:
            if pid is None:
                if ids is None:
                    ids = {r["map_name"]: int(r["id"]) for r in P.Table("map")}
                pid = ids.get(name)
            if pid is None:
                continue
            e = {"pr_map": pid, "pr_name": name, "snes_map": m, "png": rel, "x": dx, "y": dy, "blend": blend, "over": over,
                 "cells": [size[0], size[1]]}
            if name not in best or rank < best[name][0]:
                best[name] = (rank, e)
    entries = [e for _, e in sorted(best.values(), key=lambda v: v[1]["pr_map"])]
    with open(pkg, "w", encoding="utf-8") as f:
        json.dump({"about": "SNES BG3 layers the mod added, drawn over these PR rooms by PrKit's RoomOverlays "
                            "(tools/snes_bg3_overlay.py)", "overlays": entries}, f, indent=1)
    return entries


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("rom")
    ap.add_argument("--out", default=os.path.join("build", "room_overlays"))
    ap.add_argument("--maps", type=int, nargs="*")
    ap.add_argument("--vanilla")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    for e in port(a.rom, a.out, vanilla_path=a.vanilla, maps=a.maps):
        print(json.dumps(e))


if __name__ == "__main__":
    main()
