"""What the remaster draws for an FF VI NPC sprite of a mod's ROM, decided by comparing pictures.

    looks = Looks(us_rom, game_names, game_colors, sheets, palettes)
    looks.walker(sprite, palette)                     # an NPC that walks and turns
    looks.object(sprite, palette, count)              # an NPC of `count` 16x16 pictures in a loop
    looks.still(sprite, palette)                      # an NPC that only shows its sheet's first picture

Each answer is a Look, the first of these that fits:
  game     one of the remaster's groups: the same figure in nearly the same colors.
  repaint  a group in the mod's colors: the mod's sheet is the game's, its palette is not. The group's own pictures are
           repainted on the player's machine (ArtSwap's new_groups "grade", from color_grade.py's table).
  own      the mod's drawing: a new group with the mod's frames, moving as the nearest group does.
A group the mod redraws for someone else (`redrawn`) keeps its own pictures under a new name: "copy".
  none     a drawing of the game's that no group is known to show.
A mod's data then holds its own drawings and color tables, never a picture of the game's.

FIGURES, OBJECTS and STILLS say which group is which SNES sprite's: the remaster renumbered them, and where an NPC stands on a map
doesn't always tell (a flame and the man beside it). `python ff6_npc_looks.py` finds the palette each color of a group was
drawn from.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import color_grade  # noqa: E402
import snes_charsprites as C  # noqa: E402

# SNES sprite -> the remaster's group, without its color (_c00, _c01...)
FIGURES = {14: "p021", 15: "p016", 16: "p020", 17: "p017", 18: "p015", 19: "n078", 20: "p019", 21: "p018", 22: "n025",
           23: "n004", 24: "n002", 25: "n049", 26: "n039", 27: "n048", 28: "n038", 29: "n035", 30: "n029", 31: "n041",
           32: "n040", 33: "n009", 34: "n026", 35: "n031", 36: "n005", 37: "n003", 38: "n006", 39: "n007", 40: "n056",
           41: "n046", 42: "n030", 43: "n037", 44: "n055", 45: "n045", 46: "n032", 47: "n034", 48: "n050", 49: "n008",
           50: "n044", 51: "n033", 52: "n043", 53: "n047", 54: "n014", 55: "n052", 56: "n053", 57: "n054", 58: "n057",
           59: "n001", 60: "n036", 61: "n042", 62: "n027"}
FIGURES.update({n: f"p{n + 1:03d}" for n in range(14)})
OBJECTS = {87: "b012_c00", 88: "b029_c00", 89: "b003_c00", 90: "b038_c00", 91: "b005_c00", 92: "b002_c00",
           97: "b031_c00", 105: "b065_c00", 106: "b063_c00", 108: "n077_c00", 109: "n083_c00", 111: "b062_c00", 112: "e009_c00"}
# sheets of single pictures: the espers in glass, treasure chests, a skeleton
STILLS = {63: "n051", 65: "n071", 66: "n080", 67: "n081", 68: "p023", 69: "n061", 71: "b007", 72: "n060", 73: "n068",
          74: "n066", 75: "n070", 76: "n067", 77: "n064", 78: "n065", 81: "b033", 83: "n069", 84: "b032", 86: "n059"}
# a drawn thing hanging from others (byte 4's top bit set): the rope, and the crane's hook in two parts
HANGING = {119: "b037_c00", 128: "b037_c00", 132: "b019_c00"}
FACES = {1: "b003_c00", 2: "b063_c00", 4: "e009_c00"}     # a group with that many pictures, for a mod's own object

WALK = tuple(f"{d}_0{i}" for d in ("Default", "WalkB", "WalkL") for i in range(3))
STANDS = {"Default": "Default_01", "WalkB": "WalkB_00", "WalkL": "WalkL_01"}     # the SNES's standing poses 1, 4 and 7
FRAME = 0xC0              # a 16x24 picture: 6 tiles
SAME = 14                 # colors this near (mean difference a channel, of 255) read as the same
EDITED = 0.9              # share of a sheet's pixels the game's has too: the same drawing, a touch edited at most
KIN = 0.6                 # ...and the same figure, drawn again
SPRITES = 165             # the game's sheets
MISSING = 128             # what a pixel only one of two pictures has counts as


class Look:
    def __init__(self, kind, group, like=None, frames=None, pairs=None, near=0.0, figure=None):
        self.kind, self.group, self.like, self.frames, self.pairs = kind, group, like, frames, pairs
        self.near, self.figure = near, figure

    def grade(self):
        return color_grade.pack(color_grade.table(self.pairs))


def indexes(raw):
    """4bpp tiles -> one color number a pixel."""
    import numpy as np
    a = np.frombuffer(bytes(raw[:len(raw) // 32 * 32]), np.uint8).reshape(-1, 32)
    bits = np.unpackbits(a, axis=1).reshape(-1, 32, 8)
    return (bits[:, 0:16:2] | bits[:, 1:16:2] << 1 | bits[:, 16:32:2] << 2 | bits[:, 17:32:2] << 3).reshape(-1)


def shared(mine, game):
    """The share of the pixels either sheet draws that are the game's drawing: a mod may give the colors other numbers, so
    each of the game's numbers counts as the one most of its pixels have on the mod's sheet."""
    import numpy as np
    both = (mine > 0) & (game > 0)
    seen = np.bincount(game[both].astype(int) * 16 + mine[both], minlength=256).reshape(16, 16)
    return float(seen.max(axis=1).sum() / max(int(((mine > 0) | (game > 0)).sum()), 1))


def distance(a, b):
    """How unlike two sets of frames are, over the names both have: 0 the same, MISSING nothing in common."""
    import numpy as np
    off = total = 0
    for n in a.keys() & b.keys():
        p, q = (np.frombuffer(bytes(x[n]), np.uint8).reshape(-1, 4).astype(int) for x in (a, b))
        if len(p) != len(q):
            return MISSING
        both, either = (p[:, 3] > 0) & (q[:, 3] > 0), (p[:, 3] > 0) | (q[:, 3] > 0)
        off += abs(p[both, :3] - q[both, :3]).sum() / 3 + MISSING * int(either.sum() - both.sum())
        total += int(either.sum())
    return float(off / total) if total else 0.0


def object_frames(sheet, palette, count):
    """An object's 16x16 pictures: tile 0 is the empty one, then 4 tiles a picture."""
    tl, pal, out = C.tiles(sheet[:32 * (1 + 4 * count)]), C.palette(palette), {}
    for i in range(count):
        out[f"Default_0{i}"] = C.rgba(C.pose(tl, {"tiles": [1 + 4 * i + k for k in range(4)]}), pal)
    return out


