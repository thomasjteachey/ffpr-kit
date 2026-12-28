"""Where an FF IV (SNES, US) ROM keeps its tables, asked of the ROM's own code.

A mod moves tables into added banks, gives item ids new ranges or puts a hook in front of a load. Vanilla's addresses
then still hold bytes, vanilla's old ones, and a reader that trusts them reads plausible nonsense without an error. So
nothing here is assumed: each table is found by running the game's own loader (snes_cpu) or by reading the operand of
the instruction that uses it, at vanilla's code addresses. Vanilla's ROM gives vanilla's layout through the same code.

    import ff4_layout
    ff4_layout.MapLayouts(data).cells(index, msb, under)     # a room's picture: 32 rows of 32 cells
    lay = ff4_layout.Layout(data)
    lay.parts["helmet"], lay.consumables                     # item ids: range(109, 129), range(176, 222) in vanilla
    lay.adapt(rip)                                           # the disassembly's asset list with this ROM's places
    lay.attack_name(14), lay.level_row(actor, level)         # what the ROM's own routine gives
    lay.moved, lay.notes, lay.blocked                        # {asset: (vanilla, here)}, remarks, {asset: why it can't be read}

A table's place needs a majority of the instructions that load it (SITES) to agree; with none, the asset is blocked and
reading it raises LayoutError.
"""
import copy
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snes_cpu  # noqa: E402
import snes_disasm as D  # noqa: E402

# DecodeSubTilemap (field/tilemap.asm): A = the layout byte of the map's properties; from here to the copy loop it
# works out the pointer ($3D), its bank ($06) and the length ($40) from the map's layout bit ($0FE5) and $1701, the
# world the map belongs to (0 overworld, 1 underground and moon: maps 256 and up)
ROOM_LAYOUT = (0x00FC32, 0x00FC98)


def unpack_cells(data, at, count=1024):
    """The RLE of a room layout: a byte with bit 7 set repeats its low 7 bits as often as the next byte says, plus 1."""
    cells = []
    while len(cells) < count and at < len(data):
        v = data[at]
        at += 1
        if v & 0x80:
            cells.extend([v & 0x7F] * ((data[at] if at < len(data) else 0) + 1))
            at += 1
        else:
            cells.append(v)
    return cells[:count]


class LayoutError(ValueError):
    """The ROM's code doesn't give a sensible answer: the table can't be read."""


class MapLayouts:
    """The rooms' pictures, found by the ROM's own decoder. `short` lists the layouts whose stored length is less than
    a room: the game shows whatever its buffer held, so those cells are not the room's."""

    def __init__(self, data):
        self.rom = D.Rom(data, "lorom")
        self._spans, self._cells = {}, {}
        self.short = []

    def span(self, index, msb=0, under=0):
        """(file offset, length) of layout `index` as the field code loads it for a map with the layout bit `msb`
        (map property byte 10 bit 0) in world `under` ($1701)."""
        key = index, bool(msb), bool(under)
        if key not in self._spans:
            c = snes_cpu.Cpu(self.rom)
            c.a, c.ram[0x0FE5], c.ram[0x1701] = index, int(key[1]), int(key[2])
            try:
                c.run(ROOM_LAYOUT[0], stop={ROOM_LAYOUT[1]}, limit=2000)
            except snes_cpu.Stuck as e:
                raise LayoutError(f"room layout {index}: {e}") from None
            at = self.rom.offset(c.ram[0x06] << 16 | 0x8000 + c.ram_word(0x3D) & 0xFFFF)
            size = c.ram_word(0x40)
            if at is None or c.ram_word(0x3D) >= 0x8000:
                raise LayoutError(f"room layout {index}: its pointer {c.ram[0x06]:02X}:{c.ram_word(0x3D):04X} is not in the ROM")
            self._spans[key] = at, size
        return self._spans[key]

    def cells(self, index, msb=0, under=0):
        """32 rows of 32 cells."""
        key = index, bool(msb), bool(under)
        if key not in self._cells:
            at, size = self.span(*key)
            if len(unpack_cells(self.rom.data[at:at + size], 0)) < 1024:
                self.short.append(key)
            cells = unpack_cells(self.rom.data, at)
            if len(cells) < 1024:
                raise LayoutError(f"room layout {index}: runs off the ROM at {at:06X}")
            self._cells[key] = [cells[r * 32:(r + 1) * 32] for r in range(32)]
        return self._cells[key]


