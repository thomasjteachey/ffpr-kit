"""Readers for FF6 (SNES, US v1.0 layout) data tables.

Offsets are unheadered file offsets. Layouts follow a mod's data
modules (mods/<mod>/data) and are checked against the Pixel
Remaster's vanilla tables by tools/check_vanilla.py.
"""
from dataclasses import dataclass, field

# --- name text (menu font) -------------------------------------------------
_NAME = {0xbe: "!", 0xbf: "?", 0xc0: "/", 0xc1: ":", 0xc2: '"', 0xc3: "'", 0xc4: "-",
         0xc5: ".", 0xc6: ",", 0xc7: "…", 0xc8: ";", 0xc9: "#", 0xca: "+", 0xcb: "(",
         0xcc: ")", 0xcd: "%", 0xce: "~", 0xd2: "=", 0xfe: " "}
_NAME.update({c + 0x3f: chr(c) for c in range(ord("A"), ord("Z") + 1)})
_NAME.update({c + 0x39: chr(c) for c in range(ord("a"), ord("z") + 1)})
_NAME.update({c + 0x84: chr(c) for c in range(ord("0"), ord("9") + 1)})
ICONS = range(0xd7, 0xfe)  # weapon/armor/magic icons (a mod adds more above 0xEA, and 0xD7: its boomerangs)


def decode_name(raw: bytes) -> str:
    """Fixed-length menu names: 0xFF pads (and fills the empty icon slot)."""
    out = []
    for b in raw:
        if b in ICONS or (b < 0x80 and b != 0):  # icons; a mod also uses low tile ids as icons
            continue
        out.append(" " if b == 0xff else _NAME.get(b, f"<{b:02x}>"))
    return "".join(out).strip()


ELEMENTS = ["fire", "ice", "bolt", "poison", "wind", "pearl", "earth", "water"]
STATUS1 = ["dark", "zombie", "poison", "magitek", "clear", "imp", "petrify", "death"]
STATUS2 = ["condemned", "near_fatal", "image", "mute", "berserk", "muddle", "seizure", "sleep"]
STATUS3 = ["dance", "regen", "slow", "haste", "stop", "shell", "safe", "reflect"]
STATUS4 = ["rage", "frozen", "reraise", "morph", "casting", "removed", "interceptor", "float"]


def bits(value, names):
    return {n for i, n in enumerate(names) if value & (1 << i)}


def nibble_stat(n):
    """Item stat boosts: 0-7 = +n, 8-15 = -(n-8)."""
    return n if n < 8 else -(n - 8)


EVADE_STEPS = [0, 10, 20, 30, 40, 50, -10, -20, -30, -40, -50]


# ROM bytes held in memory, by absolute path (the ROM-free generator: its input is
# a mod's shipped base data, its output never a ROM file)
MEMORY = {}
# A mod image's tables grown past the US layout's counts (e.g. 512 monsters, 768 formations),
# by the id() of the image's bytes (the object registered in MEMORY): {name: (file offset in the
# image, record size, count)} for tables in the image, or data the profile hands the porters
# ("monster_names", "special_names": lists by monster; "sprites": a snes_sprites-like reader).
# Empty unless a profile registers its image (port_monster_ext.register); readers that know a table read past the US count through extended().
# Tables: formations (15), formation_flags (4), formation_ap (1), monsters (32), monster_items (4,
# the US layout's), sketches (2), monster_graphics (5), map_properties (33).
EXTENDED = {}


def extended(rom, name, default=None):
    """A grown table of rom's image ((offset, record size, count)) or a profile's data, else default. An entry holds
    its image ("_image"): an id Python reused for another object after the image was freed finds nothing."""
    data = getattr(rom, "data", rom)
    entry = EXTENDED.get(id(data))
    if entry is None or entry.get("_image") is not data:
        return default
    return entry.get(name, default)


def extend(data, **more):
    """Add names to an image's EXTENDED entry (made where it has none)."""
    entry = EXTENDED.get(id(data))
    if entry is None or entry.get("_image") is not data:
        entry = EXTENDED[id(data)] = {"_image": data}
    entry.update(more)


