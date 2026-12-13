"""SNES maps with no aligned PR room, given the rooms of their twins (any SNES-era Pixel Remaster).

The SNES games keep one place in several maps (before and after a story event, a town by day and by night): the same
layout and tiles under another map number, with other NPCs and triggers. The PR keeps such a place as one room with
story layouts, so the tile alignment (tools/snes_tile_register.py) ties the room to one of the maps and leaves its twins
with none. A twin gets the rooms of the aligned maps that share its layout key (a game's front end reads it from its
map properties: layouts and tileset first, then the first layout alone), at the same offset, as copies (not aligned:
the event VM's router tells the twins in a room apart by the exits the party came through and the objects on the
field). When the twins' rooms are in more than one PR place (a layout the game reuses, such as a house interior), the
place a neighbouring map (one an exit leads to or from) is aligned to decides; with none, the map gets no room.
"""
import collections


def place(name):
    """A PR room's place: Map_20010_1 -> Map_20010."""
    return name.rsplit("_", 1)[0]


def extend(alignment, keys, exits):
    """alignment: {SNES map: [(PR id, PR room, dx, dy, aligned)]}; keys: {SNES map: [layout keys, surest first]};
    exits: [(SNES map, SNES map)] (either way). Returns ({SNES map: rows} for the twins, {SNES map: why} for the maps
    left out)."""
    by = collections.defaultdict(list)
    for m, rows in alignment.items():
        if rows:
            for k in keys.get(m, ()):
                by[k].append(m)
    near = collections.defaultdict(set)
    for a, b in exits:
        if a != b:
            near[a].add(b)
            near[b].add(a)
    out, left = {}, {}
    for m, ks in sorted(keys.items()):
        if alignment.get(m):
            continue
        twins = next((by[k] for k in ks if by.get(k)), [])
        rows = [r for t in sorted(twins) for r in alignment[t]]
        if not rows:
            left[m] = "no twin"
            continue
        places = {place(r[1]) for r in rows}
        if len(places) > 1:
            around = {place(r[1]) for n in near[m] for r in alignment.get(n, ())}
            rows = [r for r in rows if place(r[1]) in around]
            if len({place(r[1]) for r in rows}) != 1:
                left[m] = f"twins in {len(places)} places"
                continue
        seen = set()
        out[m] = [(pid, name, dx, dy, False) for pid, name, dx, dy, _a in rows
                  if (pid, name) not in seen and not seen.add((pid, name))]
    return out, left
