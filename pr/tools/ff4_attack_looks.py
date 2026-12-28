"""FF IV: what each of a mod's spells and enemy attacks looks like in battle (attack_looks for FF IV's ROM).

    python tools/ff4_attack_looks.py MOD.sfc list             # every attack without a twin in vanilla, with its colors
    python tools/ff4_attack_looks.py MOD.sfc creatures OUT.png  # the summoned creatures, the mod's under vanilla's (dev PC)
    import ff4_attack_looks as A
    A.port(port), A.write(port, looks)                        # port_ff4's stages: the tables, then <port>/effects

An attack (slot 1-192) is 4 bytes: palette, graphics, frame script, and the routine that moves it; its sound is a table of
its own. The last three together are "the animation" here, so an attack of the mod takes the PR effect of the vanilla one
with the same three, in the colors of its palette and with the PR's sound for its sound. The others need a word from the
mod: Port(..., attack_looks={"likes": {slot: effect or vanilla slot}, "layers": {slot: {layer: colors}}}), as
attack_looks says. Vanilla's summon spells (49-63) call an attack of their own; their own records are never shown and mean
nothing. "calls": the slots that do so in the mod, when they are others.

A summoned creature is drawn by the ROM's own code (snes_cpu runs its loader and its sprite routine), so new creatures,
moved tables and bigger pictures come out as the game shows them. In a layer, {"creature": [the game's sprites, in order]}
is the mod's frames in their place, and {"creature": "particle"} one frame as a particle's picture (EffectLooks: frames,
image).
"""
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import attack_looks  # noqa: E402
import ff4_helpers  # noqa: E402
import snes_cpu  # noqa: E402
import snes_disasm as D  # noqa: E402
from ff4_art import rgb  # noqa: E402

# the loads of vanilla's battle graphics code (btlgfx/magic.asm: DoItemMagicAnim, PlayMagicSfx; ppu.asm: LoadAnimPal)
SITES = {"attack": 0x02EB04, "palette": 0x029194, "sound": 0x02F5EE}
ATTACKS = 192
CALLS = range(49, 64)                   # the summon spells: what is seen is the attack they call
SHOW, LOAD, PLAIN = 0x02EAC6, 0x02EA7F, 0x02EAFB     # DoItemMagicAnim, LoadSummonGfx, and where an ordinary attack goes on
TILES_TO_VRAM, PLACE, PLACED, DRAW = 0x028409, 0x03FD53, 0x03FDBE, 0x01FDF9   # TfrSummonGfx, InitSummonSprite, DrawSummon
FOLDER, FILE = "effects", "attack_looks.json"

Record = collections.namedtuple("Record", "animations palettes script sound")
Creature = collections.namedtuple("Creature", "w h frames")      # frames: RGBA bytes, one a pose


class LookError(ValueError):
    pass