def own_rooms(rom):
    """{SNES map: {"source": the game's map it copies, "pr": [(PR map id, PR source room)]}}: the maps whose PR rooms
    a mod's room step made (extend(image, own_rooms=room_clones.Cloner.own_rooms())). Most are map numbers the mod
    reused: what its tables say of such a number is about its new room, never about the game's room that had it
    (reused_maps). A map that copies itself is a room the PR left out."""
    return extended(rom, "own_rooms") or {}


def reused_maps(rom):
    """The map numbers of own_rooms the game used for something else."""
    return {m for m, r in own_rooms(rom).items() if r["source"] != m}


# A mod image's tables the porter reads somewhere else than the US layout (tools/snes_tables.py finds
# them from the game's own code; port.py registers them): {name: (file offset, record size, count)},
# by the id() of the image's bytes like EXTENDED. Names a mod moved and lengthened (some mods), and variable-length tables reached through pointers (monster AI, chests). Tables a
# mod only moved are copied back into the image instead, so their readers need nothing.
LAYOUT = {}


def layout(rom, name, default):
    """Where rom's image keeps table `name` ((offset, record size, count)), else default."""
    data = getattr(rom, "data", rom)
    entry = LAYOUT.get(id(data))
    if entry is None or entry.get("_image") is not data:
        return default
    return entry.get(name, default)


OUT_MAGIC = b"FF6WCO1\0"   # a ROM-free run's output (a mod's ROM-free runner): zlib'd bytes
OUT_MAGICS = (OUT_MAGIC, b"FF6BCO1\0")   # ... and another mod's run (its runner script)


def rom_bytes(path):
    """A ROM's bytes, unheadered: registered in MEMORY, a ROM-free output file, or the file."""
    import os
    key = os.path.abspath(path)
    if key in MEMORY:
        return MEMORY[key]
    with open(path, "rb") as f:
        data = f.read()
    if data.startswith(OUT_MAGICS):
        import zlib
        data = zlib.decompress(data[len(OUT_MAGIC):])
    if len(data) % 0x8000 == 0x200:
        data = data[0x200:]
    return data


class Rom:
    def __init__(self, path):
        self.data = rom_bytes(path)

    def b(self, start, size):
        return self.data[start:start + size]

    def table(self, start, size, count):
        return [self.data[start + i * size:start + (i + 1) * size] for i in range(count)]


STARTING_LORES = 0x26F564


def starting_lore_slots(data):
    """The SNES new-game Lore bitfield (E6/F564), returned as spell slots."""
    mask = int.from_bytes(data[STARTING_LORES:STARTING_LORES + 3], "little")
    return [0x8B + i for i in range(24) if mask & (1 << i)]


# --- characters -------------------------------------------------------------
CHAR_INIT = 0x2D7CA0, 22, 64
CHAR_NAMES = 0x0478C0, 6, 64


@dataclass
class Character:
    id: int
    name: str
    hp: int
    mp: int
    commands: list
    vigor: int
    speed: int
    stamina: int
    magic: int
    attack: int
    defense: int
    mdef: int
    evade: int
    mblock: int
    equip: list  # rhand, lhand, head, body, relic1, relic2 (item ids, 0xff = none)
    level_factor: int


def characters(rom):
    names = rom.table(*layout(rom, "char_names", CHAR_NAMES))
    out = []
    for i, d in enumerate(rom.table(*CHAR_INIT)):
        out.append(Character(i, decode_name(names[i]), d[0], d[1], list(d[2:6]), d[6], d[7], d[8], d[9],
                             d[10], d[11], d[12], d[13], d[14], [d[15], d[16], d[17], d[18], d[19], d[20]],
                             (d[21] >> 2) & 3))
    return out


# --- items ------------------------------------------------------------------
ITEMS = 0x185000, 30, 256
ITEM_NAMES = 0x12B300, 13, 256
ITEM_TYPES = {0: "tool", 1: "weapon", 2: "armor", 3: "shield", 4: "helmet", 5: "relic", 6: "item"}


