"""FINAL FANTASY IV (SNES, US "Final Fantasy II" v1.0/1.1) data, read through the disassembly's asset
list (tools/snes_rip.py) — the FF IV counterpart of ff6snes.py.

    import ff4snes as F4
    g = F4.Game.load("rom/vanilla/Final Fantasy II (USA) (Rev 1).sfc")
    g.items()[1]          # Item: id, name, kind ('weapon'/'armor'/'item'), price, stats...
    g.spells()[14]        # Spell (attack properties 0-255 with names)
    g.monsters()[0]       # Monster, its drops and stats tables resolved
    g.formations(), g.shops(), g.chests(), g.levels(), g.characters(), g.spell_lists()
    g.dialogue()          # {("event1", n) / ("map", map, n) / ("battle", n): text}

Only FF IV's own formats live here (the variable-length monster record, equipment bonuses, chest triggers). Field
layouts, pointer tables and text come from the rip; where each table is and which ids are what comes from the ROM's own
code (ff4_layout: g.layout), so a mod that moved a table or gave item ids new ranges reads right. Asking for a table
whose place the code doesn't prove raises LayoutError.

A mod's menu font with letters packed into tiles is read with snes_font (names_reader()), so
names come out as the player sees them.
"""
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snes_rip as R  # noqa: E402
from ff4_layout import ROW, LAST_ROW, GAINS, Layout, LayoutError  # noqa: E402,F401

GAME = "ff4"
ROM_NAME = "Final Fantasy II (USA) (Rev 1).sfc"
CHAR_COUNT = 14
# the five stats in the records that mark some of them (equipment, level-ups), as the rip's "stats" field has the bits:
# the record's top bit is strength (battle/equip.asm 0398B1)
STAT_BITS = {"strength": 0x10, "agility": 0x08, "vitality": 0x04, "intelligence": 0x02, "spirit": 0x01}
LEVEL_GAIN = (0, 1, 2, 3, 4, 5, 6, -1)              # a level-up's stat modifier number -> the gain
SPELL_ICONS = range(0x01, 0x42)                    # codes below the letters: a name's leading symbol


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
    kind: str                                       # "weapon", "armor" or "item"
    price: int
    symbol: int = 0
    part: str = ""                                  # an armor's "shield", "helmet", "body" or "arms"; a weapon's "bow" or "arrow"
    stats: dict = field(default_factory=dict)       # {stat: bonus} of a piece of equipment
    equip: dict = field(default_factory=dict)       # weaponArmorProperties fields
    use: dict = field(default_factory=dict)         # itemConsumable fields
    spell_power: int = 0
    equip_mask: int = 0                             # the classes (bit = class number) who can equip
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


class Image(R.Image):
    """The ROM through the rip; an asset the code doesn't prove a place for raises LayoutError when it is read. font:
    {code: text} of the letters a mod drew into the menu font (two in one tile), for the texts written in that font."""
    blocked = {}
    font = {}

    def codec(self, encoding):
        if encoding not in self._codecs and self.font and encoding != "dialog":
            c = super().codec(encoding)
            table = {k: v for k, v in c.table.items() if k[0] not in self.font} | {bytes([k]): v for k, v in self.font.items()}
            self._codecs[encoding] = R.Codec(table, None, c.terminator)
        return super().codec(encoding)

    def offsets(self, name):
        if name in self.blocked:
            raise LayoutError(self.blocked[name])
        return super().offsets(name)