class Attacks:
    """A ROM's attacks, read where its battle code reads them, and what its mod says of those vanilla has no twin of."""

    def __init__(self, data, likes=None, layers=None, calls=CALLS):
        self.calls = calls
        self.rom = D.Rom(data, "lorom")
        self.data = self.rom.data
        self.at = {}
        for name, site in SITES.items():
            o = self.rom.offset(site)
            if self.data[o] != 0xBF:
                raise LookError(f"{name}: the instruction at {site:06X} is {self.data[o]:02X}, not a load")
            self.at[name] = int.from_bytes(self.data[o + 1:o + 4], "little")
        self.likes, self.layers = likes or {}, layers or {}

    def bytes(self, table, index, size):
        o = self.rom.offset(self.at[table] + index * size)
        return self.data[o:o + size]

    def record(self, attack):
        palette, *animation = self.bytes("attack", attack - 1, 4)
        shown = animation[2] != 0xFF and animation[1] != 0xFF
        return Record((int.from_bytes(bytes(animation), "big") if shown else None,), (palette,), animation[1],
                      self.bytes("sound", attack - 1, 1)[0])

    def seen(self):
        """The slots whose own record is shown."""
        return [a for a in range(1, ATTACKS + 1) if a not in self.calls]

    def drawn(self, attack):
        r = self.record(attack)
        return {0: r.palettes[0]} if r.animations[0] is not None else {}

    def palette(self, n):
        raw = self.bytes("palette", n, 16)
        return [rgb(int.from_bytes(raw[2 * k:2 * k + 2], "little")) for k in range(8)]

    def colors(self, attack, which=0):
        return self.palette(self.record(attack).palettes[which])[1:]

    @staticmethod
    def text(record):
        a = record.animations[0]
        return "none" if a is None else f"graphics {a >> 16}, script {a >> 8 & 0xFF}, routine {a & 0xFF}"

    # --- creatures --------------------------------------------------------------------------------
    def creature(self, attack):
        """The Creature an attack summons, None for one that summons nothing."""
        c = snes_cpu.Cpu(self.rom)
        c.db = 0x7E
        try:
            c.a = attack
            if c.run(SHOW, stop={LOAD, PLAIN}) != LOAD:
                return None
            c.a = attack
            c.run(LOAD, stop={TILES_TO_VRAM}, near=True)
        except snes_cpu.Stuck as e:
            raise LookError(f"attack {attack}'s creature: {e}") from None
        # what goes to video memory: for each 8x8 tile its place there (bit 7: an empty one), FF ends
        o, tiles, n = self.rom.offset((c.a & 0xFF) << 16 | c.x), {}, 0
        while self.data[o] != 0xFF:
            at = self.data[o]
            o += 1
            if not at & 0x80:
                t = c.ram[0xDBE6 + 32 * n:0xDBE6 + 32 * n + 32]
                tiles[at] = [sum((t[p + 2 * y] >> b & 1) << k for k, p in enumerate((0, 1, 16, 17)))
                             for y in range(8) for b in range(7, -1, -1)]
                n += 1
        colors = [bytes(rgb(c.ram_word(0xED50 + 12 * 32 + 2 * k))) + b"\xff" for k in range(16)]
        c.a = attack
        c.run(PLACE, stop={PLACED}, near=False)
        x0, y0, w, h = c.ram[0xF321:0xF325]
        c.ram[0xF320], c.ram[0xF330] = 1, 0x38
        c.ram[0x26D2] = attack
        frames = []
        for pose in range(4):
            c.ram[0x0300:0x0500] = b"\xF0" * 0x200
            c.ram[0xF326] = (8 * pose - c.ram[0xF327]) & 0xFF         # the routine shows pose [F326]/8
            c.run(DRAW, near=True)
            px = bytearray(w * h * 16 * 16 * 4)
            for k in range(39, -1, -1):
                x, y, tile, flags = c.ram[0x0460 + 4 * k:0x0464 + 4 * k]
                if y == 0xF0:
                    continue
                for j in range(256):
                    sx, sy = j & 15, j >> 4
                    if flags & 0x40:
                        sx = 15 - sx
                    if flags & 0x80:
                        sy = 15 - sy
                    t = tiles.get(tile + (sx >> 3) + 16 * (sy >> 3))
                    v = t[(sy & 7) * 8 + (sx & 7)] if t else 0
                    px_x, px_y = x - x0 + (j & 15), y - y0 + (j >> 4)
                    if v and 0 <= px_x < 16 * w and 0 <= px_y < 16 * h:
                        a = 4 * (px_y * 16 * w + px_x)
                        px[a:a + 4] = colors[v]
            if bytes(px) not in frames:
                frames.append(bytes(px))
        return Creature(16 * w, 16 * h, frames)


def squared(creature, frame=0):
    """(side, RGBA) of a frame in the middle of a square: a particle's picture is square."""
    side = max(creature.w, creature.h)
    dx, dy, out = (side - creature.w) // 2, (side - creature.h) // 2, bytearray(side * side * 4)
    for y in range(creature.h):
        row = creature.frames[frame][4 * creature.w * y:4 * creature.w * (y + 1)]
        at = 4 * ((y + dy) * side + dx)
        out[at:at + len(row)] = row
    return side, bytes(out)


def with_creatures(mod, van):
    """The mod's layers with each {"creature": ...} as EffectLooks takes it. -> (layers, {png name: (w, h, RGBA)}, notes)"""
    layers, pictures, notes = {}, {}, []
    for attack in mod.seen():
        given = mod.layers.get(attack)
        asks = [t["creature"] for t in (given or {}).values() if isinstance(t, dict) and "creature" in t]
        own = mod.creature(attack)
        if own is None:
            if asks:
                raise LookError(f"attack {attack} summons nothing, but its layers show a creature")
            if given is not None:
                layers[attack] = given
            continue
        if not asks:
            twins = [v for v in van.seen() if van.record(v).animations == mod.record(attack).animations]
            like = mod.likes.get(attack, twins[0] if twins else None)
            if isinstance(like, int) and van.creature(like) != own:
                notes.append(f"attack {attack} summons a creature of the mod's: its layers need a \"creature\"")
            if given is not None:
                layers[attack] = given
            continue
        out = {}
        for name, take in given.items():
            if not isinstance(take, dict) or "creature" not in take:
                out[name] = take
            elif take["creature"] == "particle":
                side, px = squared(own)
                png = f"creature_{attack}.png"
                pictures[png] = side, side, px
                out[name] = {"image": png, "pixels": side}
            else:
                pngs = [f"creature_{attack}_{k}.png" for k in range(len(own.frames))]
                pictures.update({p: (own.w, own.h, f) for p, f in zip(pngs, own.frames)})
                frames = {s.upper(): pngs[min(k, len(pngs) - 1)] for k, s in enumerate(take["creature"])}
                out[name] = {"frames": {**frames, "*": pngs[0]}}
        layers[attack] = out
    return layers, pictures, notes


