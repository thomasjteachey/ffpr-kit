"""FINAL FANTASY V (SNES, Japanese 1.0 with the RPGe 1.1 translation) data: the FF V counterpart of
ff4snes.py and ff6snes.py.

    import ff5snes as F5
    g = F5.Game.load()                 # build/ff5/ffv_rpge.sfc, or FF5_VANILLA_ROM
    g.items()[2]          # Item: id, name ("Knife"), kind ('weapon'/'armor'/'item'), price, props
    g.spells()[0]         # Spell: attack properties 0-255 with names (magic, summons, then attacks)
    g.monsters()[0]       # Monster: stats (MonsterStats struct), items, control, AI pointer
    g.formations(), g.shops(), g.chests(), g.jobs(), g.characters(), g.levels()

Addresses and text come from the disassembly's asset list (snes_rip.RipList, build/ff5-disasm);
the tables it lists only inline (prices, shops, job tables, level tables) use the ROM map's
addresses (notes/ff5-sfc-rom-map.txt). Field layouts follow the disassembly's battle structs
(src/battle/battle_ram.inc: AttackInfo, MagicInfo, MonsterStats, EncounterInfo) and the field and
menu code that reads chests (TreasureProp) and shops (ShopProp).

A mod built on RPGe reads the same way: pass its ROM to Game.load. A mod
that moves a table (into an expanded bank) needs that table's new address here.
"""
import os
import sys
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snes_rip as R  # noqa: E402

GAME = "ff5"
ROM_NAME = "ffv_rpge.sfc"
WEAPONS = range(1, 0x80)        # item ids: 0 = none, 1 "Empty" (bare hand), 2-127 weapons (WeaponProp[id])
ARMOR = range(0x80, 0xE0)       # 128 = none, 129-223 armor (ArmorProp[id - 128])
CONSUMABLES = range(0xE0, 0x100)  # usable items (ItemProp[id - 224], the 8-byte MagicInfo layout)
SPELL_NAMES = 87                # spells 0-86 take magic_name (72 spells + 15 summons), 87-255 attack_name

# tables the asset list doesn't name (file offsets in the HiROM image, from the ROM map)
PRICES = 0x112A00               # 384 x 2: items 0-255, then spells (MagicPriceTbl at +0x200)
SHOPS = (0x112D40, 64, 9)       # type, then 8 item (or spell) ids
JOB_ABILITY_PTRS = 0x1152C0     # 21 x 2 (+$D10000), 3-byte entries: AP (16 bits), ability id
JOB_ABILITY_COUNT = 0x1152EA    # 22 x 1
JOB_STATS = 0x1156B0            # 22 x 4: strength, agility, vitality, magic modifiers
JOB_EQUIP = 0x115708            # 22 x 4: equippable weapon/armor bits
JOB_COMMANDS = 0x115760         # 22 x 4
JOB_PASSIVES = 0x1157B8         # 22 x 2
CHAR_STATS = 0x11551E           # 5 x 4: character stat modifiers
LEVEL_EXP, LEVEL_HP, LEVEL_MP = 0x115000, 0x115129, 0x1151EF   # 99 x 3, 99 x 2, 99 x 2
MONSTER_ITEMS = (0x105000, 4)   # 384 x 4
MONSTER_CONTROL = (0x105600, 4)  # 384 x 4: control / charmed attacks
MONSTER_SPECIAL = (0x109900, 2)  # 384 x 2
MONSTER_AI_PTRS = 0x109C00      # 384 x 2 (+$D00000)
MONSTER_GFX = (0x14B180, 5)     # 384 x 5: the picture (2 bytes), its colors (2), its shape
POW10 = (1, 10, 100, 1000, 10000, 100000, 1000000)

# The learned-abilities bitfield (the menu's ability list, and the index a mod uses to give an ability) numbers the
# job abilities its own way: the job lists' commands (ids 6-43) one lower, the magic levels in blocks of 8 from $30
# (spellblade, white, black, time, summon, red; then dualcast $60, blue $61), the support abilities (128+) $18 lower.
MAGIC_LEVELS = ((44, 6, 0x30), (50, 6, 0x38), (56, 6, 0x40), (62, 6, 0x48), (68, 5, 0x50), (73, 3, 0x58),
                (76, 1, 0x60), (77, 1, 0x61))