# --- the data tables ------------------------------------------------------------------------------

# asset (a name ending in ".ptr": its pointer table): the instructions of vanilla's code that load it.
#   an address      LDA long,X (or long), the operand is the table's start; a hook put there is run
#   (address, d)    the same, the operand is the start + d
#   (address, bank) both > 0xFFFF: a 16-bit immediate with the start's low word, and the LDA #bank that goes with it
SITES = {
    "itemNames": (0x019034, 0x019049, 0x029E4C, 0x02A014, 0x02CB80, 0x00B041),
    "itemProperties": (0x01C4B8, 0x01C950),
    "weaponArmorProperties": ((0x038AC2, 0x038AC7), (0x038B3C, 0x038B41), (0x038F6C, 0x038F71), (0x03A176, 0x03A17B),
                              (0x03E382, 0x03E387), (0x03EB42, 0x03EB47), (0x01C25E, 6), (0x039C78, 2)),
    "itemConsumable": (0x039E9D, (0x038AFD, 0x038B02), (0x03CDB5, 0x03CDBA), (0x03EB7D, 0x03EB82), (0x01A5FE, 1)),
    "weaponSpellPower": (0x03EBDE,),
    "itemEquipability": (0x01C26A,),
    "EquipStatTbl": (0x0398AA, 0x0398B1),
    "attackElementStatus": (0x038F99, 0x03CDE3, 0x03E5BD, 0x03EA8D),
    "attackProperties": (0x039EB1, (0x038A4E, 0x038A53), (0x03B6D8, 0x03B6DD), (0x03CD9F, 0x03CDA4), (0x03E59D, 0x03E5A2),
                         (0x03EA6D, 0x03EA72), (0x03EB5F, 0x03EB64), (0x01B422, 5)),
    "spellNames": (0x02A107, 0x02A574, 0x02CBDA, (0x01B2F8, 0x01B2FE)),
    "spellListInitial": (0x15C246,),
    "spellListLearned": (0x03F111, (0x03F106, 0x03F109)),
    "battleCommandNames": (0x029D41, 0x02CB51),
    "characterBattleCommands": (0x038BA3,),
    "monsterName": (0x02A7E2,),
    "monsterProperties": (0x038FF7,),
    "monsterProperties.ptr": (0x038FEA,),
    "monsterExperience": (0x03EC9B, (0x03ECA5, 1)),
    "monsterGP": (0x038863, 0x03ECC7, (0x03886A, 1), (0x03ECD1, 1)),
    "monsterItems": (0x03ED15, 0x03E256),
    "monsterAttackDefense": (0x0394A2,),
    "monsterAgility": (0x03906F, (0x039069, 1)),
    "monsterPosition": (0x0381B9,),
    "battleProperties": (0x038103, (0x028A46, 6)),
    "battleGroup": (0x008A7E,),
    "battleGroupWorld": (0x008A12,),
    "mapBattle": (0x008A75,),
    "worldBattle": (0x008996,),
    "shopProperties": ((0x01C496, 0x01C49D),),
    "mapTriggers1": (0x0096C3, 0x009981, 0x009A42),
    "mapTriggers1.ptr": (0x009953, 0x009A34),
    "CharProp": (0x0092D6, 0x0092E7, 0x0092F8, 0x00E623),
    "CharInitEquip": (0x00E67D,),
    "eventDialog1": (0x00B2D0,),
    "eventDialog1.ptr": (0x00B1CB, (0x00B1D1, 1)),
    "eventDialog2": (0x00B2D7,),
    "eventDialog2.ptr": (0x00B1FD, (0x00B203, 1)),
    "battleDialog.ptr": (0x02C907, (0x02C90D, 1)),
    "battleMessage.ptr": (0x02CC04,),
    "statusName.ptr": (0x02A332, 0x02A520),
    "mapDialog": (0x00B1A8, 0x00B2C5),
    "mapDialog.ptr": (0x00B194, (0x00B19A, 1)),
    "mapTitle": (0x00B630, 0x00B640, 0x00B66B),
    "mapProperties": (0x0083EF,),
    "overworldTilemap": (0x00FAFA, (0x00FB03, 1)),
    "overworldTilemap.ptr": (0x00FAEC, (0x00FAF2, 1)),
    "undergroundTilemap": (0x00FB88, (0x00FB91, 1)),
    "undergroundTilemap.ptr": (0x00FB7A, (0x00FB80, 1)),
    "moonTilemap": (0x00FBD5, (0x00FBDE, 1)),
    "moonTilemap.ptr": (0x00FBC7, (0x00FBCD, 1)),
    "dteTable": (0x00B2E1, (0x00B2E9, 1)),
    "windowGraphics": ((0x018CCB, 0x018CD0), (0x0290AF, 0x0290BB)),
}
WORDS = {0x01C26A}                                  # loads that take two bytes
# code that gives a record its size, unchanged as long as the size is: asset -> (address, bytes)
SHAPES = {"itemNames": (0x01902B, "0a0a0a6543aa"), "shopProperties": (0x01C490, "1a0a0a0a"),
          "weaponArmorProperties": (0x01C258, "0a0a0aaa")}
