"""What each of a mod's FF IV weapons looks like in battle: its picture, its hit, the item thrown.

A weapon's record (4 bytes) has a palette, a picture, a hit and a routine (swing, claw, bow, thrown ...). A picture is one
16x16 cell; a second one follows it for a weapon that is drawn or spins. The remaster's sprites are the SNES's pictures, the
swung ones a quarter turn round, in palettes of its own. A mod's weapon is one of three things:

  - a picture, palette and routine the game has: its battle_equipment_asset;
  - a picture of the game's in other colors: the sprite's colors -> the mod's (weapon_drawings);
  - another picture: the asset of the vanilla weapon with the same routine and the likest shape, for its place in the hand
    and its motion, with only the pixels that differ.
  - the hit: the effect vanilla's weapons with that hit and routine have, in the color nearest the palette's; a color the
    remaster never drew is a row of its own, the effect in a ramp of the mod's palette (PrKit/EffectLooks.cs).
  - thrown (the Throw command): the remaster's spinning disc in the weapon's palette, as the SNES has it.
  - a weapon that is thrown when it attacks flies as its own pictures (EffectLook's "weapon").

    python tools/ff4_weapon_looks.py <mod.sfc> list
    python tools/ff4_weapon_looks.py <mod.sfc> sheet OUT.png        every weapon as it will be, beside the SNES's
"""
import collections
import json
import os
import re

import ff4_idmap
import snes_disasm as S
import weapon_drawings as D
from ff4_art import PictureError, rgb

# the loads of btlgfx/weapon.asm (LoadWeaponAnim, LoadWeaponGfx, LoadHitGfx, LoadWeaponPal)
SITES = {"record": (0x02D8D2, 0xBF), "pictures": (0x02D96F, 0xBF), "hits": (0x02D8E3, 0xBF), "palette": (0x02D8AA, 0xBF)}
TILES, TILES_BANK = 0x02D994, 0x02D982  # ADC #.loword(WeaponGfx), LDA #^WeaponGfx
TILE = 24                               # bytes of a 3 bpp tile
WEAPONS = 0x80                          # item numbers that can be a weapon's
SWING, ROD, CLAW, BOW, ARROW, STAR, AXE, RING, HARP, WHIP, HAMMER = range(1, 12)
THROWN = {AXE, RING}                    # its attack throws it, as an effect that shows its pictures
STILL = {SWING, ROD, CLAW, HAMMER}      # one picture in the hand
BIG_HITS = 8                            # hits below this have 16 tiles, the others 8
EFFECT_ROWS = 9400                      # the first new battle_effect_asset row (attack_looks' are 9500-)
FOLDER, FILE = "effects", "weapon_looks.json"

WORDS = {"white": (255, 255, 255), "yellow": (255, 224, 48), "blue": (72, 96, 255), "cyan": (96, 192, 255),
         "green": (32, 255, 32), "orange": (255, 144, 0), "red": (255, 40, 0), "purple": (200, 0, 255)}
SAME = 34.0                             # Lab a/b distance under which a hit's color is the remaster's own
GREY = 18.0                             # Lab chroma under which a color is a white or a grey
DISC = re.compile(r"throwweapon\d+$")
STAR_LAYERS = ("Card_Flying_main", "Card_Hit_main", "Default_00")
FLYING = "st_sk_Throwweapon_01"         # the thrown weapon in the effects of the weapons that are


Record = collections.namedtuple("Record", "palette picture hit routine")