def learned_index(ability):
    """A job list's ability id -> its learned-abilities index (None: not a learnable ability)."""
    if 1 <= ability < 44:
        return ability - 1
    for lo, n, at in MAGIC_LEVELS:
        if lo <= ability < lo + n:
            return at + ability - lo
    if ability >= 0x80:
        return ability - 0x18
    return None


def ability_of_index(index):
    """The inverse: a learned-abilities index -> the job lists' ability id (None: a blank slot)."""
    if index < 43:
        return index + 1
    for lo, n, at in MAGIC_LEVELS:
        if at <= index < at + n:
            return lo + index - at
    if index >= 0x68:
        return index + 0x18
    return None

ATTACK_INFO = ("targeting", "category", "misc", "element_stats", "description", "properties",
               "item_magic", "power", "atk_type", "param1", "param2", "param3")   # weapons and armor
MAGIC_INFO = ("targeting", "category", "misc", "mp", "atk_type", "param1", "param2", "param3")
MONSTER_STATS = ("speed", "attack", "attack_mult", "evade", "defense", "magic", "mdefense", "mevade",
                 "hp", "mp", "exp", "gil", "attack_fx", "element_immune", "status_immune1",
                 "status_immune2", "status_immune3", "element_absorb", "cant_evade", "element_weak",
                 "creature_type", "cmd_immunity", "status1", "status2", "status3", "status4",
                 "name_id", "level")
WORD_FIELDS = {"hp", "mp", "exp", "gil"}


def vanilla_rom_path():
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.environ.get("FF5_VANILLA_ROM"), os.path.join(here, "..", "..", "build", "ff5", ROM_NAME)):
        if p and os.path.exists(p):
            return os.path.normpath(p)
    return os.path.normpath(os.path.join(here, "..", "..", "build", "ff5", ROM_NAME))


def price(word):
    """FF V's encoded price: high byte x 10^(low 5 bits)."""
    lo, hi = word & 0xFF, word >> 8
    return hi * POW10[lo & 0x1F] if (lo & 0x1F) < len(POW10) else 0


def strip_symbol(name):
    """'{dagger}Knife' -> 'Knife' (the icon the menu draws before a name)."""
    return name.split("}", 1)[1] if name.startswith("{") and "}" in name else name


def _fields(names, rec):
    out, i = {}, 0
    for n in names:
        if n in WORD_FIELDS:
            out[n] = rec[i] | rec[i + 1] << 8
            i += 2
        else:
            out[n] = rec[i]
            i += 1
    return out


@dataclass
class Item:
    id: int
    name: str
    kind: str                     # 'weapon', 'armor', 'item' or '' (none)
    price: int
    props: dict = field(default_factory=dict)
    symbol: str = ""              # the menu icon ('dagger', 'shield', ...)
    short_name: str = ""


@dataclass
class Spell:
    id: int
    name: str
    props: dict = field(default_factory=dict)
    price: int = 0
    symbol: str = ""


@dataclass
class Monster:
    id: int
    name: str
    props: dict = field(default_factory=dict)
    items: tuple = ()             # MonsterItem: rare steal, common steal, common drop, rare drop
                                  # (the PR's steal_content_id2, steal_content_id1, drop 1, drop 2)
    control: tuple = ()           # 4 control/charmed attacks
    special: tuple = ()           # special attack properties (2 bytes)
    ai_offset: int = 0            # file offset of the AI script
    gfx: bytes = b""              # its picture (2 bytes), colors (2) and shape (1)


@dataclass
class Formation:
    id: int
    monsters: list                # 8 monster ids (None = empty slot); +256 in a boss formation
    props: dict = field(default_factory=dict)

    def members(self, mask):
        """The monsters in the slots a mask names (bit 7 = the first slot, as the record's "visible" byte)."""
        return [m for k, m in enumerate(self.monsters) if m is not None and mask >> (7 - k) & 1]

    @property
    def shown(self):
        """The monsters the battle starts with; the hidden ones come in by a monster's script (ff5_battle_forms)."""
        return self.members(self.props["visible"])

    @property
    def hidden(self):
        return self.members(~self.props["visible"] & 0xFF)


@dataclass
class Chest:
    map: int
    index: int                    # treasure id (TreasureProp row)
    x: int
    y: int
    kind: str                     # 'gil', 'spell', 'item' (a monster-in-a-box: what it gives after the fight);
                                  # a mod's reward codes add 'job', 'ability' and 'key' (chests(codes))
    value: int                    # gil amount, spell id, item id; job id, learned-ability index, key item id
    raw: tuple = ()
    battle: int = None            # a monster-in-a-box: the event battle it fights (EventBattleGrp id), else None


