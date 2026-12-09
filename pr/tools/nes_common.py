"""Shared pieces of the NES readers (nes_ff1.py, nes_ff2.py, nes_ff3.py): the ROM files, the
console's colours and its 2-bit character format.

The ROMs are the developer's own copies under build/nes/roms (never shipped, never copied into a
game folder). Offsets in the readers are into the PRG data: the file without its 16-byte iNES header.
"""

from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
ROMS = ROOT / "build" / "nes" / "roms"

# The console's 64 colours as RGB. One table for all three games: change it here and bake again.
NES_RGB = np.array([[int(c[i:i + 2], 16) for i in (0, 2, 4)] for c in """
7C7C7C 0000FC 0000BC 4428BC 940084 A80020 A81000 881400 503000 007800 006800 005800 004058 000000 000000 000000
BCBCBC 0078F8 0058F8 6844FC D800CC E40058 F83800 E45C10 AC7C00 00B800 00A800 00A844 008888 000000 000000 000000
F8F8F8 3CBCFC 6888FC 9878F8 F878F8 F85898 F87858 FCA044 F8B800 B8F818 58D854 58F898 00E8D8 787878 000000 000000
FCFCFC A4E4FC B8B8F8 D8B8F8 F8B8F8 F8A4C0 F0D0B0 FCE0A8 F8D878 D8F878 B8F8B8 B8F8D8 00FCFC F8D8F8 000000 000000
""".split()], np.uint8)


def load_prg(game):
    """The PRG data of ff<game>.nes (header and any trainer removed)."""
    raw = (ROMS / f"ff{game}.nes").read_bytes()
    if raw[:4] != b"NES\x1a":
        raise ValueError(f"ff{game}.nes is not an iNES file")
    start = 16 + (512 if raw[6] & 4 else 0)
    return raw[start:start + raw[4] * 0x4000]


def chars(data, offset, count):
    """`count` 8x8 characters from 2-bit planar data: (count, 8, 8) colour numbers 0-3."""
    raw = np.frombuffer(bytes(data[offset:offset + count * 16]), np.uint8).reshape(count, 2, 8)
    bits = np.unpackbits(raw, axis=2).reshape(count, 2, 8, 8)
    return bits[:, 0] | bits[:, 1] << 1


def rgba(indices, palette, transparent=None):
    """Colour numbers (any shape) through a palette of NES colour numbers to RGBA.

    `transparent`: the colour number that is see-through (0 for sprites), or None for an opaque picture.
    """
    indices = np.asarray(indices)
    colours = NES_RGB[np.asarray(palette, np.uint8) & 0x3F]
    out = np.empty(indices.shape + (4,), np.uint8)
    out[..., :3] = colours[indices]
    out[..., 3] = 255 if transparent is None else np.where(indices == transparent, 0, 255)
    if transparent is not None:
        out[out[..., 3] == 0] = 0
    return out


def save_png(path, pixels, scale=1):
    """Write an RGBA or RGB array as a PNG, enlarged by a whole factor."""
    from PIL import Image
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.fromarray(np.ascontiguousarray(pixels))
    if scale != 1:
        image = image.resize((image.width * scale, image.height * scale), Image.NEAREST)
    image.save(path)
    return path
