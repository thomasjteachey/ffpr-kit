"""Check the FFVI tile reader against the game itself: a field map's characters, colours and screen
in the windowless emulator (tools/snes_harness.py).

    python tools/snes_tile_emu_ff6.py MAP[@X,Y][+HEX] ... [--shots DIR] [--out FILE] [--jobs N]
    python tools/snes_tile_emu_ff6.py --all [--out FILE] [--jobs N]
    python tools/snes_tile_emu_ff6.py --palettes [--jobs N]

snes_tile_sources.py draws a SNES map from the ROM by rules worked out by hand: which graphics sets
land where in video memory, what the animated characters at 640-703 are, which palette a map has.
The plugin draws the same way (and proves it with checksums), so if the reader is wrong the game
shows wrong tiles with every check green. This asks the SNES. (It found the fourth graphics set
missing from 80 maps: snes_tile_sources.ff6_graphics.)

How a map is reached: in a scratch copy of the ROM the new game's opening script (CA/5E33) is
replaced by one that makes Terra the party and loads the wanted map at the wanted cell, so the game
starts there: the map's own entrance event runs as it does when the room is walked into. +HEX adds
event commands after the load (a room an event recolours as it loads it: `258@4,9+610704FF` is the
grey room of Kefka's Tower, command 61 = colour range). The ROM copy is deleted afterwards.

What is compared with the reader's look of the map:
  characters  video memory's characters 0-703 (the four graphics sets and the animated characters)
              against look.vram; the animated ones against every tick of the reader's cycle
  colours     the palette the game shows (work RAM $7E7400, colours 0-127) against look.pal; colour 0
              of each sixteen is see-through and not compared. A colour that changes while the party
              stands there is being cycled (water, lights) and is listed apart ("cycled"); so are
              the ones the game sets on every map (1-3: the text's; 121-127: the window's; no
              tile of a room the mod draws uses them)
--shots keeps the screen (the party stands on the cell asked for, the screen's cell 7,7).

--all goes through every field map the reader has and writes the maps that differ (default
build/snes_tiles_v5/emu_check_ff6.json). With the reader right, what is left are the maps whose
entrance event recolours them: the opera's rafters dim the stage below, Cyan's dream is sepia.

--palettes writes those down for the reader: data/snes_tile_ff6_palettes.json, for each map the
colours the game shows it in that the ROM's palette does not have: after its entrance event (in a
new game: no story has happened), and after each scene of data/snes_tile_ff6_scenes.json (a map and
the palette commands an event runs as it loads it). snes_tile_sources.py makes a look of each
(Source.variants) and snes_tile_retile.py draws a room with one where the PR's own art is clearly
nearer it: the PR paints such rooms the way the SNES shows them, grey or sepia.
"""

import argparse
import ctypes
import json
from multiprocessing import Pool
import os
from pathlib import Path
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "snes_tiles_v5" / "emu_check_ff6.json"
PALETTES = ROOT / "data" / "snes_tile_ff6_palettes.json"
SCENES = ROOT / "data" / "snes_tile_ff6_scenes.json"
SCRIPT = 0x0A5E33           # CA/5E33 in the ROM: the script a new game runs (117 bytes to its return)
ROOM = 117
START = (                   # its beginning, kept: Terra made, named, shown and put in party 1
    "7F001D 400000 3D00 3F0001 370000 430002 D4E0 D4F0 3C00FFFFFF 4601")
WAIT = 420                  # frames from power on for the map to be loaded and faded in
CHARACTERS = 704            # the characters of the graphics sets and the animated ones
PALETTE = 0x7400            # the colours on screen, 2 bytes each (BG 0-127, then the sprites')
LATER = (0, 7, 16, 29, 64, 131)    # frames between the looks at the colours: a colour that changes is being cycled
GAME = {1, 2, 3, 121, 122, 123, 124, 125, 126, 127}     # colours the game sets itself on every map (listed apart)
WORLDS = 3                  # maps 0-2 are the world maps: not field maps, whatever their properties say