class Game:
    def __init__(self, data, rl=None):
        if len(data) % 0x8000 == 0x200:
            data = data[0x200:]
        self.data = data
        self.rl = rl or R.RipList(R.default_disasm_root(GAME), langs=("en",))

    @classmethod
    def load(cls, path=None, rl=None):
        with open(path or vanilla_rom_path(), "rb") as f:
            return cls(f.read(), rl)

    # raw access
    def span(self, asset):
        return self.rl.span(asset)

    def records(self, asset_or_offset, size, count=None):
        if isinstance(asset_or_offset, str):
            lo, hi = self.span(asset_or_offset)
        else:
            lo, hi = asset_or_offset, asset_or_offset + size * count
        if count is not None:
            hi = min(hi, lo + size * count)
        return [self.data[s:s + size] for s in range(lo, hi - size + 1, size)]

    def word(self, off):
        return self.data[off] | self.data[off + 1] << 8

    def texts(self, asset):
        return self.rl.texts(self.data, asset)

    # tables
    def items(self):
        names, longs = self.texts("item_name"), self.texts("item_name_long")
        weps, arms = self.records("weapon_prop", 12), self.records("armor_prop", 12)
        cons = self.records("item_prop", 8)
        out = []
        for i in range(256):
            short = names[i] if i < len(names) else ""
            sym = short[1:short.index("}")] if short.startswith("{") and "}" in short else ""
            name = longs[i] if i < len(longs) and longs[i] else strip_symbol(short)
            if i in WEAPONS:
                kind, props = "weapon", dict(zip(ATTACK_INFO, weps[i]))
            elif i in ARMOR and i > ARMOR.start:
                kind, props = "armor", dict(zip(ATTACK_INFO, arms[i - ARMOR.start]))
            elif i in CONSUMABLES:
                kind, props = "item", dict(zip(MAGIC_INFO, cons[i - CONSUMABLES.start]))
            else:
                kind, props = "", {}
            if kind in ("weapon", "armor"):
                props["equip_type"] = props["misc"] & 0x3F
                if kind == "armor":   # the armor reading of the shared 12-byte layout
                    props.update(evade=props["item_magic"], defense=props["power"], mevade=props["atk_type"],
                                 mdefense=props["param1"], element_def=props["param2"], status_def=props["param3"])
            out.append(Item(i, name, kind, price(self.word(PRICES + 2 * i)), props, sym, strip_symbol(short)))
        return out

    def spells(self):
        """Names: magic_name for 0-86; RPGe's long attack names (168, spells 87-254), else the short ones."""
        magic, attacks = self.texts("magic_name"), self.texts("attack_name")
        try:
            longs = self.texts("attack_name_long")
        except KeyError:
            longs = []
        out = []
        for i, rec in enumerate(self.records("attack_prop", 8)):
            k = i - SPELL_NAMES
            raw = magic[i] if k < 0 else (longs[k] if k < len(longs) and longs[k] else
                                          (attacks[k] if k < len(attacks) else ""))
            sym = raw[1:raw.index("}")] if raw.startswith("{") and "}" in raw else ""
            p = dict(zip(MAGIC_INFO, rec))
            p["mp_cost"], p["reflectable"] = p["mp"] & 0x7F, not p["mp"] & 0x80
            pr = price(self.word(PRICES + 0x200 + 2 * i)) if i < 128 else 0
            out.append(Spell(i, strip_symbol(raw), p, pr, sym))
        return out

    def monsters(self):
        names = self.texts("monster_name")
        items = self.records(MONSTER_ITEMS[0], MONSTER_ITEMS[1], 384)
        ctrl = self.records(MONSTER_CONTROL[0], MONSTER_CONTROL[1], 384)
        spec = self.records(MONSTER_SPECIAL[0], MONSTER_SPECIAL[1], 384)
        gfx = self.records(MONSTER_GFX[0], MONSTER_GFX[1], 384)
        out = []
        for i, rec in enumerate(self.records("monster_prop", 32)):
            p = _fields(MONSTER_STATS, rec)
            out.append(Monster(i, names[i] if i < len(names) else "", p, tuple(items[i]), tuple(ctrl[i]),
                               tuple(spec[i]), 0x100000 + self.word(MONSTER_AI_PTRS + 2 * i), bytes(gfx[i])))
        return out

    def formations(self):
        """EncounterInfo (16 bytes): IntroFX, FleeChance, AP, Visible, MonsterID[8], Palettes[2], Music,
        Flags. Flag $20 (boss battle) takes the monster ids from the second half of the table."""
        out = []
        for i, rec in enumerate(self.records("battle_prop", 16)):
            boss = 0x100 if rec[15] & 0x20 else 0
            mons = [None if b == 0xFF else b + boss for b in rec[4:12]]
            out.append(Formation(i, mons, {"intro": rec[0], "flee": rec[1], "ap": rec[2], "visible": rec[3],
                                           "palettes": (rec[12], rec[13]), "music": rec[14], "flags": rec[15]}))
        return out

    def shops(self):
        """[(type, [item or spell ids])]: type & 7 names the shop (shop_name); a magic shop sells spells."""
        lo, n, size = SHOPS
        return [(r[0], [x for x in r[1:] if x]) for r in self.records(lo, size, n)]

    def chests(self, codes=None):
        """Every chest. codes {flags byte: kind}: a mod's own reward types (a chest hook reading the flags byte as a
        reward type: 'job', 'ability', 'key', 'item', 'spell'), else the game's own (gil, spell, item, box)."""
        first = list(self.data[self.span("map_treasures")[0]:self.span("map_treasures")[1]])
        props = self.records("treasure_prop", 4)
        out = []
        for m in range(len(first) - 1):
            for t in range(first[m], min(first[m + 1], len(props))):
                x, y, flags, v = props[t]
                battle = None
                if flags & 0x80:
                    # a monster-in-a-box (field code OpenTreasure): event battle $40 | flags & $3F, then byte 3 as an
                    # item, or as a spell when bit 6 is set
                    battle = 0x40 | flags & 0x3F
                    kind, value = ("spell" if flags & 0x40 else "item"), v
                elif codes and flags in codes:
                    kind, value = codes[flags], v
                elif flags & 0xE0 == 0:
                    kind, value = "gil", v * POW10[flags & 7]
                elif flags & 0xE0 == 0x20:
                    kind, value = "spell", v
                else:
                    kind, value = "item", v
                out.append(Chest(m, t, x, y, kind, value, (x, y, flags, v), battle))
        return out

    def jobs(self):
        names = self.texts("job_name")
        out = []
        for j in range(22):
            abil = []
            if j < 21:
                p = 0x110000 + self.word(JOB_ABILITY_PTRS + 2 * j)
                for k in range(self.data[JOB_ABILITY_COUNT + j]):
                    e = p + 3 * k
                    abil.append((self.word(e), self.data[e + 2]))
            out.append({"id": j, "name": names[j] if j < len(names) else "",
                        "stats": tuple(self.data[JOB_STATS + 4 * j:JOB_STATS + 4 * j + 4]),
                        "equip": tuple(self.data[JOB_EQUIP + 4 * j:JOB_EQUIP + 4 * j + 4]),
                        "commands": tuple(self.data[JOB_COMMANDS + 4 * j:JOB_COMMANDS + 4 * j + 4]),
                        "passives": tuple(self.data[JOB_PASSIVES + 2 * j:JOB_PASSIVES + 2 * j + 2]),
                        "abilities": abil})
        return out

    def characters(self):
        """The 4 starting party records (FieldChar struct, 80 bytes): job, level, HP, MP, stats..."""
        out = []
        for i, r in enumerate(self.records("char_prop", 80)):
            out.append({"id": i, "row": r[0], "job": r[1], "level": r[2], "hp": r[8] | r[9] << 8,
                        "mp": r[0x0C] | r[0x0D] << 8, "strength": r[0x24], "agility": r[0x25],
                        "vitality": r[0x26], "magic": r[0x27], "commands": tuple(r[0x16:0x1A]),
                        "stat_mods": tuple(self.data[CHAR_STATS + 4 * i:CHAR_STATS + 4 * i + 4]) if i < 5 else ()})
        return out

    def levels(self):
        return [{"level": k + 1,
                 "exp": int.from_bytes(self.data[LEVEL_EXP + 3 * k:LEVEL_EXP + 3 * k + 3], "little"),
                 "hp": self.word(LEVEL_HP + 2 * k), "mp": self.word(LEVEL_MP + 2 * k)} for k in range(99)]
