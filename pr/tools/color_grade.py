"""A picture's colors moved to another palette, as a table over the color cube (PrKit/ColorGrade.cs reads it).

A mod recolors one of the game's pictures: its SNES picture is the game's drawing in another palette, and the remaster
repainted that drawing with many more colors. Each color of the repainting moves by the change (old palette -> new, in
CIE Lab) of the palette colors near it, weighted by closeness, so its shading stays. The change is worked out once per
point of an N x N x N grid of colors; the game's own picture is repainted through that table on the player's machine, so
a mod ships neither the picture nor its palette.

  pairs = [((r, g, b), (r, g, b)), ...]      each color of the old palette and what it becomes
  text = color_grade.pack(color_grade.table(pairs))
  rgba = color_grade.apply(text, rgba)        as the plugin does it
"""
import base64
import collections
import zlib

SIZE = 18          # points a side: 15 apart (255 / 17)
SOFT = 8.0         # Lab distance over which a color blends its near palette colors' changes

_WHITE = (0.95047, 1.0, 1.08883)
_TO_XYZ = ((0.4124, 0.3576, 0.1805), (0.2126, 0.7152, 0.0722), (0.0193, 0.1192, 0.9505))


def to_lab(rgb):
    """sRGB 0-255 (an array of rows of 3) -> CIE Lab (D65)."""
    import numpy as np
    c = np.asarray(rgb, float) / 255
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    v = c @ np.array(_TO_XYZ).T / np.array(_WHITE)
    f = np.where(v > 0.008856, np.cbrt(v), 7.787 * v + 16 / 116)
    return np.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], 1)


def from_lab(lab):
    """CIE Lab -> sRGB 0-255, clipped and rounded."""
    import numpy as np
    fy = (lab[:, 0] + 16) / 116
    f = np.stack([fy + lab[:, 1] / 500, fy, fy - lab[:, 2] / 200], 1)
    v = np.where(f ** 3 > 0.008856, f ** 3, (f - 16 / 116) / 7.787) * np.array(_WHITE)
    c = np.maximum(v @ np.linalg.inv(np.array(_TO_XYZ)).T, 0)
    c = np.where(c > 0.0031308, 1.055 * c ** (1 / 2.4) - 0.055, 12.92 * c)
    return np.clip(np.rint(c * 255), 0, 255).astype(np.uint8)


def move(colors, pairs):
    """Rows of sRGB colors, each moved as the palette's near colors move."""
    import numpy as np
    seen = collections.OrderedDict()
    for old, new in pairs:              # a color the old palette repeats takes the mean of what its copies become
        seen.setdefault(tuple(old[:3]), []).append(tuple(new[:3]))
    old = to_lab(list(seen))
    change = np.stack([to_lab(v).mean(0) for v in seen.values()]) - old
    out = np.empty((len(colors), 3), np.uint8)
    for i in range(0, len(colors), 4096):
        lab = to_lab(colors[i:i + 4096])
        d = ((lab[:, None, :] - old[None]) ** 2).sum(2)
        w = np.exp(-(d - d.min(1, keepdims=True)) / (2 * SOFT ** 2))
        out[i:i + 4096] = from_lab(lab + (w @ change) / w.sum(1, keepdims=True))
    return out


def table(pairs, n=SIZE):
    """The table's bytes: n, then n^3 RGB triples, red fastest, then green, then blue."""
    import numpy as np
    at = np.rint(np.arange(n) * 255 / (n - 1)).astype(np.uint8)
    b, g, r = np.meshgrid(at, at, at, indexing="ij")
    return bytes([n]) + move(np.stack([r.ravel(), g.ravel(), b.ravel()], 1), pairs).tobytes()


def pack(raw):
    return base64.b64encode(zlib.compress(raw, 9)).decode()


def apply(text, rgba):
    """RGBA bytes repainted by a packed table (ColorGrade.Apply: black and see-through stay)."""
    import numpy as np
    raw = zlib.decompress(base64.b64decode(text))
    n, t = raw[0], np.frombuffer(raw, np.uint8, offset=1).reshape(-1, 3).astype(np.int64)
    px = np.frombuffer(rgba, np.uint8).reshape(-1, 4)
    colors, where = np.unique(px[:, :3], axis=0, return_inverse=True)
    c = colors.astype(np.int64) * (n - 1)
    at = np.minimum(c // 255, n - 2)
    f = c - 255 * at
    out = np.zeros((len(colors), 3), np.int64)
    for k in range(8):
        w = np.ones(len(colors), np.int64)
        i = np.zeros(len(colors), np.int64)
        for axis, step in enumerate((1, n, n * n)):
            up = k >> axis & 1
            w *= f[:, axis] if up else 255 - f[:, axis]
            i += step * (at[:, axis] + up)
        out += w[:, None] * t[i]
    full = 255 ** 3
    out = ((out + full // 2) // full).astype(np.uint8)
    out[(colors == 0).all(1)] = 0
    new = px.copy()
    new[:, :3] = out[where.ravel()]
    new[px[:, 3] == 0] = px[px[:, 3] == 0]
    return new.tobytes()
