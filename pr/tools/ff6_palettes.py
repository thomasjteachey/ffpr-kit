"""FF VI: what the remaster draws in each of the SNES ROM's palettes, and the file a mod's plugin reads to show it in
other colors.

The SNES colors a picture by a palette, so a mod recolors a room, a battle background or an attack with a few bytes. The
remaster painted each picture in its own colors. A mod that changes a palette gives the change (a ColorGrade's text:
tools/palette_swap.py, tools/color_grade.py) by the palette's number, and `Colors` names everything that takes it. No
picture is read or written.

    colors = Colors()
    colors.field(24, text)          a field palette (ED/C480, 256 bytes each), or .sheet("map217", text): one map's tiles
    colors.world("ruin", text)      a world map's
    colors.backdrop(18, text)       a battle background's (E7/0150, 96 bytes each)
    colors.attacks({7: rules})      attack and weapon palettes (D2/6000, 16 bytes each): {number: palette_swap.Swap}
    colors.scene(43)                the battle_background_asset row of a SNES battle background (None: none)
    colors.write(path)              the file of MapColors.cs, BackdropLooks.cs, EffectLooks.cs and WeaponLooks.cs

Which palette is whose comes from pr/data/ff6_palette_use.json (numbers only; `python ff6_palettes.py build` makes it
from a vanilla ROM and the remaster's tables, `check` compares), so a player's generator needs neither.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import palette_swap  # noqa: E402

USE = os.path.join(HERE, os.pardir, "data", "ff6_palette_use.json")

# The remaster names a tile sheet after the SNES map it painted it from (map024). These have other names: the field
# palette of the SNES rooms their maps are.
OTHER_SHEETS = {"tileset_13": 29, "tileset_29": 33}
WORLDS = {"balance": "wmap_chip_000", "ruin": "wmap_chip_001"}
# Textures under a sheet's name that keep the game's colors: the animated colors the SNES loads from a table of its own,
# whatever the room's palette holds, and the picture that steers the ocean's shader.
OWN_COLORS = ("map120_pal_anim", "map210_pal_anim", "map285_pal_anim", "map398_pal_anim", "map400_pal_anim",
              "map_far_map_10020_water_controller")
FIELD_MAPS = 415


class Colors:
    def __init__(self, use=None):
        if use is None:
            with open(USE, encoding="utf-8") as fh:
                use = json.load(fh)
        self.use = use
        self.grades, self.sheets, self.backgrounds, self.looks, self.weapons = {}, {}, {}, {}, {}

    def _grade(self, text):
        for name, known in self.grades.items():
            if known == text:
                return name
        name = f"c{len(self.grades) + 1}"
        self.grades[name] = text
        return name

    def sheet(self, name, text):
        self.sheets[name] = self._grade(text)

    def field(self, palette, text):
        for name in self.use["field"].get(str(palette), []):
            self.sheet(name, text)

    def world(self, name, text):
        self.sheet(WORLDS[name], text)

    def backdrop(self, palette, text):
        for row, asset in self.use["backdrops"].get(str(palette), {}).items():
            self.backgrounds[row] = {"asset": asset, "grade": text}

    def scene(self, background):
        row = self.use["scenes"].get(str(background))
        return None if row is None else int(row)

    def attacks(self, swaps):
        """An effect of several animations, each with a palette of its own, is one picture here: a color takes the first
        palette's rule that has colors like it."""
        for row, palettes in self.use["effects"].items():
            rules = [swaps[p] for p in palettes if p in swaps]
            if rules:
                self.looks[row] = {"layers": {"*": {"grade": palette_swap.merged(rules).text()}}}
        for row, (asset, palette) in self.use["weapons"].items():
            if palette in swaps:
                self.weapons[row] = {"asset": asset, "grade": swaps[palette].text()}

    def __bool__(self):
        return any((self.sheets, self.backgrounds, self.looks, self.weapons))

    def data(self):
        sheets = dict(self.sheets)
        if sheets:
            sheets.update({name: "" for name in OWN_COLORS})
        return {"grades": self.grades, "sheets": sheets, "backgrounds": self.backgrounds, "looks": self.looks,
                "weapons": self.weapons, "drawings": {}}

    def write(self, path, **more):
        """The file, with the caller's own entries beside the colors."""
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump({**self.data(), **more}, fh, separators=(",", ":"))


