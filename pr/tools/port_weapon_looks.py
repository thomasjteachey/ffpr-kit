"""What each of a mod's weapons looks like in battle: its sprite, its hit, its trail, the item thrown.

The SNES keeps 8 bytes a weapon (EC/E408: the right and left hand's drawing, both attack animations of ff6_battle_anim;
the drawing's palette; the hit's animation and palette; ...). The remaster redrew nothing: every weapon sprite of its own
(wp_ff6_*) is an SNES drawing pixel for pixel, in a palette of its own. So a mod's weapon is a drawing the game has, in
the mod's colors, or one with pixels of the mod's:

  - the row takes the battle_equipment_asset whose drawing it is (its way of swinging comes with it, and with a rod's
    swing the category: rod_categories);
  - other colors: a table from the sprite's colors to the mod's, made by matching the two drawings pixel by pixel;
  - another drawing: only the pixels the mod changed, as palette indexes. Nothing of the game's art is in the file.
  - the hit: the row of the game's with that animation and color; a color it never drew is a new battle_effect_asset row,
    its white effect in the mod's color (PrKit/EffectLooks.cs).

A profile opts in: S.extended(mod, "weapon_looks", Weapons(rom, address)), and "weapon_looks_file" names the file
PrKit/WeaponLooks.cs reads. Without it nothing here runs. The remaster's sprites are read from the installed game.
"""
import collections
import functools
import json
import os

import ff6snes as S
import pr_images
import prdata as P
from ff6_battle_anim import BattleAnims

TABLE = 0x2CE408                        # vanilla's, by weapon 0-89; 90 and 91 are the Atma Weapon's longer blades
VANILLA_WEAPONS = 90
ATMA = {0x38: "Default_00", 0x37: "Default_01", 0x36: "Default_02"}   # its blade by HP: one group's three sprites
ATMA_ROW = 30                           # the weapon row the game changes the blade of
ROD = "11"                              # weapon.csv's category_type
ROD_SWING = "8"                         # battle_equipment_asset.csv's motion_type
EFFECT_ROWS = 9400                      # the first new battle_effect_asset row
MAIN = "Default_00"

# The color each word of a hit effect's name stands for: the palette of the vanilla weapons that use it
HIT_PALETTES = {"white": 0x36, "yellow": 0x37, "thunder": 0x37, "blue": 0x32, "ice": 0x32, "green": 0x30, "orange": 0x34,
                "red": 0x34, "fire": 0x34, "purple": 0x35}
ELEMENTS = ("fire", "ice", "thunder")   # their hits are pictures of their own, not one in three colors
KIN = {"ef_ff6_hitslashcrescent": "ef_ff6_hitcrescent"}   # a hit with no white of its own, and the like one that has
SAME = 30.0                             # Lab a/b distance under which a hit's color is the game's own variant's
GREY = 18.0                             # Lab chroma under which a color is a white or a grey

# The remaster's swing trails (WeaponsTrailEffect's table: its battle_effect_asset row -> weapon rows), one shape a line
TRAILS = (
    {1117: (2, 3, 6, 9, 11, 12, 13, 16, 18, 21, 23, 39, 40, 42, 43, 46, 47, 48, 75, 76), 1118: (4, 5, 10, 22, 45, 66),
     1119: (7,), 1120: (8, 15, 41), 1121: (14, 17, 44), 1122: (63, 65, 77), 1123: (19,)},
    {1125: (20,), 1126: (24, 27), 1127: (25, 50), 1128: (49, 51), 1130: (26, 28, 29, 52)},
    {1131: (64, 70, 72)},
    {1132: (53,), 1133: (54, 58, 60), 1134: (55,), 1135: (56, 59), 1136: (57,), 1137: (62,)},
    {1138: (67, 68, 79, 89), 1139: (69, 90), 1140: (81, 86, 87), 1141: (91,)},
    {1142: (71, 82), 1143: (74,), 1144: (80,)})


