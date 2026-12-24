"""A mod's rooms in other colors than the game's, on the remaster (FF VI): PrKit/RoomColors.cs repaints the game's own
tiles by them, on the player's machine.

An SNES map names one of 48 palettes. A mod makes a new place of an old one by naming another (a snowfield of a green
field, a cave in another stone): its new map is a copy of the remaster's room (mod_maps), and a vanilla map it recolors
stays the remaster's room, so both would show the game's colors.

  sources(...)          which vanilla map's painting each room's tiles are, and so in which palette they were painted
  change(...)           the colors the room draws whose palette entry the mod's palette changes: [(old, new), ...], or none
  fitted(...)           the same for a converted room (snes_rooms.Model), whose tiles are the nearest of other vanilla
                        rooms: the SNES picture each tile was drawn for -> the picture the mod's cell shows
  write(path, rooms)    {"grades": {name: <ColorGrade>}, "rooms": {PR map id: {"map": PR map, "grade": name}}}

A palette moves only when it is another *of the same drawing*: the two maps must load the same graphics sets. mod_maps.Builder writes the file beside the maps (room_colors.json).

    python tools/snes_room_colors.py MOD.sfc        the vanilla maps a mod shows in other colors
"""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import color_grade  # noqa: E402
import snes_maps as SM  # noqa: E402
import snes_rooms as R  # noqa: E402

SHOWS = 3.0     # the room's mean change (CIE Lab distance over its pixels) that is worth repainting


def sets(rom, m, t):
    return R.look(R.graphics(rom, m, t.props))["sets"]


def painted_for(pr_map):
    """The vanilla maps whose painting a remaster's room is, best match first."""
    return [m for m, mt in sorted(SM.snes_maps(pr_map), key=lambda x: (x[1].lookalike, -x[1].share))]


def change(mod, t, m, vanilla, v, vt=None, bg1=None, bg2=None):
    """The mod's map m drawn with vanilla map v's tiles: [(old color, new color)] of the colors m draws that differ,
    the most drawn first, and the room's mean change; ([], 0.0) when they are other drawings or look the same."""
    import numpy as np
    vt = vt or SM.US
    old = R.map_palette(vanilla, SM.properties(vanilla, v, vt.props)["palette"], vt)
    new = R.map_palette(mod, SM.properties(mod, m, t.props)["palette"], t)
    if (old == new).all() or sets(vanilla, v, vt) != sets(mod, m, t):
        return [], 0.0
    drawn = R.snes_colors(mod, m, bg1, bg2, t)
    if drawn is None:
        return [], 0.0
    count = np.bincount(drawn.ravel(), minlength=128)
    count[0] = 0
    used = [i for i in np.argsort(-count, kind="stable") if count[i]]
    if not used:
        return [], 0.0
    far = np.sqrt(((color_grade.to_lab(new[used]) - color_grade.to_lab(old[used])) ** 2).sum(1))
    mean = float((far * count[used]).sum() / count[used].sum())
    if mean < SHOWS:
        return [], mean
    return [(tuple(int(c) for c in old[i]), tuple(int(c) for c in new[i])) for i in used], mean


BIN, MOST = 8, 128      # fitted(): colors this near in RGB are one; and the most a grade is made from
NEAR = 4.0              # its color_grade softness: a wall and a floor of one brown can become two colors
DARK = 24               # a color this dark is the void around a room: it keeps its place, and isn't counted below
BETTER = 0.75           # a fitted grade must bring the room's colors this much nearer (their distance after / before)


def pictures(every):
    """{the remaster's stack of tiles: the coarse SNES picture (Look.signature) of the vanilla cell it draws most}."""
    best = {}
    for key, counter in every.vis.items():
        for stack, n in counter.items():
            if n > best.get(stack, (0, None))[0]:
                best[stack] = (n, key)
    return {stack: every.signatures[key] for stack, (_, key) in best.items() if key in every.signatures}