@dataclass
class Item:
    id: int
    name: str
    raw: bytes
    type: str = field(init=False)
    equip_chars: int = field(init=False)
    price: int = field(init=False)
    power: int = field(init=False)      # battle power (weapons) / defense (armor)
    hit_or_mdef: int = field(init=False)  # hit rate (weapons) / magic defense (armor)
    vigor: int = field(init=False)
    speed: int = field(init=False)
    stamina: int = field(init=False)
    magic: int = field(init=False)
    evade: int = field(init=False)
    mblock: int = field(init=False)

    def __post_init__(self):
        d = self.raw
        self.type = ITEM_TYPES.get(d[0] & 7, f"?{d[0] & 7}")
        self.equip_chars = d[1] | ((d[2] & 0x3f) << 8)
        self.price = d[28] | (d[29] << 8)
        self.power = d[20]
        self.hit_or_mdef = d[21]
        self.vigor, self.speed = nibble_stat(d[16] & 0x0f), nibble_stat(d[16] >> 4)
        self.stamina, self.magic = nibble_stat(d[17] & 0x0f), nibble_stat(d[17] >> 4)
        ev, mb = d[26] & 0x0f, d[26] >> 4
        self.evade = EVADE_STEPS[ev] if ev < len(EVADE_STEPS) else 0
        self.mblock = EVADE_STEPS[mb] if mb < len(EVADE_STEPS) else 0


def items(rom):
    """Every item of a ROM: the US table's 256, and past them a mod image's grown table when its profile registered
    one (extended "items", 30-byte records, and "item_names", 13-byte menu names: a mod's 280)."""
    names = rom.table(*layout(rom, "item_names", ITEM_NAMES))
    out = [Item(i, decode_name(names[i]), d) for i, d in enumerate(rom.table(*ITEMS))]
    ext, ext_names = extended(rom, "items"), extended(rom, "item_names")
    if ext:
        at, size, count = ext
        for i in range(len(out), count):
            nm = rom.data[ext_names[0] + ext_names[1] * i:ext_names[0] + ext_names[1] * (i + 1)] if ext_names else b""
            out.append(Item(i, decode_name(nm), rom.data[at + size * i:at + size * (i + 1)]))
    return out


IMP_LOAD = bytes.fromhex("0A0AA5FEB00249208920D003A901")   # C2/1021: marked gear on anyone but an Imp counts for 1


def imp_gear(rom):
    """The items a ROM marks as Imp gear (bit 14 of the equip word), worth 1 attack or defense on anyone but an Imp:
    [item id], empty where the mod marks none or its equipment load skips the check (the bytes before it aren't the read
    of that word any more); None when the load isn't there to be read."""
    at = rom.data.find(IMP_LOAD, 0x20F00, 0x21100)
    if at < 0:
        return None
    if rom.data[at - 5:at - 3] != b"\xEB\xBF":     # XBA, LDA long,X
        return []
    marks = int.from_bytes(rom.data[at - 3:at], "little") & 0x3FFFFF   # the load's own address: a mod may have moved the items
    return [i for i in range(256) if rom.data[marks + 30 * i] & 0x40]


# --- spells -----------------------------------------------------------------
SPELLS = 0x046AC0, 14, 256
SPELL_NAMES = [(0x26F567, 7, 54), (0x26F6E1, 8, 27), (0x26F7B9, 10, 175)]  # magic, espers, skills
# A mod moved and lengthened them (see c1/c3 asm "spell name length 12").
SPELL_NAMES_MOVED = [(0x2FFC00, 8, 54), (0x2FFDB0, 9, 27), (0x26F567, 11, 175)]


@dataclass
class Spell:
    id: int
    name: str
    targets: int
    elements: int
    flags1: int
    flags2: int
    flags3: int
    mp: int
    power: int
    flags4: int
    accuracy: int
    effect: int
    status: tuple


def moved_spell_names(rom):
    return decode_name(rom.b(0x2FFC00, 8)) == "Fire"


def spell_name_tables(rom):
    """(magic, esper, skill) name tables: a followed layout's, else a mod's, else the US layout's."""
    base = SPELL_NAMES_MOVED if moved_spell_names(rom) else SPELL_NAMES
    return [layout(rom, n, d) for n, d in zip(("magic_names", "esper_names", "skill_names"), base)]


