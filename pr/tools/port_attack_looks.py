"""What each of a mod's spells and attacks looks like in battle: the game's effect that is its animation, in its colors.

The SNES keeps 14 bytes an attack: three attack animations (ff6_battle_anim: the sprites' and both layers'), a palette
for each, the sound, the script that moves them, ... A mod's attack is most often the animations of one of the original
game's, in the same palettes or in others. The remaster has one effect (battle_effect_asset) for each of the original
game's attacks, painted anew in its own colors. So a mod's attack:

  - takes the effect of the original attack with its three animations (the one in its colors, when there are several);
  - in other palettes: a battle_effect_asset row of its own, whose layers take the palette's colors by how light they are
    (color_grade.ramp, PrKit/EffectLooks.cs);
  - with animations no original attack puts together: what the mod's profile says is nearest (`likes`), else it keeps the
    effect of the row it was ported on, and the log names it.

A profile opts in: S.extended(mod, "attack_looks", Attacks(rom, likes={...}, layers={...})); "attack_looks_file" names
the file its plugin gives EffectLooks. Without it nothing here runs.

  likes   {attack: one of the original game's attacks, or an effect's name}
  layers  {attack: {the effect's particle layer (EffectLooks' names): what it takes}}: 0, 1 or 2, the colors of that one
          of the attack's three animations; a list of colors; None, the game's own; or an EffectLooks layer as it is.
          Without an entry every layer takes the colors of all the animations whose palette changed. {} is "no change":
          for an attack whose palette the remaster's own colors already look like.
"""
import collections
import json
import os

import color_grade
import ff6snes as S
import idmap
import prdata as P
from ff6_battle_anim import REGION, BattleAnims

TABLE = {0: 0x107F8F, 1: 0x107FB2}      # by the cartridge header's region: Japan, US
SIZE, ATTACKS = 14, 256
UNUSED = (0xFFFF, 0x027E)               # no animation, and an empty one
EFFECT_ROWS = 9500                      # the first new battle_effect_asset row (port_weapon_looks' are 9400-9499)
NOTHING = ("0", "")

Record = collections.namedtuple("Record", "animations palettes sound script")


class Attacks:
    """A ROM's attacks, and what its mod says of the ones the original game has no twin of."""

    def __init__(self, rom, address=None, likes=None, layers=None):
        self.rom, self.anims = rom, BattleAnims(rom)
        self.at = TABLE.get(rom[REGION], TABLE[0]) if address is None else address
        self.likes, self.layers = likes or {}, layers or {}

    def record(self, attack):
        r = self.rom[self.at + SIZE * attack:self.at + SIZE * (attack + 1)]
        ids = [r[2 * k] | r[2 * k + 1] << 8 for k in range(3)]
        return Record(tuple(None if i in UNUSED else i & 0x7FFF for i in ids), tuple(r[6:9]), r[9], r[10])

    def drawn(self, attack):
        """The palettes that show: {which animation: palette}."""
        r = self.record(attack)
        return {k: r.palettes[k] for k in range(3) if r.animations[k] is not None}

    def colors(self, attack, which):
        """The colors one of the attack's animations is drawn in."""
        r = self.record(attack)
        palette = self.anims.palette(r.palettes[which])
        try:
            used = sorted({i for frame in self.anims.pixels(r.animations[which]) for i in frame.values()})
        except ValueError:                     # 2 bpp: three colors
            used = [1, 2, 3]
        return [palette[i] for i in used or range(1, 8)]


