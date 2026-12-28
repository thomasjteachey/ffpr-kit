"""What the hit of a mod's monsters' special attacks looks like: the game's effect that is its animation, in its colors.

The SNES keeps a number a monster (CF/37C0), and for each number the same 8 bytes a weapon has (EC/E6E8; the hit's
animation, palette and sound are what shows). The remaster has one effect (battle_effect_asset) for nearly every number of
the original game's, on the ability of the special attack. So a mod's monster:

  - keeps its ability's effect when its hit is the one the original game gives it;
  - takes the effect of the original number with its animation and palette, else the likest one with its animation, in the
    palette's colors (a battle_effect_asset row of its own, its colors by how light they are: color_grade.ramp and
    PrKit/EffectLooks.cs);
  - with an animation the original specials don't use: what the mod's profile says (`likes`), else it keeps the effect of
    the ability its special was built on, and the log names it.

A profile opts in: `special_looks = {}` for tables where the original game has them (use(); its keys are Specials'
arguments), or S.extended(mod, "special_looks", Specials(rom, monsters=, records=, likes=)) with an image of its own;
"special_looks_file" names the file its plugin gives EffectLooks. Without it nothing here runs. port_specials and port_monster_ext put the effects on
the abilities they write, and give monsters whose hits look different abilities of their own.
"""
import collections
import functools
import json
import os

import color_grade
import ff6snes as S
import prdata as P
from port_weapon_looks import Record, Weapons
from weapon_drawings import hue_distance

MONSTERS, RECORDS = 0x0F37C0, 0x2CE6E8
EFFECT_ROWS = 9600       # the first new battle_effect_asset row (weapons' 9400-9499, attacks' 9500-9599)
NONE = 0                 # the row of no effect at all
HIGH = 0x60              # a hit's animation from here on is one of the attack animations past 200


class Specials(Weapons):
    """A ROM's special attack hits. `monsters`: where the number of each monster is; `records`: 8 bytes a number.
    likes: {an animation the original specials don't use: the effect's name, or None for no effect}.
    extra: {a monster the profile adds past the table: its 8 bytes}."""

    def __init__(self, rom, monsters=MONSTERS, records=RECORDS, likes=None, count=384, extra=None):
        super().__init__(rom, records)
        self.monsters, self.likes, self.count, self.extra = monsters, likes or {}, count, extra or {}

    def number(self, monster):
        return self.rom[self.monsters + monster]

    def look(self, monster):
        return Record(*self.extra[monster]) if monster in self.extra else self.record(self.number(monster))

    def colors(self, record):
        """The colors the hit is drawn in."""
        palette = self.palette(record.hit_palette)
        try:
            frames = self.anims.pixels(record.hit + (0x200 if record.hit >= HIGH else 0))
            used = sorted({i for frame in frames for i in frame.values()})
        except ValueError:                     # 2 bpp: three colors
            used = [1, 2, 3]
        return [palette[i] for i in used or range(1, 8)]


def original(van, specials):
    """{an original number: the effect most of its monsters' abilities have}. specials: {monster: ability}."""
    abilities = P.Table("ability").rows
    votes = collections.defaultdict(collections.Counter)
    for monster, ability in specials.items():
        effect = abilities.get(ability, {}).get("battle_effect_asset_id")
        if monster < van.count and effect not in (None, "", "0"):
            votes[van.number(monster)][int(effect)] += 1
    return {n: max(sorted(c), key=c.get) for n, c in votes.items()}