class Weapons:
    """A ROM's weapon looks. `hits_like`: an animation the mod uses as a hit that no vanilla weapon does -> the vanilla
    hit animation it stands for."""

    def __init__(self, rom, address=TABLE, hits_like=None):
        self.rom, self.address, self.hits_like = rom, address, hits_like or {}
        self.anims = BattleAnims(rom)
        self._frames = {}

    def record(self, weapon):
        return Record(*self.rom[self.address + 8 * weapon:self.address + 8 * weapon + 8])

    def drawing(self, animation):
        """The weapon in the swing's first frame: {(x, y): palette index}."""
        if animation not in self._frames:
            self._frames[animation] = self.anims.pixels(animation)[0]
        return self._frames[animation]

    def palette(self, index):
        return self.anims.palette(index)

    def main_color(self, palette):
        """The color a hit in this palette reads as: the two brightest of a 2 bpp animation's three, its first ones that
        aren't near black."""
        colors = self.palette(palette)[1:4]
        colors = [c for c in colors if max(c) >= 64][:2]
        if not colors:
            return 255, 255, 255             # a black hit: the remaster's effects only add light
        return _bright([sum(c[k] for c in colors) / len(colors) for k in range(3)])


Record = collections.namedtuple("Record", "right left palette hit hit_palette flags swing last")


def _lab(color):
    import color_grade
    return color_grade.to_lab([color])[0]


@functools.lru_cache(None)
def _chroma(color):
    lab = _lab(color)
    return float((lab[1] ** 2 + lab[2] ** 2) ** 0.5)


def _bright(color):
    """The color at full brightness: a dark hit lights the screen in the remaster, so only its tint counts."""
    return tuple(min(255, round(c * 255 / max(color))) for c in color) if max(color) else (255, 255, 255)


def _hue_distance(a, b):
    x, y = _lab(_bright(a)), _lab(_bright(b))
    return float(((x[1] - y[1]) ** 2 + (x[2] - y[2]) ** 2) ** 0.5)


def _distance(a, b):
    """How far apart two palettes are (the drawn colors 2-7, in Lab)."""
    import color_grade
    x, y = color_grade.to_lab(a[2:8]), color_grade.to_lab(b[2:8])
    return float((((x - y) ** 2).sum(1) ** 0.5).mean())


@functools.lru_cache(None)
def vanilla():
    return Weapons(S.rom_bytes(P.VANILLA_ROM))


class Sprites:
    """The remaster's weapon sprites, from the installed game: {name: {(x, y up from the bottom): (r, g, b, a)}}."""

    def __init__(self, game=None):
        if game is None:
            from prkit import games
            game = games.get("ff6").install
        self.game = game
        self._groups = {}

    def group(self, name):
        if name not in self._groups:
            out = {}
            for sprite, (w, h, rgba) in pr_images.textures(pr_images.bundle_for(self.game, name)).items():
                out[sprite] = {(x, h - 1 - y): tuple(rgba[4 * (y * w + x):4 * (y * w + x) + 4])
                               for y in range(h) for x in range(w) if rgba[4 * (y * w + x) + 3]}
            self._groups[name] = out
        return self._groups[name]


def _box(pixels):
    xs, ys = [x for x, _ in pixels], [y for _, y in pixels]
    return min(xs), min(ys), max(xs), max(ys)


def align(sprite, drawing):
    """How the SNES drawing lies in the remaster's sprite: a function (x, y) -> the sprite's (x, y up), or None if they
    aren't one drawing. The remaster turned some of them round."""
    a, b = _box(sprite), _box(drawing)
    if (a[2] - a[0], a[3] - a[1]) != (b[2] - b[0], b[3] - b[1]):
        return None
    for flip in (False, True):
        def to(at, flip=flip):
            x, y = at
            return (a[2] - (x - b[0]) if flip else a[0] + x - b[0]), a[3] - (y - b[1])
        if {to(p) for p in drawing} == set(sprite):
            return to
    return None