def original(port):
    """{vanilla attack: its battle_effect_asset id}: those the PR gives an effect."""
    ability, out = port.gd.table("ability"), {}
    ties = getattr(port, "pristine", port.idm)               # (a whole port's own id map names the mod's attacks)
    for attack in range(1, ATTACKS + 1):
        row = ability.rows.get(ties.spell(attack))
        if attack not in CALLS and row and int(row["battle_effect_asset_id"] or 0):
            out[attack] = int(row["battle_effect_asset_id"])
    return out


def sounds(van, assets, table):
    """{SNES sound: the PR's se_asset ids of the attacks that play it, most used first}: 0 is silence, not a sound."""
    out = collections.defaultdict(collections.Counter)
    for attack, effect in sorted(assets.items()):
        se = table[effect]["se_asset_id"]
        if van.record(attack).sound and int(se or 0):
            out[van.record(attack).sound][se] += 1
    return {k: [se for se, _ in c.most_common()] for k, c in out.items()}


def port(port, **options):
    """port_ff4's stage: every attack's effect. Returns what write() puts in the port's folder."""
    mod, van = Attacks(port.mod.img.data, **options), Attacks(port.van.img.data)
    mod.layers, pictures, notes = with_creatures(mod, van)
    ability, effects = port.mm.table("ability"), port.mm.table("battle_effect_asset")
    rows = {a: r for a in mod.seen() if (r := port.spell_row(a)) in ability.rows}
    table = port.gd.table("battle_effect_asset").rows
    assets = original(port)
    now = {a: int(ability.rows[r]["battle_effect_asset_id"] or 0) for a, r in rows.items()}
    looks = attack_looks.Looks(mod, van, assets, table, now, sounds(van, assets, table))
    looks.looks.update(ff4_helpers.looks(port, (port.battle or {}).get("helpers")))
    for row, r in looks.rows.items():
        effects.add({k: v for k, v in r.items() if k != "id"}, copy_of=next(iter(table)), id=row)
    for attack, effect in looks.effects.items():
        ability.set(rows[attack], "battle_effect_asset_id", effect)
    for note in notes + looks.notes:
        port.skip(f"attack looks: {note}")
    changed = sum(now[a] != e for a, e in looks.effects.items())
    port.report["attack_looks"] = {"attacks": len(now), "another effect": changed, "own rows": len(looks.rows),
                                   "own colors": len(looks.looks), "creatures": len(pictures)}
    port.log(f"attack looks: {len(now)} attacks; {changed} take another effect, {len(looks.rows)} of them a row of their own; "
             f"{len(pictures)} pictures of summoned creatures")
    return looks, pictures


def write(port, made):
    """The looks and the creatures' pictures, into <port>/effects (EffectLooks.Read's file and folder)."""
    from pr_images import png
    looks, pictures = made
    folder = os.path.join(port.out, FOLDER)
    attack_looks.write(looks, os.path.join(folder, FILE))
    for name, (w, h, px) in pictures.items():
        with open(os.path.join(folder, name), "wb") as f:
            f.write(png(w, h, px))


def main():
    import argparse
    import ff4snes as F4
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("command", choices=("list", "creatures"))
    ap.add_argument("out", nargs="?")
    a = ap.parse_args()
    game = F4.Game(open(a.rom, "rb").read())
    mod, van = Attacks(game.img.data), Attacks(open(F4.vanilla_rom_path(), "rb").read())
    if a.command == "list":
        known = {van.record(v).animations for v in van.seen()}
        names = game.spells()
        for i in range(1, ATTACKS + 1):
            r = mod.record(i)
            if r.animations[0] is not None and r.animations not in known:
                print(i, names[i].name if i < len(names) else "", mod.text(r), "sound", r.sound, *("%02X%02X%02X" % c for c in mod.colors(i)))
        return
    from PIL import Image, ImageDraw
    rows = [[(i, c) for i in range(1, ATTACKS + 1) if (c := g.creature(i))] for g in (van, mod)]
    im = Image.new("RGB", (120 * max(map(len, rows)), 2 * 140), (70, 90, 110))
    draw = ImageDraw.Draw(im)
    for y, row in enumerate(rows):
        for x, (i, c) in enumerate(row):
            pic = Image.frombytes("RGBA", (c.w, c.h), c.frames[0])
            im.paste(pic, (120 * x + 4, 140 * y + 14), pic)
            draw.text((120 * x + 4, 140 * y), f"{i} x{len(c.frames)}")
    im.save(a.out)


if __name__ == "__main__":
    main()
