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

BG3 may animate (BNW's pool ripples: 8 pictures, each held 8 SNES frames). The first screen that shows BG3 is
watched alone for PROBE frames; when its pictures repeat in a cycle, every screen is taken once per picture of the
cycle, in the middle of that picture's hold (the boots are frame-exact, so every screen's cycle keeps the same
time), and the map gets one picture per step plus the order and holds. BG3 that changes without a cycle (a
scroll) keeps one picture, noted in the log.

Writes <out>/room_overlays/snes_<map>.png (and snes_<map>_<n>.png for the other pictures of a cycle) and
<out>/room_overlays.json, one entry per PR room of each map (a SNES map's rooms are separate PR maps that each draw
the whole layout: tools/snes_maps.py pairs them, lookalikes left out):
    {"overlays": [{"pr_map": 511, "pr_name": "Map_30801_4", "snes_map": 402, "png": "room_overlays/snes_402.png",
                   "frames": ["room_overlays/snes_402.png", "room_overlays/snes_402_1.png", ...],
                   "timeline": [[0, 8], [1, 8], ...], "x": 13, "y": 45, "blend": "half", "cells": [64, 64]}]}
x, y: the PR cell the picture's cell (0, 0) goes on (the pairing's dx, dy plus the cells cropped off the map's
top-left: the pictures hold only the cells BG3 shows on). frames and timeline only when BG3 animates: timeline is
one cycle, [frame index, SNES frames held] in order.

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
PROBE = 256                       # SNES frames BG3 is watched for a cycle (two of the longest cycle found)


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
    # map px = screen px + scroll word + screen_origin. The field's scroll words are 8 px right of the screen's
    # left edge (the party, centred on screen x 128, stands on map x scroll + 128 - 8), and the SNES shows BG
    # line VOFS + 1 on screen line 0. Fitted on BNW's ladder room against the PR's tiles (2026-12-23: without it the
    # pool stood half a cell right, the water covering half of each ladder)
    screen_origin = (-8, 1)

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


