"""Record from the emulator what FFIV puts in video memory for each of its field tile sheets.

    python tools/snes_tile_vram.py [--state STATE] [--check]

Reading a sheet's characters straight from the ROM needs the game's own loading rules: how many
characters each sheet has, which sheets run on into the next one's data, and which of the sixteen
characters at 288-303 are swapped for animation frames (water, torches, banners) and when. The
old address table got several sheets wrong (sheet 5, Castle Baron's outside, lost 78 of its 128
tiles). So the game does the loading: in a scratch copy of the ROM every map is given the wanted
sheet, the emulator walks Cecil out of the room he starts in, and the next room's characters are
read from video memory over one animation cycle.

Writes build/snes_tile_cache/ff4_sheets.npz: for each sheet its 384 characters (4 bits a pixel,
as in video memory) at each step of the animation cycle; steps are 8 frames apart.
--check compares it with the ROM read directly.

Flowing water (the cave sheet's rivers and falls) is not swapped but redrawn: the game turns the
rows of a pair of characters a pixel at a time. --flow records the sheets that have such
characters frame by frame (ff4_flow.npz) and works the rule out (find_flow).

data/snes_tile_ff4_chars.json is what comes of it all: where in the ROM each character is and how
it moves. snes_tile_sources.py and the plugin draw FFIV's tiles from the ROM with it.

The state is any save state of the windowless emulator (tools/snes_harness.py) with Cecil free to
walk in Castle Baron's entrance room at the start of the game; the copy used is kept beside the output.
"""

import argparse
import ctypes
import os
from pathlib import Path
import shutil
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "build" / "snes_tile_cache"
SHEETS = CACHE / "ff4_sheets.npz"
STATE = CACHE / "ff4_field.state"
CHARS = 384                 # characters a field map can use; the rest of video memory is sprites and text
STEP = 8                    # frames between animation steps
STEPS = 4
FLOWS = CACHE / "ff4_flow.npz"
FLOW_FRAMES = 640           # a flowing pair is back where it began after 512
FLOW_PERIOD = 32            # frames between a row's one-pixel moves
FLOW_STEPS = 16 * FLOW_PERIOD // STEP        # animation steps in a flowing sheet's cycle


class Room:
    """The emulator with Cecil just arrived in the next room, in a scratch ROM where every map uses one sheet."""

    def __init__(self, state, sheet):
        from snes_art_45 import rom_bytes
        from snes_harness import Snes
        from snes_tile_atlases_45 import lorom
        rom = rom_bytes(4)
        props = lorom(0x159C84)
        patched = bytearray(rom)
        for mid in range(383):
            patched[props + mid * 13 + 2] = sheet
        handle, self.path = tempfile.mkstemp(suffix=".sfc")
        os.write(handle, bytes(patched))
        os.close(handle)
        self.snes = snes = Snes(self.path)
        try:
            snes.load_state(str(state))
            for _ in range(2):                       # the state may have the menu open
                snes.press("b")
                snes.run(4)
                snes.release()
                snes.run(90)
            self.start, frames = snes.rd(0x1702), 0  # $1702: the map Cecil is on
            snes.press("down")
            while snes.rd(0x1702) == self.start and frames < 900:
                snes.run(4)
                frames += 4
            snes.release()
            if snes.rd(0x1702) == self.start:
                raise RuntimeError("Cecil did not leave the room: the state is not at the start of the game")
            snes.run(150)
            snes.lib.retro_get_memory_data.restype = ctypes.c_void_p
            self.memory = snes.lib.retro_get_memory_data(3)     # video memory
        except Exception:
            self.close()
            raise

    def characters(self):
        return np.frombuffer(ctypes.string_at(self.memory, CHARS * 32), np.uint8).reshape(CHARS, 32)

    def close(self):
        self.snes.close()
        os.remove(self.path)