class Weapons:
    """A US ROM's weapon looks, read where its battle code reads them."""

    def __init__(self, data):
        self.rom = S.Rom(data, "lorom")
        self.data, self.at = self.rom.data, {}
        for name, (site, op) in SITES.items():
            o = self.rom.offset(site)
            if self.data[o] != op:
                raise PictureError(f"weapon {name}: the instruction at {site:06X} is {self.data[o]:02X}, not a load")
            self.at[name] = int.from_bytes(self.data[o + 1:o + 4], "little")
        low, bank = self.rom.offset(TILES), self.rom.offset(TILES_BANK)
        if (self.data[low], self.data[bank]) != (0x69, 0xA9):
            raise PictureError("the weapon tiles: no ADC # / LDA # where the game has them")
        self.tiles = self.data[bank + 1] << 16 | int.from_bytes(self.data[low + 1:low + 3], "little")

    def bytes(self, addr, n):
        o = self.rom.offset(addr)
        return self.data[o:o + n]

    def record(self, weapon):
        return Record(*self.bytes(self.at["record"] + 4 * weapon, 4))

    def palette(self, n):
        raw = self.bytes(self.at["palette"] + 16 * n, 16)
        return [rgb(int.from_bytes(raw[2 * k:2 * k + 2], "little")) for k in range(8)]

    def tile(self, n):
        t = self.bytes(self.tiles + TILE * n, TILE)
        return [sum((t[at] >> b & 1) << k for k, at in enumerate((2 * y, 2 * y + 1, 16 + y))) for y in range(8) for b in range(7, -1, -1)]

    def drawing(self, picture):
        """The 16x16 cell: {(x, y down): palette index}."""
        first = self.bytes(self.at["pictures"] + picture, 1)[0]
        return {((q & 1) * 8 + (i & 7), (q >> 1) * 8 + (i >> 3)): v
                for q in range(4) for i, v in enumerate(self.tile(first + q)) if v}

    def hit_indexes(self, hit):
        """How much of a hit's picture each palette index is."""
        first = self.bytes(self.at["hits"] + hit, 1)[0]
        count = collections.Counter(v for t in range(16 if hit < BIG_HITS else 8) for v in self.tile(first + t))
        del count[0]
        return count

    def hit_color(self, record):
        """The color a hit reads as: its palette's middle ones, that most of every hit is drawn in."""
        colors = [c for c in self.palette(record.palette)[3:5] if max(c) >= 64] or [(255, 255, 255)]
        return tuple(round(sum(c[k] for c in colors) / len(colors)) for k in range(3))


# --- how a picture lies in the remaster's sprite --------------------------------------------------
def _identity(x, y):
    return x, 15 - y


def _turned(x, y):
    return 15 - y, 15 - x


def place(sprite, drawing):
    """A function (x, y down) -> the sprite's (x, y up) under which the drawing is the sprite's shape, or None."""
    if not drawing or not sprite:
        return None
    for turn in (_identity, _turned):
        a, b = D.box(sprite), D.box([turn(*p) for p in drawing])
        dx, dy = a[0] - b[0], a[1] - b[1]
        if {(turn(*p)[0] + dx, turn(*p)[1] + dy) for p in drawing} == set(sprite):
            return lambda at, turn=turn, dx=dx, dy=dy: (turn(*at)[0] + dx, turn(*at)[1] + dy)
    return None


def alike(a, b):
    """How much two shapes cover each other, the best of a few pixels' shift (1: the same)."""
    best = 0
    for dx in range(-2, 3):
        for dy in range(-2, 3):
            m = {(x + dx, y + dy) for x, y in a}
            best = max(best, len(m & set(b)) / len(m | set(b)))
    return best


def shift(a, b):
    """The (dx, dy) that makes drawing a the drawing b, color for color, or None."""
    p, q = D.box(a), D.box(b)
    dx, dy = q[0] - p[0], q[1] - p[1]
    return (dx, dy) if {(x + dx, y + dy): v for (x, y), v in a.items()} == dict(b) else None


class Art:
    """The remaster's pictures and hits by the vanilla weapon that has them. `rows`: {vanilla item: weapon.csv row}."""

    def __init__(self, van, rows, assets, effects, sprites):
        self.van, self.rows, self.assets, self.effects, self.sprites = van, rows, assets, effects, sprites
        self.weapons = {i: van.record(i) for i, r in rows.items() if int(r["battle_equipment_asset_id"] or 0) in assets}
        self._pictures, self._indexes = {}, {}

    def asset(self, weapon):
        return int(self.rows[weapon]["battle_equipment_asset_id"])

    def group(self, weapon):
        return self.assets[self.asset(weapon)]["asset_name"]

    def effect(self, weapon):
        return int(self.rows[weapon]["battle_effect_asset_id"] or 0)

    def pictures(self, weapon):
        """{the sprite: (how many pictures after the weapon's own it is, its place)} of the weapon's group."""
        key = self.group(weapon), self.weapons[weapon].picture
        if key not in self._pictures:
            out = {}
            for name, sprite in self.sprites.group(key[0]).items():
                for k in range(2):
                    to = place(sprite, self.van.drawing(key[1] + k)) if key[1] + k <= 0x19 else None
                    if to:
                        out[name] = k, to
                        break
            self._pictures[key] = out
        return self._pictures[key]

    def indexes(self, weapon):
        """{a color of the weapon's sprites: the palette index it was painted over}."""
        r, group = self.weapons[weapon], self.group(weapon)
        if (group, r.picture, r.palette) not in self._indexes:
            theirs, votes = self.van.palette(r.palette), collections.defaultdict(collections.Counter)
            art = self.sprites.group(group)
            for name, (k, to) in self.pictures(weapon).items():
                for at, index in self.van.drawing(r.picture + k).items():
                    votes[art[name][to(at)][:3]][index] += 1
            out = {c: v.most_common(1)[0][0] for c, v in votes.items()}
            known = dict(out)
            for color in {p[:3] for pixels in art.values() for p in pixels.values()} - set(out):   # one the remaster drew itself
                near = min(known or {t: i for i, t in enumerate(theirs) if i}, key=lambda c: sum((a - b) ** 2 for a, b in zip(c, color)))
                out[color] = known[near] if known else theirs.index(near)
            self._indexes[group, r.picture, r.palette] = out
        return self._indexes[group, r.picture, r.palette]