class Game:
    def __init__(self, data, rip=None, names=None, font=None):
        if len(data) % 0x8000 == 0x200:
            data = data[0x200:]
        self.layout = Layout(data)
        self.rip = self.layout.adapt(rip or R.Rip.load(R.default_rip_path(GAME)))
        self.img = Image(data, self.rip, formats={"ff4-monster": decode_monster}, dte="dteTable")
        self.img.blocked = self.layout.blocked
        self.img.font = font or {}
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
        lay = self.layout
        names = self.name_list("itemNames")
        syms = self.symbols("itemNames")
        prices = self.img.read("itemProperties")
        equip = self.img.read("weaponArmorProperties")
        if self.data[0x19AB2:0x19AB5] == b"\xB1\x82\x29":     # 03/9AB4 and #: how much of the byte is magic evasion (a hack's flags may share it)
            for e in equip:
                e["magicDefensePct"] &= self.data[0x19AB5]
        use = self.img.read("itemConsumable")
        power = self.img.read("weaponSpellPower")
        # a bit for each of the 16 class numbers (menu/equip.asm CheckClassEquip); the asset list stops at vanilla's 14
        masks = [int.from_bytes(r, "little") for r in self.img.records("itemEquipability")]
        es = self.img.read("attackElementStatus")
        desc = self.descriptions()
        out = []
        for i in range(256):
            p = prices[i]
            price = p["price1000"] if p["multiplier"] else p["price10"]
            it = Item(i, names[i], lay.kind(i), price, syms[i])
            if i < len(equip):
                it.part = lay.part(i) or ("bow" if i in lay.bows else "arrow" if i in lay.arrows else "")
                it.equip = equip[i]
                it.equip_mask = masks[it.equip["equipability"]] if it.equip["equipability"] < len(masks) else 0
                it.element_status = es[it.equip["elementStatus"]] if it.equip["elementStatus"] < len(es) else {}
                if i not in lay.nothing:
                    it.stats = self.equip_stats(it.equip)
            if i < len(power):
                it.spell_power = power[i]
            if i in lay.consumables:
                it.use = use[i - lay.consumables.start]
                it.element_status = es[it.use["element"]] if it.use["element"] < len(es) else {}
            it.description = desc.get(i, "")
            out.append(it)
        return out

    def equip_stats(self, e):
        """{stat: bonus} of an equipment record: its modifier's first number for the stats it marks, the second for the
        others (a record that marks none gives the second to all five)."""
        up, down = self.layout.stat_bonus[e["statMod"]]
        got = {k: up if e["stats"] & bit else down for k, bit in STAT_BITS.items()}
        return {k: v for k, v in got.items() if v}

    def descriptions(self):
        """{item id: text} of the items the menu shows a description for."""
        first = self.layout.described
        texts = self.img.texts("itemDescription")
        index = self.img.read("itemDescriptionIndex")
        return {i: texts[k] for i, k in zip(first, index) if k < len(texts)}

    # --- spells and attacks -----------------------------------------------------------------
    def attack_names(self, ram=None):
        """[name] of attacks 0-191 as the battle's own routine shows them (its symbol dropped); "" for a slot without one,
        the bytes behind the last name included. ram: the state a mod's routine looks at (Layout.attack_name)."""
        codec = self.img.codec("fixedLength")
        raws = [self.layout.attack_name(i, ram) for i in range(192)]
        sizes = Counter(len(raw) for raw in raws)          # a record with a 0 in it comes out shorter: code or data, no name
        out = []
        for i, raw in enumerate(raws):
            if sizes[len(raw)] < 20:
                raw = b""
            if raw[:1] and raw[0] in (0x03, 0xFF):       # the message window's "no icon" code, before a spell's symbol
                raw = raw[1:]
            if raw[:1] and raw[0] in SPELL_ICONS:
                raw = raw[1:]
            text = self.names_reader("attackNames", i, raw) if self.names_reader else None
            if any(c in SPELL_ICONS for c in raw):
                text = ""
            elif text is None:
                text = codec.decode(raw).rstrip()
            out.append(text)
        return out

    def spells(self):
        props = self.img.read("attackProperties")
        names = self.attack_names() + self.img.texts("battleCommandNames")
        return [Spell(i, names[i] if i < len(names) else "", p) for i, p in enumerate(props)]

    def spell_lists(self):
        """{list: {"initial": [spell ids], "learned": [(level, spell id)]}} (13 lists, rip names them)."""
        init = self.img.read("spellListInitial")
        learned = self.img.read("spellListLearned")
        return {k: {"initial": list(init[k]) if k < len(init) else [],
                    "learned": [(e["level"], e["spell"]) for e in learned[k]] if k < len(learned) else []}
                for k in range(max(len(init), len(learned)))}

    def class_spell_lists(self):
        """{class id: (white, black, summon list or None)}."""
        return self.layout.class_spell_lists()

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

    def world_squares(self):
        """The battle group of every 32 x 32 square of the worlds: 64 over the ground, 16 under it, 4 on the moon."""
        at = self.rip.to_file(self.layout.place["worldBattle"])
        return self.data[at:at + 84]

    def chests(self):
        """{(map 0-383, index): {"x", "y", "type", "switch", "item" or "gp", "battle"}} from the map triggers. As the field
        code has it (field/field.asm 0083FD, trigger.asm 0098D3): a map owns as many chests as its number in the treasure
        switches (property byte 12) is below the next map's, and they are the first of its trigger list, which two maps
        may share. switch: the chest's bit in $12A0, 256 more for maps 256 up. A monster box's battle is 0x1C0 + n, on maps
        256 up 0x1E0 + n."""
        lo, _ = self.rip.span("mapProperties")
        rec = R.num(self.rip.spec("mapProperties")["itemLength"])
        first = [self.data[lo + rec * m + rec - 1] for m in range(384)]
        ptr, base = (self.rip.to_file(self.layout.place[k]) for k in ("mapTriggers1.ptr", "mapTriggers1"))
        out = {}
        for m in range(383):
            for n in range((first[m + 1] - first[m]) & 0xFF):
                at = base + self.img.word(ptr + 2 * m) + 5 * n
                r = self.data[at:at + 5]
                if r[2] != 0xFE:                   # the count of the last map of a world means nothing: not a chest
                    continue
                c = {"x": r[0], "y": r[1], "type": r[3] >> 6, "switch": first[m] + n + (m & 0x100)}
                if r[3] & 0x80:
                    c["item"] = r[4]
                else:
                    c["gp"] = (r[4] & 0x7F) * (1000 if r[4] & 0x80 else 10)
                if r[3] & 0x40:
                    c["battle"] = 0x1C0 + (m >> 8 << 5) + (r[3] & 0x1F)
                out[m, n] = c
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

    def actor_ids(self):
        """The actor ids of the character records' slots (the record's first byte: the id that picks a level table and a
        set of start equipment), in slot order."""
        return [c["props"]["initEquip"] + 1 for c in self.characters()]

    def levels(self):
        """{actor id: {"at": address, "start": level, "rows": {level: {exp, hp, mp, gains}}}}: what the level-up routine
        reads to take each of actor_ids() from a level to the next. start: the level the actor's record starts at (rows
        below it may be another table's). gains is {stat: gain}; from level 70 on it is a list of 8 of them, one picked at
        random. exp is what the next level takes; hp and mp the gain (hp plus up to an eighth more)."""
        low = self.rip.spec("LevelUpPropLow")["assembly"]
        low = low["assembly"] if low.get("type") == "array" else low
        out = {}
        for slot, actor in enumerate(self.actor_ids()):
            start = self.characters()[slot]["props"]["level"]
            if actor in out:
                out[actor]["start"] = min(start, out[actor]["start"])
                continue
            try:
                at, first = self.layout.level_row(actor, 1)
            except LayoutError as e:
                out[actor] = {"at": None, "start": start, "rows": {}, "problem": str(e)}
                continue
            rows = {}
            for level in range(1, LAST_ROW + 2):
                a, raw = self.layout.level_row(actor, level)
                if a != at + ROW * (min(level, LAST_ROW) - 1):
                    raise LayoutError(f"level tables: actor {actor} level {level} reads {a:06X}, not a row of {at:06X}")
                f = R.props(low, raw)
                rows[level] = {"exp": f["exp"], "hp": f["hp"], "mp": f["mp"], "gains": level_gains(raw[0])}
            behind = self.layout.bytes(at + ROW * LAST_ROW, GAINS)
            rows[LAST_ROW + 1]["gains"] = [level_gains(b) for b in behind]
            out[actor] = {"at": at, "start": start, "rows": rows}
        return out

    # --- does it read like data --------------------------------------------------------------
    def doubts(self):
        """[what looks wrong] in the tables as read: a table read at the wrong place or with the wrong shape points at
        things that aren't there. Empty for the vanilla game but for its own oddities (none)."""
        out = []

        def check(what, test):
            try:
                bad = [str(x) for x in test()]
            except LayoutError:
                return                                  # not read at all: Layout.blocked says so
            if bad:
                out.append(f"{what}: {len(bad)}, e.g. {', '.join(bad[:4])}")
        named = lambda name: re.search(r"[A-Za-z0-9]", re.sub(r"\\x[0-9A-F]{2}", "", name or ""))  # noqa: E731
        items = self.name_list("itemNames")
        real = lambda i: i in self.layout.nothing or named(items[i])  # noqa: E731
        check("shops that sell a nameless item", lambda: [k for k, s in enumerate(self.shops()) if not all(map(real, s))])
        check("monsters that drop a nameless item",
              lambda: [m.id for m in self.monsters() if not all(map(real, m.drops))])
        check("chests with a nameless item", lambda: [k for k, c in self.chests().items() if not real(c.get("item", 0))])
        check("characters that start with a nameless item",
              lambda: [k for k, c in enumerate(self.characters()) if not all(real(v) for f, v in c["equip"].items() if "Count" not in f)])
        check("equipment records with an unknown element or equip row", lambda: [
            i for i, e in enumerate(self.img.read("weaponArmorProperties"))
            if e["elementStatus"] >= len(self.img.read("attackElementStatus")) or e["equipability"] >= len(self.img.read("itemEquipability"))])
        names = self.attack_names()
        check("spell lists that teach a nameless spell or go down", lambda: [
            k for k, v in self.spell_lists().items()
            if not all(named(names[s]) for _, s in v["learned"]) or [lv for lv, _ in v["learned"]] != sorted(lv for lv, _ in v["learned"])])
        check("battles with a monster that isn't there", lambda: [
            k for k, f in enumerate(self.formations()) if any(m >= 224 for m, _ in f["monsters"])])
        check("level tables whose EXP halves", lambda: [
            a for a, t in self.levels().items() if t["rows"] and any(
                t["rows"][lv]["exp"] > 2 * t["rows"][lv + 1]["exp"] for lv in range(t["start"], LAST_ROW))])
        check("chests off the map", lambda: [k for k, c in self.chests().items() if c["x"] > 0x3F or c["y"] > 0x3F])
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
            while msgs and not msgs[-1]:             # the last map's list runs into the empty bytes behind the text
                msgs.pop()
            for n, t in enumerate(msgs):
                out[("map", m, n)] = t
        return out

    def map_titles(self):
        """[text]: every title a map names. The field code counts zeros from the first title (window.asm 00B630), so the list
        is as long as the maps ask for, whatever the asset list says."""
        codec = self.img.codec(self.rip.spec("mapTitle")["assembly"].get("encoding", "nullTerminated"))
        at, out, stop = self.rip.span("mapTitle")[0], [], self.rip.span("mapProperties")[0]
        for _ in range(1 + max(p["title"] for p in self.img.read("mapProperties"))):
            end = self.data.index(b"\0", at)
            out.append(codec.decode(self.data[at:end]) if end < stop else "")       # (an unused map may ask for one too many)
            at = end + 1
        return out


# --- shared helpers -------------------------------------------------------------------------


def level_gains(byte):
    """{stat: gain} of a level-up's stat byte."""
    return {k: LEVEL_GAIN[byte & 7] for k, bit in STAT_BITS.items() if byte >> 3 & bit and LEVEL_GAIN[byte & 7]}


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