# the bytes a hook reads before the load are the actor's record ($E5) and the like: an empty RAM is "nothing special"

# LDX #hi:lo in the menu's "can it go in this slot" checks (menu/equip.asm): the first and last id of each part
PARTS = {"weapon": 0x01BFB4, "shield": 0x01BFC5, "helmet": 0x01BFDB, "body": 0x01BFD1, "arms": 0x01BFD6}
BOWS, ARROWS = (0x01C07A, 0x01C096), (0x01C085, 0x01C08B)
# CMP # in the battle's "use an item" (03EB29): past the consumables, first consumable, first helmet, first shield
ITEM_BOUNDS = (0x03EB2B, 0x03EB2F, 0x03EB33, 0x03EB37)
FIRST_CONSUMABLE = (0x01BF80, 0x01C252)

ATTACK_NAME = (0x02CB95, frozenset({0x02CBC1, 0x02CBEC, 0x02CB9A}), 0x34C8, 0x74FD)    # start, ends, the attack, its text
LEVEL_ROW = (0x03EF01, 0x03EF40, 0x289C)           # start, end (before the random gains), the row
LEVEL_CAP = (0x03EFB0, 0x03EFB7, 0x03EFF1)         # start, "up one level", "at the cap"
LEVEL_TABLE = 0x03EF34                             # LDA [$80],Y: the row's bytes
ROW, LAST_ROW, GAINS = 5, 69, 8                    # bytes of a row; from level 70 on: row 69 and one of 8 bytes behind it
DESCRIPTION = {"first": 0x01A7BA, "end": 0x01A7BE, "base": 0x01A7C3, "index": 0x01A7C8, "text": 0x01A7CE, "banks": (0x01A7D4, 0x01A7E0)}
CLASS_LISTS = (0x0389EC, 0x03F0B2)                 # 3 spell lists a class
CLASS_NAME = 0x018FE9

SELL = {"never": (0x01C927, 0x01C92B), "never_from": 0x01C92F, "one_gil": (0x01C983, 0x01C97F)}   # CMP # in the sell menu