class Looks:
    """`effects` {monster: battle_effect_asset id, None: its ability's own}, and the new rows (`rows`) and looks (`looks`)."""

    def __init__(self, mod, van, assets, table, own=()):
        """assets: original()'s; table: battle_effect_asset's rows; own: the monsters whose special the remaster has."""
        self.mod, self.van, self.assets, self.table = mod, van, assets, table
        self.names = {r["asset_name"]: i for i, r in sorted(table.items(), reverse=True)}
        self.effects, self.looks, self.rows, self.keys = {}, {}, {}, {}
        self.unknown = collections.defaultdict(list)
        for monster in [*range(mod.count), *sorted(mod.extra)]:
            self.effects[monster] = self.effect(monster, monster in own)

    def effect(self, monster, own):
        look, colors = self.mod.look(monster), None
        if own and look == self.van.look(monster) and self.same_palette(look, look):
            return None
        if look.hit in self.mod.likes:
            name = self.mod.likes[look.hit]
            return self.names[name] if name else NONE
        numbers = [n for n in sorted(self.assets) if self.van.record(n).hit == look.hit]
        if not numbers:
            self.unknown[look.hit].append(monster)
            return None
        color = self.mod.main_color(look.hit_palette)

        def far(n):
            record = self.van.record(n)
            return (not self.same_palette(look, record), record.last != look.last or record.flags != look.flags,
                    hue_distance(self.van.main_color(record.hit_palette), color), n)
        number = min(numbers, key=far)
        if self.same_palette(look, self.van.record(number)):
            return self.assets[number]
        colors = self.mod.colors(look)
        return self.colored(self.assets[number], color_grade.ramp(colors)) if any(map(any, colors)) else self.assets[number]

    def same_palette(self, mine, theirs):
        return self.mod.palette(mine.hit_palette) == self.van.palette(theirs.hit_palette)

    def colored(self, effect, ramp):
        """The row of an effect in a palette's colors: one for each look."""
        key = effect, tuple(ramp)
        if key not in self.keys:
            row = self.keys[key] = EFFECT_ROWS + len(self.keys)
            if row in self.table:
                raise ValueError(f"battle effect {row} would overwrite one of the game's")
            self.looks[row] = {"layers": {"*": {"ramp": ramp}}}
            self.rows[row] = dict(self.table[effect], id=str(row))
        return self.keys[key]


@functools.lru_cache(None)
def _looks(mod):
    import port_specials
    van, specials = Specials(S.rom_bytes(P.VANILLA_ROM)), port_specials.pr_specials()
    return Looks(mod, van, original(van, specials), P.Table("battle_effect_asset").rows, set(specials))


def use(profile, mod):
    """Register the looks a profile's `special_looks` asks for (Specials' arguments, None: none) on the mod's image, which
    every reader of its ROM then gets (ff6snes.MEMORY)."""
    how = getattr(profile, "special_looks", None)
    if how is None:
        return
    data = S.MEMORY.setdefault(os.path.abspath(profile.rom), mod.data)
    if data is not mod.data:
        raise ValueError(f"{profile.rom}: another image than the one read")
    S.extend(data, special_looks=Specials(data, **how))


def of(mod):
    """The Looks of a mod's ROM, None for a profile that registers none."""
    specials = S.extended(mod, "special_looks")
    return _looks(specials) if specials else None


def effect_of(mod, monster):
    """The battle_effect_asset row of a monster's special attack; None: its ability's own."""
    looks = of(mod)
    return looks.effects.get(monster) if looks else None


def port(mod, tables, out_dir, log):
    """The new effect rows and the file of their colors. -> {table: changed ids}."""
    looks = of(mod)
    if not looks:
        return {}
    tables.setdefault("battle_effect_asset", P.Table("battle_effect_asset")).rows.update(looks.rows)
    for hit, monsters in sorted(looks.unknown.items()):
        log(f"special looks: hit animation ${hit:02X} is none of the original specials': monsters {monsters} keep their ability's effect")
    name = S.extended(mod, "special_looks_file")
    if name:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"_doc": "The hits of the mod's monsters' special attacks that are one of the game's in other colors: "
                               "battle_effect_asset id -> its look (PrKit/EffectLooks.cs)",
                       "looks": {str(k): v for k, v in sorted(looks.looks.items())}}, fh, indent=1)
    given = {m: e for m, e in looks.effects.items() if e is not None}
    log(f"special looks: {len(given)} of {len(looks.effects)} monsters' specials hit with another effect than their ability's, "
        f"{len(looks.rows)} effects in colors of the mod's")
    return {"battle_effect_asset": set(looks.rows)} if looks.rows else {}