def still_frame(sheet, palette):
    """A sheet's first picture."""
    return C.group_frames(sheet, palette, ["Default_00"])


class Looks:
    """us_rom: the US ROM. names(group) -> the names of a group's pictures; colors(sprite) -> {group: SNES palette} for
    every color the remaster has of a figure. sheets(sprite) -> the mod's sheet; palettes(n) -> 32 bytes of it."""

    def __init__(self, us_rom, names, colors, sheets, palettes, redrawn=()):
        self.us, self.names, self.colors, self.sheets, self.palettes = us_rom, names, colors, sheets, palettes
        self.redrawn = redrawn
        self._game = {}

    def us_sheet(self, sprite, size=C.SHEET_SIZE):
        at = (self.us[0xD23C + 2 * sprite] - 0xC0) << 16 | self.us[0xD0F2 + 2 * sprite] | self.us[0xD0F3 + 2 * sprite] << 8
        return self.us[at:at + size]

    def us_palette(self, n):
        return self.us[C.PALETTES + 0x20 * n:C.PALETTES + 0x20 * n + 0x20]

    def _numbers(self, sprite, size):
        key = sprite, size
        if key not in self._game:
            self._game[key] = indexes(self.us_sheet(sprite, size))
        return self._game[key]

    def figure(self, sheet, sprites, size):
        """(the game's sprite a sheet shares most with, that share)."""
        mine = indexes(sheet[:size])
        return max(((s, shared(mine, self._numbers(s, size))) for s in sprites), key=lambda x: x[1])

    def _pairs(self, sheet, palette, sprite, theirs, size):
        """The game's colors of `sprite` in palette bytes `theirs`, each with the color the mod draws it in: the mod's
        color number is the one most of its pixels have (an edited sheet may use the palette in another order)."""
        import numpy as np
        mine, game = indexes(sheet[:size]), self._numbers(sprite, size)
        old, new, out = C.palette(theirs), C.palette(palette), []
        for i in range(1, 16):
            at = mine[game == i]
            at = at[at > 0]
            if len(at):
                out.append((tuple(old[i]), tuple(new[int(np.bincount(at).argmax())])))
        return out

    def _nearest(self, mine, sprite, draw):
        """[(distance, group, palette)] of the figure's groups, nearest first."""
        return sorted((distance(mine, draw(self.us_sheet(sprite), self.us_palette(p))), g, p)
                      for g, p in self.colors(sprite).items())

    def _of_the_game(self, sheet, sprites, mine, draw, size):
        """The look of a drawing of the game's, in whatever colors (None: the mod drew it)."""
        figure, share = self.figure(sheet, sprites, size)
        if share < EDITED:
            return Look("none", None) if self.figure(sheet, range(SPRITES), size)[1] >= EDITED else None
        far, group, theirs = self._nearest(mine, figure, draw)[0]
        if far > SAME:
            return Look("repaint", None, like=group, near=far, figure=figure)
        return Look("copy" if group in self.redrawn else "game", None if group in self.redrawn else group, like=group,
                    near=far, figure=figure)

    def _finish(self, look, sheet, palette, size):
        """A repaint's colors: from the palette the group was drawn from to the mod's."""
        if look.kind == "repaint":
            theirs = self.us_palette(self.colors(look.figure)[look.like])
            look.pairs = self._pairs(sheet, palette, look.figure, theirs, size)
        return look

    def walker(self, sprite, palette):
        sheet, pal, size = self.sheets(sprite), self.palettes(palette), 9 * FRAME
        mine = C.group_frames(sheet, pal, WALK)
        look = self._of_the_game(sheet, FIGURES, mine, lambda s, p: C.group_frames(s, p, WALK), size)
        if look:
            return self._finish(look, sheet, pal, size)
        figure, share = self.figure(sheet, FIGURES, size)
        if share < KIN:
            return Look("own", None, like="mo_ff6_n008_c00", frames=things(mine))
        far, group, _ = self._nearest(mine, figure, lambda s, p: C.group_frames(s, p, WALK))[0]
        names = [n for n in self.names(group) if C.spec_for(n, fallback=False)]
        return Look("own", None, like=group, frames=C.group_frames(sheet, pal, names), near=far, figure=figure)

    def object(self, sprite, palette, count):
        sheet, pal, size = self.sheets(sprite), self.palettes(palette), 32 * (1 + 4 * count)
        mine = object_frames(sheet, pal, count)
        look = None
        if any(any(f[3::4]) for f in mine.values()):
            look = self._of_the_game(sheet, OBJECTS, mine, lambda s, p: object_frames(s, p, count), size)
        if look:
            return self._finish(look, sheet, pal, size)
        return Look("own", None, like="mo_ff6_" + FACES[count], frames=mine)

    def still(self, sprite, palette):
        sheet, pal = self.sheets(sprite), self.palettes(palette)
        mine = still_frame(sheet, pal)
        look = self._of_the_game(sheet, STILLS, mine, still_frame, FRAME)
        if look:
            return self._finish(look, sheet, pal, FRAME)
        return Look("own", None, like="mo_ff6_n008_c00", frames=dict.fromkeys(WALK, mine["Default_00"]))


