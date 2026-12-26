"""A mod's battle backgrounds and the places that show them, on the remaster (FF VI).

The SNES picks a random battle's background by place: a map's properties byte 2, a world map ground's entry in a table.
A background is an entry of 6 bytes (three graphics sets, two layouts, a palette) and a palette of 48 colors. A mod adds
entries, most of them one of the game's drawings in other colors, and gives its maps other backgrounds.

The remaster has one painting per vanilla entry (entry b: battle_background_asset's bg_ff6_<b + 1>) and picks by the
battle's monster_party row, or on a world map by the ground's foot_information row. So, for a profile that registers
its tables (ff6snes.extended "battle_backgrounds": a Tables):

- an entry that shows what a vanilla one shows (the same drawing, the same colors where it is drawn) is that entry's row;
- a drawing of the game's in other colors is a new battle_background_asset row (ROW_BASE + b) naming the painting the
  game has, and the colors' change as a table (color_grade): written to the file "battle_backgrounds_file" names, which
  PrKit/BackdropLooks.cs repaints the painting by;
- a drawing no vanilla entry has gets no row and is named in the log (a mod's own picture: PrKit/BattleBackdrop.cs);
- map_look(m): the row a map's battles need where the mod changed what that map shows, for the encounter porter (sets
  of the place's own) and the event battles' parties;
- a world ground whose table entry the mod changed gets its foot_information row's background.

A profile that registers nothing changes nothing.
"""
import collections
import functools
import json
import os

import ff6snes as S
import prdata as P

ROW_BASE = 100          # the game's rows end at 58
MAPS, MAP_PROPS = 415, 0x2D8F00
WORLD_TABLE = 0x00C27F  # 8 grounds of the World of Balance, 8 of the World of Ruin (C0/C27F)
WORLD_MAPS = {1: (0x2ED434, 0x2E9B14), 2: (0x2F6A56, 0x2E9D14)}   # a world map's layout (LZSS), its tiles' properties
VISIBLE = 4             # a palette difference that shows: more than this on a color's 0-248 scale
SAME = 0.01             # drawings this close are one (a sign's letters differ between the US and the Japanese game)


class Tables:
    """A ROM's battle background tables: `rom` the bytes they are in (a profile's own layout), `entries` and `palettes`
    their offsets, `count` the entries, `world` the 16 world ground entries' offset; `paintings` {entry: the vanilla
    entry whose painting suits it best} where several share its drawing and the nearest colors aren't the best look."""

    def __init__(self, rom, entries, palettes, count, world, paintings=None):
        self.rom, self.entries, self.palettes, self.count, self.world = rom, entries, palettes, count, world
        self.paintings = paintings or {}

    def entry(self, b):
        return bytes(self.rom[self.entries + 6 * b:self.entries + 6 * b + 6])

    def palette(self, b):
        import snes_art
        return snes_art.background_palette(self.rom, self.entry(b)[5] & 0x7F, self.palettes)

    def grounds(self, w):
        """The 8 grounds' entries of world w (1 Balance, 2 Ruin)."""
        return list(self.rom[self.world + 8 * (w - 1):self.world + 8 * w])

    @functools.lru_cache(None)
    def picture(self, b):
        import snes_art
        return b"".join(snes_art.background_colors(self.rom, self.entry(b)))

    def blank(self, b):
        return b >= self.count or not any(self.entry(b)) or not any(any(c) for c in self.palette(b))


@functools.lru_cache(None)
def vanilla():
    import snes_art
    return Tables(S.rom_bytes(P.VANILLA_ROM), snes_art.BG_TABLE, snes_art.BG_PALS, 56, WORLD_TABLE)


@functools.lru_cache(None)
def pr_rows():
    """{vanilla entry: battle_background_asset row}."""
    names = {r["asset_name"]: r["id"] for r in P.Table("battle_background_asset")}
    return {b: names[f"bg_ff6_{b + 1:02d}"] for b in range(0x7F) if f"bg_ff6_{b + 1:02d}" in names}


class Look:
    """What a mod's entry shows: `base` the vanilla entry with its drawing (None: a drawing of its own), `pairs` the
    colors it draws, [(vanilla's, the mod's)], empty when they are the same."""

    def __init__(self, entry, base, pairs):
        self.entry, self.base, self.pairs = entry, base, pairs

    @property
    def row(self):
        """Its battle_background_asset row (None: no painting)."""
        return None if self.base is None else str(ROW_BASE + self.entry) if self.pairs else pr_rows().get(self.base)


def look(tables, b):
    """The Look of a mod's entry b, None for an empty one. The base is the vanilla entry with the same drawing (SAME)
    whose colors move least (or the profile's choice among them: paintings)."""
    van = vanilla()
    if tables.blank(b):
        return None
    picture, pal = tables.picture(b), tables.palette(b)
    used = collections.Counter(picture)
    used.pop(0, None)
    best = None
    for v in range(van.count):
        if v not in pr_rows() or van.blank(v) or tables.paintings.get(b, v) != v:
            continue
        off = 0 if van.picture(v) == picture else sum(x != y for x, y in zip(van.picture(v), picture)) / len(picture)
        if off > SAME:
            continue
        old = van.palette(v)
        far = off, sum(n * sum((x - y) ** 2 for x, y in zip(old[c], pal[c])) for c, n in used.items())
        if best is None or far < best[0]:
            best = (far, v, old)
    if best is None:
        return Look(b, None, [])
    _, v, old = best
    pairs = [(old[c], pal[c]) for c in sorted(used)]
    if all(abs(x - y) <= VISIBLE for o, n in pairs for x, y in zip(o, n)):
        pairs = []
    return Look(b, v, pairs)


