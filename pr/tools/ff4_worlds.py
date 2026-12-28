"""FF IV's three worlds: a mod's land put on the remaster's world maps.

The remaster's worlds are the SNES's cell for cell, shifted (the world rows of the tile alignment): its picture, terrain, which
way of travel may enter a cell and what is met there. So a cell the mod changed takes all of these from the remaster's own cell
that stands for the same SNES tile among the likeliest neighbours. Where the mod builds beyond the part of a world the
remaster has (its underground is 144 x 144 of the SNES's 256 x 256), the map gets the SNES's whole size and goes round like the
ground does. The rules of a tile the mod changed (who walks, rides, flies and lands there) change the cell's terrain: to the
remaster's terrain with these rules, or to a new one.

ff4_map_port draws the worlds first and puts the doors on them after. The pictures of the map menu are drawn from the game's own
by the plugin (PrKit/WorldPictures.cs) from the list of cells made here: no pixel of the game's is in the port.
"""
import collections
import json
import os

import numpy as np

WORLDS = ("overworld", "underground", "moon")
SIZES = (256, 256, 64)
WORLD_MAP = 507
NEAR = ((0, -1), (0, 1), (-1, 0), (1, 0), (-1, -1), (1, -1), (-1, 1), (1, 1))      # the first four: side by side
SIDE, CORNER, JOIN = 3, 1, 4            # what a like neighbour counts: the SNES tile beside it, at a corner; the same PR tiles beside it
AGAIN = 4                               # a cell the mod left alone is drawn anew when another fits this much better
TILE_RULES = 0x148A80                   # 2 bytes a tile, 128 tiles a world
ROUND = 3                               # map.csv loop_type: both ways
SQUARES = (("100", 8, 64), ("200", 4, 16), ("300", 1, 1))       # the encounter squares' first number, how many in a row, in all
# the vehicles (transportation.csv ids) each bit of a tile's first byte lets in: field/move.asm VehiclePassBit
PASS = {0x01: (1,), 0x02: (6,), 0x04: (7,), 0x10: (2,), 0x20: (3, 4, 8, 9, 10), 0x80: (5,)}
LANDS = {(0, 0x08): (7,), (0, 0x01): (6,), (1, 0x10): (3, 4, 5, 8, 9, 10)}      # and (byte, bit) each lets get down (field/vehicle.asm)
TERRAINS = 32                           # the terrain columns of transportation_group and landing_group
SPARE = (28, 24, 14, 13, 5, 31, 32)     # the terrains on none of the game's maps
WALKS, BATTLES = 0x01, 0x40             # a tile's first byte: a party on foot; its second: monsters are met
# What the story changes on the ground (field/field.asm ModOverworldTilemap, by three switches): (switch, the remaster's story
# flag its load script asks for the same, which the event package answers for: the kit's NativeStoryFlags).
STORY = {"mist": (0x0E, 7), "damcyan": (0x14, 14), "agart": (0x30, 44)}
BOOK = {"underground": (0x30, 45), "moon": (0x48, 64)}                  # and the bestiary, for its pictures of these worlds
STORY_CODE = (0x00C6F4, 0x00C7E5)
SPIRE = (0x30, 0x40, 0x41, 0x32)        # the moon's crystal spires: the tip, the middle, the one over the foot, the foot
PALACE = "mo_ff4_b053_c00"              # the remaster draws the palace's three as one figure over the land: 48 x 80
FIGURES = 900                           # mapobject.csv ids of a mod's own spires


