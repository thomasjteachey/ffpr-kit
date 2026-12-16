"""Read vanilla FF6 menu descriptions from an unheadered US v1.0 ROM.

The standard item, spell, and Lore tables use 16-bit offsets into their text
banks. A mod with a different encoding or relocated tables supplies its own
profile.descriptions() implementation.
"""

import re

import ff6snes as S


# name: text bank, pointer table, entries used by the shared porter
TABLES = {
    "items": (0xED6400, 0xED7AA0, 255),
    "spells": (0xD8C9A0, 0xD8CF80, 54),
    "lores": (0xED77A0, 0xED7A70, 24),
}


def _decode(data):
    chars = []
    for value in data:
        if value == 0:
            break
        if value == 1:
            chars.append("\n")
        elif value in (0xC2, 0xC7, 0xD3):
            chars.append('"')
        else:
            chars.append(" " if value == 0xFF else S._NAME.get(value, ""))
    return re.sub(r"\s*\n\s*", "\n", "".join(chars)).strip()


def sections(rom_path, only=None):
    """Return standard descriptions keyed by items, spells, and lores."""
    data = S.rom_bytes(rom_path)
    result = {}
    for name, (text_bank, pointer_table, count) in TABLES.items():
        if only and name not in only:
            continue
        base = text_bank - 0xC00000
        pointer = pointer_table - 0xC00000
        result[name] = []
        for index in range(count):
            start = base + int.from_bytes(data[pointer + index * 2:pointer + index * 2 + 2], "little")
            result[name].append(_decode(data[start:start + 200]))
    return result