# The magic effects' handlers (bank 03) that treat an attack slot or an item differently: a list of compares behind
# LDA $352A (an item?) and LDA $26D2 (which). Found by the code around the compares, so a mod's shifted routine is found too.
_SLOTS = rb"((?:\xc9.\xf0.)*\xc9.)"                 # CMP #a / BEQ .. / CMP #b
EXCEPTIONS = {
    # name: (the code, which of its groups are attack slots, which are items)
    "misses_floating": (rb"\xad\x04\x27\x29\x40\xf0.\xad\x2a\x35\xd0.\xad\xd2\x26" + _SLOTS + rb"\xd0.\x60\xad\xd2\x26" + _SLOTS, 1, 2),
    "saps_undead_only": (rb"\xad\x2a\x35\xd0.\xad\xd2\x26" + _SLOTS + rb"\xd0.\xf0.\xad\xd2\x26" + _SLOTS + rb"\xd0.\xad\x40\x27\x29\x80", 1, 2),
    "fills_one_target": (rb"\xad\x2a\x35\xd0.\xad\xd2\x26" + _SLOTS + rb"\xd0.\xad\x06\x39\xc9\x01", 1, None),
    "raises_to_full": (rb"\xad\x2a\x35\xd0.\xad\xd2\x26" + _SLOTS + rb"\xf0.\xad\x16\x27", 1, None),
    "cures_all": (rb"\xad\x2a\x35\xf0.\xad\xd2\x26" + _SLOTS + rb"\xf0.\x4c..\xad\xd2\x26" + _SLOTS + rb"\xf0.\x4c", 2, 1),
}

LOAD_LONG = {0xAF, 0xBF}
# random battles: the four reads of an encounter rate (of 256 a step), and the odds of a group's eight battles
RATES = {"map": 0x008A45, "overworld": 0x008978, "underground": 0x0089B0, "moon": 0x0089E7}
RATE_ROWS = {"map": 512, "overworld": 64, "underground": 1, "moon": 1}
GROUP_ODDS = 0x008B05                              # CMP #a / BCC / INX, seven times
MOON_AI = ((0x00875A, 0x00875E), (0x008765, 0x008769))    # CMP # pairs: the maps (256 up) whose fights are the moon's
# lists of battle numbers (words, FF ends): (LDX #address, LDA #bank) or an LDA long,X
BATTLE_LISTS = {"fanfare": (0x0387D8, 0x0387DD), "still": (0x038803, 0x038808), "no_rewards": 0x03A066}
AUTO_BATTLES, AUTO_SCRIPTS, BATTLE_SONGS = 0x038954, 0x038972, 0x038225