def tiles(rom, world):
    """The tile numbers of an SNES world, rows of cells (field/tilemap.asm DecodeOverworldTilemap ...): runs, and on the ground
    a mountain's four tiles in one byte."""
    place, off, size = rom.layout.place, rom.layout.rom.offset, SIZES[world]
    ptr, base = (off(place[f"{WORLDS[world]}Tilemap{x}"]) for x in (".ptr", ""))
    out = np.zeros((size, size), np.int16)
    for y in range(size):
        at, row = base + int.from_bytes(rom.data[ptr + 2 * y:ptr + 2 * y + 2], "little"), []
        while len(row) < size:
            v = rom.data[at]
            if v & 0x80:
                row += [v & 0x7F] * (rom.data[at + 1] + 1)
                at += 1
            elif world == 0 and v in (0, 0x10, 0x20, 0x30):
                row += [v] + [0x70 + 3 * (v >> 4) + k for k in range(3)]
            else:
                row.append(v)
            at += 1
        out[y] = row[:size]
    return out


def rules(rom, world):
    """[(byte 0, byte 1)] of a world's 128 tiles."""
    at = rom.layout.rom.offset(TILE_RULES) + 256 * world
    return [tuple(rom.data[at + 2 * t:at + 2 * t + 2]) for t in range(128)]


def walk(layers):
    for lay in layers or ():
        yield lay
        yield from walk(lay.get("layers"))


def tile_layers(doc):
    return [lay for lay in walk((doc or {}).get("layers")) if lay.get("data")]


def plain_script(doc):
    """A world's load script that only says which picture the map menu has."""
    cmds = doc["Mnemonics"]
    first = next(i for i, c in enumerate(cmds) if c["mnemonic"] == "ChangeGpsData") + 1
    cmds[first] = next(c for c in cmds if c["mnemonic"] == "Exit")
    return doc


def ground_script(doc):
    """The ground's load script: the mountains at Mist, Damcyan's ruin, the hole at Agart, each by its flag alone. The commands
    are the game's own: those that swing each picture stay where they are, behind the main part."""
    cmds = doc["Mnemonics"]
    end = next(s["Count"] for s in doc["Segments"] if s["Label"] == "Main")
    start = {s["Label"]: s["EntryPoint"] for s in doc["Segments"]}

    def like(mnemonic, ints=None, text=None):
        c = json.loads(json.dumps(next(c for c in cmds if c["mnemonic"] == mnemonic)))
        c["label"] = ""
        for k, v in enumerate(ints or ()):
            c["operands"]["iValues"][k] = v
        if text:
            c["operands"]["sValues"][0] = text
        return c
    first = next(i for i, c in enumerate(cmds) if c["mnemonic"] == "ChangeGpsData") + 1
    out = cmds[:first]

    def when(story, *then):
        """Those commands when the flag is set, else on behind them."""
        out.append(like("Branch", (STORY[story][1], 0, len(out) + 1 + len(then)), "ScenarioFlag1"))
        out.extend(then)
    when("mist", like("ChangeGpsData", (4,)), like("Call", (start["stop"],)))
    when("damcyan", like("SetEntities", text="ev_e_0015_2"), like("Call", (start["damu_wall"],)))
    out.append(like("Branch", (STORY["damcyan"][1], 1, len(out) + 2), "ScenarioFlag1"))
    out.append(like("SetEntities", text="ev_e_0015_1"))
    when("agart", like("ChangeGpsData", (5,)), like("Call", (start["Open"],)))
    doc["Mnemonics"] = out + [like("Exit") for _ in range(end - len(out))] + cmds[end:]
    return doc


def spires(world):
    """[(x, y of the tip, its tiles down to the foot)] of the moon's crystal spires."""
    out, n = [], len(world)
    for y, x in zip(*np.nonzero(world == SPIRE[0])):
        run = [SPIRE[0]]
        while run[-1] in SPIRE[:3] and len(run) < 16 and int(world[(y + len(run)) % n, x]) in SPIRE[1:]:
            run.append(int(world[(y + len(run)) % n, x]))
        if run[-1] == SPIRE[3]:
            out.append((int(x), int(y), tuple(run)))
    return out