def stem(name):
    """(an effect's name without its color, the color's word)"""
    base = re.sub(r"^ef_ff\d_", "", name)
    word = next((w for w in WORDS if base.endswith(w)), None)
    return (base[:-len(word)], word) if word else (base, None)


class Looks:
    """The looks of a mod's weapons. slots: {its item: weapon row}; likes: {its item: the vanilla item it is drawn like}."""

    def __init__(self, mod, art, slots, likes=None):
        self.mod, self.art, self.van, self.likes = mod, art, art.van, likes or {}
        self.weapons, self.drawings, self.assets = {}, {}, {}
        self.effects, self.rows, self.hits, self.discs, self.keys = {}, {}, {}, {}, {}
        self.like, self.notes = {}, []
        self.families = collections.defaultdict(dict)
        for i, e in sorted(art.effects.items()):
            base, word = stem(e["asset_name"])
            if word:
                self.families[base].setdefault(word, i)
        for slot, row in sorted(slots.items(), key=lambda kv: kv[1]):
            r = mod.record(slot)
            if r.routine not in range(SWING, HAMMER + 1):
                continue
            self.sprite(slot, row, r)
            self.hit(slot, row, r)
            self.disc(row, r)

    def same_colors(self, r, weapon):
        return self.mod.palette(r.palette)[1:] == self.van.palette(self.art.weapons[weapon].palette)[1:]

    def twin(self, slot, r, row=None):
        """The vanilla weapon it is drawn like: the one of its own PR row among several with the same picture."""
        if slot in self.likes:
            return self.likes[slot]
        mine, colors = self.mod.drawing(r.picture), self.mod.palette(r.palette)

        def score(weapon):
            v = self.art.weapons[weapon]
            shape = 1.0 if shift(mine, self.van.drawing(v.picture)) else alike(mine, self.van.drawing(v.picture))
            return -round(shape, 3), not self.same_colors(r, weapon), D.distance(self.van.palette(v.palette), colors), self.art.rows[weapon]["id"] != str(row), weapon
        kin = [w for w, v in self.art.weapons.items() if v.routine == r.routine]
        return min(kin or self.art.weapons, key=score)

    # -- the picture
    def sprite(self, slot, row, r):
        like = self.like[row] = self.twin(slot, r, row)
        v, art, colors = self.art.weapons[like], self.art, self.mod.palette(r.palette)
        self.assets[row] = art.asset(like)
        look, table = {"asset": art.group(like)}, art.indexes(like)
        if not self.same_colors(r, like):
            changed = {D.text(c): D.text(colors[i]) for c, i in sorted(table.items()) if c != colors[i]}
            if changed:
                look["colors"] = changed
        entry = {}
        for name, (k, to) in sorted(art.pictures(like).items()):
            theirs = {to(at): i for at, i in self.van.drawing(v.picture + k).items()}
            mine = self.mod.drawing(r.picture + k)
            if r.picture == v.picture or shift(mine, self.van.drawing(v.picture + k)) != (0, 0):
                after = {to(at): i for at, i in mine.items()}
                diff = {at: after.get(at, 0) for at in set(theirs) | set(after) if after.get(at) != theirs.get(at)}
                if diff:
                    entry[name] = D.drawn(diff)
        if entry:
            name = f"{r.picture:02X}-{art.group(like)[7:11]}"
            self.drawings[name] = entry
            look["drawing"] = name
            own = {}                             # the game's own shade of a palette it has
            for c, i in table.items():
                own.setdefault(i, c)
            look["palette"] = [D.text(own.get(i, c) if self.same_colors(r, like) else c) for i, c in enumerate(colors)]
        if len(look) > 1:
            self.weapons[row] = look

    # -- the hit
    def hit(self, slot, row, r):
        art = self.art
        found = [w for w, v in art.weapons.items() if (v.hit, v.routine) == (r.hit, r.routine) and art.effect(w)] or \
                [w for w, v in art.weapons.items() if v.routine == r.routine and art.effect(w)]
        if not found:
            self.notes.append(f"weapon {slot}: no vanilla weapon attacks by routine {r.routine}")
            return
        exact = [w for w in found if self.same_colors(r, w)]
        like = self.like[row]
        if r.routine in THROWN:                  # the effect is the weapon in flight: the likest one's, with this one's pictures
            effect = art.effect(like)
            if row in self.weapons:
                effect = self.own(effect, {FLYING: {"weapon": row}}, None)
        elif exact:
            effect = art.effect(like if like in exact else exact[0])
        else:
            effect = self.colored(art.effect(found[0]), r)
        self.hits[row] = effect

    def colored(self, effect, r):
        """The effect of its kind in the palette's color: the game's own, else a row of its own."""
        base, word = stem(self.art.effects[effect]["asset_name"])
        family = self.families.get(base, {}) if word else {}
        color = self.mod.hit_color(r)
        if not family:
            return effect
        if D.chroma(color) < GREY and "white" in family:
            return family["white"]
        away = {w: D.hue_distance(WORDS[w], color) for w in family if w != "white"}
        best = min(away, key=lambda w: (away[w], w))
        return family[best] if away[best] < SAME else self.own(family[best], {"*": {"ramp": self.ramp(r)}}, color)

    def ramp(self, r):
        import color_grade
        used = self.mod.hit_indexes(r.hit)
        return color_grade.ramp([c for i, c in enumerate(self.mod.palette(r.palette)) if i > 1 and used[i]])

    def own(self, effect, layers, _):
        key = effect, json.dumps(layers, sort_keys=True)
        if key not in self.keys:
            row = self.keys[key] = EFFECT_ROWS + len(self.keys)
            if row in self.art.effects:
                raise ValueError(f"battle effect {row} would overwrite one of the game's")
            self.effects[row] = {"layers": layers}
            self.rows[row] = dict(self.art.effects[effect], id=str(row))
        return self.keys[key]

    # -- the Throw command
    def disc(self, row, r):
        """The effect it is thrown as: `throws` {vanilla item: effect} says which palette each disc has."""
        colors = self.mod.palette(r.palette)
        kin = {w: e for w, e in self.throws().items() if (self.art.weapons[w].routine == STAR) == (r.routine == STAR)}
        if not kin:
            return
        near = min(kin, key=lambda w: (D.distance(self.van.palette(self.art.weapons[w].palette), colors), w))
        if self.same_colors(r, near):
            self.discs[row] = kin[near]
            return
        import color_grade
        layers = {name: {"ramp": color_grade.ramp(colors[2:])} for name in (STAR_LAYERS if r.routine == STAR else STAR_LAYERS[:1])}
        self.discs[row] = self.own(kin[near], layers, None)

    def throws(self):
        return getattr(self.art, "throws", {})