def looks(mod):
    """{entry: Look} of the mod's background table ({} for a profile that registers none)."""
    tables = S.extended(mod, "battle_backgrounds")
    if tables is None:
        return {}
    if not hasattr(tables, "looks"):
        tables.looks = {b: k for b in range(tables.count) for k in [look(tables, b)] if k}
    return tables.looks


def rows(mod):
    """{entry: battle_background_asset row}: the game's own, the mod's where its table differs."""
    out = dict(pr_rows())
    for b, k in looks(mod).items():
        if k.row:
            out[b] = k.row
    return out


def map_entry(rom, m):
    """The background entry SNES map m's properties name."""
    ext = S.extended(rom, "map_properties")
    if m <= MAPS:
        return rom.data[MAP_PROPS + 33 * m + 2] & 0x7F
    return rom.data[ext[0] + 33 * m + 2] & 0x7F if ext and m < ext[2] else None


def room_row(mod, m):
    """The row map m shows in the mod, None for a profile that registers no table."""
    return rows(mod).get(map_entry(mod, m)) if looks(mod) else None


def map_look(van, mod, m):
    """The row map m's battles need where the mod changed what vanilla's map m shows; None: the game's stays (also a
    map past vanilla's, whose sets are the mod's own: rows())."""
    mine = looks(mod)
    if not mine or m > MAPS:
        return None
    b, v = map_entry(mod, m), map_entry(van, m)
    k = mine.get(b)
    if k is None or not k.row or k.row == pr_rows().get(v):
        return None
    was = vanilla()       # vanilla has twins: another number, the same picture
    if not k.pairs and was.picture(v) == was.picture(k.base) and was.palette(v) == was.palette(k.base):
        return None
    return k.row


def ground_terrains(world):
    """{the remaster's ground type: Counter of the SNES's terrain (0-7) at the same cells} of world map `world`."""
    import port_encounter_rates as R
    import snes_maps
    us = S.rom_bytes(P.VANILLA_ROM)
    layout, props = WORLD_MAPS[world]
    tiles = snes_maps.lzss(us[layout:layout + 0x8000])
    with open(os.path.join(R._map_dir(R.PR_WORLDS[world]), "attribute.json"), encoding="utf-8") as fh:
        ground = json.load(fh)["layers"][0]["data"]
    out = collections.defaultdict(collections.Counter)
    for i in range(min(len(ground), 65536)):
        out[ground[i]][us[props + 2 * tiles[i] + 1] & 7] += 1
    return out


def port_grounds(mod, tables, log):
    """foot_information rows of the world grounds whose SNES table entry the mod changed: a ground takes the terrain
    most of its cells are, over both worlds."""
    table = S.extended(mod, "battle_backgrounds")
    van, mine, to = vanilla(), looks(mod), rows(mod)
    changed = {(w, t) for w in (1, 2) for t in range(8) if table.grounds(w)[t] != van.grounds(w)[t]}
    if not changed:
        return set()
    cells = collections.defaultdict(collections.Counter)
    for w in (1, 2):
        for foot, terrains in ground_terrains(w).items():
            for t, n in terrains.items():
                cells[foot][w, t] += n
    foots = tables.setdefault("foot_information", P.Table("foot_information"))
    done, served = set(), set()
    for foot, c in sorted(cells.items()):
        (w, t), n = c.most_common(1)[0]
        row = foots.rows.get(foot)
        if (w, t) not in changed or row is None or int(row["battle_background_asset_id"]) < 1:
            continue
        b = table.grounds(w)[t]
        if b not in mine or b not in to:
            continue
        served.add((w, t))
        if row["battle_background_asset_id"] != to[b]:
            row["battle_background_asset_id"] = to[b]
            done.add(foot)
        log(f"backgrounds: world {w} ground {t} shows the mod's {b}: the remaster's ground {foot} "
            f"({n} of {sum(c.values())} cells), row {to[b]}")
    for w, t in sorted(changed - served):
        log(f"backgrounds: world {w} ground {t} changed to {table.grounds(w)[t]}, no ground of the remaster's is mostly it")
    return done


def port(van, mod, tables, out_dir, log):
    """The mod's battle_background_asset rows, the colors' file and the world grounds. -> {table: changed ids}."""
    mine = looks(mod)
    if not mine:
        return {}
    import color_grade
    assets = tables.setdefault("battle_background_asset", P.Table("battle_background_asset"))
    file, new = {}, set()
    for b, k in sorted(mine.items()):
        if k.base is None:
            if b >= vanilla().count or vanilla().picture(b) != S.extended(mod, "battle_backgrounds").picture(b):
                log(f"backgrounds: {b} is a drawing of the mod's own: no row")   # (else one the remaster redid its own way)
        elif k.pairs:
            row = int(k.row)
            if row in P.Table("battle_background_asset").rows:
                raise ValueError(f"battle background {row} would overwrite one of the game's")
            like = assets.rows[int(pr_rows()[k.base])]
            assets.rows[row] = dict(like, id=k.row)
            new.add(row)
            file[k.row] = {"asset": like["asset_name"], "grade": color_grade.pack(color_grade.table(k.pairs))}
    name = S.extended(mod, "battle_backgrounds_file")
    if name:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"_doc": "battle_background_asset rows that are one of the game's pictures in the mod's colors: "
                               "the picture's asset, the colors' change (PrKit/ColorGrade.cs)", "backgrounds": file}, fh, indent=1)
    log(f"backgrounds: {len(mine)} of the mod's entries; {len(new)} are the game's pictures in other colors "
        f"({', '.join(f'{b} from {k.base}' for b, k in sorted(mine.items()) if k.pairs)})")
    return {k: v for k, v in {"battle_background_asset": new, "foot_information": port_grounds(mod, tables, log)}.items() if v}