def spire_parts(run):
    """The parts of the palace's figure a spire is made of: its left one, 16 x 64, up to four tiles high, else the middle one,
    16 x 80, with its middle again and again."""
    left, top = (0, 16) if len(run) <= 4 else (16, 0)
    middle, seen = (16, 32) if left else (16,), 0
    parts = []
    for k, tile in enumerate(run):
        y = 0 if tile == SPIRE[0] else (64 if left else 48) if tile == SPIRE[3] else (48 if left else 32)
        if tile == SPIRE[1]:
            y, seen = middle[seen % len(middle)], seen + 1
        parts.append((left, top + y, 16, 16, 0, 16 * k))
    return parts


class Terrains:
    """The remaster's terrains (foot_information, transportation_group, landing_group: one number, its columns), and the one for
    a rule the mod changed."""

    def __init__(self, mm, log):
        self.mm, self.log = mm, log
        self.vehicles = mm.table("transportation").rows
        self.go, self.land, self.foot = (mm.table(t) for t in ("transportation_group", "landing_group", "foot_information"))
        self.made, self.spare = {}, list(SPARE)

    @staticmethod
    def column(row, terrain):
        name = f"type{terrain}"
        return name if name in row else f"type_{terrain}"

    def _get(self, table, group, terrain):
        row = table.rows.get(int(group))
        return int(row[self.column(row, terrain)]) if row and 1 <= terrain <= TERRAINS else 0

    def enters(self, terrain):
        return {v: self._get(self.go, r["transportation_group_id"], terrain) for v, r in self.vehicles.items()}

    def lands(self, terrain):
        return {v: self._get(self.land, r["landing_group_id"], terrain) for v, r in self.vehicles.items() if int(r["landing_group_id"])}

    def scenery(self, terrain):
        row = self.foot.rows.get(terrain)
        return int(row["battle_background_asset_id"]) if row else None

    def ruled(self, terrain, old, new):
        """The terrain of a cell whose tile's rules went from `old` to `new`."""
        key = terrain, old, new
        if key not in self.made:
            enters, lands = self.enters(terrain), self.lands(terrain)
            for bit, who in PASS.items():
                if (old[0] ^ new[0]) & bit:
                    enters.update((v, int(bool(new[0] & bit))) for v in who if v in enters)
            for (byte, bit), who in LANDS.items():
                if (old[byte] ^ new[byte]) & bit:
                    lands.update((v, int(bool(new[byte] & bit))) for v in who if v in lands)
            self.made[key] = self._like(terrain, enters, lands, bool(new[0] & WALKS and new[1] & BATTLES))
        return self.made[key]

    def _like(self, terrain, enters, lands, battles):
        """The terrain with these rules, one with the same scenery where the party can be attacked."""
        if (self.enters(terrain), self.lands(terrain)) == (enters, lands):
            return terrain
        alike = [t for t in sorted(self.foot.rows) if t not in self.spare and self.enters(t) == enters and self.lands(t) == lands]
        alike.sort(key=lambda t: self.scenery(t) != self.scenery(terrain))
        if alike and (self.scenery(alike[0]) == self.scenery(terrain) or not battles):
            return alike[0]
        if not self.spare:
            self.log(f"worlds: no terrain number left for one like {terrain} with other rules")
            return terrain
        free = self.spare.pop(0)
        if free in self.foot.rows:
            self.foot.set(free, "battle_background_asset_id", self.scenery(terrain))
        else:
            self.foot.add({"type_id": free}, copy_of=terrain, id=free)
        for table, column, values in ((self.go, "transportation_group_id", enters), (self.land, "landing_group_id", lands)):
            for v, on in values.items():
                group = int(self.vehicles[v][column])
                if group in table.rows:
                    table.set(group, self.column(table.rows[group], free), on)
        return free