class Art:
    """The game's weapon sprites by SNES drawing."""

    def __init__(self, sprites):
        self.sprites = sprites
        self.van = vanilla()
        weapons, assets = P.Table("weapon"), P.Table("battle_equipment_asset")
        self.effects = P.Table("battle_effect_asset").rows
        self.variants = collections.defaultdict(dict)      # drawing -> {(asset row, palette): (group, sprite)}
        self.users = collections.defaultdict(list)         # drawing -> its vanilla weapons
        self.hits = collections.defaultdict(list)          # hit animation -> [(record, effect row; 0: none)]
        for j in range(VANILLA_WEAPONS):
            r, row = self.van.record(j), weapons.rows[j + 2]
            asset = int(row["battle_equipment_asset_id"])
            group = assets.rows[asset]["asset_name"]
            for drawing, sprite in (ATMA.items() if r.right in ATMA else ((r.right, MAIN),)):
                self.variants[drawing].setdefault((asset, r.palette), (group, sprite))
                self.users[drawing].append(j)
            self.hits[r.hit].append((r, int(row["battle_effect_asset_id"])))
        self._indexes = {}

    def indexes(self, drawing, group, sprite, palette):
        """({the sprite's color: the palette index it was painted over}, how many colors stand for several)."""
        key = drawing, group, sprite, palette
        if key in self._indexes:
            return self._indexes[key]
        art, theirs = self.sprites.group(group), self.van.palette(palette)
        votes = collections.defaultdict(collections.Counter)
        to = align(art[sprite], self.van.drawing(drawing))
        if to:
            for at, index in self.van.drawing(drawing).items():
                votes[art[sprite][to(at)][:3]][index] += 1
        out = {c: v.most_common(1)[0][0] for c, v in votes.items()}
        known = {c: theirs[i] for c, i in out.items()}
        for name, pixels in art.items():         # the group's other sprites, and one the remaster drew its own way
            for color in {p[:3] for p in pixels.values()} - set(out):
                near = min(known or dict.fromkeys(theirs[1:]), key=lambda c: sum((a - b) ** 2 for a, b in zip(c, color)))
                out[color] = known and out[near] or theirs.index(near)
        self._indexes[key] = out, sum(len(v) > 1 for v in votes.values())
        return self._indexes[key]

    def borrowed(self, drawing):
        """A drawing no weapon of the game's has: the one it covers best stands in, every pixel of it redrawn."""
        mine = set(drawing)
        return max((d for d in self.variants if d not in ATMA),
                   key=lambda d: (len(mine & set(self.van.drawing(d))) / len(mine | set(self.van.drawing(d))), -d))


def _hex(color):
    return "%02X%02X%02X" % tuple(color[:3])


def _drawn(changed, to):
    """Changed pixels {(x, y): index, 0 = cleared} as the file has them: rows from the top, x and y of the lower left."""
    place = {to(at): index for at, index in changed.items()}
    left, bottom, right, top = _box(place)
    return {"x": left, "y": bottom, "rows": ["".join(str(place.get((x, y), ".")) for x in range(left, right + 1))
                                             for y in range(top, bottom - 1, -1)]}


def _placed(drawing, like, sprite):
    """Where a drawing with no sprite of its own goes: its lower left corner on the stand-in's."""
    a, b, c = _box(sprite), _box(like), _box(drawing)
    return lambda at: (a[0] + at[0] - b[0], a[1] + b[3] - at[1]) if c else at


def stretched(sprite):
    """A spear's Default_01, thrust out: its head 16 pixels further left and the shaft's end drawn on."""
    return {**{(x, y): c for (x, y), c in sprite.items() if x >= 48}, **{(x - 16, y): c for (x, y), c in sprite.items()}}


def shown(pixels, name, look, drawings):
    """The picture PrKit/WeaponLooks.cs makes of the game's sprite `name` for a look: {(x, y up): (r, g, b, a)}."""
    colors = {bytes.fromhex(k): tuple(bytes.fromhex(v)) for k, v in look.get("colors", {}).items()}
    out = {at: colors.get(bytes(c[:3]), c[:3]) + (c[3],) for at, c in pixels.items()}
    drawn = drawings.get(look.get("drawing"), {}).get(name)
    if drawn:
        for down, row in enumerate(reversed(drawn["rows"])):
            for right, index in enumerate(row):
                at = drawn["x"] + right, drawn["y"] + down
                if index == "0":
                    out.pop(at, None)
                elif index != ".":
                    out[at] = tuple(bytes.fromhex(look["palette"][int(index)])) + (255,)
    return out


