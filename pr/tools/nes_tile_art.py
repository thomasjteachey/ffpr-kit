"""The NES tile art file for FF I-III (snes_tiles_art.bin): every look a tile table names, as drawn.

    python tools/nes_tile_art.py 1 build/nes/tiles/ff1/snes_tiles.bin build/nes/tiles/ff1/snes_tiles_art.bin

The same file as the SNES games' (plugin/BattleOptionsPlugin/SnesTileRom.cs, "SNESLOOK"): there the
plugin's own ROM reader writes it; the NES games have no reader in the plugin, so it is written here
from tools/nes_ff<N>.py's tiles. One layer, one tick (nothing moves), a colour number per pixel, each
look deflated by itself. A look carries the table's checksum: bake again when the table's looks change.
"""

import struct
import sys
import zlib

import numpy as np

import snes_tile_table as table
from snes_tile_sources import Source, World


def packed_look(low, high):
    pixels = np.concatenate([low.reshape(-1, 4), high.reshape(-1, 4)])
    colours, numbers = np.unique(pixels, axis=0, return_inverse=True)
    wide = 1 if len(colours) <= 256 else 2
    numbers = numbers.reshape(-1).astype("<u1" if wide == 1 else "<u2")
    raw = struct.pack("<HBBBH", len(low), 1, 1, wide, len(colours)) + colours.astype(np.uint8).tobytes() + numbers.tobytes()
    squeeze = zlib.compressobj(9, zlib.DEFLATED, -15)
    return squeeze.compress(raw) + squeeze.flush()


def bake(game, table_path, out):
    source = Source(game)
    looks = table.read(table_path)["looks"]
    blobs = []
    for key, crc, steps in looks:
        look = World(game, key[1])
        if source.look_crc(look) != crc or steps:
            raise SystemExit(f"look {key}: the table was made from other tiles; build the table again")
        blobs.append(packed_look(*source._world_art[look]))
    at = 12 + 12 * len(looks)
    with open(out, "wb") as file:
        file.write(b"SNESLOOK" + struct.pack("<BBH", 1, game, len(looks)))
        for (key, crc, _), blob in zip(looks, blobs):
            file.write(struct.pack("<III", at, len(blob), crc))
            at += len(blob)
        for blob in blobs:
            file.write(blob)
    print(f"{out}: {len(looks)} looks, {at} bytes")


if __name__ == "__main__":
    bake(int(sys.argv[1]), sys.argv[2], sys.argv[3])