def fitted(rooms, look, known):
    """Converted rooms of one look, [(snes_rooms.Room, dx, dy, bg1, bg2)] with PR = SNES + (dx, dy), in the colors their
    SNES cells show: (pairs with how many blocks show them, the colors' mean distance before, after); no pairs when a
    grade doesn't bring them nearer. `known`: pictures()."""
    import numpy as np
    old, new = [], []
    for room, dx, dy, bg1, bg2 in rooms:
        for y in range(room.height):
            for x in range(room.width):
                was = known.get(tuple(room.layers[n][y][x] for n in R.LAYERS))
                sx, sy = x - dx, y - dy
                if was is None or not (0 <= sy < len(bg1) and 0 <= sx < len(bg1[0])):
                    continue
                b = bg2[sy][sx] if bg2 and sy < len(bg2) and sx < len(bg2[0]) else None
                old.append(was)
                new.append(look.signature(bg1[sy][sx], b))
    if not old:
        return [], 0.0, 0.0
    old, new = np.array(old, float).reshape(-1, 3), np.array(new, float).reshape(-1, 3)
    drawn = (old.max(1) >= DARK) & (new.max(1) >= DARK)
    if not drawn.any():
        return [], 0.0, 0.0
    bins = collections.defaultdict(list)
    for i, k in enumerate(map(tuple, (old // BIN).astype(int))):
        bins[k].append(i)
    pairs = [tuple(tuple(int(round(c)) for c in side[at].mean(0)) for side in (old, new)) + (len(at),)
             for at in sorted(bins.values(), key=len, reverse=True)[:MOST]]
    old, new = old[drawn], new[drawn]
    lab = color_grade.to_lab(new)
    before = float(np.sqrt(((color_grade.to_lab(old) - lab) ** 2).sum(1)).mean())
    after = float(np.sqrt(((color_grade.to_lab(color_grade.move(old, pairs, NEAR)) - lab) ** 2).sum(1)).mean())
    return (pairs if before >= SHOWS and after <= BETTER * before else []), before, after


def write(path, rooms):
    """rooms: [(PR map id, PR map, name, pairs, softness)]; the rooms of one name share its grade. Without rooms no file
    is left."""
    if not rooms:
        if os.path.exists(path):
            os.remove(path)
        return
    grades = {}
    for _, _, name, pairs, soft in rooms:
        if name not in grades:
            grades[name] = color_grade.pack(color_grade.table(pairs, soft=soft))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"_doc": "rooms that are the game's in the mod's colors (PrKit/RoomColors.cs): the colors' change "
                           "(PrKit/ColorGrade.cs) by the SNES map, and each PR map's",
                   "grades": grades,
                   "rooms": {str(i): {"map": pr, "grade": name} for i, pr, name, *_ in sorted(rooms)}}, f, indent=1)


def recolored(mod, t, vanilla, vt=None, maps=range(416)):
    """{vanilla map: its pairs} the mod shows in other colors than vanilla with the same drawings."""
    out = {}
    for m in maps:
        try:
            pairs, _ = change(mod, t, m, vanilla, m, vt)
        except (IndexError, ValueError):       # a slot without a map
            continue
        if pairs:
            out[m] = pairs
    return out


def walked(vanilla, m, vt=None):
    """Whether the player walks in vanilla map m: doors or event tiles (an event's stage and an unused copy have none)."""
    vt = vt or SM.US
    return bool(SM.exits(vanilla, m, vt) or SM.event_tiles(vanilla, m, vt))


def vanilla_rooms(found, ids, vanilla, vt=None, log=print):
    """The recolored vanilla maps' PR rooms as write()'s rows (without the softness). A PR room the player also walks in as a map the mod left
    alone keeps the game's colors."""
    out, seen = [], collections.OrderedDict()
    for m in sorted(found):
        for mt in SM.pr_maps(m):
            if not mt.lookalike and mt.pr in ids:
                seen.setdefault(mt.pr, m)
    for pr, m in seen.items():
        others = [o for o, _ in SM.snes_maps(pr) if o not in found and SM.pr_maps(o)[0].pr == pr and walked(vanilla, o, vt)]
        if others:
            log(f"room colors: {pr} is map {', '.join(map(str, others))} too, which keeps the game's colors")
            continue
        out.append((ids[pr], pr, str(m), found[m]))
    return out


def main(argv):
    import mod_maps as MM
    import prdata as P
    mod, van = MM._bytes(argv[0]), MM._bytes(P.VANILLA_ROM)
    t, _ = MM.locate(mod, van)
    for m, pairs in recolored(mod, t, van).items():
        print(m, ", ".join(mt.pr for mt in SM.pr_maps(m)) or "no PR room", f"{len(pairs)} colors")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
