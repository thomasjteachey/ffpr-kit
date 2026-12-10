"""FF II's rooms as the real NES shows them, against the reader (nes_ff2.py) that NES Tiles is drawn from.

    python tools/nes_emu_ff2.py --all --out build/nes/emu/ff2_check.json [--shots DIR]
    python tools/nes_emu_ff2.py 100 101 --shots DIR

Runs the game windowless (RetroArch's fceumm core through snes_harness.py), plays the opening once (names,
the lost battle, the scene in Altair) and keeps that moment as a state file. For every room it then points
the throne room's exit at the room (the tile property bytes the game keeps at $0400), walks through it and
compares, with the party standing on the room's arrival cell:

- the room's 32 x 32 tiles in the game's memory ($7000) with the reader's, cell for cell;
- the tile property bytes ($0400) with the reader's;
- the screen with the reader's pictures of the cells in view, cell by cell. Colours are compared as NES
  colour numbers (a reader colour always shown as the same emulator colour): the RGB an emulator gives an NES
  colour is its own choice. A cell with a sprite on it (townsfolk, the party) differs and is counted apart:
  look at the --shots pictures of a room with many (NES screen, reader, differences in red).

No ROM is changed: the door is re-pointed in the running game's memory. Random battles are kept away by
holding the game's step counter ($F5). The story state is a new game's.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nes_common
import nes_ff2
from snes_harness import Snes

CORE = os.environ.get("NES_LIBRETRO_CORE", r"C:\Program Files (x86)\Steam\steamapps\common\RetroArch\cores\fceumm_libretro.dll")
STATE = Path(__file__).resolve().parents[1] / "build" / "nes" / "emu" / "ff2_field.state"
# From power-on to the throne room of Altair (map 4), free to walk at cell (8, 22). Names must differ: the
# game takes a name when A is pressed on a full one, and refuses a name another character has.
OPENING = ("240 start 60 600 600 a 60 a 60 start 60 a 90 a 90 a 90 a 90 a 90 a 90 "
           "a start 61 a start 61 a start 61 a start 61 121 "                          # the first name: AAA so far
           "a a a a 31 right 10 a*7 31 right 10 a*7 31 right 10 a*7 61 "                 # AAAAAA, BBBBBB, CCCCCC, DDDDDD
           "300 " + "a*12 401 " * 12 +                                                   # the battle that cannot be won
           "a*10 201 " * 6 +                                                             # the scene, to Hilda
           "b 30 b 30 b 31 down:16 21 down:16 20 right:16 21")
START_MAP, START_AT = 4, (8, 22)
EXIT_PROPS = 0x46C          # the throne room's exit tile ($36): its two property bytes in the game's table
MAP, AT_X, AT_Y, CAMERA_X, CAMERA_Y, STEPS = 0x48, 0x68, 0x69, 0x29, 0x2A, 0xF5


class Nes(Snes):
    MIN_RAM = 0x800


def play(nes, steps):
    """tap a button (name), tap it N times (a*7), hold it (right:16), or run frames (120)."""
    for step in steps.split():
        if step.isdigit():
            nes.run(int(step))
        elif ":" in step:
            button, frames = step.split(":")
            nes.press(button)
            nes.run(int(frames))
            nes.release()
            nes.run(2)
        else:
            button, _, times = step.partition("*")
            for _ in range(int(times or 1)):
                nes.press(button)
                nes.run(4)
                nes.release()
                nes.run(12)


def cartridge_ram(nes):
    nes.lib.retro_get_memory_data.restype = __import__("ctypes").c_void_p
    nes.lib.retro_get_memory_size.restype = __import__("ctypes").c_size_t
    size, addr = nes.lib.retro_get_memory_size(0), nes.lib.retro_get_memory_data(0)
    if not addr or size < 0x2000:
        raise RuntimeError("the core gives no cartridge RAM")
    return (__import__("ctypes").c_uint8 * size).from_address(addr)


def reach_field(nes):
    """Load the kept state, or play the opening and keep it."""
    if STATE.exists():
        nes.run(2)
        nes.load_state(str(STATE))
    else:
        play(nes, OPENING)
        if (nes.ram[MAP], (nes.ram[AT_X], nes.ram[AT_Y])) != (START_MAP, START_AT):
            raise RuntimeError(f"the opening ended on map {nes.ram[MAP]} at {(nes.ram[AT_X], nes.ram[AT_Y])}, "
                               f"not map {START_MAP} at {START_AT}")
        STATE.parent.mkdir(parents=True, exist_ok=True)
        nes.save_state(str(STATE))


def signed(value):
    return value - 0x40 if value >= 0x30 else value


def screen_of(nes, path):
    nes.screenshot(str(path), 1)
    return np.asarray(Image.open(path).convert("RGB"))


def reader_screen(game, mid, camera):
    """(240, 256, 3) the reader's pictures of the cells a screen shows, and the tile of each cell."""
    room = game.maps[mid]
    pictures = game.tiles(room.look)
    high, wide = room.tiles.shape
    canvas = np.zeros((240, 256, 3), np.uint8)
    cells = np.zeros((15, 16), np.int16)
    for row in range(15):
        for col in range(16):
            x, y = camera[0] + col, camera[1] + row
            tile = int(room.tiles[y, x]) if 0 <= x < wide and 0 <= y < high else game.fill[mid]
            cells[row, col] = tile & 0x7F
            canvas[row * 16:row * 16 + 16, col * 16:col * 16 + 16] = pictures[tile & 0x7F][..., :3]
    return canvas, cells


