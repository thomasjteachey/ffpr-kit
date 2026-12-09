"""Check the ROM tile reader against the game itself: every FFIV field map, in the emulator.

    python tools/snes_tile_emu_check.py [MAP ...] [--jobs N] [--out FILE] [--shots DIR]

snes_tile_sources.py draws a SNES map from the ROM by rules worked out by hand: where a sheet's
characters are, which palette a map takes, how the two layers lie on each other. The plugin draws
the same way (and proves it with checksums), so if the reader is wrong the game shows wrong tiles
with every check green. This tool asks the SNES: it sends Cecil into each map in the windowless
emulator (tools/snes_harness.py), takes the screen, and compares it cell by cell with the reader's
picture of the same cells.

How a map is reached: in a scratch copy of the ROM the room next to Castle Baron's entrance hall
is given the wanted map's properties (layout, sheet, palette, second layer), and the door into it
is pointed at the cell to look at. The state is the one snes_tile_vram.py uses (Cecil free to walk
in the entrance hall at the start of the game). Underground and moon maps (256 and up) are reached
the same way with the game's own "which world" byte set.

A cell counts as the same when all 256 pixels are (5 bits a channel). An animated tile is compared
with every step of its cycle. People walk about on the SNES, so one cell differing proves nothing:
the verdict is per picture (a look's BG1 tile over a BG2 tile). A picture seen the same anywhere
is right. Otherwise, in this order:

  moved    the same once the second layer is slid over: the game scrolls BG2 by itself (the water of
           moats, harbours and seas) or with the camera (a cave's far wall). The picture is what the
           SNES shows at one moment.
  cycling  within NEAR pixels: the right shapes, and a few pixels whose colour the game cycles (the
           blinking lights of the towers). The reader does not know palette animation.
  wrong    seen several times and never close: the reader's picture is not what the SNES shows (a
           layer the game blends instead of laying on top: pools, mist).

Writes data/snes_tile_emu_ff4.json, the verdicts (snes_tile_retile.py keeps the PR's tile wherever
the SNES picture is "wrong"), and build/snes_tiles_v5/emu_check_ff4.json, the whole count by map.
"""

import argparse
from collections import defaultdict
import json
from multiprocessing import Pool
import os
from pathlib import Path
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
VERDICTS = ROOT / "data" / "snes_tile_emu_ff4.json"
ENTRY = 0x2A                # the room the entrance hall's south door leads to; 256 + ENTRY underground
DOOR = 0xA8811              # that door in the ROM: x, y, map, x of arrival | facing << 6, y of arrival
WAIT = 150                  # frames for the room to fade in
HALF = (7, 6)               # whole cells on screen left of and above Cecil's
SPAN = (16, 13)             # whole cells on screen
BANNER = 3                  # rows of them under the room's name, which stays up until Cecil moves
NEAR = 24                   # pixels of a cell that may differ for it to count as the same shapes


def frame(snes):
    """The screen as (224, 256, 3), 5 bits a channel in the high bits."""
    snes._want_frame = True
    snes.run(1)
    data, width, height, pitch, kind = snes.last_frame
    if kind == 1:
        pixels = np.frombuffer(data, np.uint8).reshape(height, pitch)[:, :width * 4].reshape(height, width, 4)
        return pixels[..., [2, 1, 0]] & 0xF8
    words = np.frombuffer(data, np.uint8).reshape(height, pitch)[:, :width * 2].copy().view(np.uint16)
    shifts = (11, 6, 0) if kind == 2 else (10, 5, 0)
    return np.stack([(words >> shift & 31) << 3 for shift in shifts], -1).astype(np.uint8)


def windows(shows):
    """Cells to stand Cecil on so that every cell of the map that shows something is on screen once."""
    out = []
    for cy in (3, 13, 23, 25):
        for cx in (7, 23):
            part = shows[cy - HALF[1] + BANNER:cy - HALF[1] + SPAN[1], cx - HALF[0]:cx - HALF[0] + SPAN[0]]
            if part.any():
                out.append((cx, cy))
    return out