def patched(rom, mid, x, y, extra=b""):
    """The ROM with a new game starting on map `mid` at (x, y); `extra` runs after the load."""
    script = bytes.fromhex(START.replace(" ", ""))
    script += bytes([0x6B, mid & 0xFF, mid >> 8 | 0x20, x, y, 0x80])    # load the map, facing down; 0x80: its entrance event runs
    script += bytes(extra) + bytes([0x96, 0xFE])                        # fade in; return
    if len(script) > ROOM:
        raise ValueError("too many commands after the load")
    out = bytearray(rom)
    out[SCRIPT:SCRIPT + len(script)] = script
    return bytes(out)


def visit(rom, mid, x, y, extra=b"", shot=None, frames=WAIT):
    """(video memory's bytes, the 128 BG colours as words at each of LATER's moments, the map the
    game says it is on)."""
    sys.path.insert(0, str(Path(__file__).parent))
    from snes_harness import Snes
    handle, path = tempfile.mkstemp(suffix=".sfc")
    os.write(handle, patched(rom, mid, x, y, extra))
    os.close(handle)
    snes = Snes(path)
    try:
        snes.run(frames)
        snes.lib.retro_get_memory_data.restype = ctypes.c_void_p
        memory = snes.lib.retro_get_memory_data(3)
        vram = ctypes.string_at(memory, CHARACTERS * 32)
        at = snes.rd16(0x1F64) & 0x1FF
        if shot:
            snes.screenshot(str(shot), scale=2)
        words = []
        for more in LATER:
            snes.run(more)
            words.append(np.frombuffer(bytes(snes.ram[PALETTE:PALETTE + 256]), "<u2").copy())
        return vram, np.array(words), at
    finally:
        snes.close()
        os.remove(path)


def colours(look):
    """The reader's 128 colours as the game's words (None where it has none: colour 0 of each sixteen)."""
    out = []
    for entry in look.pal:
        out.append(None if entry is None else (entry[0] >> 3) | (entry[1] >> 3) << 5 | (entry[2] >> 3) << 10)
    return out


def spans(numbers):
    """[[first, last]...] of a sorted list of numbers."""
    out = []
    for n in numbers:
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


def check(job):
    """One map's verdict: {"map", "status", "characters", "animated", "colours", "cycled", "shown"...}."""
    mid, x, y, extra, shot = job
    sys.path.insert(0, str(Path(__file__).parent))
    from snes_tile_sources import Source, World, FF6_ANIMATED, ff6_animated
    global _source
    try:
        source = _source
    except NameError:
        source = _source = Source(6)
    field = source.fields.get(mid)
    if field is None or isinstance(field.look, World):
        return {"map": mid, "status": "not a field map"}
    look = field.look
    vram, words, at = visit(source.rom, mid, x, y, extra, shot)
    row = {"map": mid, "at": [x, y], "look": source._look_map[look], "animation": look.animation}
    if extra:
        row["commands"] = extra.hex().upper()
    if at != mid:
        row["status"] = f"the game is on map {at}"
        return row
    mine = bytes(look.vram[:CHARACTERS * 32])
    plain = [n for n in range(FF6_ANIMATED) if vram[n * 32:n * 32 + 32] != mine[n * 32:n * 32 + 32]]
    ticks = [bytes(ff6_animated(source.rom, look.animation, tick)) for tick in range(source.ticks(look))]
    moving = []
    for n in range(FF6_ANIMATED, CHARACTERS):
        k = (n - FF6_ANIMATED) * 32
        if not any(vram[n * 32:n * 32 + 32] == tick[k:k + 32] for tick in ticks):
            moving.append(n)
    wanted = colours(look)
    cycled = [n for n in range(128) if wanted[n] is not None and (words[:, n] != words[0, n]).any()]
    words = words[0]
    wrong = [n for n in range(128) if wanted[n] is not None and int(words[n]) != wanted[n] and n not in cycled]
    own = [n for n in wrong if n in GAME]
    wrong = [n for n in wrong if n not in GAME]
    row.update(characters=spans(plain), animated=spans(moving), colours=spans(wrong), cycled=spans(cycled),
               game=spans(own), status="differs" if plain or moving else "recoloured" if wrong else "cycling" if cycled else "same")
    if wrong:
        row["shown"] = {n: f"{int(words[n]):04x}" for n in wrong}
        row["colour_sample"] = [[n, f"{int(words[n]):04x}", f"{wanted[n]:04x}"] for n in wrong[:6]]
    return row