class Looks:
    """Every attack's effect: `effects` {attack: battle_effect_asset id}, and the new rows' looks (`looks`, `rows`)."""

    def __init__(self, mod, van, assets, table, now):
        """assets: {original attack: its battle_effect_asset id}; table: that table's rows; now: {the mod's attack: the id
        its ported row has}."""
        self.mod, self.van, self.assets, self.table, self.now = mod, van, assets, table, now
        self.names = {r["asset_name"]: i for i, r in sorted(table.items(), reverse=True)}
        self.effects, self.looks, self.rows, self.notes, self.keys = {}, {}, {}, [], {}
        self.by_animations = collections.defaultdict(list)
        for attack in sorted(assets):
            animations = van.record(attack).animations
            if any(a is not None for a in animations):
                self.by_animations[animations].append(attack)
        for attack in sorted(now):
            self.look(attack)

    def look(self, attack):
        record = self.mod.record(attack)
        like, twin = self.mod.likes.get(attack), None
        if like is None:
            twins = self.by_animations.get(record.animations)
            if not twins:
                own = attack in self.assets and self.van.record(attack) == record
                if not own and any(a is not None for a in record.animations):
                    self.notes.append(f"attack ${attack:02X} (animations {self.text(record)}) is none of the original game's: "
                                      f"it keeps {self.table[self.now[attack]]['asset_name'] if self.now[attack] in self.table else 'no effect'}")
                return
            shown = self.mod.drawn(attack)
            twin = min(twins, key=lambda v: (self.van.drawn(v) != shown, self.van.record(v).script != record.script,
                                             v != attack, self.assets[v] != self.now[attack], v))
        elif isinstance(like, int):
            twin = like
        effect = self.names[like] if isinstance(like, str) else self.assets[twin]
        layers = self.painted(attack, twin)
        self.effects[attack] = self.colored(effect, layers) if layers else effect

    @staticmethod
    def text(record):
        return " ".join("-" if a is None else f"${a:X}" for a in record.animations)

    def changed(self, attack, twin):
        """Which of the attack's animations the twin shows in other colors."""
        mine, theirs = self.mod.record(attack), self.van.record(twin)
        out = []
        for k, palette in self.mod.drawn(attack).items():
            j = k if theirs.animations[k] == mine.animations[k] else \
                next((j for j in range(3) if theirs.animations[j] == mine.animations[k]), None)
            if j is not None and self.mod.anims.palette(palette) != self.van.anims.palette(theirs.palettes[j]):
                out.append(k)
        return out

    def painted(self, attack, twin):
        """The look's layers, {} for the game's own."""
        given = self.mod.layers.get(attack)
        if given is None:
            changed = self.changed(attack, twin) if twin is not None else []
            colors = [c for k in changed for c in self.mod.colors(attack, k)]
            return {"*": {"ramp": color_grade.ramp(colors)}} if any(map(any, colors)) else {}
        out = {}
        for name, take in given.items():
            if take is None:
                out[name] = {}
            elif isinstance(take, dict):
                out[name] = take
            else:
                colors = self.mod.colors(attack, take) if isinstance(take, int) else \
                    [tuple(bytes.fromhex(c.lstrip("#"))) for c in take]
                out[name] = {"ramp": color_grade.ramp(colors)}
        return out

    def colored(self, effect, layers):
        """The row of an effect in a look: one for each look."""
        key = effect, json.dumps(layers, sort_keys=True)
        if key not in self.keys:
            row = self.keys[key] = EFFECT_ROWS + len(self.keys)
            if row in self.table:
                raise ValueError(f"battle effect {row} would overwrite one of the game's")
            self.looks[row] = {"layers": layers}
            self.rows[row] = dict(self.table[effect], id=str(row))
        return self.keys[key]


def original(abilities=None):
    """{the original game's attack: its battle_effect_asset id}: those the remaster gives an effect."""
    abilities = abilities or P.Table("ability").rows
    out = {}
    for attack in range(ATTACKS):
        if attack in idmap.SPELL_OVERRIDES:      # the mod moved it: its row there is the mod's attack's
            continue
        row = abilities.get(idmap.spell(attack))
        if row and row["battle_effect_asset_id"] not in NOTHING:
            out[attack] = int(row["battle_effect_asset_id"])
    return out


def port(mod, tables, out_dir, log):
    """The mod's attacks' effects and the file of their colors. -> {table: changed ids}."""
    attacks = S.extended(mod, "attack_looks")
    if not attacks:
        return {}
    ability = tables.setdefault("ability", P.Table("ability"))
    effects = tables.setdefault("battle_effect_asset", P.Table("battle_effect_asset"))
    rows = {a: idmap.spell(a) for a in range(ATTACKS)}
    now = {a: int(ability.rows[r]["battle_effect_asset_id"] or 0) for a, r in rows.items() if r in ability.rows}
    looks = Looks(attacks, Attacks(S.rom_bytes(P.VANILLA_ROM)), original(), P.Table("battle_effect_asset").rows, now)
    changed = set()
    for attack, effect in looks.effects.items():
        if now[attack] != effect:
            ability.rows[rows[attack]]["battle_effect_asset_id"] = str(effect)
            changed.add(rows[attack])
    effects.rows.update(looks.rows)
    for note in looks.notes:
        log(f"attack looks: {note}")
    name = S.extended(mod, "attack_looks_file")
    if name:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"_doc": "The mod's attacks that are one of the game's in other colors: battle_effect_asset id -> its "
                               "look (PrKit/EffectLooks.cs)",
                       "looks": {str(k): v for k, v in sorted(looks.looks.items())}}, fh, indent=1)
    log(f"attack looks: {len(now)} attacks; {len(changed)} take another effect, {len(looks.looks)} of them in colors of the mod's")
    return {k: v for k, v in {"ability": changed, "battle_effect_asset": set(looks.rows)}.items() if v}