class Looks:
    """The looks of a mod's weapons, `rows`: {its weapon slot: weapon row}, `now`: {weapon row: its hit effect so far}."""

    def __init__(self, mod, rows, art, now=None):
        self.mod, self.art, self.van, self.now = mod, art, art.van, now or {}
        self.weapons, self.drawings, self.assets = {}, {}, {}
        self.effects, self.effect_rows, self.hits = {}, {}, {}
        self.like, self.notes = {}, []
        for slot, row in sorted(rows.items(), key=lambda kv: kv[1]):
            self.sprite(slot, row)
            self.hit(slot, row)
            self.like[row] = row if row == ATMA_ROW else self.twin(slot)

    # -- the sprite
    def sprite(self, slot, row):
        r, art = self.mod.record(slot), self.art
        mine, colors = self.mod.drawing(r.right), self.mod.palette(r.palette)
        base = r.right if r.right in art.variants else art.borrowed(mine)
        theirs = self.van.drawing(base) if base == r.right else {}

        def fit(item):
            (asset, palette), (group, sprite) = item
            unsure = art.indexes(base, group, sprite, palette)[1]
            same = palette == r.palette and self.van.palette(palette) == colors
            return not same, unsure, _distance(self.van.palette(palette), colors), asset
        (asset, palette), (group, sprite) = min(art.variants[base].items(), key=fit)
        self.assets[row] = asset
        look, table = {"asset": group}, art.indexes(base, group, sprite, palette)[0]
        resized = row == ATMA_ROW and base in ATMA
        same = palette == r.palette and self.van.palette(palette) == colors
        if sprite != MAIN and not resized:
            look["sprite"] = sprite
        if not same:
            look["colors"] = {_hex(c): _hex(colors[i]) for c, i in sorted(table.items()) if c != colors[i]}
        changed = {at: mine.get(at, 0) for at in set(mine) | set(theirs) if mine.get(at) != theirs.get(at)}
        if changed:
            look["drawing"] = self.draw(r.right, base, group, sprite, changed)
            if resized:
                for blade in ATMA:
                    theirs, mine = self.van.drawing(blade), self.mod.drawing(blade)
                    self.draw(r.right, blade, group, ATMA[blade], {
                        at: mine.get(at, 0) for at in set(mine) | set(theirs) if mine.get(at) != theirs.get(at)}, blade)
            own = {}                             # the game's own shade of a palette it has
            for c, i in table.items():
                own.setdefault(i, c)
            look["palette"] = [_hex(own.get(i, c) if same else c) for i, c in enumerate(colors)]
        if len(look) > 1:
            self.weapons[row] = look

    def draw(self, name, base, group, sprite, changed, drawing=None):
        """The file's entry of a drawing: its changed pixels on each of the group's sprites that show it."""
        name, drawing = f"{name:02X}", name if drawing is None else drawing
        if sprite not in self.drawings.setdefault(name, {}):
            pixels, like = self.art.sprites.group(group), self.van.drawing(base)
            to = align(pixels[sprite], like)
            if drawing != base or to is None:
                to = _placed(self.mod.drawing(drawing), like, pixels[sprite])
                changed = {**{at: 0 for at in like}, **self.mod.drawing(drawing)} if drawing != base else changed
            entry = {sprite: _drawn(changed, to)}
            if sprite == MAIN and "Default_01" in pixels and set(stretched(pixels[MAIN])) == set(pixels["Default_01"]):
                before = {to(at): i for at, i in like.items()}
                after = {to(at): i for at, i in self.mod.drawing(drawing).items()}
                before, after = stretched(before), stretched(after)
                entry["Default_01"] = _drawn({at: after.get(at, 0) for at in set(before) | set(after)
                                              if after.get(at) != before.get(at)}, lambda at: at)
            self.drawings[name].update(entry)
        return name

    # -- the hit
    def hit(self, slot, row):
        r, art = self.mod.record(slot), self.art
        kind = self.mod.hits_like.get(r.hit, r.hit)
        if kind not in art.hits:
            self.notes.append(f"weapon {row}: hit animation ${r.hit:02X} is no vanilla weapon's")
            return
        found = art.hits[kind]                   # the likest of the vanilla weapons that hit so: its drawing, else its swing
        drawn, swung = ([f for f in found if f[0].right == r.right], [f for f in found if f[0].swing == r.swing])
        near = [f for f in drawn if f in swung] + drawn + swung
        exact = [e for v, e in near if v.hit_palette == r.hit_palette]
        effect = (self.now[row] if self.now.get(row) in exact else exact[0]) if exact else (near or found)[0][1]
        name = art.effects[effect]["asset_name"] if effect else ""
        word = next((w for w in HIT_PALETTES if name.endswith(w)), None)
        if not exact and word:
            effect = self.colored(effect, name[:-len(word)], word, self.mod.main_color(r.hit_palette))
        self.hits[row] = effect

    def colored(self, effect, stem, word, color):
        """The effect row of `effect`'s kind (named stem + word) in a color: the game's, else a new one of its white."""
        art = self.art
        names = {w: rows for w in HIT_PALETTES if (w in ELEMENTS) == (word in ELEMENTS) or w == "white"
                 for rows in [[i for i, e in sorted(art.effects.items()) if e["asset_name"] == stem + w]] if rows}
        white = [i for i, e in sorted(art.effects.items()) if e["asset_name"] == KIN.get(stem, stem) + "white"]
        if _chroma(color) < GREY and white:
            return effect if effect in white else white[0]
        away = {w: _hue_distance(self.van.main_color(HIT_PALETTES[w]), color) for w in names if w != "white" or len(names) == 1}
        best = min(away, key=away.get)
        if away[best] < SAME or not white:
            return effect if effect in names[best] else names[best][0]
        tint = "#" + _hex(color)
        key = art.effects[white[0]]["asset_name"], tint, art.effects[effect]["se_asset_id"]
        if key not in self.effect_rows:
            row = EFFECT_ROWS + len(self.effect_rows)
            if row in art.effects:
                raise ValueError(f"battle effect {row} would overwrite one of the game's")
            self.effect_rows[key] = row
            self.effects[row] = {"layers": {"*": {"color": tint}}}
        return self.effect_rows[key]

    def new_effects(self):
        """The battle_effect_asset rows of the hits in the mod's colors."""
        for (white, _, sound), row in self.effect_rows.items():
            like = next(e for _, e in sorted(self.art.effects.items()) if e["asset_name"] == white)
            yield dict(like, id=str(row), se_asset_id=sound)

    # -- the trail and the throw
    def twin(self, slot):
        """The game's weapon row whose swing trail this weapon has: one with its drawing's kind of trail, the nearest in
        the color of the palette's blade edge, which the remaster's trails go by."""
        r, art = self.mod.record(slot), self.art
        base = r.right if r.right in art.variants else art.borrowed(self.mod.drawing(r.right))
        users = [j + 2 for j in art.users[base]]
        shape = TRAILS[1] if base in ATMA else next((t for t in TRAILS if any(users[0] in rows for rows in t.values())), None)
        rows = [w for ws in shape.values() for w in ws] if shape else users
        edge = self.mod.palette(r.palette)[2]
        return min(rows, key=lambda w: (round(_hue_distance(self.van.palette(self.van.record(w - 2).palette)[2], edge)),
                                        w not in users, w))