class Reader:
    def __init__(self):
        sys.path.insert(0, str(Path(__file__).parent))
        from snes_art_45 import rom_bytes
        from snes_tile_atlases_45 import lorom
        from snes_tile_sources import Source
        from snes_tile_vram import STATE
        self.rom = bytes(rom_bytes(4))
        self.props = lorom(0x159C84)
        self.source = Source(4)
        self.state = STATE
        self._ticks = {}

    def cells(self, mid):
        """{(x, y): (upper, lower)} and which cells show something."""
        field = self.source.fields[mid]
        shows = np.zeros((32, 32), bool)
        tiles = {}
        for y in range(32):
            for x in range(32):
                tiles[x, y] = pair = self.source.cell(field, x, y)
                picture = self.source.picture(field.look, *pair)
                seen = picture[..., :3][picture[..., 3] > 0]
                shows[y, x] = len(seen) and bool((seen != seen[0]).any())
        return tiles, shows

    def picture(self, look, upper, lower, tick=0):
        """A cell's pixels over black at one tick of the look's cycle, 5 bits a channel."""
        key = look, upper, lower, tick
        if key not in self._ticks:
            source = self.source
            low, high = source.tick_tile(look, 0, upper, tick)
            if lower is not None:
                back_low, back_high = source.tick_tile(look, 1, lower, tick)
                low = np.where(low[..., 3:] > 0, low, back_low)
                high = np.where(high[..., 3:] > 0, high, back_high)
            both = np.where(high[..., 3:] > 0, high, low)
            self._ticks[key] = (both[..., :3] * (both[..., 3:] > 0)) & 0xF8
        return self._ticks[key]

    def layer(self, mid, which, tick):
        """One layer of the whole map as (under sprites, over sprites): 512 x 512 RGBA each."""
        key = "layer", mid, which, tick
        if key not in self._ticks:
            field = self.source.fields[mid]
            count = self.source.look_tiles(field.look)[0]
            tiles = [self.source.tick_tile(field.look, which, number, tick) for number in range(count)]
            grid = np.clip(field.layers[which], 0, count - 1)
            self._ticks[key] = tuple(np.stack([tile[part] for tile in tiles])[grid].transpose(0, 2, 1, 3, 4).reshape(512, 512, 4)
                                     for part in (0, 1))
        return self._ticks[key]

    def slid(self, mid, screen, cx, cy, cells):
        """{(x, y)} of the cells that are the same once BG2 is slid: the slide (dx, dy, tick) most of them agree on."""
        field = self.source.fields[mid]
        if field.layers[1] is None or len(cells) < 4:
            return set()
        sample = cells[::max(1, len(cells) // 12)]
        best = (0, None)
        # a BG2 tile that is itself animated may be at any of its steps
        swaps = any(self.source.late(field.look, 1, int(field.layers[1][y % 32, x % 32])) for x, y in sample)
        for tick in range(min(4, self.source.ticks(field.look)) if swaps else 1):
            first, second = self.layer(mid, 0, tick), self.layer(mid, 1, tick)
            votes = np.zeros((32, 32), np.int32)
            for x, y in sample:
                votes += self._slides(first, second, screen, cx, cy, x, y)
            if votes.max() > best[0]:
                dy, dx = np.unravel_index(int(votes.argmax()), votes.shape)
                best = int(votes.max()), (int(dx), int(dy), tick)
        if best[1] is None or best[0] < max(2, .5 * len(sample)):
            return set()
        dx, dy, tick = best[1]
        first, second = self.layer(mid, 0, tick), self.layer(mid, 1, tick)
        return {(x, y) for x, y in cells if self._slides(first, second, screen, cx, cy, x, y, (dx, dy))[0, 0]}

    @staticmethod
    def _slides(first, second, screen, cx, cy, x, y, only=None):
        """(32, 32) bool: is the cell the same with BG2 slid by (dx - 16, dy - 16) pixels? Indexed [dy, dx].
        `only`: just that (dx, dy), as (1, 1)."""
        sx, sy = x - cx + HALF[0], y - cy + HALF[1]
        block = screen[sy * 16 + 15:sy * 16 + 31, sx * 16:sx * 16 + 16]
        rows = (np.arange(y * 16 - 16, y * 16 + 31)) % 512
        cols = (np.arange(x * 16 - 16, x * 16 + 31)) % 512
        if only:
            rows, cols = rows[only[1]:only[1] + 16], cols[only[0]:only[0] + 16]
        windows = [np.lib.stride_tricks.sliding_window_view(part[np.ix_(rows, cols)], (16, 16), axis=(0, 1))
                   for part in second]                                  # (32, 32, 4, 16, 16) each
        low, high = (part[y * 16:y * 16 + 16, x * 16:x * 16 + 16].transpose(2, 0, 1) for part in first)
        under = np.where(low[3:] > 0, low, windows[0])
        over = np.where(high[3:] > 0, high, windows[1])
        both = np.where(over[:, :, 3:] > 0, over, under)
        shown = (both[:, :, :3] * (both[:, :, 3:] > 0)) & 0xF8          # (32, 32, 3, 16, 16)
        return (shown == block.transpose(2, 0, 1)[None, None]).all(axis=(2, 3, 4))

    def visit(self, mid, places, shots=None):
        """[(cx, cy, screen)] for each place; a place the game would not stand Cecil on is left out."""
        from snes_harness import Snes
        entry = ENTRY + (256 if mid >= 256 else 0)
        out = []
        for cx, cy in places:
            patched = bytearray(self.rom)
            patched[self.props + entry * 13:self.props + entry * 13 + 13] = self.rom[self.props + mid * 13:self.props + mid * 13 + 13]
            patched[DOOR + 3] = cx | (patched[DOOR + 3] & 0xC0)
            patched[DOOR + 4] = cy
            handle, path = tempfile.mkstemp(suffix=".sfc")
            os.write(handle, bytes(patched))
            os.close(handle)
            snes = Snes(path)
            try:
                snes.load_state(str(self.state))
                for _ in range(2):                       # the state may have the menu open
                    snes.press("b")
                    snes.run(4)
                    snes.release()
                    snes.run(90)
                if mid >= 256:
                    snes.wr(0x1700, 1)                   # the world the next map is read from
                start, frames = snes.rd(0x1702), 0
                snes.press("down")
                while snes.rd(0x1702) == start and frames < 900:
                    snes.run(4)
                    frames += 4
                snes.release()
                snes.run(WAIT)
                if snes.rd(0x1702) != ENTRY or (snes.rd(0x1706), snes.rd(0x1707)) != (cx, cy):
                    continue                             # an exit or an event of the stand-in room took him away
                screen = frame(snes)
                out.append((cx, cy, screen))
                if shots:
                    from PIL import Image
                    Image.fromarray(screen).save(Path(shots) / f"ff4_map{mid}_{cx}_{cy}.png")
            finally:
                snes.close()
                os.remove(path)
        return out

    def check(self, mid, shots=None):
        """{"cells", "same", "moved", "near", "pictures": {key: [seen, same, near, moved]}} for one map."""
        field = self.source.fields[mid]
        tiles, shows = self.cells(mid)
        ticks = self.source.ticks(field.look)
        row = {"map": mid, "look": list(field.look), "shows": int(shows.sum()), "cells": 0, "same": 0, "moved": 0,
               "near": 0, "pictures": {}}
        seen = {}
        for cx, cy, screen in self.visit(mid, windows(shows), shots):
            graded = {}
            for sy in range(BANNER, SPAN[1]):
                for sx in range(SPAN[0]):
                    x, y = cx - HALF[0] + sx, cy - HALF[1] + sy
                    if not (0 <= x < 32 and 0 <= y < 32) or not shows[y, x]:
                        continue
                    upper, lower = tiles[x, y]
                    block = screen[sy * 16 + 15:sy * 16 + 31, sx * 16:sx * 16 + 16]
                    moving = self.source.late(field.look, 0, upper) or self.source.late(field.look, 1, lower)
                    if moving:      # each pixel row may be at its own step (flowing water moves a row at a time)
                        steps = np.stack([self.picture(field.look, upper, lower, tick) for tick in range(ticks)])
                        off = int((steps != block[None]).any(axis=3).sum(axis=2).min(axis=0).sum())
                    else:
                        off = int((self.picture(field.look, upper, lower) != block).any(axis=2).sum())
                    graded[x, y] = 3 if off == 0 else 1 if off <= NEAR else 0
            # 3 the same, 2 the same with BG2 slid, 1 near, 0 different
            for xy in self.slid(mid, screen, cx, cy, [xy for xy, grade in graded.items() if grade < 3 and tiles[xy][1] is not None]):
                graded[xy] = 2
            for (x, y), grade in graded.items():
                seen[x, y] = max(seen.get((x, y), 0), grade)
                upper, lower = tiles[x, y]
                entry = row["pictures"].setdefault(f"{upper},{-1 if lower is None else lower}", [0, 0, 0, 0])
                entry[0] += 1
                entry[1] += grade == 3
                entry[2] += grade == 1
                entry[3] += grade == 2
        row["cells"] = len(seen)
        row["same"] = sum(1 for grade in seen.values() if grade == 3)
        row["moved"] = sum(1 for grade in seen.values() if grade == 2)
        row["near"] = sum(1 for grade in seen.values() if grade == 1)
        return row


READER = None


def work(job):
    global READER
    if READER is None:
        READER = Reader()
    mid, shots = job
    try:
        return READER.check(mid, shots)
    except Exception as error:                      # one map must not stop the run
        return {"map": mid, "error": repr(error)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("maps", nargs="*", type=int, help="SNES map numbers (default: every field map)")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "snes_tiles_v5" / "emu_check_ff4.json")
    parser.add_argument("--shots", type=Path, help="also save every screen here")
    args = parser.parse_args()
    reader = Reader()
    maps = args.maps or sorted(reader.source.fields)
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    jobs = [(mid, str(args.shots) if args.shots else None) for mid in maps]
    rows = []
    with Pool(min(args.jobs, len(jobs))) as pool:
        for n, row in enumerate(pool.imap_unordered(work, jobs)):
            rows.append(row)
            if (n + 1) % 25 == 0:
                print(f"{n + 1} of {len(jobs)} maps", file=sys.stderr, flush=True)
    rows.sort(key=lambda row: row["map"])
    # the verdict per picture of a look
    pictures = defaultdict(lambda: [0, 0, 0, 0, set()])
    for row in rows:
        for key, (seen, same, near, moved) in row.get("pictures", {}).items():
            entry = pictures[tuple(row["look"]), key]
            for n, count in enumerate((seen, same, near, moved)):
                entry[n] += count
            entry[4].add(row["map"])

    def named(test):
        return {f"{look[0]},{look[1]}:{key}": {"seen": entry[0], "maps": sorted(entry[4])}
                for (look, key), entry in sorted(pictures.items()) if test(*entry[:4])}

    moved = named(lambda seen, same, near, moved: not same and moved)
    cycling = named(lambda seen, same, near, moved: not same and not moved and near)
    wrong = named(lambda seen, same, near, moved: not same and not moved and not near and seen >= 2)
    once = sum(1 for seen, same, near, slid, _ in pictures.values() if not same and not slid and not near and seen < 2)
    summary = {"maps": len(rows), "errors": [row["map"] for row in rows if "error" in row],
               "cells_seen": sum(row.get("cells", 0) for row in rows),
               "cells_same": sum(row.get("same", 0) for row in rows),
               "cells_same_with_bg2_moved": sum(row.get("moved", 0) for row in rows),
               "cells_same_shapes": sum(row.get("near", 0) for row in rows),
               "pictures": len(pictures), "pictures_right": sum(1 for entry in pictures.values() if entry[1]),
               "pictures_moved": len(moved), "pictures_cycling": len(cycling),
               "pictures_wrong": len(wrong), "pictures_seen_once_and_different": once}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"summary": summary, "wrong": wrong, "moved": moved, "cycling": cycling, "maps": rows},
                                   indent=1), encoding="utf-8")
    if not args.maps:           # the whole game: the verdicts the table builder reads
        VERDICTS.write_text(json.dumps({
            "about": "FFIV: what the windowless emulator says of the ROM reader's pictures (tools/snes_tile_emu_check.py). "
                     "A key is 'sheet,palette:BG1 tile,BG2 tile'. wrong: the SNES never shows the reader's picture "
                     "(snes_tile_retile.py keeps the PR's tile there). moved: right once BG2 is slid (water the game "
                     "scrolls, a far wall that moves with the camera). cycling: right but for a few pixels whose colour "
                     "the game cycles.",
            "summary": summary, "wrong": sorted(wrong), "moved": sorted(moved), "cycling": sorted(cycling)}, indent=1) + "\n",
            encoding="utf-8")
    print(json.dumps(summary))
    for key, entry in sorted(wrong.items(), key=lambda item: -item[1]["seen"])[:20]:
        print("  never the same:", key, entry)
    print(args.out)


if __name__ == "__main__":
    main()