def spell_names(rom):
    out = []
    for start, size, count in spell_name_tables(rom):
        out += [decode_name(n) for n in rom.table(start, size, count)]
    return out


def spells(rom):
    names = spell_names(rom)
    out = []
    for i, d in enumerate(rom.table(*SPELLS)):
        out.append(Spell(i, names[i] if i < len(names) else "", d[0], d[1], d[2], d[3], d[4], d[5], d[6],
                         d[7], d[8], d[9], (d[10], d[11], d[12], d[13])))
    return out


BUSHIDO_NAMES = 0x0F3C40, 12, 8   # Cyan's techniques (spells 85-92): blank in the spell name list
BUSHIDO_FIRST = 85


def spell_label(rom, spell_id, name=""):
    """A spell's name as the game shows it: Bushido slots read their own table (a followed layout's
    if the mod moved it), everything else the name given (else the spell name list's)."""
    if BUSHIDO_FIRST <= spell_id < BUSHIDO_FIRST + BUSHIDO_NAMES[2]:
        at, rec, _ = layout(rom, "bushido_names", BUSHIDO_NAMES)
        return decode_name(rom.b(at + rec * (spell_id - BUSHIDO_FIRST), rec)).strip()
    if not name:
        names = spell_names(rom)
        name = names[spell_id] if spell_id < len(names) else ""
    return name.strip()


# --- espers -----------------------------------------------------------------
ESPERS = 0x186E00, 11, 27
ESPER_NAMES = 0x26F6E1, 8, 27


@dataclass
class Esper:
    id: int
    name: str
    spells: list  # [(rate, spell_id)] for up to 5
    bonus: int


def espers(rom):
    names = rom.table(*spell_name_tables(rom)[1])
    out = []
    for i, d in enumerate(rom.table(*ESPERS)):
        learn = [(d[j], d[j + 1]) for j in range(0, 10, 2) if d[j + 1] != 0xff]
        out.append(Esper(i, decode_name(names[i]), learn, d[10]))
    return out


# --- enemies ----------------------------------------------------------------
ENEMIES = 0x0F0000, 32, 384
ENEMY_NAMES = 0x0FC050, 10, 384
ENEMY_ITEMS = 0x0F3000, 4, 384  # rare steal, common steal, rare drop, common drop


@dataclass
class Enemy:
    id: int
    name: str
    raw: bytes
    items: bytes
    speed: int = field(init=False)
    vigor: int = field(init=False)
    accuracy: int = field(init=False)
    evade: int = field(init=False)
    mblock: int = field(init=False)
    defense: int = field(init=False)
    mdef: int = field(init=False)
    magic: int = field(init=False)
    hp: int = field(init=False)
    mp: int = field(init=False)
    exp: int = field(init=False)
    gold: int = field(init=False)
    level: int = field(init=False)

    def __post_init__(self):
        d = self.raw
        (self.speed, self.vigor, self.accuracy, self.evade, self.mblock, self.defense,
         self.mdef, self.magic) = d[0:8]
        self.hp = d[8] | d[9] << 8
        self.mp = d[10] | d[11] << 8
        self.exp = d[12] | d[13] << 8
        self.gold = d[14] | d[15] << 8
        self.level = d[16]


def blank_enemy(rom, e):
    """A monster slot the mod emptied (e.g. no name, 0 HP, level 0; it moved or dropped the
    monster that was there). The PR's own event battles and kept encounter sets still fight the
    vanilla monster in that slot (by id), so the port keeps the PR's monster there."""
    d = rom.data[ENEMIES[0] + ENEMIES[1] * e: ENEMIES[0] + ENEMIES[1] * (e + 1)]
    hp, level = d[8] | d[9] << 8, d[16]
    return hp == 0 and level == 0 and not decode_name(rom.table(*layout(rom, "enemy_names", ENEMY_NAMES))[e]).strip()


def enemies(rom):
    names = rom.table(*layout(rom, "enemy_names", ENEMY_NAMES))
    itm = rom.table(*ENEMY_ITEMS)
    return [Enemy(i, decode_name(names[i]), d, itm[i]) for i, d in enumerate(rom.table(*ENEMIES))]
