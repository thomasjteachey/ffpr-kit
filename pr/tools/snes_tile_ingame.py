"""Check in the running game that the SNES Tiles table is drawn the way its builder expects.

    python tools/snes_tile_ingame.py 4 --dll BattleOptions.PR.dll --pack snes_tiles.bin --maps 4 6 --out build/snes_tiles_v4/ingame/ff4

The parity audit (snes_tile_retile.py) compares the table with the ROM for every cell of every map,
offline, with the Python ROM reader. The plugin draws the same table from the ROM with its own
reader. This checks in the game itself, for a few maps, that the two agree:

  1. runs the game's sandbox copy headless (build/game_sandbox_ff<N>, its own save folder; the
     Steam install and the player's saves are not touched), with the given plugin, the table and
     the SNES ROM (--rom; put in the sandbox for the run and taken out again);
  2. warps to each map and, with SNES Tiles on and then off, has the plugin write what it is
     drawing (`bo snesmap dump`: each layer's tile id per cell, each texture as a PNG) and a screenshot;
  3. compares every cell's tile id and every texture slot with the simulation.

With --compare it only runs step 3 on dumps already in --out.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
ART = {4: "snes_art_ff4", 5: "snes_art_ff5", 6: "snes_art"}
SAVES = {4: "nexus-ff4", 5: "nexus-ff5", 6: "deck_20261120"}
ROMS = {4: ROOT / "build" / "bo_menu_layouts" / "roms" / "Final Fantasy 4 (tr).sfc",
        5: ROOT / "build" / "bo_menu_layouts" / "roms" / "Final Fantasy 5 (tr).sfc",
        6: ROOT.parent / "rom" / "vanilla" / "Final Fantasy III (USA).sfc"}


HELD = .1                       # more of a room's redirected cells held for events than this is not doors and chests


def expected_ids(layout, entry):
    """{layer: tile ids per cell (slot + 1, 0 = none)} once the pack's redirects are applied."""
    width, height = layout.size
    ids = {}
    for (x, y), layers in layout.cells.items():
        for name, (slot, _) in layers.items():
            ids.setdefault(name, np.zeros(width * height, np.int64))[layout.index(x, y)] = slot + 1
    for name, rows in (entry[4] if entry else {}).items():
        for cell, old, new in rows:
            layer = ids.setdefault(name, np.zeros(width * height, np.int64))
            if layer[cell] == old:
                layer[cell] = new
    return ids


def expected_texture(layout, entry):
    """The texture the plugin should be drawing from, rows in the texture's stored order."""
    from snes_tile_atlases import atlas_pixels
    pixels = atlas_pixels(layout.atlas).copy()
    if entry:
        columns = layout.atlas[0] // 16
        for slot, tile in entry[3].items():
            x, y = slot % columns * 16, slot // columns * 16
            if entry[2]:
                pixels[y:y + 16, x:x + 16] = tile
            else:                       # older packs: SNES colours inside the PR tile's outline
                area = pixels[y:y + 16, x:x + 16]
                both = (tile[..., 3] > 0) & (area[..., 3] > 0)
                area[..., :3][both] = tile[..., :3][both]
    return pixels