def record(state):
    sheets = {}
    for sheet in range(16):
        room = Room(state, sheet)
        snes, memory, start = room.snes, room.memory, room.start
        try:
            # Start the recording on a step boundary: the frame something changes.
            last = ctypes.string_at(memory, CHARS * 32)
            for _ in range(64):
                snes.run(1)
                now = ctypes.string_at(memory, CHARS * 32)
                if now != last:
                    break
                last = now
            steps = []
            for _ in range(STEPS):
                steps.append(np.frombuffer(ctypes.string_at(memory, CHARS * 32), np.uint8).reshape(CHARS, 32))
                snes.run(STEP)
            sheets[f"sheet{sheet}"] = np.stack(steps)
            moving = int((np.stack(steps) != steps[0]).any(axis=(0, 2)).sum())
            print(f"sheet {sheet}: room {start} -> {snes.rd(0x1702)}, {moving} characters animate", flush=True)
        finally:
            room.close()
    CACHE.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(SHEETS, **sheets)


def record_flow(state, sheets):
    """Video memory at every frame, for the sheets whose tiles use characters the game redraws itself."""
    out = {}
    for sheet in sheets:
        room = Room(state, sheet)
        try:
            frames = []
            for _ in range(FLOW_FRAMES):
                frames.append(room.characters().copy())
                room.snes.run(1)
            out[f"sheet{sheet}"] = np.stack(frames)
            print(f"sheet {sheet}: {FLOW_FRAMES} frames recorded", flush=True)
        finally:
            room.close()
    CACHE.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(FLOWS, **out)


def pixels(raw):
    """Colour index per pixel (..., 8, 8) of characters as they lie in video memory (..., 32 bytes)."""
    rows = raw.reshape(*raw.shape[:-1], 2, 8, 2)               # planes 0/1 then 2/3, a byte pair per row
    bits = np.unpackbits(rows, axis=-1).reshape(*raw.shape[:-1], 2, 8, 2, 8)
    return (bits[..., 0, :, 0, :] | bits[..., 0, :, 1, :] << 1 | bits[..., 1, :, 0, :] << 2
            | bits[..., 1, :, 1, :] << 3).astype(np.uint8)


def load():
    """{sheet: characters (step, 384, 8, 8), colour index per pixel} from the recording."""
    if not SHEETS.exists():
        raise FileNotFoundError(f"{SHEETS}: run tools/snes_tile_vram.py first (it needs the FFIV ROM and a start state)")
    with np.load(SHEETS) as data:
        return {sheet: pixels(data[f"sheet{sheet}"]) for sheet in range(16)}


