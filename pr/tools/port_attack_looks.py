"""What each of a mod's spells and attacks looks like in battle: the game's effect that is its animation, in its colors.

The SNES keeps 14 bytes an attack: three attack animations (ff6_battle_anim: the sprites' and both layers'), a palette
for each, the sound, the script that moves them, ... This reads them; attack_looks.Looks finds the remaster's effect for
each and says what `likes` and `layers` are.

A profile opts in: S.extended(mod, "attack_looks", Attacks(rom, likes={...}, layers={...})); "attack_looks_file" names
the file its plugin gives EffectLooks. Without it nothing here runs.
"""
import collections
import os

import attack_looks
import ff6snes as S
import idmap
import prdata as P
from attack_looks import EFFECT_ROWS, Looks  # noqa: F401
from ff6_battle_anim import REGION, BattleAnims

TABLE = {0: 0x107F8F, 1: 0x107FB2}      # by the cartridge header's region: Japan, US
SIZE, ATTACKS = 14, 256
UNUSED = (0xFFFF, 0x027E)               # no animation, and an empty one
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

    def palette(self, n):
        return self.anims.palette(n)

    @staticmethod
    def text(record):
        return " ".join("-" if a is None else f"${a:X}" for a in record.animations)

    def colors(self, attack, which):
        """The colors one of the attack's animations is drawn in."""
        r = self.record(attack)
        palette = self.anims.palette(r.palettes[which])
        try:
            used = sorted({i for frame in self.anims.pixels(r.animations[which]) for i in frame.values()})
        except ValueError:                     # 2 bpp: three colors
            used = [1, 2, 3]
        return [palette[i] for i in used or range(1, 8)]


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
        attack_looks.write(looks, os.path.join(out_dir, name))
    log(f"attack looks: {len(now)} attacks; {len(changed)} take another effect, {len(looks.looks)} of them in colors of the mod's")
    return {k: v for k, v in {"ability": changed, "battle_effect_asset": set(looks.rows)}.items() if v}
