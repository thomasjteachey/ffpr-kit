"""What a FF VI mod's Optimum puts on: the list its equipment menu goes by, from its ROM.

The menu code (bank C3) sorts the items that fit by their attack or defense (byte $14 of the item's data), the highest first,
and leaves out a short list of items (ED/82E4). A mod can change that list, or sort by a table of its own, a byte an item, the
lowest first. The remaster's Optimize knows neither.

    order = optimum_order.port_order(rom, item_content)      # {"rank": {content: place}, "never": [content]}; {} as vanilla

The plugin's side: PrKit/Ff6/OptimumOrder.cs.
"""
import re

TABLE = re.compile(rb"\xB9\x69\x18\xAA\xBF(...)\x8D\x80\x21", re.S)                              # LDA $1869,Y / TAX / LDA table,X
POWER = re.compile(rb"\xB9\x69\x18\x20\x21\x83\xAE\x34\x21\xBF\x14\x50\xD8\x8D\x80\x21", re.S)   # ... LDA $D85014,X
NEVER = re.compile(rb"\xBD\x69\x18\xFA\xDF(...)\xF0.\xE8\xE0(.)\x00", re.S)                      # CMP list,X / BEQ / INX / CPX #n
VANILLA_NEVER = (102, 130, 36, 101, 131, 155, 28, 18, 22, 51)
EMPTY = 0xFF


def _offset(address):
    return int.from_bytes(address, "little") & 0x3FFFFF


def read(rom):
    """(places {SNES item: place} or None where the menu goes by strength, the SNES items left out), or None where the menu
    code isn't the one known here. `rom`: the image's bytes, or a ff6snes.Rom."""
    rom = getattr(rom, "data", rom)
    code = rom[0x30000:0x40000]
    table, power, never = TABLE.search(code), POWER.search(code), NEVER.search(code)
    if never is None or not (table or power):
        return None
    at = _offset(never[1])
    out = [i for i in rom[at:at + never[2][0]] if i != EMPTY]
    if not table:
        return None, out
    at = _offset(table[1])
    return {i: p for i, p in enumerate(rom[at:at + EMPTY]) if p != EMPTY}, out


def port_order(rom, item_content):
    """The plugin's data, {} where the mod does as the unchanged game."""
    order = read(rom)
    if order is None or order[0] is None and sorted(order[1]) == sorted(VANILLA_NEVER):
        return {}
    ids = {i: item_content(i) for i in {*(order[0] or ()), *order[1]}}
    return {"rank": {str(ids[i]): p for i, p in sorted((order[0] or {}).items(), key=lambda x: x[1]) if ids[i]},
            "never": sorted(ids[i] for i in order[1] if ids[i])}