def compare(layout, pack, folder, on, dressing=None):
    """Mismatches between one dump and the simulation, as a report row."""
    from PIL import Image
    entry = (pack.get(f"{layout.texture_name}#{layout.mid}") or pack.get(layout.texture_name)) if on else None
    if entry and entry[:2] != layout.atlas[:2]:
        entry = None
    state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    row = {"map": layout.mid, "layout": layout.name, "snes_tiles": on, "dumped_map": state["map"],
           "cells": 0, "wrong_ids": 0, "layers": {}, "texture": None}
    wanted = expected_ids(layout, entry)
    native = expected_ids(layout, None)
    width, height = layout.size
    # A cell where an event plays one layer's tile (a door, a chest) keeps the PR's tiles on every layer:
    # the plugin says which cells it found so (only the game knows which animations wait for an event).
    held = np.zeros(width * height, bool)
    held[[cell for cell in state.get("held", ()) if cell < held.size]] = True
    row["held"] = int(held.sum())
    if state.get("layout_differs"):
        row["layout_differs"] = True
    animated = np.zeros(width * height, bool)
    for (x, y), layers in layout.cells.items():
        if any(slot in layout.reserved for slot, _ in layers.values()):
            animated[layout.index(x, y)] = True
    # ... but a cell the table redirects shows the table's tile, animated by the PR or not.
    for rows in (entry[4] if entry else {}).values():
        for cell, _, _ in rows:
            animated[cell] = False
    textures = set()
    for layer in state["layers"]:
        ids = wanted.get(layer["name"])
        if ids is None:
            continue
        got = np.asarray(layer["ids"], np.int64)
        if got.shape == ids.shape and held.any():
            ids = np.where(held, native.get(layer["name"], np.zeros_like(ids)), ids)
        if got.shape != ids.shape:
            row["layers"][layer["name"]] = f"size {got.size} against {ids.size}"
            row["wrong_ids"] += int(ids.size)
            continue
        # A cell on an animation's frames shows whichever frame is up; the pack leaves those alone. So does a
        # held cell whose own tile is such a one: the game puts it on the frame the story stands on (the 78
        # ceiling cells of FFVI's Thamasa are on their second frame from the first visit on).
        own = native.get(layer["name"])
        loose = held & np.isin(own - 1, list(layout.reserved)) if own is not None and own.shape == held.shape else False
        check = ~animated & ~loose
        wrong = (got != ids) & check
        row["cells"] += int(check.sum())
        row["wrong_ids"] += int(wrong.sum())
        row["layers"][layer["name"]] = {"cells": int((ids > 0).sum()),
                                        "redirects": len(entry[4].get(layer["name"], ())) if entry else 0,
                                        "wrong": int(wrong.sum()),
                                        "first_wrong": [[int(i % width) + layout.span[0], int(i // width) + layout.span[1],
                                                         int(got[i]), int(ids[i])]
                                                        for i in np.nonzero(wrong)[0][:5]]}
        textures.add(layer["file"])
    missing = sorted(set(wanted) - {layer["name"] for layer in state["layers"]})
    if missing:
        row["layers"]["missing"] = missing
    if len(textures) == 1:
        drawn = np.asarray(Image.open(folder / textures.pop()).convert("RGBA"))
        want = expected_texture(layout, entry)
        if drawn.shape == want.shape:
            # A transparent pixel's colour is not drawn: compare colour only where there is something to see.
            def off(image):
                seen = (want[..., 3] > 0) | (image[..., 3] > 0)
                delta = np.abs(image.astype(np.int16) - want)
                delta[..., :3][~seen] = 0
                return delta
            flipped = off(drawn[::-1])
            straight = off(drawn)
            delta, order = (flipped, "stored") if flipped.sum() <= straight.sum() else (straight, "top-down")
            slots = delta.reshape(delta.shape[0] // 16, 16, delta.shape[1] // 16, 16, 4).max(axis=(1, 3, 4))
            row["texture"] = {"size": [int(drawn.shape[1]), int(drawn.shape[0])], "rows": order,
                              "patched_slots": len(entry[3]) if entry else 0,
                              "slots_off_by_more_than_2": int((slots > 2).sum()), "largest_difference": int(delta.max())}
        else:
            row["texture"] = {"size": [int(drawn.shape[1]), int(drawn.shape[0])], "expected": list(want.shape[1::-1])}
    else:
        row["texture"] = {"textures_in_use": len(textures)}
    texture_ok = row["texture"].get("slots_off_by_more_than_2") == 0
    # The PR's dressing for replaced tiles: its flame objects hidden, its water highlights off.
    flags, effects = (dressing or {}).get(f"{layout.texture_name}#{layout.mid}", (0, ())) if entry else (0, ())
    row["effects_hidden"] = [state.get("effects_hidden"), len(effects)]
    row["plain_water"] = [state.get("plain_water"), bool(flags & 1)]
    dressed = dressing is None or (state.get("effects_hidden") == len(effects)
                                   and bool(state.get("plain_water")) == bool(flags & 1))
    redirects = sum(len(rows) for rows in entry[4].values()) if entry else 0
    row["pass"] = bool(row["cells"] and not row["wrong_ids"] and not missing and texture_ok and dressed
                       and state["map"] == layout.mid and state["enabled"] == on
                       and row["held"] <= HELD * max(redirects, 1))
    return row


def layouts_for(game, maps):
    from snes_tile_register import alignment_path, map_ranges, pr_fields, walkable_cells
    from snes_tile_retile import Layout
    from snes_tile_sources import Source
    fields, atlas_of = pr_fields(game)
    alignment = json.loads(alignment_path(game).read_text(encoding="utf-8"))
    source = Source(game)
    ranges = map_ranges(game)
    floors = walkable_cells(game)
    found = {}
    for mid, name, data in fields:
        if mid in maps and mid in atlas_of:
            found[mid] = Layout(mid, name, data, atlas_of[mid], alignment.get(f"{name}#{mid}"), source, span=ranges.get(name),
                                walk=floors.get(name))
    return found


def play(game, dll, pack, rom, maps, out, port, minutes, probes=(), tabled=None, art=None, sweep=None):
    """Run the sandbox game and collect a dump and a screenshot per map, SNES Tiles on and off.

    tabled: the maps the table has cells for (None: every map); the others keep their own tiles when on.
    art: the bundled tile art (snes_tiles_art.bin) to run with instead of a ROM; every ROM in the
    sandbox's BepInEx/BattleOptions is set aside for the run, so the game has none to read.
    sweep: a dict to fill instead: {map: the plugin's own word on it with SNES Tiles on} for every map, no dumps.
    """
    name = f"ff{game}"
    sandbox = ROOT / "build" / f"game_sandbox_{name}"
    os.environ[f"PRKIT_{name.upper()}_DIR"] = str(sandbox)
    sys.path.insert(0, str(ROOT / "tools"))
    import game_harness as harness
    from prkit import games, headless
    target = games.get(name)
    bepinex = Path(target.bepinex)
    assert Path(target.install).resolve() == sandbox.resolve(), target.install
    busy = [lock for lock in ("prkit_run.lock", "probe_run.lock", "battleoptions_test.request") if (bepinex / lock).exists()]
    if target.running() or busy:
        raise SystemExit(f"{target.title} is running or its sandbox is in use {busy}: try again when it is free")
    saves = out / "saves"
    if not saves.exists():
        shutil.copytree(ROOT / "build" / "save_sandbox" / SAVES[game], saves)
    files = {bepinex / "plugins" / "BattleOptions" / "BattleOptions.PR.dll": Path(dll),
             bepinex / "BattleOptions" / ART[game] / "snes_tiles.bin": Path(pack)}
    bundled = bepinex / "BattleOptions" / ART[game] / "snes_tiles_art.bin"
    if art:
        files[bundled] = Path(art)
    else:
        files[bepinex / "BattleOptions" / "snes_tiles_test_rom.sfc"] = Path(rom)
    aside = []
    config = bepinex / "config" / "prmod.battleoptions.cfg"
    before = {path: path.read_bytes() if path.exists() else None for path in [*files, config, bundled]}
    harness.PORT = port
    headless.REQUEST = "battleoptions_test.request"
    log = []

    def scenario():
        with harness.connect(90) as sock, sock.makefile("r", encoding="utf-8", newline="\n") as replies:
            def ask(command):
                reply = harness.ask(sock, replies, command).replace("\r", "")
                log.append(f"> {command}\n{reply}")
                return reply

            def until(command, pattern, seconds=40):
                end = time.monotonic() + seconds
                while True:
                    reply = ask(command)
                    if re.search(pattern, reply):
                        return reply
                    if time.monotonic() > end:
                        raise RuntimeError(f"{command}: {reply[:600]}")
                    ask("wait 24")

            try:
                until("bo where", "title True", 90)
                ask("wait 210")
                ask("press start")
                ask("wait 60")
                if game == 6:
                    ask("skipmsg on")
                    until("load party", "loading save")
                else:
                    assert "new game chosen" in ask("newgame")
                until("bo where", r"controller True .*main menus [1-9]", 90)
                for switch in ("snesparty", "snesenemies"):
                    ask(f"bo set {switch} off")
                ask("bo snesbg disable")
                ask("wait 90")
                ask("bo snesmap enable")
                until("bo snesmap", r"texture atlases ready.*enabled True")
                if sweep is not None:
                    ask("bo snesmap snes")
                    for mid in maps:
                        if "warping" not in ask(f"warp {mid} 1"):
                            sweep[mid] = "no warp"
                            continue
                        try:
                            until("state", rf"map {mid};.*field state (Player|Event)", 20)
                            ask("wait 40")
                            sweep[mid] = until("bo snesmap", rf"map {mid}; ", 10)
                        except RuntimeError as lost:
                            sweep[mid] = f"not reached: {str(lost)[:120]}"
                    return
                for mid in maps:
                    for mode in ("pr", "snes"):
                        (out / f"map{mid}-{mode}" / "state.json").unlink(missing_ok=True)
                    ask("bo snesmap pr")
                    assert "warping" in ask(f"warp {mid} 1"), mid
                    try:
                        until("state", rf"map {mid};.*field state (Player|Event)")
                    except RuntimeError as lost:
                        # The map's own scene took the party somewhere else (a new game walks into
                        # FFIV's Tower of Zot and is carried off): that map has no dump and fails alone.
                        print(f"map {mid} not reached: {str(lost)[:160]}", flush=True)
                        continue
                    for mode, on in (("pr", False), ("snes", True)):
                        ask(f"bo snesmap {mode}")
                        # on: the room's textures are replaced, or the plugin says why not (the dump is compared either way)
                        swapped = on and (tabled is None or mid in tabled)
                        until("bo snesmap", rf"enabled {on}; map {mid}; "
                              + (r"([1-9]\d* materials|0 materials.*layout differs)" if swapped else "0 materials"))
                        ask("wait 60")
                        folder = out / f"map{mid}-{mode}"
                        folder.mkdir(parents=True, exist_ok=True)
                        print(ask(f"bo snesmap dump {folder.as_posix()}"), flush=True)
                        ask(f"shot {(out / f'map{mid}-{mode}.png').as_posix()} 1280")
                        for probe in probes:
                            only, _, rest = probe.partition(":")
                            if only in ("pr", "snes"):
                                if only != mode:
                                    continue
                                probe = rest
                            probe = probe.replace("{mode}", mode).replace("{map}", str(mid))
                            print(f"map {mid} {mode} > {probe}: {ask(probe)}", flush=True)
                    ask("bo snesmap pr")
            finally:
                try:
                    ask("quit")
                except OSError:
                    pass

    try:
        if art:
            for pattern in ("*.sfc", "*.smc"):
                for found in sorted((bepinex / "BattleOptions").glob(pattern)):
                    found.rename(found.with_name(found.name + ".aside"))
                    aside.append(found)
        else:
            bundled.unlink(missing_ok=True)   # the plugin prefers the art file to a ROM
        for path, source in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, path)
        for attempt in range(2):
            runner = threading.Thread(target=headless.run, args=(name,), kwargs=dict(
                harness=True, graphics=True, minutes=minutes, settings={"port": str(port), "savesandbox": str(saves)}))
            runner.start()
            try:
                scenario()
                break
            except (RuntimeError, OSError, AssertionError) as failure:
                if attempt:
                    raise
                print(f"retrying after: {failure}", flush=True)
            finally:
                runner.join()
        game_log = (bepinex / "LogOutput.log").read_text(encoding="utf-8", errors="replace")
        (out / "snes_tiles_log.txt").write_text(
            "\n".join(line for line in game_log.splitlines() if "[snes tiles]" in line or "test sandbox" in line) + "\n",
            encoding="utf-8")
        for line in game_log.splitlines():
            if "[snes tiles]" in line and "atlases ready" in line:
                print("tiles from:", line.split("[snes tiles]", 1)[1].strip(), flush=True)
                break
    finally:
        (out / "harness_log.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
        for path, data in before.items():
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(data)
        for found in aside:
            found.with_name(found.name + ".aside").rename(found)


def swept(args, pack, out):
    """--sweep: every map of the table in the running game, a run of the game for each PART maps. A map passes
    if the plugin replaced its materials; it fails if the plugin says the layout differs from the table's (it
    shows the PR's tiles then). A map a scene carries the party out of is listed as not reached."""
    if not args.dll or not args.art:
        raise SystemExit("--sweep needs --dll and --art")
    tabled = sorted({int(key.rsplit("#", 1)[1]) for key in pack if "#" in key})
    maps = [mid for mid in tabled if not args.maps or mid in args.maps]
    found = {}
    path = out / "sweep.json"
    if path.exists() and args.resume:
        found = {int(mid): word for mid, word in json.loads(path.read_text(encoding="utf-8")).items()}
    left = [mid for mid in maps if mid not in found]
    while left:
        part, left = left[:args.part], left[args.part:]
        got = {}
        for wait in range(41):
            try:
                play(args.game, args.dll.resolve(), args.pack.resolve(), None, part, out, args.port or 47880 + args.game,
                     args.minutes, (), set(tabled), args.art.resolve(), got)
            except (RuntimeError, OSError, AssertionError) as failure:
                print(f"a run ended early ({str(failure)[:160]}); {len(got)} of its {len(part)} maps were seen", flush=True)
            except SystemExit as busy:              # another run has the game: wait for it, twenty minutes at most
                if "try again" in str(busy) and wait < 40:
                    time.sleep(30)
                    continue
                raise
            break
        if not got:
            found.update({mid: "not reached: the run did not start" for mid in part})
        found.update(got)
        left = [mid for mid in part if mid not in got and got] + left      # the rest of a run that stopped half-way
        path.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
        print(f"swept {len(found)} of {len(maps)} maps", flush=True)
    log = (out / "snes_tiles_log.txt")
    held = {}
    if log.exists():
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            hit = re.search(r"map (\d+) (\w+): (\d+) cells hold another tile", line)
            if hit:
                held[int(hit.group(1))] = held.get(int(hit.group(1)), 0) + int(hit.group(3))
    turned = sorted(mid for mid in maps if "layout differs" in found.get(mid, ""))
    lost = sorted(mid for mid in maps if found.get(mid, "not reached").startswith(("not reached", "no warp")))
    idle = sorted(mid for mid in maps if mid not in turned and mid not in lost and " 0 materials replaced" in found[mid])
    print(f"FF{args.game}: {len(maps)} maps; the plugin took the table on {len(maps) - len(turned) - len(lost) - len(idle)}, "
          f"turned it down on {len(turned)} {turned[:40]}, drew nothing on {len(idle)} {idle[:40]}; "
          f"not reached {len(lost)} {lost[:40]}")
    if held:
        print("cells of the last run that hold another tile than the table's (they keep the PR's):", held)
    print("SWEEP PASS" if not turned and not idle else "SWEEP FAIL", path)
    return 1 if turned or idle else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game", type=int, choices=(4, 5, 6))
    parser.add_argument("--dll", type=Path, help="the plugin build to test")
    parser.add_argument("--pack", type=Path, required=True, help="the table (snes_tiles.bin)")
    parser.add_argument("--rom", type=Path, help="the SNES ROM the plugin draws from (default: this repository's test ROM)")
    parser.add_argument("--art", type=Path, help="the bundled tile art (snes_tiles_art.bin): run with it and no ROM at all")
    parser.add_argument("--maps", type=int, nargs="+", help="PR map ids")
    parser.add_argument("--sweep", action="store_true",
                        help="walk into every map the table has (or --maps) with SNES Tiles on and ask the plugin "
                             "whether it took the table there: no dumps, a few seconds a map. Writes sweep.json to "
                             "--out and lists the maps it turned down, the maps not reached, and the cells it held")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--port", type=int)
    parser.add_argument("--minutes", type=int, default=6)
    parser.add_argument("--compare", action="store_true", help="only compare the dumps already in --out")
    parser.add_argument("--part", type=int, default=150, help="--sweep: maps per run of the game")
    parser.add_argument("--resume", action="store_true", help="--sweep: keep what sweep.json in --out already has")
    parser.add_argument("--probe", action="append", default=[], metavar="COMMAND",
                        help="a harness command to run on each map in both modes ({map} and {mode}, pr or snes, "
                             "are filled in; 'snes:COMMAND' or 'pr:COMMAND' runs in that mode only); its reply is "
                             "printed. Several run in the order given: FFVI's airship flies with "
                             "'snes:script sc_e_BJtakeoff' on map 1")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out.resolve()
    import snes_tile_table
    from snes_tile_retile import read_any
    pack = read_any(args.pack, args.game)
    if args.sweep:
        return swept(args, pack, out)
    if not args.maps:
        parser.error("--maps is needed")
    if not args.compare:
        if not args.dll:
            parser.error("--dll is needed to run the game")
        tabled = {int(key.rsplit("#", 1)[1]) for key in pack if "#" in key}
        play(args.game, args.dll.resolve(), args.pack.resolve(), (args.rom or ROMS[args.game]).resolve(), args.maps, out,
             args.port or 47880 + args.game, args.minutes, args.probe, tabled, args.art.resolve() if args.art else None)
    dressing = snes_tile_table.read(args.pack)["dressing"] if snes_tile_table.is_table(args.pack) else None
    layouts = layouts_for(args.game, set(args.maps))
    rows = []
    for mid in args.maps:
        for mode, on in (("pr", False), ("snes", True)):
            folder = out / f"map{mid}-{mode}"
            if mid not in layouts or not (folder / "state.json").exists():
                rows.append({"map": mid, "snes_tiles": on, "pass": False, "error": "no dump or no layout"})
                continue
            rows.append(compare(layouts[mid], pack, folder, on, dressing))
    report = {"game": args.game, "pack": str(args.pack), "pass": all(row["pass"] for row in rows), "maps": rows}
    (out / "ingame_report.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    for row in rows:
        texture = row.get("texture") or {}
        print(f"{'PASS' if row['pass'] else 'FAIL'} map {row['map']} {row.get('layout', '')} SNES tiles {'on ' if row['snes_tiles'] else 'off'}: "
              f"{row.get('cells', 0)} cells, {row.get('wrong_ids', '?')} wrong; texture {texture.get('patched_slots', 0)} patched slots, "
              f"{texture.get('slots_off_by_more_than_2', '?')} slots off (largest difference {texture.get('largest_difference', '?')}); "
              f"PR effects hidden {row.get('effects_hidden')}, water highlights off {row.get('plain_water')}"
              + (f" {row['error']}" if row.get("error") else ""))
    print("PASS" if report["pass"] else "FAIL", out / "ingame_report.json")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