# --- port_ff4's stages ----------------------------------------------------------------------------
THROWS = "throw_weapon_effect_asset"     # serial_misc_assets' list: what each weapon is thrown as


def items(idm):
    """{SNES item: weapon row}"""
    return {i: m[1] for i in range(1, WEAPONS) for m in [idm.item(i)] if m and m[0] == "weapon"}


def port(port, likes=None, game=None):
    """The stage: the weapon rows' pictures and hits. Returns the Looks for write()."""
    base = port.gd.table("weapon").rows
    of = {i: base[r] for i, r in items(ff4_idmap.load()).items() if r in base}
    art = Art(Weapons(port.van.img.data), of, port.gd.table("battle_equipment_asset").rows,
              port.gd.table("battle_effect_asset").rows, D.Sprites(game, "ff4"))
    by_row = {int(r["id"]): i for i, r in of.items()}
    art.throws = {by_row[t["weapon_id"]]: t["battle_effect_asset_id"] for t in port.misc()[THROWS] if t["weapon_id"] in by_row}
    weapon, effects = port.mm.table("weapon"), port.mm.table("battle_effect_asset")
    slots = {i: r for i, r in items(port.idm).items() if r in weapon.rows}
    looks = Looks(Weapons(port.mod.img.data), art, slots, likes)
    for row, r in looks.rows.items():
        effects.add({k: v for k, v in r.items() if k != "id"}, copy_of=next(iter(art.effects)), id=row)
    changed = 0
    for column, values in (("battle_equipment_asset_id", looks.assets), ("battle_effect_asset_id", looks.hits)):
        for row, value in values.items():
            changed += int(weapon.rows[row][column] or 0) != value
            weapon.set(row, column, value)
    port.misc()[THROWS] = [{"weapon_id": w, "battle_effect_asset_id": e} for w, e in sorted(looks.discs.items())]
    for note in looks.notes:
        port.skip(f"weapon looks: {note}")
    port.report["weapon_looks"] = {"weapons": len(slots), "changed": changed, "own pictures": len(looks.weapons),
                                   "drawings": len(looks.drawings), "own effects": len(looks.rows)}
    port.log(f"weapon looks: {len(slots)} weapons; {len(looks.weapons)} in the mod's colors or pixels "
             f"({len(looks.drawings)} drawings of its own), {len(looks.rows)} effects in new colors")
    return looks