class World:
    """One world of the mod's against the original's, for the PR maps that show it."""

    def __init__(self, port, number):
        self.port, self.n, self.size = port, number, SIZES[number]
        self.van, self.mod = tiles(port.van, number), tiles(port.mod, number)
        self.was, self.now = rules(port.van, number), rules(port.mod, number)
        self.ruled = {t for t in range(128) if self.was[t] != self.now[t]}
        self.changed = int((self.van != self.mod).sum())

    def differs(self):
        return self.changed or self.ruled & set(np.unique(self.mod).tolist())

    def seen(self, grid, w, h, dx, dy):
        """The SNES tiles of `grid` under the cells of a PR map of w x h, shifted by (dx, dy)."""
        return grid[(np.arange(h)[:, None] - dy) % self.size, (np.arange(w)[None] - dx) % self.size]

    def beyond(self, w, h, dx, dy):
        """Whether the mod changed something outside a PR map's part of the world."""
        inside = np.zeros((self.size, self.size), bool)
        inside[(np.arange(min(h, self.size))[:, None] - dy) % self.size, (np.arange(min(w, self.size))[None] - dx) % self.size] = True
        return bool(((self.van != self.mod) & ~inside).any())

    def sources(self, looks, dx, dy):
        """For every cell of the mod's world on this PR map, the cell (y, x) of the remaster's it is drawn as. looks: a number
        for each of the remaster's cells, the same for the same PR tiles. -> (sources, cells drawn anew, tiles nothing shows)"""
        h, w = looks.shape
        old = self.seen(self.van, w, h, dx, dy)
        whole = self.beyond(w, h, dx, dy)
        H, W = (self.size, self.size) if whole else (h, w)
        new = self.seen(self.mod, W, H, dx, dy)
        src = np.stack(np.meshgrid(np.arange(H), np.arange(W), indexing="ij"), -1)
        draw = np.ones((H, W), bool)
        draw[:h, :w] = new[:h, :w] != old
        round_ = (h, w) == (self.size, self.size)

        def beside(grid, x, y, off, wrap):
            """The grid's values one step off, -1 past an edge that doesn't go round."""
            gh, gw = grid.shape
            ys, xs = np.asarray(y) + off[1], np.asarray(x) + off[0]
            got = grid[ys % gh, xs % gw]
            return got if wrap else np.where((ys >= 0) & (ys < gh) & (xs >= 0) & (xs < gw), got, -1)
        yy, xx = np.meshgrid(np.arange(h), np.arange(w), indexing="ij")
        tiles_by = np.stack([beside(old, xx, yy, off, round_) for off in NEAR], -1)
        looks_by = np.stack([beside(looks, xx, yy, off, round_) for off in NEAR[:4]], -1)
        cells = {t: np.argwhere(old == t) for t in np.unique(new).tolist()}
        shown = np.full((H, W), -1, np.int64)
        shown[:h, :w] = looks
        shown[draw] = -1
        weights = np.array([SIDE] * 4 + [CORNER] * 4)
        memo, missing = {}, collections.Counter()

        def best(y, x):
            """(score, the remaster's cell) that fits a cell of the mod's best."""
            t = int(new[y, x])
            around = tuple(int(beside(new, x, y, off, H == self.size)) for off in NEAR)
            joined = tuple(int(beside(shown, x, y, off, H == self.size)) for off in NEAR[:4])
            key = t, around, joined
            if key not in memo:
                at = cells[t]
                if not len(at):
                    memo[key] = None
                else:
                    ys, xs = at[:, 0], at[:, 1]
                    known = np.array(joined)
                    score = ((tiles_by[ys, xs] == np.array(around)) * weights).sum(-1) + JOIN * ((looks_by[ys, xs] == known) & (known >= 0)).sum(-1)
                    top = int(score.max())
                    good = at[score == top]
                    kinds = collections.Counter(looks[good[:, 0], good[:, 1]].tolist())
                    kind = max(kinds, key=lambda k: (kinds[k], -k))
                    memo[key] = top, tuple(next(g for g in good.tolist() if looks[g[0], g[1]] == kind))
            return memo[key]

        def fits(y, x, at):
            around = np.array([int(beside(new, x, y, off, H == self.size)) for off in NEAR])
            known = np.array([int(beside(shown, x, y, off, H == self.size)) for off in NEAR[:4]])
            return int(((tiles_by[at] == around) * weights).sum() + JOIN * ((looks_by[at] == known) & (known >= 0)).sum())
        todo = np.argwhere(draw).tolist()
        edge = sorted({((y + b) % H, (x + a) % W) for y, x in todo for a, b in NEAR if not draw[(y + b) % H, (x + a) % W]})
        for turn in range(3):
            for y, x in todo:
                found = best(y, x)
                if found is None:
                    missing[int(new[y, x])] += turn == 0
                    continue
                src[y, x] = found[1]
                shown[y, x] = looks[found[1]]
            if turn == 1:
                for y, x in edge:                       # what the mod left alone beside its changes
                    found = best(y, x)
                    if found and found[0] >= fits(y, x, tuple(src[y, x])) + AGAIN:
                        src[y, x] = found[1]
                        shown[y, x] = looks[found[1]]
        return src, draw, missing


