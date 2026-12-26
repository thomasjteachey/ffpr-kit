"""A picture's colors moved to another palette, as a table over the color cube (PrKit/ColorGrade.cs reads it).

A mod recolors one of the game's pictures: its SNES picture is the game's drawing in another palette, and the remaster
repainted that drawing with many more colors. Each color of the repainting moves by the change (old palette -> new, in
CIE Lab) of the palette colors near it, weighted by closeness, so its shading stays. The change is worked out once per
point of an N x N x N grid of colors; the game's own picture is repainted through that table on the player's machine, so
a mod ships neither the picture nor its palette.

  pairs = [((r, g, b), (r, g, b)), ...]      each color of the old palette and what it becomes
  text = color_grade.pack(color_grade.table(pairs))
  rgba = color_grade.apply(text, rgba)        as the plugin does it

A battle effect is painted in its own colors, not the SNES palette's, so there is no old palette to move from. ramp()
puts the new palette in order instead, black to light, and each color becomes the one as light as it (PrKit/ColorRamp.cs).
"""
import base64
import collections
import zlib

SIZE = 18          # points a side: 15 apart (255 / 17)
SOFT = 8.0         # Lab distance over which a color blends its near palette colors' changes
RAMP = 9           # a ramp's colors
SAME_LIGHT = 0.03  # colors this near in lightness share a place on a ramp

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


def move(colors, pairs, soft=SOFT):
    """Rows of sRGB colors, each moved as the palette's near colors move (`soft`: how far "near" reaches; a pair's
    third number: its weight among them)."""
    import numpy as np
    seen, weight = collections.OrderedDict(), collections.Counter()
    for old, new, *n in pairs:          # a color the old palette repeats takes the mean of what its copies become
        seen.setdefault(tuple(old[:3]), []).append(tuple(new[:3]))
        weight[tuple(old[:3])] += n[0] if n else 1
    share = np.array([weight[k] for k in seen], float) if any(len(p) > 2 for p in pairs) else 1.0
    old = to_lab(list(seen))
    change = np.stack([to_lab(v).mean(0) for v in seen.values()]) - old
    out = np.empty((len(colors), 3), np.uint8)
    for i in range(0, len(colors), 4096):
        lab = to_lab(colors[i:i + 4096])
        d = ((lab[:, None, :] - old[None]) ** 2).sum(2)
        w = np.exp(-(d - d.min(1, keepdims=True)) / (2 * soft ** 2)) * share
        out[i:i + 4096] = from_lab(lab + (w @ change) / w.sum(1, keepdims=True))
    return out


def table(pairs, n=SIZE, soft=SOFT):
    """The table's bytes: n, then n^3 RGB triples, red fastest, then green, then blue."""
    import numpy as np
    at = np.rint(np.arange(n) * 255 / (n - 1)).astype(np.uint8)
    b, g, r = np.meshgrid(at, at, at, indexing="ij")
    return bytes([n]) + move(np.stack([r.ravel(), g.ravel(), b.ravel()], 1), pairs, soft).tobytes()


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


def light(rgb):
    """How light a color is, 0 to 1: between the eye's brightness and the strongest part (ColorRamp.Light)."""
    r, g, b = (c / 255 for c in rgb)
    return (max(r, g, b) + 0.299 * r + 0.587 * g + 0.114 * b) / 2


def ramp(colors, stops=RAMP):
    """A palette's colors in order of lightness as `stops` #RRGGBB ones, evenly spaced from black to the lightest one at
    full strength. Colors about as light as each other are averaged."""
    points = [[(0.0, (0, 0, 0))]]
    for at, color in sorted((light(c), tuple(c)) for c in set(map(tuple, colors))):
        if at - points[-1][0][0] < SAME_LIGHT:
            if len(points) > 1:              # black itself stays black
                points[-1].append((at, color))
        else:
            points.append([(at, color)])
    if len(points) == 1:
        raise ValueError("a palette of black only has no ramp")
    line = [(sum(p[0] for p in group) / len(group), [sum(p[1][k] for p in group) / len(group) for k in range(3)])
            for group in points]
    top = line[-1][1]
    if line[-1][0] < 1:
        line.append((1.0, [c * 255 / max(top) for c in top]))
    out = []
    for i in range(stops):
        x = i / (stops - 1)
        k = next((k for k in range(1, len(line)) if line[k][0] >= x), len(line) - 1)
        (a, low), (b, high) = line[k - 1], line[k]
        f = min(1, (x - a) / (b - a)) if b > a else 1
        out.append("#%02X%02X%02X" % tuple(round(low[c] + (high[c] - low[c]) * f) for c in range(3)))
    return out


def by_ramp(row, rgb):
    """A color (0-255) moved by a ramp (ColorRamp.Map)."""
    at = min(1, light(rgb)) * (len(row) - 1)
    i = min(int(at), len(row) - 2)
    low, high = ([int(row[i + k][c:c + 2], 16) for c in (1, 3, 5)] for k in (0, 1))
    return tuple(round(x + (y - x) * (at - i)) for x, y in zip(low, high))