def figure_of(looks, sprite, count=0):
    """The game's sprite that a mod's sprite is, edited or not (None: a figure of the mod's). count: an object's pictures,
    None: a still."""
    if count is None:
        figure, share = looks.figure(looks.sheets(sprite), STILLS, FRAME)
        return figure if share >= EDITED else None
    size = 32 * (1 + 4 * count) if count else 9 * FRAME
    figure, share = looks.figure(looks.sheets(sprite), OBJECTS if count else FIGURES, size)
    return figure if share >= (EDITED if count else KIN) else None


def things(frames):
    """A sheet of things holds another one per facing, not steps: each facing keeps the picture it stands in."""
    if min(sum(1 for a in f[3::4] if a) for f in frames.values()) >= 24:
        return frames
    return {n: frames[STANDS[n.split("_")[0]]] for n in frames}


# --- which SNES palette each of the remaster's groups was drawn from ------------------------------------------------

DATA = os.path.join(os.path.dirname(HERE), "data", "ff6_npc_palettes.json")


def game_colors(sprite):
    """{group: SNES palette} for every color the remaster has of an SNES sprite's figure (data/ff6_npc_palettes.json)."""
    import json
    with open(DATA, encoding="utf-8") as f:
        known = json.load(f)["palettes"]
    base = "mo_ff6_" + (FIGURES.get(sprite) or OBJECTS.get(sprite) or STILLS[sprite])
    return {g: p for g, p in known.items() if g == base or g.startswith(base + "_c")}


def game_names(group):
    """The names of a group's pictures, from its animations; the figures of the party have a list of their own."""
    import event_translate
    names = {n for a in event_translate.pr_animations(group).values() for n in a}
    known = C.data()["groups"].get(group.replace("mo_ff6_", "bc_ff6_"))
    return sorted(names | set(known or WALK))