def rod_categories(rows, weapons, assets, game):
    """{weapon row: category} for the rows whose picture and category disagree about being a rod. The picture (`assets`)
    brings the swing, but the game asks the category whether it is a rod's; a rod has no place for the other swing's second
    step, so a rod's picture on a weapon of another category stops the battle for good (2026-12-26: Healing Staff).
    `game`: the original weapon rows, whose category a weapon that is no rod any more takes with their picture."""
    of = {}
    for row in sorted(game):
        of.setdefault(game[row]["battle_equipment_asset_id"], game[row]["category_type"])
    to = {}
    for row in rows:
        asset, category = weapons[row]["battle_equipment_asset_id"], weapons[row]["category_type"]
        if int(asset) not in assets:
            continue
        rod = assets[int(asset)]["motion_type"] == ROD_SWING
        if rod != (category == ROD) and (rod or asset in of):
            to[row] = ROD if rod else of[asset]
    return to


def port(mod, slots, tables, out_dir, log, game=None):
    """The mod's weapon rows' looks, the colors' file. -> {table: changed ids}. `slots`: item_identity's."""
    weapons = S.extended(mod, "weapon_looks")
    if not weapons:
        return {}
    rows = {s.slot: s.pr_id for s in slots if s.table == "weapon"}
    table, changed = tables.setdefault("weapon", P.Table("weapon")), set()
    looks = Looks(weapons, rows, Art(Sprites(game)), {r: int(table.rows[r]["battle_effect_asset_id"]) for r in rows.values()})
    for column, values in (("battle_equipment_asset_id", looks.assets), ("battle_effect_asset_id", looks.hits)):
        for row, value in values.items():
            if int(table.rows[row][column]) != value:
                table.rows[row][column] = str(value)
                changed.add(row)
    swings = rod_categories(rows.values(), table.rows, P.Table("battle_equipment_asset").rows, P.Table("weapon").rows)
    for row, category in swings.items():
        table.rows[row]["category_type"] = category
        changed.add(row)
    effects = tables.setdefault("battle_effect_asset", P.Table("battle_effect_asset"))
    new = set()
    for row in looks.new_effects():
        effects.rows[int(row["id"])] = row
        new.add(int(row["id"]))
    for note in looks.notes:
        log(f"weapon looks: {note}")
    name = S.extended(mod, "weapon_looks_file")
    if name:
        os.makedirs(out_dir, exist_ok=True)
        twins = {str(w): t for w, t in sorted(looks.like.items()) if w != t}
        with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"_doc": "The mod's weapons in battle (PrKit/WeaponLooks.cs): the game's sprites in the mod's colors, "
                               "the pixels the mod drew itself (palette indexes, 0 clears), its hits' colors "
                               "(PrKit/EffectLooks.cs), and the game's weapon whose swing trail each one has",
                       "weapons": {str(k): v for k, v in sorted(looks.weapons.items())},
                       "drawings": looks.drawings, "effects": {str(k): v for k, v in looks.effects.items()},
                       "trails": twins}, fh, indent=1)
    log(f"weapon looks: {len(rows)} weapons; {len(changed)} rows changed ({len(swings)} to or from a rod's swing), {len(looks.weapons)} sprites in the mod's colors "
        f"({len(looks.drawings)} drawings of its own), {len(new)} hits in new colors")
    return {k: v for k, v in {"weapon": changed, "battle_effect_asset": new}.items() if v}