def build():
    """ff6_palette_use.json's content, from the vanilla ROM and the remaster's tables."""
    import ff6snes as S
    import idmap
    import prdata as P
    import types
    sys.modules.setdefault("kitpath", types.ModuleType("kitpath"))     # snes_art's callers in a mod's repo have one
    import snes_art
    rom = S.rom_bytes(P.VANILLA_ROM)
    field = {}
    for number in range(3, FIELD_MAPS):
        field.setdefault(rom[0x2D8F00 + 33 * number + 25] & 0x3F, []).append(f"map{number:03d}")
    for name, palette in OTHER_SHEETS.items():
        field.setdefault(palette, []).append(name)

    rows = {r["asset_name"]: i for i, r in P.Table("battle_background_asset").rows.items()}
    backdrops, scenes = {}, {}
    for entry in snes_art.background_list():
        asset = next(name for name in rows if name in entry["address"].lower())
        palette = rom[snes_art.BG_TABLE + 6 * entry["b"] + 5] & 0x7F
        backdrops.setdefault(palette, {})[rows[asset]] = asset
        if entry["b"] not in scenes or asset == f"bg_ff6_{entry['b'] + 1:02d}":     # its own, before a story scene's
            scenes[entry["b"]] = rows[asset]

    # attacks: 14 bytes each (C4/7FB2 in the file: three animations, a palette for each), weapons: 8 (EC/E408)
    effects, weapons = {}, {}

    def shown(effect, palettes):
        have = effects.setdefault(effect, [])
        have.extend(p for p in palettes if p not in have)

    abilities = P.Table("ability").rows
    for attack in range(256):
        row = abilities.get(idmap.spell(attack))
        r = rom[0x107FB2 + 14 * attack:0x107FB2 + 14 * attack + 14]
        palettes = [r[6 + k] for k in range(3) if (r[2 * k] | r[2 * k + 1] << 8) not in (0xFFFF, 0x027E)]
        if row and row["battle_effect_asset_id"] not in ("0", "") and palettes:
            shown(row["battle_effect_asset_id"], palettes)
    equipment = P.Table("battle_equipment_asset").rows
    for row, w in P.Table("weapon").rows.items():
        snes = int(row) - 2                       # row 1 is the bare fist
        if not 0 <= snes < 90 or str(w["battle_equipment_asset_id"]) not in equipment:
            continue
        r = rom[0x2CE408 + 8 * snes:0x2CE408 + 8 * snes + 8]
        weapons[row] = [equipment[w["battle_equipment_asset_id"]]["asset_name"], r[2]]
        if w["battle_effect_asset_id"] not in ("0", ""):
            shown(w["battle_effect_asset_id"], [r[4]])

    def by_number(d):
        return {str(k): d[k] for k in sorted(d, key=int)}
    return {"_doc": "What the remaster draws in each palette of FF VI's SNES ROM: tools/ff6_palettes.py build",
            "field": by_number(field), "backdrops": by_number(backdrops), "scenes": by_number(scenes),
            "effects": by_number(effects),
            "weapons": by_number(weapons)}


def text(use):
    """One line a palette or row."""
    parts = [f'"_doc": {json.dumps(use["_doc"])}']
    for name in ("field", "backdrops", "scenes", "effects", "weapons"):
        rows = ",\n".join(f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in use[name].items())
        parts.append(f'"{name}": {{\n{rows}\n}}')
    return "{" + ",\n".join(parts) + "}\n"


def main(argv):
    if argv[:1] not in (["build"], ["check"]):
        raise SystemExit("usage: ff6_palettes.py build|check")
    made = text(build())
    if argv[0] == "build":
        with open(USE, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(made)
        print(f"{os.path.normpath(USE)}: {len(made)} bytes")
        return 0
    with open(USE, encoding="utf-8") as fh:
        same = fh.read() == made
    print("ff6_palette_use.json is up to date" if same else "ff6_palette_use.json is stale: ff6_palettes.py build")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