def write(port, looks):
    if looks:
        D.write(os.path.join(port.out, FOLDER, FILE), looks.weapons, looks.drawings, looks.effects)


def sheet(port, looks, path):
    """Every weapon of the mod: its picture in the ROM and the sprites the plugin will show, PIL only here."""
    from PIL import Image, ImageDraw
    slots = {i: r for i, r in items(port.idm).items() if r in looks.assets}
    names, cols, cell = port.mod.items(), 11, (118, 74)
    im = Image.new("RGB", (cols * cell[0], (len(slots) + cols - 1) // cols * cell[1]), (70, 90, 110))
    draw = ImageDraw.Draw(im)

    def put(pixels, x, y):
        for (px, py), c in pixels.items():
            im.paste(c[:3], (x + 2 * px, y + 2 * py, x + 2 * px + 2, y + 2 * py + 2))
    for n, (i, row) in enumerate(sorted(slots.items())):
        x, y = n % cols * cell[0] + 2, n // cols * cell[1] + 2
        r = looks.mod.record(i)
        colors = looks.mod.palette(r.palette)
        put({at: colors[v] for at, v in looks.mod.drawing(r.picture).items()}, x, y + 24)
        group = looks.art.assets[looks.assets[row]]["asset_name"]
        look = looks.weapons.get(row, {})
        for k, (name, pixels) in enumerate(sorted(looks.art.sprites.group(group).items())[:2]):
            put({(px, 15 - py): c for (px, py), c in D.shown(pixels, name, look, looks.drawings).items()}, x + 38 + 36 * k, y + 24)
        draw.text((x, y), f"{i} {names[i].name[:13]}")
        effect = {**looks.art.effects, **looks.rows}.get(looks.hits.get(row, 0))
        draw.text((x, y + 11), re.sub(r"^ef_ff\d_", "", effect["asset_name"]) + ("*" if int(effect["id"]) >= EFFECT_ROWS else "") if effect else "-")
    im.save(path)


def main():
    import argparse
    import contextlib
    import importlib
    import sys

    import port_ff4
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("command", choices=("list", "sheet"))
    ap.add_argument("out", nargs="?")
    ap.add_argument("--profile", help="the mod's profile module (its folder on PYTHONPATH)")
    a = ap.parse_args()
    profile = importlib.import_module(a.profile).PROFILE if a.profile else {}
    with contextlib.redirect_stdout(sys.stderr):
        p = port_ff4.Port(open(a.rom, "rb").read(), "weapon-looks", **profile)
        p.run(write=False, only=("add_items", "port_items", "port_weapon_looks"))
    looks = p.weapon_looks
    if a.command == "sheet":
        sheet(p, looks, a.out)
        return
    names, rows = p.mod.items(), {**looks.art.effects, **looks.rows}
    for i, row in sorted(items(p.idm).items()):
        if row in looks.assets:
            look, r = looks.weapons.get(row, {}), looks.mod.record(i)
            of = lambda table: f"{table.get(row)} {rows[table[row]]['asset_name']}" if table.get(row) else "-"  # noqa: E731
            print(i, row, names[i].name, "pal %02x pic %02x hit %02x by %02x" % r, "| like", looks.like[row], looks.art.assets[looks.assets[row]]["asset_name"],
                  ("colors " if look.get("colors") else "") + look.get("drawing", ""), "|", of(looks.hits), "|", of(looks.discs))


if __name__ == "__main__":
    main()