def flowed(pair, phases, frame):
    """A flowing pair (8 rows of 16 pixels, as in the ROM) at a video frame: row y turned right by
    ((frame + phases[y]) // FLOW_PERIOD) pixels."""
    return np.stack([np.roll(pair[y], (frame + phases[y]) // FLOW_PERIOD % 16) for y in range(8)])


def find_flow(rom, runs, unknown, frames):
    """The rule behind characters that are in video memory but not in the ROM as they stand.

    FFIV's flowing water is a pair of characters side by side, in the ROM where the run before them
    leaves off. The game turns each of the pair's eight rows one pixel to the right every 32 frames,
    each row at its own moment, so the water creeps instead of jumping. Returns
    [[first character, ROM offset, bits per pixel, eight row phases]] (flowed() draws it) and the
    characters it explains. `frames`: the sheet's characters at every frame (record_flow)."""
    from snes_art_45 import tile
    flows, explained = [], []
    seen = pixels(frames)                                   # (frame, 384, 8, 8)
    todo = sorted(unknown)
    while len(todo) >= 2:
        first = todo.pop(0)
        if todo[0] != first + 1:
            continue
        todo.pop(0)
        # where the pair would be if it were stored like its neighbours
        at = bits = None
        for start, count, offset, depth in runs:
            if start < first <= start + count + 3:
                at, bits = offset + (first - start) * depth * 8, depth
        if at is None:
            continue
        pair = np.hstack([np.array(tile(rom, at + n * bits * 8, bits), np.uint8).reshape(8, 8) for n in range(2)])
        shown = np.concatenate([seen[:, first], seen[:, first + 1]], axis=2)     # (frame, 8, 16)
        phases = []
        for y in range(8):
            turned = np.stack([np.roll(pair[y], turn) for turn in range(16)])
            fits = (shown[:, y, None, :] == turned[None]).all(axis=2)               # (frame, turn)
            steps = (np.arange(len(shown))[:, None] + np.arange(16 * FLOW_PERIOD)[None]) // FLOW_PERIOD % 16
            good = fits[np.arange(len(shown))[:, None], steps].all(axis=0)          # per phase
            if not good.any():
                break
            phases.append(int(np.nonzero(good)[0][0]))
        else:
            least = min(phases) // FLOW_PERIOD * FLOW_PERIOD
            flows.append([first, at, bits, [phase - least for phase in phases]])
            explained += [first, first + 1]
    return flows, explained


TABLE = ROOT / "data" / "snes_tile_ff4_chars.json"


def find_sources(rom=None):
    """Where in the ROM each recorded character is: {sheet: {"bpp", "runs", "steps", "unknown"}}.

    runs: [first character, count, ROM offset, bits per pixel] for characters stored one after
    another (a 3-bit character is 24 bytes, a 4-bit one 32); a character in no run is blank.
    steps: for an animated character, [offset, bits] of its four steps. unknown: characters whose recorded pixels
    are not in the ROM as they stand (left in video memory by whatever was loaded before).
    Written to data/snes_tile_ff4_chars.json: the plugin and snes_tile_sources.py read FFIV's
    tiles from the ROM with it, so neither needs the emulator.
    """
    from snes_art_45 import rom_bytes
    from snes_tile_atlases_45 import ff4_sheet
    rom = bytes(rom or rom_bytes(4))
    with np.load(SHEETS) as data:
        recorded = {sheet: data[f"sheet{sheet}"] for sheet in range(16)}
    flowing = {}
    if FLOWS.exists():
        with np.load(FLOWS) as data:
            flowing = {int(key[5:]): data[key] for key in data.files}
    table = {}
    for sheet in range(16):
        bpp, _, words = ff4_sheet(rom, sheet)
        size = bpp * 8
        used = set(int(c) for c in np.unique(words & 0x3FF) if c < CHARS)

        def where(piece, guess, width):
            """(ROM offset, bits per pixel) of one character's bytes; offset -1 blank, -2 not in the ROM."""
            if not any(piece):
                return -1, width
            # A 4-bit sheet's animated characters are stored 3 bits deep like everyone else's.
            for bits in ((width, 3) if width == 4 else (3,)):
                if bits == 3 and any(piece[17::2]):
                    continue
                packed = piece if bits == 4 else piece[:16] + piece[16::2]
                if guess >= 0 and rom[guess:guess + bits * 8] == packed:
                    return guess, bits
                at = rom.find(packed)
                if at >= 0:
                    return at, bits
            return -2, width

        offsets, steps, unknown = [], {}, []
        last, depth = -1, bpp
        for char in range(CHARS):
            frames = [bytes(recorded[sheet][step, char]) for step in range(STEPS)]
            at, bits = where(frames[0], last + depth * 8 if last >= 0 else -1, bpp)
            offsets.append((at, bits))
            last, depth = at, bits
            if at == -2 and char in used:
                unknown.append(char)
            if len(set(frames)) > 1:
                steps[str(char)] = [list(where(frame, -1, bpp)) for frame in frames]
        runs = []
        for char, (at, bits) in enumerate(offsets):
            if at < 0:
                continue
            if runs and runs[-1][3] == bits and runs[-1][0] + runs[-1][1] == char and runs[-1][2] + runs[-1][1] * bits * 8 == at:
                runs[-1][1] += 1
            else:
                runs.append([char, 1, at, bits])
        flows = []
        if unknown and sheet in flowing:
            flows, explained = find_flow(rom, runs, unknown, flowing[sheet])
            unknown = [char for char in unknown if char not in explained]
            steps = {char: frames for char, frames in steps.items() if int(char) not in explained}
        table[str(sheet)] = {"bpp": bpp, "runs": runs, "steps": steps, "flow": flows, "unknown": unknown}
    return table


def write_sources():
    import json
    table = find_sources()
    text = json.dumps({"note": "FFIV field tile sheets: where each character the game loads is in the ROM "
                               "(tools/snes_tile_vram.py, from an emulator recording). Offsets are into the ROM without a copier header.",
                       "sheets": table}, indent=1)
    TABLE.write_text(text + "\n", encoding="utf-8")
    for sheet, row in table.items():
        print(f"sheet {sheet}: {len(row['runs'])} runs, {len(row['steps'])} animated, {2 * len(row['flow'])} flowing, "
              f"tiles use {len(row['unknown'])} characters that are not in the ROM")


def rom_chars(rom, sheets=None):
    """{sheet: (384, 8, 8) colour indices} read from the ROM with the table, first animation step."""
    import json
    from snes_art_45 import tile
    table = json.loads(TABLE.read_text(encoding="utf-8"))["sheets"]
    out = {}
    for key, row in table.items():
        if sheets is not None and int(key) not in sheets:
            continue
        chars = np.zeros((CHARS, 8, 8), np.uint8)
        for first, count, at, bits in row["runs"]:
            for n in range(count):
                chars[first + n] = np.array(tile(rom, at + n * bits * 8, bits), np.uint8).reshape(8, 8)
        out[int(key)] = chars
    return out


def check():
    """How the recording differs from the ROM read with the old address table."""
    from snes_art_45 import rom_bytes
    from snes_tile_atlases_45 import FF4_SHEETS, ff4_sheet, lorom, planar
    rom = rom_bytes(4)
    recorded = load()
    for sheet in range(16):
        bpp, count, words = ff4_sheet(rom, sheet)
        old = np.zeros((1024, 8, 8), np.uint8)
        old[:count] = planar(rom, lorom(FF4_SHEETS[sheet]), count, bpp)
        chars = recorded[sheet]
        used = np.unique(words & 0x3FF)
        used = used[used < CHARS]
        wrong = [int(c) for c in used if not np.array_equal(old[c], chars[0, c])]
        moving = [int(c) for c in used if (chars != chars[0])[:, c].any()]
        tiles = int(np.isin(words & 0x3FF, wrong).any(axis=1).sum())
        print(f"sheet {sheet}: {len(used)} characters used by its tiles; {len(wrong)} differ from the old reading "
              f"({tiles} of 128 tiles), {len(moving)} of them animated")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--state", type=Path, help=f"start state (default: {STATE})")
    parser.add_argument("--check", action="store_true", help="compare the recording with the ROM read directly")
    parser.add_argument("--sources", action="store_true",
                        help="only rewrite data/snes_tile_ff4_chars.json from the recordings already made")
    parser.add_argument("--flow", action="store_true",
                        help="record frame by frame the sheets with characters that are not in the ROM as they "
                             "stand, and rewrite data/snes_tile_ff4_chars.json with the rule found")
    args = parser.parse_args()
    if args.flow:
        import json
        table = json.loads(TABLE.read_text(encoding="utf-8"))["sheets"]
        record_flow(STATE, [int(sheet) for sheet, row in table.items() if row["unknown"] or row.get("flow")])
        write_sources()
        return
    if args.sources:
        write_sources()
        return
    if not args.check:
        if args.state and args.state.resolve() != STATE:
            CACHE.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(args.state, STATE)
        record(STATE)
        write_sources()
    check()


if __name__ == "__main__":
    main()