def compare(screen, mine):
    """(cells that differ as a 15 x 16 mask, {reader colour: emulator colour})."""
    pairs = Counter(zip(map(tuple, mine.reshape(-1, 3).tolist()), map(tuple, screen.reshape(-1, 3).tolist())))
    shown = {}
    for (theirs, ours), _ in pairs.most_common():
        shown.setdefault(theirs, ours)
    expect = np.zeros_like(mine)
    for theirs, ours in shown.items():
        expect[np.all(mine == theirs, axis=2)] = ours
    wrong = np.any(expect != screen, axis=2)
    return wrong.reshape(15, 16, 16, 16).swapaxes(1, 2).reshape(15, 16, 256).any(axis=2), wrong, shown


def visit(nes, sram, game, mid, shots=None):
    nes.load_state(str(STATE))
    nes.ram[EXIT_PROPS], nes.ram[EXIT_PROPS + 1] = 0x81, mid
    play(nes, "right:16 6 down:140 180")
    row = {"map": mid, "name": game.maps[mid].name}
    if nes.ram[MAP] != mid:
        row["arrived"] = False
        return row
    at = (int(nes.ram[AT_X]), int(nes.ram[AT_Y]))
    camera = (signed(int(nes.ram[CAMERA_X])), signed(int(nes.ram[CAMERA_Y])))
    room = game.maps[mid]
    live = np.frombuffer(bytes(sram[0x1000:0x1400]), np.uint8).reshape(32, 32)
    props = np.frombuffer(bytes(nes.ram[0x400:0x500]), np.uint8).reshape(128, 2)
    theirs = np.asarray(game.map_tile_props[mid], np.uint8).copy()
    same_props = props.copy()
    same_props[0x36, 0] = theirs[0x36, 0]              # the byte this tool wrote stays in the game's table
    folder = Path(shots) if shots else Path(tempfile.gettempdir())
    path = folder / f"ff2_map{mid:03d}.png"
    screen = screen_of(nes, path)
    mine, cells = reader_screen(game, mid, camera)
    odd, wrong, shown = compare(screen, mine)
    party = np.zeros((15, 16), bool)
    party[6:8, 7] = True
    row.update(arrived=True, at=list(at), expected_at=[int(game.map_x[mid]), int(game.map_y[mid]) & 0x1F], camera=list(camera),
               map_cells_differ=int((live != room.tiles).sum()) if room.tiles.shape == (32, 32) else -1,
               props_differ=int(np.any(same_props != theirs, axis=1).sum()),
               screen_cells_differ=int((odd & ~party).sum()), colours=len(shown),
               colours_one_to_one=len(set(shown.values())) == len(shown),
               tiles_seen_clean=sorted({int(t) for t in cells[~odd]}), tiles_seen_differ=sorted({int(t) for t in cells[odd & ~party]}),
               colour_pairs=sorted([list(theirs), list(ours)] for theirs, ours in shown.items()))
    if shots:
        diff = screen.copy()
        diff[wrong] = (255, 0, 0)
        gap = np.full((240, 6, 3), 255, np.uint8)
        Image.fromarray(np.concatenate([screen, gap, mine, gap, diff], axis=1)).save(path)
    else:
        path.unlink(missing_ok=True)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("maps", nargs="*", type=int)
    parser.add_argument("--all", action="store_true", help="every field map of the ROM")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--shots")
    args = parser.parse_args()
    game = nes_ff2.Game()
    maps = sorted(mid for mid in game.maps if mid < 0x100) if args.all else args.maps
    if args.shots:
        os.makedirs(args.shots, exist_ok=True)
    tmp = tempfile.mkdtemp()
    copy = os.path.join(tmp, "g.nes")
    shutil.copyfile(nes_common.ROMS / "ff2.nes", copy)
    nes = Nes(copy, core=CORE)
    rows = []
    try:
        sram = cartridge_ram(nes)
        reach_field(nes)
        for mid in maps:
            rows.append(visit(nes, sram, game, mid, args.shots))
    finally:
        nes.close()
        shutil.rmtree(tmp, ignore_errors=True)
    reached = [row for row in rows if row.get("arrived")]
    clean = [row for row in reached if not row["map_cells_differ"] and not row["props_differ"] and not row["screen_cells_differ"]
             and row["colours_one_to_one"]]
    looks = {}
    for row in reached:
        seen = looks.setdefault(str(game.maps[row["map"]].look), [set(), set()])
        seen[0].update(row["tiles_seen_clean"])
        seen[1].update(row["tiles_seen_differ"])
    # one NES colour is one emulator colour in every room: a room that shows a reader colour as another one
    # than most rooms do has a colour the reader got wrong (the cell check above cannot see that)
    votes = {}
    for row in reached:
        for theirs, ours in row["colour_pairs"]:
            votes.setdefault(tuple(theirs), Counter())[tuple(ours)] += 1
    usual = {theirs: seen.most_common(1)[0][0] for theirs, seen in votes.items()}
    for row in reached:
        row["colours_off"] = [[theirs, ours, list(usual[tuple(theirs)])] for theirs, ours in row["colour_pairs"]
                              if usual[tuple(theirs)] != tuple(ours)]
    clean = [row for row in clean if not row["colours_off"]]
    print(f"FF II: {len(rows)} rooms asked, {len(reached)} reached; map tiles differ in "
          f"{sum(1 for row in reached if row['map_cells_differ'])} rooms, tile properties in "
          f"{sum(1 for row in reached if row['props_differ'])}; colours off in "
          f"{sum(1 for row in reached if row['colours_off'])}; all clean in {len(clean)} rooms")
    for row in rows:
        if not row.get("arrived"):
            print(f"  map {row['map']:3d} {row['name']}: not reached")
        elif row not in clean:
            print(f"  map {row['map']:3d} {row['name']}: map cells {row['map_cells_differ']}, props {row['props_differ']}, "
                  f"screen cells {row['screen_cells_differ']} of 238, colours 1:1 {row['colours_one_to_one']}, at {row['at']} "
                  f"(expected {row['expected_at']})" + "".join(f"; reader {a} is {b}, elsewhere {c}" for a, b, c in row["colours_off"][:4]))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"rooms": rows, "looks": {look: {"tiles_clean": sorted(a), "tiles_differ": sorted(b - a)}
                                                                 for look, (a, b) in looks.items()}}, indent=1) + "\n", encoding="utf-8")
        print(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