class Worlds:
    """The mod's worlds into the port's files. room(name): the RoomFile of a PR map; place: {SNES map: [(PR id, name, dx, dy)]}."""

    def __init__(self, port, room, log):
        self.port, self.room, self.log, self.mm = port, room, log, port.mm
        self.worlds = [World(port, n) for n in range(3)]
        self.terrains = Terrains(self.mm, log)
        self.cells = {}         # {a map picture's name: (old width, height, the cells' sources)}
        self.figures = {}       # {a group of its own: {frame: (size, parts of the palace's)}}
        self.counts = collections.Counter()

    def draw(self, place):
        for world in self.worlds:
            if world.differs():
                drawn = {}
                for pid, name, dx, dy in place[WORLD_MAP + world.n]:        # (the ground's scenes are the same land)
                    drawn = self._draw(world, pid, self.room(name), dx, dy, drawn)
        self._squares(place)
        self._points()
        self._story(place)
        self._spires(place)
        return self.counts

    def _story(self, place):
        """The worlds' load scripts without the remaster's story: the land looks as the SNES's switches say."""
        code = [bytes(g.img.data[g.layout.rom.offset(STORY_CODE[0]):g.layout.rom.offset(STORY_CODE[1])]) for g in (self.port.van, self.port.mod)]
        if code[0] != code[1]:
            self.log("worlds: the mod's own code changes the ground by the story: the port shows the changes of the SNES game")
        for world in self.worlds:
            for _pid, name, _dx, _dy in place[WORLD_MAP + world.n][:1]:
                room = self.room(name)
                script = f"sc_map_{name[4:]}"
                with open(os.path.join(room.source, script + ".json"), encoding="utf-8-sig") as f:
                    room.scripts[script] = ground_script(json.load(f)) if world.n == 0 else plain_script(json.load(f))

    def _spires(self, place):
        """The moon's crystal spires where the mod put more of them: figures over the land as the palace is, put together from the
        palace's on the player's machine."""
        world = self.worlds[2]
        was, now = (spires(t) for t in (world.van, world.mod))
        by_shape = {}
        for spire in sorted(set(now) - set(was)):
            x, y, tiles_ = spire
            if tiles_ not in by_shape:
                group = f"mo_{self.port.name.lower()}_spire{len(by_shape)}"
                by_shape[tiles_] = FIGURES + len(by_shape)
                self.figures[group] = {"Default_00": ((16, 16 * len(tiles_)), spire_parts(tiles_))}
                self.mm.table("mapobject").add({"asset_name": group, "shadow_type": 0, "shadow_name": "None"}, id=by_shape[tiles_])
            for _pid, name, dx, dy in place[WORLD_MAP + 2]:
                room = self.room(name)
                palace = next(p for _l, _o, p, _c in room.objects(5) if p.get("asset_id"))
                at = (x + dx) % world.size, (y + len(tiles_) - 1 + dy) % world.size
                room.add(5, at, {**{k: v for k, v in palace.items() if k not in ("entity_id", "object_id")}, "asset_id": by_shape[tiles_]},
                         layer="GroundObject", name="spire", px=(16 * at[0], 16 * (at[1] + 1), 16, 16 * len(tiles_), 1001))
                self.counts["crystal spires"] += 1

    def write_art(self, out):
        """The spires' figures, for the kit's ArtSwap."""
        if self.figures:
            from art_folder import ArtFolder
            art = ArtFolder(os.path.join(out, "art"), standalone_battle=True)
            for group, frames in self.figures.items():
                art.pieced(group, PALACE, frames)
            art.save()

    def _draw(self, world, pid, room, dx, dy, drawn_before):
        tm = room.doc("tilemap", False)
        drawn = tile_layers(tm)
        h, w = tm["height"], tm["width"]
        stack = np.stack([np.array(lay["data"]) for lay in drawn], -1)
        looks = np.unique(stack, axis=0, return_inverse=True)[1].reshape(h, w)
        key = h, w, dx, dy
        src, draw, missing = drawn_before.get(key) or world.sources(looks, dx, dy)
        H, W = draw.shape
        flat = (src[..., 0] * w + src[..., 1]).ravel()
        keep = (H, W) == (h, w) and bool((flat == np.arange(H * W)).all())

        def sourced(lay):
            return np.array(lay["data"])[flat]

        def put(lay, data):
            lay.update(data=[int(v) for v in data], width=W, height=H)
        if not keep:
            room.doc("tilemap").update(width=W, height=H)
            for lay in drawn:
                put(lay, sourced(lay))
            for lay in walk(tm["layers"]):
                if lay.get("type") == "imagelayer":         # the water or lava behind the land
                    for p in lay.get("properties") or ():
                        if p["name"] in ("width", "height") and p["value"] == {"width": w, "height": h}[p["name"]] * 16:
                            p["value"] = {"width": W, "height": H}[p["name"]] * 16
        for part in ("sub_collision",):
            for lay in tile_layers(room.doc(part, False)) if not keep else ():
                room.touched.add(part)
                put(lay, sourced(lay))
        self._terrain(world, room, flat, src, world.seen(world.mod, W, H, dx, dy).ravel(), keep, put)
        for r in self.mm.table("gps").rows.values():
            if int(r["map_id"]) == pid:
                self.cells.setdefault(r["asset_name"], (w, h, src))
        if (H, W) != (h, w):
            self.mm.table("map").set(pid, "loop_type", ROUND)
            # the game centers what stands on a map by the size its own file names
            for part in ["entity_default"] + sorted(f[:-5] for f in os.listdir(room.source) if f.startswith("ev_") and f.endswith(".json")):
                room.doc(part).update(width=W, height=H)
            self.counts["worlds as large as the SNES's"] += 1
        self.counts["world cells drawn"] += int(draw.sum())
        for t, n in missing.items():
            self.log(f"worlds: {room.name}: no cell of the remaster's shows the SNES's tile {t:02X} ({n} cells)")
        return {**drawn_before, key: (src, draw, {})}

    def _terrain(self, world, room, flat, src, tile, keep, put):
        attribute = tile_layers(room.doc("attribute", False))
        if not attribute:
            return
        was = np.array(attribute[0]["data"])
        kinds = was[flat].copy()
        ruled = np.isin(tile, sorted(world.ruled)) if world.ruled else np.zeros(len(tile), bool)
        anew = np.zeros(len(tile), bool)
        for t, kind in {(int(tile[i]), int(kinds[i])) for i in np.flatnonzero(ruled)}:
            to = self.terrains.ruled(kind, world.was[t], world.now[t])
            if to != kind:
                here = ruled & (tile == t) & (was[flat] == kind)
                kinds[here] = to
                anew |= here
                self.counts["world cells with other rules"] += int(here.sum())
        if keep and not anew.any():
            return
        room.touched |= {"attribute", "transportation"}
        put(attribute[0], kinds)
        enters = {t: self.terrains.enters(t) for t in np.unique(kinds[anew]).tolist()}
        for lay in tile_layers(room.doc("transportation", False)):
            vehicle, data = int(lay["name"].removeprefix("Transportation")), np.array(lay["data"])[flat]
            for t, who in enters.items():
                if vehicle in who:
                    data[anew & (kinds == t)] = 1 - who[vehicle]
            put(lay, data)

    def _squares(self, place):
        """Which square's monsters are met on a cell, the SNES's own way where the mod's worlds are others."""
        van, mod = self.port.van.world_squares(), self.port.mod.world_squares()
        groups = [r.battle_groups()["world"] for r in (self.port.van, self.port.mod)]
        for world in self.worlds:
            first, across, count = SQUARES[world.n]
            at = (0, 64, 80)[world.n]
            same = all(groups[0][van[at + k]] == groups[1][mod[at + k]] for k in range(count))
            for pid, name, dx, dy in place[WORLD_MAP + world.n]:
                room = self.room(name)
                grid = room.doc("encount_grid", False)
                if not grid or world.n == 2:
                    continue
                tm = room.doc("tilemap", False)
                H, W = tm["height"], tm["width"]
                if (grid["height"], grid["width"]) == (H, W) and same:
                    continue
                y, x = (np.arange(H)[:, None] - dy) % world.size, (np.arange(W)[None] - dx) % world.size
                k = (y >> 5) * across + (x >> 5)            # (the underground's code adds a row's 5th to 8th square to the next rows)
                room.doc("encount_grid").update(width=W, height=H, cells=[str(int(first) + int(v)) for v in np.minimum(k, count - 1).ravel()])
                self.counts["worlds with the SNES's encounter squares"] += 1

    def _points(self):
        """The map menu's places on a world that grew."""
        gps, points, groups = (self.mm.table(t) for t in ("gps", "gps_point", "gps_point_group"))
        for name, (w, h, src) in self.cells.items():
            H, W = src.shape[:2]
            if (H, W) == (h, w):
                continue
            seen = set()
            for i, row in list(gps.rows.items()):
                if row["asset_name"] != name:
                    continue
                gps.set(i, "width", W)
                gps.set(i, "height", H)
                g = groups.rows[int(row["gps_point_group_id"])]
                for k in range(int(g["base_id"]), int(g["base_id"]) + int(g["point_max"])):
                    if k in points.rows and k not in seen:
                        seen.add(k)
                        points.set(k, "pos_x", round(int(points.rows[k]["pos_x"]) * w / W))
                        points.set(k, "pos_y", round(int(points.rows[k]["pos_y"]) * h / H))

    def write(self, out):
        """world_pictures.json beside the port's folder: per picture of the map menu (gps.csv asset_name) the cells it had and has
        across and down, and the runs of cells [y, x, how many, the source's y and x, how far the source moves a cell] where
        they aren't the same cell."""
        doc = {}
        for name, (w, h, src) in sorted(self.cells.items()):
            H, W = src.shape[:2]
            runs = []
            for y in range(H):
                for x in range(W):
                    sy, sx = (int(v) for v in src[y, x])
                    if (sy, sx) == (y, x):
                        continue
                    last = runs[-1] if runs else None
                    if last and last[0] == y and last[1] + last[2] == x and last[3] == sy:
                        step = (sx - last[4]) if last[2] == 1 else last[5]
                        if step in (0, 1) and sx == last[4] + step * last[2]:
                            last[2], last[5] = last[2] + 1, step
                            continue
                    runs.append([y, x, 1, sy, sx, 0])
            if runs or (H, W) != (h, w):
                doc[name] = {"was": [w, h], "is": [W, H], "runs": runs}
        if doc:
            maps = {str(int(r["map_id"])): r["asset_name"] for r in self.mm.table("gps").rows.values() if r["asset_name"] in doc}
            with open(os.path.join(out, "world_pictures.json"), "w", encoding="utf-8", newline="\n") as f:
                json.dump({"maps": maps, "pictures": doc}, f, separators=(",", ":"))
        return doc