def cycle(keys):
    """BG3's animation from one picture key per SNES frame: (start, period, timeline), timeline being one period
    from `start` (the first frame the picture changes on) as [(picture, frames held)], pictures numbered in the
    order they first show; None when the picture never changes or changes without repeating within the keys."""
    n = len(keys)
    changes = [t for t in range(1, n) if keys[t] != keys[t - 1]]
    if not changes:
        return None
    period = next((p for p in range(2, n // 2 + 1) if all(keys[t] == keys[t + p] for t in range(n - p))), None)
    s = changes[0]
    if period is None or s + period > n:
        return None
    ids, timeline = {}, []
    for t in range(s, s + period):
        k = ids.setdefault(keys[t], len(ids))
        if t > s and keys[t] == keys[t - 1]:
            timeline[-1][1] += 1
        else:
            timeline.append([k, 1])
    return s, period, [tuple(r) for r in timeline]


def moments(start, period, timeline):
    """[(picture, frame offset from the cycle's start)]: each picture once, in the middle of its first hold"""
    out, at = {}, 0
    for k, held in timeline:
        out.setdefault(k, at + held // 2)
        at += held
    return sorted(out.items())


def _boot(rom, m, x, y, game):
    from snes_harness import Snes
    fd, path = tempfile.mkstemp(suffix=".sfc")
    os.write(fd, game.patched(rom, m, x, y))
    os.close(fd)
    snes = Snes(path)
    snes.run(game.wait)
    return snes, path


def probe(rom, m, screens, game=Ff6):
    """(cycle(...) of map m's BG3 on the first screen that shows it, or None; that screen; its keys by frame
    after the map faded in). The two layer switches take 2 frames each and the blank one: keys[i] is frame 5 + i,
    the frame the emulator makes from frame count 5 + i after the fade-in."""
    import numpy as np
    for x, y in screens:
        snes, path = _boot(rom, m, x, y, game)
        try:
            _layers(snes, set())
            blank = _frame(snes)
            _layers(snes, {3})
            frames = [_frame(snes) for _ in range(PROBE)]
        finally:
            snes.close()
            os.remove(path)
        if not any((f != blank).any() for f in frames):
            continue
        keys = [hash(f.tobytes()) for f in frames]
        c = cycle(keys)
        if c:
            c = (c[0] + 5, c[1], c[2])   # frames after the fade-in: blank (2 + 1), the switch back (2)
        return c, (x, y), keys
    return None, None, None


def map_px(sy, sx, scroll, game, W, H):
    """(map y, map x) of screen pixels (arrays) under BG1 scroll words `scroll`, wrapped to the W x H px map"""
    ox, oy = getattr(game, "screen_origin", (0, 0))
    return (sy + scroll[1] + oy) % H, (sx + scroll[0] + ox) % W


def capture(rom, m, size, game=Ff6, log=print):
    """(RGBA pictures of map m's BG3 as the SNES shows it, h*16 x w*16, uint8, one per picture of its cycle;
    the cycle's timeline [(picture, SNES frames held)] or None when BG3 holds still; blend; notes; pixels shown)."""
    import numpy as np
    w, h = size
    W, H = w * CELL, h * CELL
    errs = {b: [0.0, 0] for b in BLENDS}
    notes = []
    xs = sorted({min(w - 1, x) for x in range(8, w + 12, SCREEN_STEP[0])})
    ys = sorted({min(h - 1, y) for y in range(7, h + 10, SCREEN_STEP[1])})
    screens = [(x, y) for y in ys for x in xs]
    anim, first, keys = probe(rom, m, screens, game)
    if anim:
        start, period, timeline = anim
        at = moments(start, period, timeline)   # (picture, frame after the fade-in)
        at = [(k, start + o) for k, o in at]
        notes.append(f"animates: {len(at)} pictures, a {period}-frame cycle")
    else:
        timeline = None
        at = [(0, 0)]
        if keys and len(set(keys)) > 1:
            notes.append("BG3 changes without a cycle: one picture")
    colour = [np.zeros((H, W, 3), int) for _ in at]
    seen = [np.zeros((H, W), bool) for _ in at]
    for x, y in screens:
        snes, path = _boot(rom, m, x, y, game)
        st = path + ".state"
        shots = []
        try:
            s1 = (snes.rd16(game.bg1_scroll[0]), snes.rd16(game.bg1_scroll[1]))
            s3 = (snes.rd16(game.bg3_scroll[0]), snes.rd16(game.bg3_scroll[1]))
            clock = 0
            for k, f in at:
                snes.run(f - clock)
                snes.save_state(st)
                frames = {}
                for name, on in (("all", {1, 2, 3, 4}), ("under", {1, 2, 4}), ("bg3", {3}), ("none", set())):
                    _layers(snes, on)
                    snes.load_state(st)
                    frames[name] = _frame(snes)   # frame f, every time
                clock = f + 1
                shots.append((k, frames))
        finally:
            snes.close()
            for p in (path, st):
                if os.path.exists(p):
                    os.remove(p)
        if s1 != s3 and "parallax" not in notes:
            notes.append("parallax")   # BG3 scrolls apart from BG1: the picture is where it stood at each start
        for i, (k, frames) in enumerate(shots):
            A, N, B, Z = frames["all"], frames["under"], frames["bg3"], frames["none"]
            # the probe's screen again, in another boot: its picture must be one the probe saw
            if anim and (x, y) == first and hash(B.tobytes()) not in keys and \
                    "out of step" not in " ".join(notes):
                notes.append("cycle out of step between boots: pictures may not follow the SNES's order")
            shown = (A != N).any(-1) & (B != Z).any(-1)
            if not shown.any():
                continue
            for b, e in blend_errors(A, N, B, shown).items():
                errs[b][0] += e
                errs[b][1] += int(shown.sum()) * 3
            sy, sx = np.nonzero(shown)
            my, mx = map_px(sy, sx, s1, game, W, H)
            new = ~seen[i][my, mx]   # the first screen that shows a pixel gives it
            colour[i][my[new], mx[new]] = B[sy[new], sx[new]]
            seen[i][my[new], mx[new]] = True
    fit = {b: (e / n if n else 99.0) for b, (e, n) in errs.items()}
    blend = min(fit, key=fit.get)
    pictures = []
    for c, s in zip(colour, seen):
        rgba = np.zeros((H, W, 4), np.uint8)
        rgba[..., :3] = (c * 255 // 31).astype(np.uint8)
        rgba[..., 3] = np.where(s, ALPHA[blend], 0)
        pictures.append(rgba)
    if blend in ("add", "sub", "halfsub"):
        notes.append(f"{blend} drawn as half alpha")
    notes.append("fit " + ", ".join(f"{b} {v:.2f}" for b, v in sorted(fit.items(), key=lambda kv: kv[1])))
    shown_any = np.logical_or.reduce(seen)
    return pictures, timeline, blend, notes, int(shown_any.sum())


def crop(pictures):
    """(pictures cut to the whole cells any of them shows on, left cell, top cell)"""
    import numpy as np
    shown = np.logical_or.reduce([p[..., 3] > 0 for p in pictures])
    ys, xs = np.nonzero(shown)
    if not len(ys):
        return pictures, 0, 0
    x0, y0 = int(xs.min()) // CELL, int(ys.min()) // CELL
    x1, y1 = int(xs.max()) // CELL + 1, int(ys.max()) // CELL + 1
    return [p[y0 * CELL:y1 * CELL, x0 * CELL:x1 * CELL] for p in pictures], x0, y0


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
        pictures, timeline, blend, notes, px = capture(mod, m, size, log=log)
        if not px:
            log(f"room overlays: SNES map {m}: BG3 never shows on screen ({'; '.join(notes)}): not drawn")
            continue
        covers, cell = None, None
        for c in covered_cells(pictures[0]):   # (the party may not show on a cell: an NPC or the start's effect in the way)
            try:
                covers, cell = covers_sprites(mod, m, c, blend), c
            except OSError as e:
                notes.append(f"sprite order unknown ({e})")
                break
            if covers is not None:
                break
        over = "sprites" if covers else "tiles"
        notes.append(f"over {over}" + (f" (party on {cell[0]},{cell[1]})" if cell else "") + ("" if covers is not None else ": no sprite on it, under assumed"))
        pictures, cx, cy = crop(pictures)
        rels = [f"{FOLDER}/snes_{m}.png" if i == 0 else f"{FOLDER}/snes_{m}_{i}.png" for i in range(len(pictures))]
        for i in range(1, 64):   # an earlier port's frames this one no longer has
            old = os.path.join(out, FOLDER, f"snes_{m}_{i}.png")
            if i >= len(pictures) and os.path.exists(old):
                os.remove(old)
        for rgba, rel in zip(pictures, rels):
            Image.fromarray(rgba, "RGBA").save(os.path.join(out, rel))
        rel = rels[0]
        log(f"room overlays: SNES map {m}: {px} px of BG3, {blend} ({'; '.join(notes)}) -> {', '.join(r[0] for r in rooms)}")
        for name, pid, dx, dy, rank in rooms:
            if pid is None:
                if ids is None:
                    ids = {r["map_name"]: int(r["id"]) for r in P.Table("map")}
                pid = ids.get(name)
            if pid is None:
                continue
            e = {"pr_map": pid, "pr_name": name, "snes_map": m, "png": rel, "x": dx + cx, "y": dy + cy, "blend": blend,
                 "over": over, "cells": [size[0], size[1]]}
            if timeline and len(rels) > 1:
                e["frames"] = rels
                e["timeline"] = [[k, n] for k, n in timeline]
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
