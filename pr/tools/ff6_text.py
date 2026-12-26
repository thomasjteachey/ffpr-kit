"""The SNES game's description tables (items, spells, lores, Blitz, Bushido, equip and esper
bonuses), read from an FF6 ROM's own pointer tables into plain English, in game order: shared by
every mod's profile (profiles.Profile.descriptions) and the vanilla ROM.

  sections(rom_path) -> {"spells": [...54], "items": [...], "blitz": [...], ...}

The byte legend (CODES: bigrams, element and skill icons) and the menu font's table (data/vwf.tbl) come from a
fan mod's source; of the legend, vanilla's text uses only $01 newline and $C0 "/". A mod with more or fewer entries
passes counts. Tables a mod adds are read by its own tools, with decode().
"""
import os
import re

import prdata as P

# Byte codes (bigrams + icons).
CODES = {
    0x07: "at", 0x08: "g ", 0x0E: " - ", 0xE0: "s ", 0xE1: "le", 0xE2: "al", 0xE4: "in",
    0xE5: "et", 0xE7: "e ", 0xEB: " d", 0xEC: "il", 0xF0: "ta", 0xF1: "re", 0xF3: "\"S",
    0xF4: "d ", 0xF5: "if", 0xF7: " s",
    # element icons
    0xF6: "{Holy}", 0xF8: "{Bolt}", 0xF9: "{Wind}", 0xFA: "{Earth}", 0xFB: "{Ice}",
    0xFC: "{Fire}", 0xFD: "{Water}", 0xEF: "{Dark}",
    # skill-type icons
    0xE3: "{lore}", 0xE8: "{white}", 0xE9: "{black}", 0xEA: "{gray}",
    0xC0: "/", 0xD2: "=", 0x01: "\n",
    0x03: " ", 0x11: "1/2", 0x12: "3/4", 0xD8: "X", 0xD9: "Y", 0xE6: "", 0xEE: "+",
}
# the menu font's text table: a generator bundle carries a copy in its data/; else the kit's own
_KIT_TBL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "vwf.tbl")
VWF_TBL = next((p for p in (os.path.join(P.ROOT, "data", "vwf.tbl"), _KIT_TBL) if os.path.exists(p)), _KIT_TBL)


def _font():
    table = {}
    with open(VWF_TBL, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = re.match(r"\s*'(.+)'\s*=\s*\$([0-9A-Fa-f]{2})", line)
            if m:
                table[int(m.group(2), 16)] = m.group(1)
    return table


FONT = _font()
SECTIONS = {  # name: (text org, pointer org)
    "items": ("ED6400", "ED7AA0"),
    "spells": ("D8C9A0", "D8CF80"),
    "blitz": ("CFFC00", "CFFF9E"),
    "bushido": ("CFFD00", "CFFFAE"),
    "lores": ("ED77A0", "ED7A70"),
    "equip_bonus": ("CF3940", "CFFE40"),
    "esper_bonus": ("EDFE00", "EDFFD0"),
}

# entries per table, unless the caller says otherwise
COUNTS = {"items": 255, "spells": 54, "blitz": 8, "bushido": 8, "lores": 12, "equip_bonus": 27, "esper_bonus": 16}


def tidy(text, icons=False):
    """Turn icons into words: '{Fire}{Fire}' -> 'Fire damage'. icons: element icons kept as the kit's TextIcons
    tags instead ('{Fire}{Fire}' -> '<EL_Fire><EL_Fire>', drawn as the game's own icons by PrKit/TextIcons.cs,
    as the SNES shows them); skill-type icons go either way (the PR's spell names carry their own)."""
    t = text.strip()
    if icons:
        t = re.sub(r"\{(white|black|gray|lore)\}", "", t).strip()
        t = re.sub(r"\{([A-Za-z]+)\}", r"<EL_\1>", t)
        # Cure 2 / Cure 3: "Cures HP|" + Holy icons alone, a mod's shorthand for Cure's "Holy dmg to undead"; spelled
        # out like Cure's (the user, 2026-11-29: "cure 1 deals damage to undead but cure2 doesn't?")
        lines = t.split("\n")
        for i in range(1, len(lines)):
            if lines[0].strip().startswith("Cure") and re.fullmatch(r"\s*(<EL_[A-Za-z]+>)+\s*", lines[i]):
                lines[i] = lines[i].strip() + " dmg to undead"
        t = "\n".join(lines)
        return re.sub(r"\s*\n\s*", "\n", t).strip()
    only_icons = re.fullmatch(r"(\{[A-Za-z]+\})+", t)
    if only_icons:
        elems = re.findall(r"\{([A-Za-z]+)\}", t)
        return f"{elems[0]} damage"
    t = re.sub(r"\{(white|black|gray|lore)\}", "", t).strip()
    lead = re.match(r"((?:\{[A-Za-z]+\}/?)+)\s*,?\s*", t)
    if lead:
        elems = "/".join(dict.fromkeys(re.findall(r"\{([A-Za-z]+)\}", lead.group(1))))
        rest = t[lead.end():]
        t = f"{elems} damage" + (f". {rest[0].upper()}{rest[1:]}" if rest else "")
    # a later line of icons alone: a mod's Cure 2 / Cure 3 are "Cures HP|" + 2 / 3 Holy icons, its shorthand
    # for Cure's spelled-out "Holy dmg to undead" (they read "HolyHoly" on the Deck, 2026-11-29)
    lines = t.split("\n")
    for i in range(1, len(lines)):
        if re.fullmatch(r"\s*(\{[A-Za-z]+\})+\s*", lines[i]):
            elems = "/".join(dict.fromkeys(re.findall(r"\{([A-Za-z]+)\}", lines[i])))
            lines[i] = f"{elems} dmg to undead" if lines[0].startswith("Cure") else f"{elems} damage"
    t = "\n".join(lines)
    t = re.sub(r"\{([A-Za-z]+)\}", r"\1", t)
    return re.sub(r"\s*\n\s*", "\n", t).strip()


def decode(data):
    """a description's bytes, up to its $00, as text with {icons}"""
    import ff6snes
    out = []
    for x in data:
        if x == 0:
            break
        out.append(CODES.get(x, FONT.get(x, ff6snes._NAME.get(x, "*" if x == 0xCF else ""))))
    s = "".join(out)
    return s.replace("`", "\"").replace("^", "\"").replace("[", "\"").replace("]", "\"")


def sections(rom_path, only=None, icons=False, counts=None):
    """Descriptions read from the ROM at rom_path via its pointer tables (ground truth). counts: {table: entries}
    where a table isn't COUNTS long. icons: see tidy."""
    with open(rom_path, "rb") as f:
        rom = f.read()
    if len(rom) % 0x8000 == 0x200:
        rom = rom[0x200:]
    out = {}
    for name, (text_org, ptr_org) in SECTIONS.items():
        if only and name not in only:
            continue
        base, ptr = int(text_org, 16) - 0xC00000, int(ptr_org, 16) - 0xC00000
        n = (counts or {}).get(name, COUNTS[name])
        out[name] = [tidy(decode(rom[base + int.from_bytes(rom[ptr + 2 * i:ptr + 2 * i + 2], "little"):][:200]), icons)
                     for i in range(n)]
    return out