class Layout:
    def __init__(self, data):
        self.rom = D.Rom(data, "lorom")
        self.data = self.rom.data
        self.place, self.blocked, self.notes = {}, {}, []
        self._levels = {}
        for asset, sites in SITES.items():
            try:
                self.place[asset] = self._place(asset, sites)
            except LayoutError as e:
                self.blocked[asset.removesuffix(".ptr")] = str(e)
        for asset, (at, code) in SHAPES.items():
            have = self.bytes(at, len(code) // 2).hex()
            if have != code:
                self.blocked[asset] = f"the code that sizes its records at {at:06X} is {have}, not {code}"
        self._items()
        self._descriptions()
        self.stat_bonus = self._stat_bonus()

    # --- asking the code ------------------------------------------------------------------------
    def bytes(self, at, n):
        o = self.rom.offset(at)
        return self.data[o:o + n]

    def operand(self, at, *ops, n=1):
        """The operand of the instruction at `at`, which must still be one of `ops`."""
        b = self.bytes(at, 1 + n)
        if b[0] not in ops:
            raise LayoutError(f"{at:06X}: the instruction is {b[0]:02X}, not {'/'.join(f'{o:02X}' for o in ops)}")
        return int.from_bytes(b[1:], "little")

    def loaded(self, at, x=0, a=0):
        """The ROM address a load at `at` takes its value from with X = x. A hook in its place (JSL) is run on empty
        RAM; the value it comes back with must be the byte it read last."""
        c, n = snes_cpu.Cpu(self.rom), 2 if at in WORDS else 1
        c.x, c.a = x, a
        try:
            c.run(at, stop={at + 4}, limit=2000, m8=n == 1)
        except snes_cpu.Stuck as e:
            raise LayoutError(str(e)) from None
        got = c.reads[-n][1] if len(c.reads) >= n else None
        if got is None or int.from_bytes(self.bytes(got, n), "little") != c.a & (1 << 8 * n) - 1:
            raise LayoutError(f"{at:06X}: the code there gives no byte of the ROM")
        return got

    def _site(self, site):
        """(the table's start as this load has it, whether a hook stands there)"""
        if isinstance(site, tuple) and site[1] > 0xFFFF:
            return self.operand(site[1], 0xA9) << 16 | self.operand(site[0], 0xA2, 0xA0, 0x69, n=2), False
        at, d = site if isinstance(site, tuple) else (site, 0)
        op = self.bytes(at, 1)[0]
        if op in LOAD_LONG:
            return self.operand(at, op, n=3) - d, False
        if op != 0x22:
            raise LayoutError(f"{at:06X}: the instruction is {op:02X}, no load and no hook")
        first = self.loaded(at)
        if self.loaded(at, 6) - first != 6:
            raise LayoutError(f"{at:06X}: the hook there doesn't read one table")
        return first - d, True

    def _place(self, asset, sites):
        found, bad = {}, []
        for site in sites:
            at = site[0] if isinstance(site, tuple) else site
            try:
                found[at], hooked = self._site(site)
                if hooked:
                    self.notes.append(f"{asset}: a hook at {at:06X} loads it")
            except LayoutError as e:
                bad.append(str(e))
        votes = Counter(found.values()).most_common()
        if not votes or votes[0][1] * 2 <= len(found) or len(bad) > len(found):
            raise LayoutError(f"{asset}: the code doesn't agree where it is ({', '.join(f'{k:06X} says {v:06X}' for k, v in found.items())}"
                              f"{'; ' if found and bad else ''}{'; '.join(bad)})")
        place = votes[0][0]
        for at, v in found.items():
            if v != place:
                self.notes.append(f"{asset}: read at {place:06X}, but the code at {at:06X} still reads {v:06X}")
        self.notes += [f"{asset}: {b}" for b in bad]
        if self.rom.offset(place) is None:
            raise LayoutError(f"{asset}: {place:06X} is not in the ROM")
        return place

    # --- items ----------------------------------------------------------------------------------
    def _items(self):
        """Item id ranges: parts {weapon, shield, helmet, body, arms}, consumables, bows, arrows. As in vanilla id 0 is
        bare hands and the id after the last weapon is "no armor"."""
        ends = lambda at: (lambda v: (v & 0xFF, v >> 8))(self.operand(at, 0xA2, n=2))  # noqa: E731
        lohi = {k: ends(at) for k, at in PARTS.items()}
        end, first, helmets, shields = (self.operand(at, 0xC9) for at in ITEM_BOUNDS)
        order = [lohi[k] for k in ("weapon", "shield", "helmet", "body", "arms")]
        firsts = {self.operand(at, 0xC9) for at in FIRST_CONSUMABLE} | {first, lohi["arms"][1] + 1}
        steps = [b[0] - a[1] for a, b in zip(order, order[1:])]
        if (order[0][0], steps, firsts) != (0, [2, 1, 1, 1], {first}) or (shields, helmets) != (order[1][0], order[2][0]) \
                or not first < end <= 0x100 or any(a > b for a, b in order):
            raise LayoutError("the item ids: the menu's and the battle's ranges don't fit together: "
                              f"{lohi}, consumables {sorted(firsts)}-{end}, battle's shields {shields}, helmets {helmets}")
        self.parts = {k: range(lo, hi + 1) for k, (lo, hi) in lohi.items()}
        self.weapons = self.parts["weapon"]
        self.armor = range(self.weapons.stop, first)
        self.consumables = range(first, end)
        for name, sites in (("bows", BOWS), ("arrows", ARROWS)):
            got = {ends(at) for at in sites}
            lo, hi = min(got)
            if len(got) != 1 or lo not in self.weapons or hi not in self.weapons:
                raise LayoutError(f"{name}: the menu's range checks say {got}")
            setattr(self, name, range(lo, hi + 1))
        self.nothing = (0, self.armor.start, 0xFF)        # the ids that mean "no item"

    def part(self, item):
        """'shield', 'helmet', 'body' or 'arms' of an armor id, else None."""
        return next((k for k, r in self.parts.items() if k != "weapon" and item in r), None)

    def kind(self, item):
        return "weapon" if item in self.weapons else "armor" if item in self.armor else "item"

    def _descriptions(self):
        d = DESCRIPTION
        try:
            first, end, base = self.operand(d["first"], 0xC9), self.operand(d["end"], 0xC9), self.operand(d["base"], 0xE9)
            index = self.operand(d["index"], 0xBF, n=3)
            text = self.operand(d["text"], 0xA2, n=2)
            banks = {self.operand(d["banks"][0], 0xBF, n=3) >> 16, self.operand(d["banks"][1], 0xA9)}
            if base != first or end <= first or len(banks) != 1:
                raise LayoutError(f"item descriptions: ids {first}-{end} minus {base}, text banks {sorted(banks)}")
            self.described = range(first, end)
            self.place["itemDescriptionIndex"], self.place["itemDescription"] = index, banks.pop() << 16 | text + 1
        except LayoutError as e:
            self.blocked["itemDescription"] = self.blocked["itemDescriptionIndex"] = str(e)
            self.described = range(0)

    def _stat_bonus(self):
        """[(added to the stats a piece of equipment marks, added to the others)] by its stat modifier number."""
        if "EquipStatTbl" not in self.place:
            return []
        raw = self.bytes(self.place["EquipStatTbl"], 16)
        return [tuple(b - 256 if b & 0x80 else b for b in raw[k:k + 2]) for k in range(0, 16, 2)]

    def sell_rules(self):
        """{"never": item ids the shops don't buy, "one_gil": those they pay 1 gil for}; the rest sells for half its price."""
        c = lambda at: self.operand(at, 0xC9)  # noqa: E731
        lo, hi = map(c, SELL["one_gil"])
        return {"never": {c(at) for at in SELL["never"]} | set(range(c(SELL["never_from"]), 256)), "one_gil": set(range(lo, hi))}

    def exceptions(self):
        """{name of EXCEPTIONS: (attack slots, item ids)} the magic effects' code treats differently."""
        bank, out = self.data[0x18000:0x20000], {}
        for name, (code, spells, items) in EXCEPTIONS.items():
            hits = list(re.finditer(code, bank, re.S))
            if len(hits) != 1:
                raise LayoutError(f"magic effects: {len(hits)} places compare attacks as \"{name}\" does")
            ids = lambda g: set(hits[0].group(g)[1::4]) if g else set()  # noqa: E731,B023
            out[name] = ids(spells), ids(items)
        return out

    # --- battles --------------------------------------------------------------------------------
    def encounter_rates(self):
        """{"map": rates of maps 0-511, "overworld": of its 8x8 squares, "underground", "moon": one}: the chance of 256 that a
        step brings a battle. A hook at one of the reads is run on empty RAM, and must read the table last."""
        out = {}
        for name, at in RATES.items():
            got = []
            for x in range(RATE_ROWS[name]):
                c = snes_cpu.Cpu(self.rom)
                c.x, c.a = x, 0
                try:
                    c.run(at, stop={at + 4}, limit=200)
                except snes_cpu.Stuck as e:
                    raise LayoutError(f"encounter rates ({name}): {e}") from None
                if not c.reads:
                    raise LayoutError(f"encounter rates ({name}): the code at {at:06X} reads no table")
                got.append(c.reads[-1][1])
            if got != list(range(got[0], got[0] + len(got))):
                raise LayoutError(f"encounter rates ({name}): not one table")
            out[name] = self.bytes(got[0], len(got))
        return out

    def group_odds(self):
        """The odds (of 256) of a battle group's eight battles."""
        at, last, out = GROUP_ODDS, 0, []
        for k in range(7):
            v = self.operand(at + 5 * k, 0xC9)
            out.append(v - last)
            last = v
        if min(out) <= 0:
            raise LayoutError("battle groups: the odds don't rise")
        return out + [256 - last]

    def moon_maps(self):
        """The maps whose monsters use the moon's action table, and where no side strikes first."""
        c = lambda at: self.operand(at, 0xC9)  # noqa: E731
        return {256 + m for lo, hi in MOON_AI for m in range(c(lo), c(hi))}

    def battle_lists(self):
        """{"fanfare": battles without a song of their own that get the fanfare all the same, "still": those the party doesn't
        cheer after, "no_rewards": those that give nothing}, sets of battle numbers."""
        out = {}
        for name, at in BATTLE_LISTS.items():
            at = (self.operand(at[1], 0xA9) << 16 | self.operand(at[0], 0xA2, n=2)) if isinstance(at, tuple) else self.operand(at, 0xBF, n=3)
            out[name] = set()
            while self.bytes(at, 1)[0] != 0xFF:
                out[name].add(int.from_bytes(self.bytes(at, 2), "little"))
                at += 2
                if len(out[name]) > 64:
                    raise LayoutError(f"battle list {name}: no end")
        return out

    def auto_battles(self):
        """{battle: its script's bytes} of the fights that play themselves (00 magic, 01 item, C0 up a command; FF: again from
        the start, and with two fighters the second's begins there)."""
        at, ptr = self.operand(AUTO_BATTLES, 0xBF, n=3), self.operand(AUTO_SCRIPTS, 0xBF, n=3)
        n = (ptr - at) // 2
        if not 0 < n <= 16:
            raise LayoutError(f"auto battles: {n} of them")
        words = lambda a: [int.from_bytes(self.bytes(a + 2 * i, 2), "little") for i in range(n)]  # noqa: E731
        ids, starts = words(at), words(ptr)
        ends = sorted(starts)[1:] + [self.operand(BATTLE_LISTS["fanfare"][0], 0xA2, n=2)]
        out = {}
        for b, a in zip(ids, starts):
            end = min(e for e in ends if e > a)
            if end - a > 32:
                raise LayoutError(f"auto battle {b}: a script of {end - a} bytes")
            out[b] = self.bytes(ptr & 0xFF0000 | a, end - a)
        return out

    def battle_songs(self):
        """The songs of a battle's song numbers 0-2 (3: the map's or event's goes on)."""
        return self.bytes(self.operand(BATTLE_SONGS, 0xBF, n=3), 3)

    # --- names and levels, by the ROM's own routines --------------------------------------------
    def attack_name(self, attack, ram=None):
        """The bytes the battle shows for an attack (its message window), b"" for none. ram: {address: value} of the
        state a mod's own routine looks at (a fight with names of its own)."""
        start, ends, arg, text = ATTACK_NAME
        c = snes_cpu.Cpu(self.rom)
        c.db, c.log_reads = 0x7E, False
        for at, v in (ram or {}).items():
            c.ram[at] = v
        c.ram[arg] = attack
        try:
            c.run(start, stop=ends, limit=3000)
        except snes_cpu.Stuck as e:
            raise LayoutError(f"attack names: {e}") from None
        return bytes(c.ram[text:text + 24]).split(b"\0")[0]

    def level_row(self, actor, level):
        """(ROM address, 5 bytes) of the row that takes actor (the character record's id, 1 up) from `level` to the next."""
        start, end, at = LEVEL_ROW
        c = snes_cpu.Cpu(self.rom)
        c.db, c.ram[0x1000], c.ram[0x1002] = 0x7E, actor, level
        try:
            c.run(start, stop={end}, limit=2000)
        except snes_cpu.Stuck as e:
            raise LayoutError(f"level rows: {e}") from None
        reads = [r for i, r in c.reads if i == LEVEL_TABLE]
        if len(reads) != ROW:
            raise LayoutError(f"level rows: the routine read {len(reads)} bytes, not {ROW}")
        return reads[0], bytes(c.ram[at:at + ROW])

    def level_cap(self, ram=None):
        """The level a character stops at. ram: as attack_name's."""
        start, up, stay = LEVEL_CAP
        for level in range(1, 256):
            c = snes_cpu.Cpu(self.rom)
            c.db = 0x7E
            for at, v in (ram or {}).items():
                c.ram[at] = v
            c.ram[0x1002] = level
            try:
                if c.run(start, stop={up, stay}, limit=500) == stay:
                    return level
            except snes_cpu.Stuck as e:
                raise LayoutError(f"level cap: {e}") from None
        raise LayoutError("level cap: none")

    def class_spell_lists(self):
        """{class: (list or None, x 3)}: the white, black and summon lists of each class (the low nibble of the actor
        record's second byte)."""
        at = {self.operand(a, 0xBF, n=3) for a in CLASS_LISTS}
        if len(at) != 1:
            raise LayoutError(f"spell lists by class: {', '.join(f'{a:06X}' for a in sorted(at))}")
        raw = self.bytes(at.pop(), 48)
        return {k: tuple(None if b == 0xFF else b for b in raw[3 * k:3 * k + 3]) for k in range(16)}

    def class_name_bytes(self, count=16, size=7):
        """Each class name's bytes, through the menu's own load."""
        out = []
        for k in range(count):
            at = [self.loaded(CLASS_NAME, size * k + j) for j in range(size)]
            out.append(b"".join(self.bytes(x, 1) for x in at))
        return out

    # --- the asset list with this ROM's places ----------------------------------------------------
    def adapt(self, rip):
        """rip (snes_rip.Rip) with each asset's range, pointer table and record count as this ROM's code has them; the
        same object when nothing moved. moved: {asset: (vanilla's address, this ROM's)}."""
        import snes_rip as R
        self.moved = {}
        doc = dict(rip.doc, assembly=dict(rip.doc["assembly"]))
        assets = doc["assembly"]

        def spec(name):
            if assets[name] is rip.doc["assembly"][name]:
                assets[name] = copy.deepcopy(assets[name])
            return assets[name]

        def shift(text, to):
            a, b = R.parse_range(text)
            return f"0x{to:06X}-0x{to + b - a:06X}"
        for name, place in self.place.items():
            asset, _, ptr = name.partition(".")
            if asset not in assets:
                continue
            s = assets[asset]
            old = R.parse_range(s["pointerTable"]["range"] if ptr else s["range"])[0]
            if place == old:
                continue
            s = spec(asset)
            if ptr:
                s["pointerTable"]["range"] = shift(s["pointerTable"]["range"], place)
            else:
                s["range"] = shift(s["range"], place)
                if "pointerTable" in s and not s["pointerTable"].get("isMapped"):
                    s["pointerTable"]["offset"] = f"0x{R.num(s['pointerTable']['offset']) - old + place:06X}"
                    # pointers of 16 bits: the text may be longer than vanilla's
                    s["range"] = f"0x{place:06X}-0x{place | 0xFFFF:06X}"
            self.moved[name] = old, place
        for asset, count in (("weaponArmorProperties", self.consumables.start), ("weaponSpellPower", self.weapons.stop),
                             ("itemDescriptionIndex", len(self.described))):
            s = assets[asset]
            if count != R.num(s["arrayLength"]):
                s = spec(asset)
                a, _ = R.parse_range(s["range"])
                s["arrayLength"], s["range"] = count, f"0x{a:06X}-0x{a + count * R.num(s['itemLength']) - 1:06X}"
        if "itemDescription" in self.moved:
            s, k = spec("itemDescription"), self.place["itemDescription"]
            s["range"] = f"0x{k:06X}-0x{k | 0xFFFF:06X}"
            s["arrayLength"] = 1 + max(self.bytes(self.place["itemDescriptionIndex"], len(self.described)), default=0)
        return rip if doc["assembly"] == rip.doc["assembly"] else type(rip)(doc)
