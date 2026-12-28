"""A room of the remaster in a mod's own colors: how the colors must change (PrKit/ColorGrade.cs), found from the same places
as the remaster draws them, as the SNES game showed them and as the mod shows them, and the file PrKit/RoomColors.cs reads.

Which rooms and which places: FF VI's snes_room_colors.py, FF IV's ff4_rooms.py."""
import collections
import json
import os

import color_grade

SHOWS = 3.0     # the room's mean change (CIE Lab distance over its pixels) that is worth repainting
BIN, MOST = 8, 256      # colors this near in RGB are one; and the most a grade is made from
NEAR = 3.0              # its color_grade softness: a wall and a floor of one brown can become two colors
DARK = 24               # a color this dark is the void around a room: it isn't counted, and becomes the mod's as it is
BETTER = 0.75           # a grade must bring the room's colors this much nearer (their distance after / before)
VOID = 8                # and this dark, nothing is drawn there


def fitted(rooms):
    """The rooms of one place (blocks() of each) in the mod's colors: (pairs with how many blocks show them, the colors'
    mean distance to go before, after); no pairs when it shows the game's, or a grade doesn't bring them nearer."""
    import numpy as np
    own, was, now = (np.concatenate(v) for v in zip(*rooms))
    room = (own.max(1) >= VOID) | (now.max(1) < DARK)       # not the void the SNES fills up with some tile
    own, was, now = own[room], was[room], now[room]
    seen = (own.max(1) >= DARK) & (now.max(1) >= DARK)
    if not seen.any():
        return [], 0.0, 0.0
    lab, old, new = (color_grade.to_lab(v) for v in (own, was, now))
    far = np.sqrt(((old - new) ** 2).sum(1))
    if far[seen].mean() < SHOWS:
        return [], 0.0, 0.0
    light = np.clip(new[:, 0] + lab[:, 0] - old[:, 0], 0, 100)      # what the remaster drew darker stays darker
    pale = np.clip(light / np.maximum(new[:, 0], 1), 0, 1)
    aim = color_grade.from_lab(np.column_stack([light, new[:, 1] * pale, new[:, 2] * pale])).astype(float)
    aim = np.where((now.max(1) < DARK)[:, None], now, aim)
    aim = np.where((far >= SHOWS)[:, None], aim, own)
    bins = collections.defaultdict(list)
    for i, k in enumerate(map(tuple, (own // BIN).astype(int))):
        bins[k].append(i)
    pairs = [tuple(tuple(int(round(c)) for c in side[at].mean(0)) for side in (own, aim)) + (len(at),)
             for at in sorted(bins.values(), key=len, reverse=True)[:MOST]]
    goal = color_grade.to_lab(aim[seen])
    before = float(np.sqrt(((lab[seen] - goal) ** 2).sum(1)).mean())
    after = float(np.sqrt(((color_grade.to_lab(color_grade.move(own[seen], pairs, NEAR)) - goal) ** 2).sum(1)).mean())
    return (pairs if after <= BETTER * before else []), before, after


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
