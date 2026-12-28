"""A mod's weapon pictures as PrKit/WeaponPictures.cs draws them: the parts every game's reader shares.

The remaster's weapon sprites are the SNES's drawings, pixel for pixel, in palettes of its own. A mod's weapon is one of
them in other colors ("colors": the sprite's color -> the mod's), or one with pixels the mod drew ("drawings": rows of
palette indexes, only where they differ). port_weapon_looks.py (FF VI) and ff4_weapon_looks.py read the two games' ROMs.
"""
import collections
import functools
import json
import os

MAIN = "Default_00"


def box(pixels):
    xs, ys = [x for x, _ in pixels], [y for _, y in pixels]
    return min(xs), min(ys), max(xs), max(ys)


def text(color):
    return "%02X%02X%02X" % tuple(color[:3])


def drawn(changed, to=lambda at: at):
    """Changed pixels {(x, y): index, 0 = cleared} as the file has them: rows from the top, x and y of the lower left."""
    place = {to(at): index for at, index in changed.items()}
    left, bottom, right, top = box(place)
    return {"x": left, "y": bottom, "rows": ["".join(str(place.get((x, y), ".")) for x in range(left, right + 1))
                                             for y in range(top, bottom - 1, -1)]}


def shown(pixels, name, look, drawings):
    """The picture PrKit/WeaponLooks.cs makes of the game's sprite `name` for a look: {(x, y up): (r, g, b, a)}."""
    colors = {bytes.fromhex(k): tuple(bytes.fromhex(v)) for k, v in look.get("colors", {}).items()}
    out = {at: colors.get(bytes(c[:3]), c[:3]) + (c[3],) for at, c in pixels.items()}
    rows = drawings.get(look.get("drawing"), {}).get(name)
    if rows:
        for down, row in enumerate(reversed(rows["rows"])):
            for right, index in enumerate(row):
                at = rows["x"] + right, rows["y"] + down
                if index == "0":
                    out.pop(at, None)
                elif index != ".":
                    out[at] = tuple(bytes.fromhex(look["palette"][int(index)])) + (255,)
    return out


# --- colors ---------------------------------------------------------------------------------------
@functools.lru_cache(None)
def lab(color):
    import color_grade
    return tuple(float(v) for v in color_grade.to_lab([color])[0])


@functools.lru_cache(None)
def chroma(color):
    c = lab(color)
    return (c[1] ** 2 + c[2] ** 2) ** 0.5


def bright(color):
    """The color at full brightness: a dark hit lights the screen in the remaster, so only its tint counts."""
    return tuple(min(255, round(c * 255 / max(color))) for c in color) if max(color) else (255, 255, 255)


def hue_distance(a, b):
    x, y = lab(bright(a)), lab(bright(b))
    return ((x[1] - y[1]) ** 2 + (x[2] - y[2]) ** 2) ** 0.5


def distance(a, b):
    """How far apart two palettes are (the drawn colors 2-7, in Lab)."""
    import color_grade
    x, y = color_grade.to_lab(a[2:8]), color_grade.to_lab(b[2:8])
    return float((((x - y) ** 2).sum(1) ** 0.5).mean())


# --- the game's pictures and the file -------------------------------------------------------------
class Sprites:
    """The remaster's weapon sprites, from the installed game: {name: {(x, y up from the bottom): (r, g, b, a)}}."""

    def __init__(self, game=None, game_id="ff6"):
        if game is None:
            from prkit import games
            game = games.get(game_id).install
        self.game = game
        self._groups = {}

    def group(self, name):
        if name not in self._groups:
            import pr_images
            out = {}
            for sprite, (w, h, rgba) in pr_images.textures(pr_images.bundle_for(self.game, name)).items():
                out[sprite] = {(x, h - 1 - y): tuple(rgba[4 * (y * w + x):4 * (y * w + x) + 4])
                               for y in range(h) for x in range(w) if rgba[4 * (y * w + x) + 3]}
            self._groups[name] = out
        return self._groups[name]


def write(path, weapons, drawings, effects, trails=None):
    """The file WeaponPictures.Parse reads."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    doc = collections.OrderedDict(
        _doc="The mod's weapons in battle (PrKit/WeaponLooks.cs): the game's sprites in the mod's colors, the pixels the mod "
             "drew itself (palette indexes, 0 clears), its hits' colors (PrKit/EffectLooks.cs), and the game's weapon whose "
             "swing trail each one has",
        weapons={str(k): v for k, v in sorted(weapons.items())}, drawings=drawings,
        effects={str(k): v for k, v in effects.items()}, trails=trails or {})
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=1)