def game_pictures(group, side=32):
    """{name: RGBA bytes} of a field group's pictures, each on a square of `side` with its feet on the bottom edge. For
    checks on the developer's machine (needs UnityPy and the game)."""
    import PIL.Image
    import UnityPy
    import pr_art
    import pr_images
    try:
        bundle = pr_images.bundle_for(pr_art.game_dir(), group)
    except FileNotFoundError:
        return {}
    out = {}
    for o in UnityPy.load(bundle).objects:
        if o.type.name == "Sprite":
            s = o.read()
            im, square = s.image.convert("RGBA"), PIL.Image.new("RGBA", (side, side))
            square.paste(im, ((side - im.width) // 2, side - im.height))
            out[s.m_Name] = square.tobytes()
    return out


def standing(rom):
    """({group: {palette: NPCs}}, {sprite: {palettes}}): the palettes of the vanilla NPCs a group of their figure stands in
    for on the remaster's maps, within two tiles; and every palette the vanilla NPCs give a sprite."""
    import collections
    import event_translate
    import prdata as P
    import snes_maps
    names = {int(r["id"]): r["asset_name"] for r in P.Table("mapobject")}
    out, used = collections.defaultdict(collections.Counter), collections.defaultdict(set)
    for m in range(3, 415):
        for n in snes_maps.npcs(rom, m):
            used[n["sprite"]].add(n["palette"])
            base = FIGURES.get(n["sprite"]) or OBJECTS.get(n["sprite"]) or STILLS.get(n["sprite"])
            spot = snes_maps.to_pr(m, n["x"], n["y"]) if base and not n["no_face"] else None
            for _, placed in event_translate.pr_entities(spot[0]) if spot else ():
                for _, x, y, _, asset in placed:
                    group = names.get(asset) or ""
                    if abs(x - spot[1]) + abs(y - spot[2]) <= 2 and (group + "_c").startswith(f"mo_ff6_{base}_c"):
                        out[group][n["palette"]] += 1
    return out, used


def off_color(mine, theirs):
    """How far apart the colors of two drawings of a figure are, where both draw, a line up or down to fit."""
    import numpy as np
    best = (0, MISSING)
    for dy in (0, 1, -1):
        both = off = 0
        for n in mine.keys() & theirs.keys():
            side = int((len(mine[n]) // 4) ** 0.5)
            p, q = (np.frombuffer(bytes(x[n]), np.uint8).reshape(side, side, 4).astype(int) for x in (mine, theirs))
            p = np.roll(p, dy, 0)
            at = (p[..., 3] > 0) & (q[..., 3] > 0)
            both, off = both + int(at.sum()), off + abs(p[at][:, :3] - q[at][:, :3]).sum() / 3
        if both > best[0]:
            best = both, off / both
    return best[1]


def build(log=print):
    """data/ff6_npc_palettes.json, from the US ROM and the game's own maps and art (needs UnityPy): numbers only."""
    import json
    import ff6snes
    import prdata as P
    us = Looks(ff6snes.rom_bytes(P.VANILLA_ROM), None, None, None, None)
    slots = {s["field"]: s["palette"] for s in C.data()["slots"].values()}
    out, (seen, used) = {}, standing(us.us)
    groups = sorted({r["asset_name"] for r in P.Table("mapobject")})
    for sprite, base in [*FIGURES.items(), *OBJECTS.items(), *STILLS.items()]:
        base = "mo_ff6_" + base
        for g in groups:
            if g != base and not g.startswith(base + "_c"):
                continue
            if g in slots:
                out[g], far = slots[g], 0
            else:
                theirs = game_pictures(g, 16 if sprite in OBJECTS else 32)
                if not theirs:
                    log(f"  {g} (sprite {sprite}): no pictures")
                    continue
                if sprite in STILLS:
                    theirs = {"Default_00": theirs[min(theirs)]}
                tried = []
                for p in range(8):
                    sheet, pal = us.us_sheet(sprite), us.us_palette(p)
                    mine = (still_frame(sheet, pal) if sprite in STILLS else C.group_frames(sheet, pal, WALK)
                            if sprite in FIGURES else object_frames(sheet, pal, min(4, len(theirs))))
                    tried.append((off_color(mine, theirs), p))
                most = max(seen[g].values(), default=0)
                left = set()                # people have colors the original never gave them, a thing has not
                if sprite in STILLS:
                    left = used[sprite] - {p for o in seen if o != g and o.startswith(base + "_c") for p in seen[o]}
                far, out[g] = min(t for t in tried if (seen[g][t[1]] == most if most else t[1] in left or not left))
            log(f"  sprite {sprite}: {g} palette {out[g]} ({far:.0f})")
    doc = {"about": "The SNES palette each color of the remaster's NPC groups was drawn from: tools/ff6_npc_looks.py",
           "palettes": dict(sorted(out.items()))}
    with open(DATA, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")
    return out


if __name__ == "__main__":
    build()
