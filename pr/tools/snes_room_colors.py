"""A mod's rooms in other colors than the game's, on the remaster (FF VI): PrKit/RoomColors.cs repaints the game's own
tiles by them, on the player's machine.

An SNES map names one of 48 palettes. A mod makes a new place of an old one by naming another (a snowfield of a green
field, a cave in another stone): its new map is a copy of the remaster's room, or drawn with its tiles (mod_maps), and
a vanilla map it recolors stays the remaster's room, so all would show the game's colors.

  recolored(...)        the vanilla maps a mod shows in another palette
  pictures(...)         what each of the remaster's stacks of tiles is on the SNES
  blocks(...)           a room's cells three ways: the remaster's picture, that SNES picture, the mod's
  fitted(...)           the colors to move, [(the remaster's, the room's, how many blocks show it)], or none (room_grades)
  write(path, rooms)    {"grades": {name: <ColorGrade>}, "rooms": {PR map id: {"map": PR map, "grade": name}}} (room_grades)

The remaster painted some rooms in colors of its own (a purple cave yellow), so the change of the SNES palette can't be
put on its picture: a color moves to the mod's, with the light and shade the remaster gave it. Where the mod's cell is
in the colors those tiles have on the SNES anyway, the remaster's stay. mod_maps.Builder writes the file beside the maps.

    python tools/snes_room_colors.py MOD.sfc        the vanilla maps a mod shows in other colors
"""
import collections
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import color_grade  # noqa: E402
import snes_maps as SM  # noqa: E402
import snes_rooms as R  # noqa: E402
from room_grades import NEAR, SHOWS, fitted, write  # noqa: E402,F401

FLAT = 0.25             # a cell this much less rough than the tile there on the SNES is another drawing


def sets(rom, m, t):
    return R.look(R.graphics(rom, m, t.props))["sets"]


_shown = {}     # (rom, map, tables) -> the rom, how many pixels of the map have each color


def change(mod, t, m, vanilla, v, vt=None, alike=4):
    """How far the colors the mod's map m shows are from what vanilla map v's palette has in their place, on average; None
    when fewer than `alike` of their four graphics sets are the same, or not the first (half of the tiles)."""
    import numpy as np
    vt = vt or SM.US
    a, b = sets(mod, m, t), sets(vanilla, v, vt)
    if a[0] != b[0] or sum(x == y for x, y in zip(a, b)) < alike:
        return None
    old = R.map_palette(vanilla, SM.properties(vanilla, v, vt.props)["palette"], vt)
    new = R.map_palette(mod, SM.properties(mod, m, t.props)["palette"], t)
    if (old == new).all():
        return 0.0
    if (id(mod), m, t) not in _shown:
        shown = R.snes_colors(mod, m, t=t)
        _shown[id(mod), m, t] = mod, np.bincount(shown.ravel(), minlength=128)[:128] if shown is not None else np.zeros(128)
    count = _shown[id(mod), m, t][1].copy()
    count[0] = 0
    if not count.any():
        return 0.0
    far = np.sqrt(((color_grade.to_lab(new) - color_grade.to_lab(old)) ** 2).sum(1))
    return float((far * count).sum() / count.sum())


def painted(maps=range(416)):
    """{map group of the remaster: the vanilla maps its rooms are}."""
    out = collections.defaultdict(list)
    for m in maps:
        for group in {R.group_of(mt.pr) for mt in SM.pr_maps(m) if not mt.lookalike}:
            out[group].append(m)
    return out


def own_look(mod, t, m, vanilla, maps, vt=None):
    """Whether the mod's map m has a look none of the vanilla `maps` has (a map group's: painted()). Else the
    remaster has painted it: a room it draws browner than the SNES stays so."""
    found = (change(mod, t, m, vanilla, v, vt, alike=3) for v in maps)
    return not any(c is not None and c < SHOWS for c in found)


def pictures(every):
    """{the remaster's stack of tiles: the coarse SNES picture (Look.signature) of the vanilla cell it draws most}."""
    best = {}
    for key, counter in every.vis.items():
        for stack, n in counter.items():
            if n > best.get(stack, (0, None))[0]:
                best[stack] = (n, key)
    return {stack: every.signatures[key] for stack, (_, key) in best.items() if key in every.signatures}


def _rough(signature):
    """How much a cell's coarse picture varies."""
    light = [sum(signature[i:i + 3]) for i in range(0, len(signature), 3)]
    return max(light) - min(light)


def blocks(cells, group, dx, dy, bg1, bg2, look, known):
    """A room's 4x4 pixel blocks, three rows of colors: as the remaster draws them (`cells`: rows of stacks of map group
    `group`), as the SNES showed those tiles (`known`: pictures()), and as the mod's map does (its `look`, BG1 and BG2,
    PR = SNES + (dx, dy))."""
    import numpy as np
    own = R.picture(cells, group)
    own = own.reshape(own.shape[0] // 4, 4, own.shape[1] // 4, 4, 3).mean((1, 3))
    at, was, now = [], [], []
    for y, row in enumerate(cells):
        for x, stack in enumerate(row):
            sx, sy = x - dx, y - dy
            stack = tuple(R._learned(ref, group) for ref in stack)
            if stack in known and 0 <= sy < len(bg1) and 0 <= sx < len(bg1[0]):
                sig = look.signature(bg1[sy][sx], bg2[sy][sx] if bg2 and sy < len(bg2) and sx < len(bg2[0]) else None)
                if _rough(sig) < FLAT * _rough(known[stack]):     # the sky, where the remaster's room goes on
                    continue
                at.append(own[y * 4:y * 4 + 4, x * 4:x * 4 + 4])
                was.append(known[stack])
                now.append(sig)
    return tuple(np.array(v, float).reshape(-1, 3) for v in (at, was, now))


def recolored(mod, t, vanilla, vt=None, maps=range(416)):
    """The vanilla maps the mod shows in other colors than vanilla with the same drawings."""
    out = []
    for m in maps:
        try:
            if (change(mod, t, m, vanilla, m, vt) or 0) >= SHOWS:
                out.append(m)
        except (IndexError, ValueError):       # a slot without a map
            continue
    return out


def walked(vanilla, m, vt=None):
    """Whether the player walks in vanilla map m: doors or event tiles (an event's stage and an unused copy have none)."""
    vt = vt or SM.US
    return bool(SM.exits(vanilla, m, vt) or SM.event_tiles(vanilla, m, vt))


def vanilla_rooms(found, vanilla, vt=None, log=print):
    """{recolored vanilla map: its PR rooms (snes_maps.Match)}. A PR room the player also walks in as a map the mod left
    alone keeps the game's colors."""
    out, seen = collections.OrderedDict(), collections.OrderedDict()
    for m in sorted(found):
        for mt in SM.pr_maps(m):
            if not mt.lookalike:
                seen.setdefault(mt.pr, (m, mt))
    for pr, (m, mt) in seen.items():
        others = [o for o, _ in SM.snes_maps(pr) if o not in found and SM.pr_maps(o)[0].pr == pr and walked(vanilla, o, vt)]
        if others:
            log(f"room colors: {pr} is map {', '.join(map(str, others))} too, which keeps the game's colors")
            continue
        out.setdefault(m, []).append(mt)
    return out


def main(argv):
    import mod_maps as MM
    import prdata as P
    mod, van = MM._bytes(argv[0]), MM._bytes(P.VANILLA_ROM)
    t, _ = MM.locate(mod, van)
    for m in recolored(mod, t, van):
        print(m, ", ".join(mt.pr for mt in SM.pr_maps(m)) or "no PR room")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
