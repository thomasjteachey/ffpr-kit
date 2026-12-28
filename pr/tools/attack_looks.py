"""Which of the game's effects a mod's attack looks like, in which colors: the part every game's reader shares
(port_attack_looks: FF VI, ff4_attack_looks: FF IV).

The remaster has one effect (a battle_effect_asset row) for each of the original game's attacks, painted anew in its own
colors. So a mod's attack:

  - takes the effect of the original attack with its animations (the one in its colors, when there are several);
  - in other colors, or with another sound: a battle_effect_asset row of its own, whose layers take the palette's colors
    by how light they are (color_grade.ramp, PrKit/EffectLooks.cs);
  - with animations no original attack puts together: what the mod's profile says is nearest (`likes`), else it keeps the
    effect of the row it was ported on, and the log names it.

A reader of a ROM's attacks (`mod`, `van`) has
    record(attack)          .animations (a tuple, None where nothing is drawn), .palettes, .script, .sound
    drawn(attack)           {which animation: palette}, the palettes that show
    palette(n)              a palette's colors
    colors(attack, which)   the colors one of its animations is drawn in
    text(record)            its animations for the log
and the mod's has
    likes   {attack: one of the original game's attacks, or an effect's name}
    layers  {attack: {the effect's layer (EffectLooks' names): what it takes}}: 0, 1 or 2, the colors of that one of the
            attack's animations; a list of colors; None, the game's own; or an EffectLooks layer as it is. Without an entry
            every layer takes the colors of all the animations whose palette changed. {} is "no change": for an attack
            whose palette the remaster's own colors already look like.
"""
import collections
import json
import os

import color_grade

EFFECT_ROWS = 9500                      # the first new battle_effect_asset row (port_weapon_looks' are 9400-9499)


class Looks:
    """Every attack's effect: `effects` {attack: battle_effect_asset id}, and the new rows' looks (`looks`, `rows`)."""

    def __init__(self, mod, van, assets, table, now, sounds=None):
        """assets: {original attack: its battle_effect_asset id}; table: that table's rows; now: {the mod's attack: the id
        its ported row has}; sounds: {the original game's sound: the remaster's se_asset ids of its attacks, best first},
        for a mod's attack whose sound isn't its twin's (none: every effect keeps its own sound)."""
        self.mod, self.van, self.assets, self.table, self.now = mod, van, assets, table, now
        self.sounds = sounds or {}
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
                    self.notes.append(f"attack ${attack:02X} (animations {self.mod.text(record)}) is none of the original game's: "
                                      f"it keeps {self.table[self.now[attack]]['asset_name'] if self.now[attack] in self.table else 'no effect'}")
                return
            shown = self.mod.drawn(attack)
            twin = min(twins, key=lambda v: (self.van.drawn(v) != shown, self.van.record(v).script != record.script,
                                             v != attack, self.assets[v] != self.now[attack], v))
        elif isinstance(like, int):
            twin = like
        effect = self.names[like] if isinstance(like, str) else self.assets[twin]
        layers = self.painted(attack, twin)
        sound = self.sound(record, twin, effect)
        self.effects[attack] = self.own(effect, layers, sound) if layers or sound else effect

    def sound(self, record, twin, effect):
        """The remaster's sound for the attack's, None for the effect's own."""
        known = self.sounds.get(record.sound)
        if not known or twin is not None and self.van.record(twin).sound == record.sound:
            return None
        return None if self.table[effect]["se_asset_id"] in known else known[0]

    def changed(self, attack, twin):
        """Which of the attack's animations the twin shows in other colors."""
        mine, theirs = self.mod.record(attack), self.van.record(twin)
        out = []
        for k, palette in self.mod.drawn(attack).items():
            j = k if theirs.animations[k] == mine.animations[k] else \
                next((j for j in range(len(theirs.animations)) if theirs.animations[j] == mine.animations[k]), None)
            if j is not None and self.mod.palette(palette) != self.van.palette(theirs.palettes[j]):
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

    def own(self, effect, layers, sound):
        """The row of an effect in a look and with a sound: one for each."""
        key = effect, json.dumps(layers, sort_keys=True), sound
        if key not in self.keys:
            row = self.keys[key] = EFFECT_ROWS + len(self.keys)
            if row in self.table:
                raise ValueError(f"battle effect {row} would overwrite one of the game's")
            if layers:
                self.looks[row] = {"layers": layers}
            self.rows[row] = dict(self.table[effect], id=str(row))
            if sound:
                self.rows[row].update(se_asset_id=str(sound), se_asset_id_1="0")
        return self.keys[key]


def write(looks, path):
    """The file of the looks: {battle_effect_asset id: its look}, as EffectLooks.Read takes it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"_doc": "The mod's attacks that are one of the game's in other colors: battle_effect_asset id -> its "
                           "look (PrKit/EffectLooks.cs)",
                   "looks": {str(k): v for k, v in sorted(looks.looks.items())}}, fh, indent=1)
