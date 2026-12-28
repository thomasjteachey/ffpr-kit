"""FF IV's hidden passages in a port's rooms. The remaster marks the cells of a secret way and the walls beside it
(hidden_passage.json: a layer of 1s) and lets the party be seen there. A mod's rooms get theirs from what it marked in its own: a
cell is marked where the remaster marks most cells with the same SNES tile and the same four around it."""
import collections
import json
import os

import ff4_events as E

PART = "hidden_passage"
FEWEST = 4              # cells: a passage and its walls
SIZE = 32               # cells across an SNES map


def around(tileset, cells, x, y):
    n = len(cells)
    return (tileset, *(int(cells[(y + b) % n][(x + a) % n]) & 0x7F for a, b in ((0, 0), (0, -1), (0, 1), (-1, 0), (1, 0))))


def beside(x, y):
    return {(x + a, y + b) for a in (-1, 0, 1) for b in (-1, 0, 1)}


def marks(doc):
    """{(x, y)} of a hidden_passage.json."""
    return {(i % lay["width"], i // lay["width"]) for lay in doc["layers"] for i, v in enumerate(lay["data"]) if v}


def document(width, height, cells):
    lay = {"data": [int((x, y) in cells) for y in range(height) for x in range(width)], "height": height, "id": 26, "name": "BottomHiddenPassage",
           "opacity": 1, "type": "tilelayer", "visible": True, "width": width, "x": 0, "y": 0}
    return {"id": 25, "layers": [lay], "name": "HiddenPassageGroup", "opacity": 1, "type": "group", "visible": True, "x": 0, "y": 0}


class Passages:
    def __init__(self, maps, vanilla):
        """maps, vanilla: ff4_maps.Maps of the mod's ROM and of the game's."""
        self.maps, self.van = maps, vanilla
        self.seen = collections.defaultdict(collections.Counter)
        for m, rows in E.alignment(twins=False).items():
            if m >= E.WORLD_MAP:
                continue
            tileset, cells, *_ = vanilla.map(m)
            for _pid, name, dx, dy, *_ in rows:
                path = os.path.join(E.room_dir(name), PART + ".json")
                if not os.path.exists(path):
                    continue
                with open(path, encoding="utf-8-sig") as f:
                    doc = json.load(f)
                marked, lay = marks(doc), doc["layers"][0]
                for y in range(max(0, -dy), min(SIZE, lay["height"] - dy)):
                    for x in range(max(0, -dx), min(SIZE, lay["width"] - dx)):
                        self.seen[around(tileset, cells, x, y)][(x + dx, y + dy) in marked] += 1

    def hidden(self, look):
        return self.seen[look][True] > self.seen[look][False] if look in self.seen else False

    def cells(self, m, kept=None):
        """The marked cells of the mod's map. kept: those of the remaster's own room for it, where the mod changed nothing."""
        tileset, cells, *_ = self.maps.map(m)
        looks = {(x, y): around(tileset, cells, x, y) for y in range(SIZE) for x in range(SIZE)}
        same = set()
        if kept is not None:
            was, old, *_ = self.van.map(m)
            same = {at for at, look in looks.items() if look == around(was, old, *at)}
        old = (kept or set()) & same
        rules, out = self.maps.tile_props(tileset), set()
        found = old | {at for at, look in looks.items() if at not in same and self.hidden(look)}
        while found:                                            # whole passages: some cells together, one of them walked on
            part, ring = set(), [found.pop()]
            while ring:
                at = ring.pop()
                part.add(at)
                near = beside(*at) & found
                found -= near
                ring += near
            if part & old or len(part) >= FEWEST and any(rules[looks[at][1]][0] & 3 for at in part):
                out |= part
        secret = {at for at, look in looks.items() if at not in same and rules[look[1]][0] & 3 == 3}      # walked on under a roof
        ring = list(out)
        while ring:                                             # and all of a way, with the roof over it, not the known pieces alone
            for at in beside(*ring.pop()) & secret - out:
                ring.append(at)
                out |= {at} | {over for over in [(at[0], at[1] - 1)] if over in looks and over not in same}
        return out