def centre(source, mid):
    """A cell of the map that shows something, for the party to stand on."""
    first = source.fields[mid].layers[0]
    ys, xs = np.nonzero(first > 0)
    if not len(xs):
        return 8, 8
    return int(np.median(xs)), int(np.median(ys))


def write_palettes(rows):
    """data/snes_tile_ff6_palettes.json from the rows of every map and scene."""
    maps = {}
    for row in rows:
        if not row.get("shown"):
            continue
        why = f"after the commands {row['commands']}" if row.get("commands") else "after its entrance event"
        entry = {"why": why, "colours": {str(n): word for n, word in row["shown"].items()}}
        if entry["colours"] not in [other["colours"] for other in maps.get(str(row["map"]), ())]:
            maps.setdefault(str(row["map"]), []).append(entry)
    about = ("The colours the SNES shows a FFVI map in where they are not its palette's: {map: [{why, colours: "
             "{colour 0-127: the word the game shows}}]}. From the emulator: tools/snes_tile_emu_ff6.py --palettes "
             "(entrance events in a new game, and the scenes of snes_tile_ff6_scenes.json). "
             "snes_tile_sources.py makes a look of each; snes_tile_retile.py uses one where the PR's art is nearer it.")
    lines = ["{", f' "about": {json.dumps(about)},', ' "maps": {']
    body = []
    for mid in sorted(maps, key=int):
        entries = ",\n   ".join(json.dumps(entry) for entry in maps[mid])
        body.append(f'  "{mid}": [\n   {entries}\n  ]')
    lines.append(",\n".join(body))
    lines += [" }", "}"]
    PALETTES.write_text("\n".join(lines) + "\n", newline="\n")
    return maps


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("maps", nargs="*")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--palettes", action="store_true")
    parser.add_argument("--shots")
    parser.add_argument("--out")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).parent))
    from snes_tile_sources import Source
    source = Source(6)
    jobs = []
    everything = args.all or args.palettes
    wanted = [str(mid) for mid in sorted(source.fields) if mid >= WORLDS] if everything else list(args.maps)
    if args.palettes:
        wanted += [f"{scene['map']}+{scene['commands']}" for scene in json.loads(SCENES.read_text())["scenes"]]
    if args.shots:
        Path(args.shots).mkdir(parents=True, exist_ok=True)
    for word in wanted:
        word, _, extra = word.partition("+")
        word, _, where = word.partition("@")
        mid = int(word)
        if mid not in source.fields or not hasattr(source.fields[mid].look, "vram"):
            continue
        x, y = map(int, where.split(",")) if where else centre(source, mid)
        shot = str(Path(args.shots) / f"ff6_map{mid}_{x}_{y}.png") if args.shots else None
        jobs.append((mid, x, y, bytes.fromhex(extra), shot))
    if args.jobs > 1 and len(jobs) > 1:
        with Pool(args.jobs) as pool:
            rows = pool.map(check, jobs, chunksize=4)
    else:
        rows = [check(job) for job in jobs]
    counts = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    for row in rows:
        if row["status"] == "differs" or not everything:
            print(json.dumps({key: value for key, value in row.items() if key != "shown"})[:400])
    print("EMU FF6:", ", ".join(f"{count} {status}" for status, count in sorted(counts.items())))
    if everything or args.out:
        out = Path(args.out) if args.out else OUT
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"maps": rows, "counts": counts}, indent=1), newline="\n")
        print(out)
    if args.palettes:
        maps = write_palettes(rows)
        print(f"{PALETTES}: {sum(map(len, maps.values()))} palettes of {len(maps)} maps")
    return 1 if counts.get("differs") else 0


if __name__ == "__main__":
    sys.exit(main())
