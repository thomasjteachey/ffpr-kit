"""FINAL FANTASY IV (SNES, US "Final Fantasy II" v1.0/1.1) data, read through the disassembly's asset
list (tools/snes_rip.py) — the FF IV counterpart of ff6snes.py.

    import ff4snes as F4
    g = F4.Game.load("rom/vanilla/Final Fantasy II (USA) (Rev 1).sfc")
    g.items()[1]          # Item: id, name, kind ('weapon'/'armor'/'item'), price, stats...
    g.spells()[14]        # Spell (attack properties 0-255 with names)
    g.monsters()[0]       # Monster, its drops and stats tables resolved
    g.formations(), g.shops(), g.chests(), g.levels(), g.characters(), g.spell_lists()
    g.dialogue()          # {("event1", n) / ("map", map, n) / ("battle", n): text}

Only FF IV's own formats live here (the variable-length monster record, the level table's start
level, the item id ranges, chest triggers). Addresses, pointer tables and text come from the rip.

A mod's menu font with letters packed into tiles is read with snes_font (names_reader()), so
names come out as the player sees them.
"""
import os
import re
import sys
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snes_rip as R  # noqa: E402

GAME = "ff4"
ROM_NAME = "Final Fantasy II (USA) (Rev 1).sfc"
WEAPONS = range(0, 96)          # item ids: 0 = none, 1-95 weapons
ARMOR = range(96, 176)          # 96 = none, 97-175 shields, helmets, armor, gloves/rings
ARMOR_PARTS = {"shield": range(97, 109), "helmet": range(109, 129), "body": range(129, 156), "arms": range(156, 176)}
CONSUMABLES = range(176, 222)   # items with battle properties (itemConsumable[id - 176])
CHAR_COUNT = 14


def armor_part(item_id):
    return next((k for k, r in ARMOR_PARTS.items() if item_id in r), None)


def vanilla_rom_path():
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.environ.get("FF4_VANILLA_ROM"), os.path.join(here, "..", "rom", ROM_NAME),
              os.path.join(here, "..", "..", "rom", "vanilla", ROM_NAME)):
        if p and os.path.exists(p):
            return os.path.normpath(p)
    return os.path.normpath(os.path.join(here, "..", "..", "rom", "vanilla", ROM_NAME))


def decode_monster(data):
    """FF IV's monster record: 9 fixed bytes, a flags byte, then only the parts the flags name
    (attack element/status 3, resist 3, weakness 1, magic power 1, creature type 1, counter 1)
    -> the 20-byte layout the rip's fields use."""
    out = bytearray(20)
    out[0:9] = data[0:9]
    flags, i = data[9], 10
    if flags & 0x80:
        out[10:13] = data[i:i + 3]; i += 3
    if flags & 0x40:
        out[13:16] = data[i:i + 3]; i += 3
    for bit, at in ((0x20, 16), (0x10, 17), (0x08, 18), (0x04, 19)):
        if flags & bit:
            out[at] = data[i]; i += 1
    return bytes(out)


def encode_monster(rec):
    """The inverse (tests: synthetic ROMs)."""
    out = bytearray(rec[0:9]) + b"\0"
    flags = 0
    if any(rec[10:13]):
        flags |= 0x80; out += rec[10:13]
    if any(rec[13:16]):
        flags |= 0x40; out += rec[13:16]
    for bit, at in ((0x20, 16), (0x10, 17), (0x08, 18), (0x04, 19)):
        if rec[at]:
            flags |= bit; out.append(rec[at])
    out[9] = flags
    return bytes(out)


@dataclass
class Item:
    id: int
    name: str
    kind: str
    price: int
    symbol: int = 0
    equip: dict = field(default_factory=dict)       # weaponArmorProperties fields
    use: dict = field(default_factory=dict)         # itemConsumable fields
    spell_power: int = 0
    equip_mask: int = 0                             # characters (bit = character graphic) who can equip
    element_status: dict = field(default_factory=dict)
    description: str = ""


@dataclass
class Spell:
    id: int
    name: str
    props: dict