def thrown(mod, slots, out_dir, log):
    """The effect a thrown weapon flies as (serial_misc_assets' list by weapon row): each of the mod's weapons as the
    game throws its drawing's."""
    weapons = S.extended(mod, "weapon_looks")
    if not weapons:
        return
    import port_veldt as misc
    art = Art(Sprites())
    path = os.path.join(out_dir, misc.GROUP, *misc.ASSET.split("/")) + ".json"
    if not os.path.exists(path):
        path = os.path.join(P.VANILLA, misc.GROUP, *misc.ASSET.split("/")) + ".json"
    doc = json.load(open(path, encoding="utf-8"))
    before = {e["weapon_id"]: e["battle_effect_asset_id"] for e in doc["thorw_weapon_effect_asset"]}
    after = dict(before)
    for s in slots:
        if s.table != "weapon":
            continue
        drawing = weapons.record(s.slot).right
        base = drawing if drawing in art.variants else art.borrowed(weapons.drawing(drawing))
        kinds = collections.Counter(before[j + 2] for j in art.users[base] if j + 2 in before)
        after.pop(s.pr_id, None)
        if kinds:
            after[s.pr_id] = kinds.most_common(1)[0][0]
    if after != before:
        doc["thorw_weapon_effect_asset"] = [{"weapon_id": w, "battle_effect_asset_id": e} for w, e in sorted(after.items())]
        misc.write(doc, out_dir)
        log(f"weapon looks: {len(after)} weapons fly as an effect when thrown (the game's {len(before)})")