@dataclass
class Monster:
    id: int
    name: str
    props: dict
    exp: int
    gp: int
    drops: list           # 4 item ids (255 = none): steal/50%, 33%, 16%, 2%
    drop_rate: int        # 0-3: how often it drops (props itemRate)
    attack: tuple         # (multiplier, percent, base) from monsterAttackDefense
    defense: tuple
    magic_defense: tuple
    speed: tuple          # (min, max) from monsterAgility


class Game:
    def __init__(self, data, rip=None, names=None):
        self.rip = rip or R.Rip.load(R.default_rip_path(GAME))
        self.img = R.Image(data, self.rip, formats={"ff4-monster": decode_monster}, dte="dteTable")
        self.data = self.img.data
        self.names_reader = names      # callable(asset, index, raw bytes) -> str, or None

    @classmethod
    def load(cls, path, rip=None):
        with open(path, "rb") as f:
            return cls(f.read(), rip)

    # --- names ------------------------------------------------------------------------------
    def name_list(self, asset, stride=None):
        """Names of a fixed-length name asset (symbol byte dropped), read with the mod's font reader
        when one is set."""
        spec = self.rip.spec(asset)
        rec = stride or R.num(spec["itemLength"])
        lo, hi = self.rip.span(asset)
        count = (hi - lo) // rec if stride else R.num(spec["arrayLength"])
        sym = spec.get("assembly", {}).get("type") == "assembly"
        codec = self.img.codec("fixedLength")
        out = []
        for k in range(count):
            raw = self.data[lo + k * rec:lo + (k + 1) * rec]
            body = raw[1:] if sym else raw
            text = self.names_reader(asset, k, body) if self.names_reader else None
            out.append(text if text is not None else codec.decode(body).rstrip())
        return out

    def symbols(self, asset):
        spec = self.rip.spec(asset)
        lo, _ = self.rip.span(asset)
        rec = R.num(spec["itemLength"])
        return [self.data[lo + k * rec] for k in range(R.num(spec["arrayLength"]))]

    # --- items ------------------------------------------------------------------------------
    def items(self):
        names = self.name_list("itemNames")
        syms = self.symbols("itemNames")
        prices = self.img.read("itemProperties")
        equip = self.img.read("weaponArmorProperties")
        use = self.img.read("itemConsumable")
        power = self.img.read("weaponSpellPower")
        masks = self.img.read("itemEquipability")
        es = self.img.read("attackElementStatus")
        desc = self.img.texts("itemDescription")
        desc_ix = self.img.read("itemDescriptionIndex")
        out = []
        for i in range(256):
            p = prices[i]
            price = p["price1000"] if p["multiplier"] else p["price10"]
            kind = "weapon" if i in WEAPONS else "armor" if i in ARMOR else "item"
            it = Item(i, names[i], kind, price, syms[i])
            if i < 176:
                it.equip = equip[i]
                it.equip_mask = masks[it.equip["equipability"]] if it.equip["equipability"] < len(masks) else 0
                it.element_status = es[it.equip["elementStatus"]] if it.equip["elementStatus"] < len(es) else {}
            if i < 96:
                it.spell_power = power[i]
            if i in CONSUMABLES:
                it.use = use[i - 176]
                it.element_status = es[it.use["element"]] if it.use["element"] < len(es) else {}
            if 206 <= i < 206 + len(desc_ix):
                k = desc_ix[i - 206]
                it.description = desc[k] if k < len(desc) else ""
            out.append(it)
        return out

    # --- spells and attacks -----------------------------------------------------------------
    def attack_name_stride(self):
        """The record size of the monster attack names (8 in vanilla; a mod may shorten them to fit
        more): the size whose records read most like names."""
        return name_stride(self, "attackNames", (5, 6, 7, 8, 9, 10))

    def spells(self):
        props = self.img.read("attackProperties")
        spell_names = self.name_list("spellNames")
        attack_names = self.name_list("attackNames", stride=self.attack_name_stride())
        cmd_names = self.img.texts("battleCommandNames")
        out = []
        for i, p in enumerate(props):
            if i < len(spell_names):
                n = spell_names[i]
            elif 72 <= i < 72 + len(attack_names) and i < 192:
                n = attack_names[i - 72]
            elif 192 <= i < 192 + len(cmd_names):
                n = cmd_names[i - 192]
            else:
                n = ""
            out.append(Spell(i, n, p))
        return out

    def spell_lists(self):
        """{list: {"initial": [spell ids], "learned": [(level, spell id)]}} (13 lists, rip names them)."""
        init = self.img.read("spellListInitial")
        learned = self.img.read("spellListLearned")
        return {k: {"initial": list(init[k]) if k < len(init) else [],
                    "learned": [(e["level"], e["spell"]) for e in learned[k]] if k < len(learned) else []}
                for k in range(max(len(init), len(learned)))}

    # --- monsters ---------------------------------------------------------------------------
    def monsters(self):
        names = self.name_list("monsterName")
        props = self.img.read("monsterProperties")
        exp = self.img.read("monsterExperience")
        gp = self.img.read("monsterGP")
        items = self.img.read("monsterItems")
        ad = self.img.read("monsterAttackDefense")
        agi = self.img.read("monsterAgility")
        out = []
        for i, p in enumerate(props):
            it = items[p["items"]] if p["items"] < len(items) else {}
            drops = [it.get(f"drop{k}", 255) for k in (1, 2, 3, 4)]

            def t3(ix):
                r = ad[ix] if ix < len(ad) else {"multiplier": 0, "percent": 0, "base": 0}
                return (r["multiplier"], r["percent"], r["base"])
            a = agi[p["agility"]] if p["agility"] < len(agi) else {"min": 0, "max": 0}
            out.append(Monster(i, names[i] if i < len(names) else "", p, exp[i], gp[i], drops, p["itemRate"],
                               t3(p["attack"]), t3(p["defense"]), t3(p["magicDefense"]), (a["min"], a["max"])))
        return out

    # --- battles ----------------------------------------------------------------------------
    def formations(self):
        """[{"monsters": [(monster id, count)], "raw": fields}] for the 512 battles."""
        out = []
        for i, f in enumerate(self.img.read("battleProperties")):
            mons = []
            for k in (1, 2, 3):
                m = f[f"monster{k}"]
                if m != 0xFF and f[f"monster{k}Count"]:
                    mons.append((m, f[f"monster{k}Count"]))
            out.append({"monsters": mons, "raw": f})
        return out

    def battle_groups(self):
        return {"map": self.img.read("battleGroup"), "world": self.img.read("battleGroupWorld"),
                "map_group": self.img.read("mapBattle")}

    def shops(self):
        """[[item ids]] (255 = empty slot dropped)."""
        return [[v for k, v in sorted(s.items(), key=lambda kv: int(kv[0][4:])) if v != 255]
                for s in self.img.read("shopProperties")]

    def chests(self):
        """{(trigger bank, map, index): {"x", "y", "item" or "gp", "battle"}} from the map triggers
        (map byte 0xFE = treasure). Bank 1 = maps 0-255, bank 2 = 256+ (underground and moon)."""
        out = {}
        for bank, name in ((1, "mapTriggers1"), (2, "mapTriggers2")):
            try:
                offs = self.img.offsets(name)
            except KeyError:
                continue
            for m, (s, e) in enumerate(offs):
                raw = self.data[s:e]
                for k in range(0, len(raw) - 4, 5):
                    r = raw[k:k + 5]
                    if r[2] != 0xFE:
                        continue
                    typ = r[3] >> 6
                    c = {"x": r[0], "y": r[1], "type": typ}
                    if typ == 0:
                        c["gp"] = (r[4] & 0x7F) * (1000 if r[4] & 0x80 else 10)
                    else:
                        c["item"] = r[4]
                    if typ & 1 and typ:
                        c["battle"] = 0x1C0 + (r[3] & 0x1F)
                    out[(bank, m, k // 5)] = c
        return out

    # --- characters -------------------------------------------------------------------------
    def characters(self):
        """[{"props": CharProp fields, "equip": CharInitEquip fields}] for the 14 character slots
        (slot -> start equipment via props initEquip)."""
        props = self.img.read("CharProp")
        equip = self.img.read("CharInitEquip")
        out = []
        for p in props:
            e = equip[p["initEquip"]] if 0 <= p["initEquip"] < len(equip) else {}
            out.append({"props": p, "equip": e})
        return out

    def levels(self):
        """[{"start": level, "entries": [{exp, hp, mp, statMod, stats}], "high": [{statMod, stats}]}]
        per level table (13). An entry k is the level-up from level start + k."""
        spec = self.rip.spec("LevelUpPropLow")["assembly"]
        hspec = self.rip.spec("LevelUpPropHigh")["assembly"]["assembly"]
        out = []
        for k, (s, e) in enumerate(self.img.offsets("LevelUpProp")):
            raw = self.data[s:e]
            n = (len(raw) - 8) // 5
            entries = [R.props(spec["assembly"] if spec.get("type") == "array" else spec, raw[5 * j:5 * j + 5])
                       for j in range(n)]
            high = [R.props(hspec, raw[5 * n + j:5 * n + j + 1]) for j in range(8)]
            # the tables end at the level-up to 70 (higher levels use the 8 random entries), so a
            # table's first entry is the level-up from 70 - entries (Cecil's Dark Knight table: 10)
            out.append({"start": 70 - n, "entries": entries, "high": high})
        return out

    # --- text -------------------------------------------------------------------------------
    def dialogue(self):
        """{key: text}: ("event1", n), ("event2", n), ("map", map, n), ("battle", n)."""
        out = {}
        for name, tag in (("eventDialog1", "event1"), ("eventDialog2", "event2"), ("battleDialog", "battle")):
            try:
                for n, t in enumerate(self.img.texts(name)):
                    out[(tag, n)] = t
            except KeyError:
                pass
        for m, msgs in enumerate(self.img.texts("mapDialog")):
            for n, t in enumerate(msgs):
                out[("map", m, n)] = t
        return out


# --- shared helpers -------------------------------------------------------------------------


def name_stride(game, asset, strides):
    """The record size at which a fixed-length name asset reads best (every record starting with a
    symbol or letter and ending in padding), for a mod that changed its name length."""
    spec = game.rip.spec(asset)
    lo, hi = game.rip.span(asset)
    letters = {k[0] for k, v in game.rip.char_table("fixedLength").items() if len(k) == 1 and len(v) == 1}
    default = R.num(spec["itemLength"])
    best = (-1, default)
    for s in strides:
        recs = [game.data[lo + k * s:lo + (k + 1) * s] for k in range((hi - lo) // s)][:120]
        if not recs:
            continue
        good = 0
        for r in recs:
            body = r.rstrip(b"\xff")
            if not body:
                good += 0.5; continue
            # a name: letters packed to the left, no letter right after padding inside it
            inner_pad = b"\xff" in body[1:]
            first_ok = body[0] in letters or 0x15 <= body[0] < 0x42
            good += (not inner_pad and r[-1:] == b"\xff") * 0.6 + first_ok * 0.4
        score = good / len(recs)
        if score > best[0] + 0.02 or (abs(score - best[0]) <= 0.02 and s == default):
            best = (score, s)
    return best[1]


def font_reader(mod, vanilla, corpus_words, lm=None):
    """A names_reader for Game: reads names that use codes the vanilla table has no letter for
    with snes_font.StripReader on the mod's own menu font (None for plain names)."""
    import snes_font as F
    rip = mod.rip
    off = rip.span("windowGraphics")[0]
    tm = F.tiles_2bpp(mod.data, off, 256)
    tv = F.tiles_2bpp(vanilla.data, off, 256)
    base = rip.char_table("fixedLength")
    letters = {k[0]: v for k, v in base.items() if len(k) == 1 and len(v) == 1}
    changed = {c for c in range(256) if c < len(tm) and tm[c] != tv[c] and c not in letters}
    if not changed:
        return None
    reader = F.StripReader(tm, letters, lm or F.bigram_model(corpus_words), {w.lower() for w in corpus_words})

    def read(asset, index, body):
        codes = [c for c in body if c != 0xFF]
        if not any(c in changed for c in codes):
            return None
        # icons and pads keep their table meaning; only the letter run is read as pixels
        return reader.read(codes)
    read.reader = reader
    read.changed = changed
    return read
