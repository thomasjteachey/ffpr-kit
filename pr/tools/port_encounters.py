"""Port a mod random encounters (formations, packs, where packs appear) to the PR.

PR model (learned from vanilla):
  * monster_party = a formation (vanilla PR party f+1 ~ SNES formation f).
  * monster_set = a pack: 4 parties at rates 80/80/80/16 (SNES 5/16 x3, 1/16).
  * World map: the PR re-zoned the maps; areas 164-188 (WoB) / 264-297 (WoR)
    each use one set (401-425 / 451-484) that equals one SNES pack. Dungeon maps
    use map.monster_set_id. So PR locations are tied to vanilla packs, not to
    SNES zone numbers.
Port: match each PR set to its vanilla SNES pack (by enemy line-ups), find the
SNES places that used that pack, look up which pack a mod uses at those places
(majority), and refill the PR set with a mod's formations. A mod formations get new
party rows (2000 + SNES formation id) so event/boss battles, which the PR's
scripts call by party id, keep their original parties.
A PR party also holds its battle's background and music; the SNES takes the background from
the map. So a formation gets one party per look of the places it is fought (the set's own
vanilla background and music): the first at 2000 + f, the next at 4000 + 600 k + f (a seed
fought a factory formation in the Crumbling House on the factory's background with the battle
music the house doesn't play: the user's playtest, 2026-11-06). Formations 600+ (a mod's grown
table: a mod's 576-767, ff6snes.extended) have parties of their own at 30000 + 1000 k + f, since
4000 + 600 k + f would meet formation f - 600's; under 600 nothing changes (a mod's plugin reads
2000 + f and 4000 + 600 k + f).
"""
import json
import math
import os
from collections import Counter, defaultdict

import ff6snes as S
import idmap as M
import prdata as P

FORMATIONS, PACKS = 0x0F6200, 0x0F4800
ZONES = {"WoB": 0x0F5400, "WoR": 0x0F5500}  # 64 zones x 4 terrain packs
MAP_PACKS, MAPS = 0x0F5600, 416
NEW_PARTY_BASE = 2000
VARIANT_BASE, VARIANT_STRIDE = 4000, 600    # past vanilla's parties (to 3410)
EXT_FROM, EXT_BASE, EXT_STRIDE = 600, 30000, 1000   # formations 600+ (a mod's grown table): 30000 + 1000 k + f
LOOK = ("battle_background_asset_id", "battle_bgm_asset_id")


def party_ids(f, rows):
    """The parties this porter made for SNES formation f, present in `rows` (first one first)."""
    if f >= EXT_FROM:
        out = []
        while EXT_BASE + EXT_STRIDE * len(out) + f in rows:
            out.append(EXT_BASE + EXT_STRIDE * len(out) + f)
        return out
    out = [NEW_PARTY_BASE + f] if NEW_PARTY_BASE + f in rows else []
    k = 0
    while VARIANT_BASE + VARIANT_STRIDE * k + f in rows:
        out.append(VARIANT_BASE + VARIANT_STRIDE * k + f)
        k += 1
    return out


def next_party_id(f, rows, vanilla_rows):
    """The id formation f's next party takes (party_ids' order; port_chests' box copies share it)."""
    made = party_ids(f, rows)
    if f >= EXT_FROM:
        pid = EXT_BASE + EXT_STRIDE * len(made) + f
        assert pid not in vanilla_rows and f < EXT_STRIDE, f"party {pid}: vanilla's, or past the per-look range"
        return pid
    pid = NEW_PARTY_BASE + f if not made else VARIANT_BASE + VARIANT_STRIDE * (len(made) - 1) + f
    assert pid not in vanilla_rows and pid < 20000, f"party {pid}: vanilla's, or past the per-look range"
    return pid


def first_party_id(f):
    """The id formation f's first party takes (2000 + f; 30000 + f from 600): the one mod's event
    battles fight (port_monster_ext makes it where no random set needed it)."""
    return EXT_BASE + f if f >= EXT_FROM else NEW_PARTY_BASE + f

# PR formation cells form a 3x3 grid: 1-3 front column, 4-6 middle, 7-9 back;
# within a column top/middle/bottom. Approximate SNES cell centres (x, y in 8px tiles):
CELL_XY = {1: (10, 6), 2: (10, 9), 3: (10, 12), 4: (7.5, 6), 5: (7.5, 9), 6: (7.5, 12),
           7: (5, 6), 8: (5, 9), 9: (5, 12)}

# Where the PR stands a monster: it draws the picture by its bottom-centre (pr_art.pivot) at its cell's point
# moved by the party's monsterN_x/y_position. Fitted on the vanilla parties against their SNES formations
# (1143 monsters; feet = the bottom-centre of the SNES sprite's opaque box, in SNES pixels): the cells'
# points (rms 10 px across, 14 px up and down: the PR's hand-tuning) and SNES pixels per offset unit (a
# positive y_position moves a monster up). CELL_XY's top-left distances pick the cell (port_ai.party_slots
# and other slot maps match SNES slots to cells by them); these offsets then put the feet where the SNES has
# them (a tall monster at the top of a formation stood on the top cell's point with no offset, floating above
# the ground: the user's Deck screenshot, 2026-12-09).
CELL_FEET = {1: (111.9, 77.2), 2: (107.5, 113.9), 3: (101.6, 140.4), 4: (80.3, 75.6), 5: (75.1, 115.7),
             6: (69.8, 144.2), 7: (53.6, 75.5), 8: (46.8, 114.6), 9: (42.5, 140.7)}
OFFSET_PX = (0.755, -0.823)


def monster_sprites(rom):
    """A snes_sprites-like reader of rom's monster pictures (a profile's own, ff6snes.extended "sprites",
    else the mod's battle code's layout); None where it can't be read."""
    reader = S.extended(rom, "sprites")
    if reader:
        return reader
    try:
        import snes_sprites as SS
        from_code = getattr(SS, "layout_from_code", None)
        return SS.Sprites(rom, from_code(rom.data)) if from_code else SS.Sprites(rom)
    except Exception:
        return None


def feet_offsets(cell, feet):
    """(x_position, y_position) standing a monster's feet (SNES pixels) on the PR's `cell`."""
    (ax, ay), (sx, sy) = CELL_FEET[cell], OFFSET_PX
    return round((feet[0] - ax) / sx), round((feet[1] - ay) / sy)

def pr_feet(row, k):
    """Where the PR's party `row` stands slot k's feet, in SNES pixels (CELL_FEET's fit)."""
    (ax, ay), (sx, sy) = CELL_FEET[k], OFFSET_PX
    return ax + sx * int(row[f"monster{k}_x_position"]), ay + sy * int(row[f"monster{k}_y_position"])


def snes_slots(row, enemies, feet):
    """[[slot, PR monster, x, y]]: each filled slot of PR party `row` on the SNES formation member it stands
    for (same monster, nearest to where the PR stands it), x/y that member's feet on the SNES screen
    (feet(e, x, y): SNES pixels from the screen's top-left). Slots with no such member are left out."""
    members = [(M.monster(e), feet(e, x, y)) for e, x, y in enemies]
    slots = [(k, int(row[f"monster{k}"])) for k in range(1, 10) if row.get(f"monster{k}", "0") not in ("0", "")]
    pairs = sorted((math.dist(pr_feet(row, k), ft), k, i) for k, m in slots
                   for i, (mm, ft) in enumerate(members) if mm == m and ft)
    taken, used, out = set(), set(), []
    for _, k, i in pairs:
        if k in taken or i in used:
            continue
        taken.add(k)
        used.add(i)
        fx, fy = members[i][1]
        out.append([k, int(row[f"monster{k}"]), round(fx, 1), round(fy, 1)])
    return sorted(out)


# Each party's monsters' feet where the SNES draws them: an add-on drawing the SNES battle backgrounds stands
# each monster there instead of the PR's layout, which is made for the PR's own backgrounds.
# party_row fills PARTY_FEET for every party a mod's porter makes; write_party_feet saves it beside the mod's
# data as PARTY_FEET_FILE.
PARTY_FEET = {}
PARTY_FEET_FILE = "snes_party_feet.json"
PARTY_FEET_DOC = ("Each monster party's monsters' feet on the SNES screen, for add-ons drawing the SNES battle "
                  "backgrounds: parties[id] = [[slot 1-9, monster id, x, y]], x/y in SNES pixels from the "
                  "screen's top-left (256x224; a monster's feet = the bottom-centre of its picture's opaque box). "
                  "Parties not listed keep the game's layout.")


def write_party_feet(path, parties):
    """Saves {party id: snes_slots} as a party-feet file (compact JSON, ids in order)."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"_doc": PARTY_FEET_DOC, "parties": {str(k): parties[k] for k in sorted(parties)}},
                  f, separators=(",", ":"))


# Each vanilla SNES monster's opaque box (x0, y0, x1, y1, exclusive, in its sprite's tile grid; coordinates
# only): what feet() stands a monster on when the mod's image has no monster pictures (a ROM-free generator's
# input carries no graphics). The PR then draws its own picture of that monster, or a mod's new one pivoted
# to this box (pr_art.pivot), so the vanilla box is where its feet are.
VANILLA_BOXES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data",
                             "snes_monster_boxes.json")
_vanilla_boxes = None


def vanilla_box(e):
    """Vanilla SNES monster e's opaque box from VANILLA_BOXES, or None."""
    global _vanilla_boxes
    if _vanilla_boxes is None:
        try:
            with open(VANILLA_BOXES, encoding="utf-8") as f:
                _vanilla_boxes = {int(k): tuple(v) for k, v in json.load(f)["boxes"].items()}
        except (OSError, ValueError, KeyError):
            _vanilla_boxes = {}
    return _vanilla_boxes.get(e)


def write_vanilla_boxes(rom_path):
    """(dev PC, with the vanilla ROM) remakes VANILLA_BOXES."""
    import snes_sprites as SS
    sp = SS.Sprites(S.Rom(rom_path))
    boxes = {str(i): list(b) for i in range(SS.N) for b in [sp.sprite(i).bbox()] if b}
    with open(VANILLA_BOXES, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"_doc": "FF6 SNES monsters 0-383: the opaque box (x0, y0, x1, y1, exclusive) of each sprite in its "
                           "tile grid, coordinates only (tools/port_encounters.py write_vanilla_boxes).",
                   "boxes": boxes}, f, separators=(",", ":"))
    return len(boxes)



# Pincer sides. A party's monsterN_group says which side of the party a monster stands on in a pincer
# (1 the usual side, 2 the other): every vanilla pincer party of 2+ monsters has some in group 2, and they
# are the SNES formation's left half (x < 8 of its 16 tiles: 205 of 231 vanilla pincer parties match it
# exactly, the rest are the PR's hand-tuning). A party with all of them in group 1 opens a pincer with every
# monster on one side (a mod's Wasps and Fighters, party 2068: the user's Deck screenshot, 2026-11-28).
PINCER_SPLIT_X = 8


def _back_first(row, ks):
    return sorted(ks, key=lambda k: (CELL_XY[k][0], int(row.get(f"monster{k}_x_position", "0") or 0)))


def set_pincer_groups(row, candidates):
    """Sets row's monsterN_group for a pincer from the first SNES formation of `candidates` [(rom, f)] whose
    members are the party's monsters: per PR monster, as many group-2 slots as the formation has members of it
    left of PINCER_SPLIT_X, given to that monster's slots furthest back (cells 7-9, then smaller x_position).
    No formation matching (a vanilla party a mod's formation no longer fits): the back half of the layout."""
    slots = defaultdict(list)
    for k in range(1, 10):
        m = int(row.get(f"monster{k}", "0") or 0)
        if m:
            slots[m].append(k)
    members = Counter({m: len(ks) for m, ks in slots.items()})
    for rom, f in candidates:
        enemies = formation(rom, f) if f is not None else []
        if Counter(M.monster(e) for e, _, _ in enemies) == members:
            left = Counter(M.monster(e) for e, x, _ in enemies if x < PINCER_SPLIT_X)
            for m, ks in slots.items():
                for i, k in enumerate(_back_first(row, ks)):
                    row[f"monster{k}_group"] = "2" if i < left[m] else "1"
            return
    ks = _back_first(row, [k for ks in slots.values() for k in ks])
    for i, k in enumerate(ks):
        row[f"monster{k}_group"] = "2" if i < len(ks) // 2 else "1"


def one_sided(row):
    """True where a party of 2+ monsters has none in group 2 (a pincer would put them all on one side)."""
    ks = [k for k in range(1, 10) if row.get(f"monster{k}", "0") not in ("0", "")]
    return len(ks) > 1 and all(row.get(f"monster{k}_group", "1") != "2" for k in ks)


def formation_raw(rom, f):
    """Formation f's 15 bytes; past the US table's 576 from a mod image's grown table (ff6snes.extended
    "formations") when the profile registered one (b"" past its end)."""
    base = FORMATIONS
    if f >= 576:
        ext = S.extended(rom, "formations")
        if ext:
            if f >= ext[2]:
                return b""
            base = ext[0]
    return rom.data[base + 15 * f:base + 15 * f + 15]


def formation(rom, f):
    """[(SNES monster, x, y)] of formation f's members shown at the start (formation_raw: past 576 from a
    grown table). A profile can hand formations over decoded (ff6snes.extended "formation_monsters":
    {f: [(monster, x, y, shown)]}: a mod's, whose monsters are past the 9 bits a record holds)."""
    decoded = S.extended(rom, "formation_monsters")
    if decoded and f in decoded:
        return [(e, x, y) for e, x, y, shown in decoded[f] if shown]
    r = formation_raw(rom, f)
    if not r:
        return []
    return [((r[2 + s] | ((r[14] >> s & 1) << 8)), r[8 + s] >> 4, r[8 + s] & 15) for s in range(6) if r[1] >> s & 1]


def formation_ap(rom, f):
    """Formation f's magic points (the US table holds 512; past it from a grown table, else 0)."""
    if f < 512:
        return rom.data[0x1FB400 + f]
    ext = S.extended(rom, "formation_ap")
    return rom.data[ext[0] + f] if ext and f < ext[2] else 0


def pack(rom, p):
    d = rom.data
    return [int.from_bytes(d[PACKS + 8 * p + 2 * i:PACKS + 8 * p + 2 * i + 2], "little") & 0x3FF for i in range(4)]


MAP_PROPS = 0x2D8F00  # 33 bytes per map; byte 5 bit 7 = random battles enabled


def locations(rom):
    """{place: pack id} for world zone/terrain slots and dungeon maps that have random battles."""
    out = {}
    for world, base in ZONES.items():
        for z in range(64):
            for t in range(4):
                out[(world, z, t)] = rom.data[base + 4 * z + t]
    for m in range(MAPS - 1):
        if rom.data[MAP_PROPS + 33 * m + 5] & 0x80:
            out[("map", m)] = rom.data[MAP_PACKS + m]
    return out


def party_members(row):
    return tuple(sorted(int(row[f"monster{k}"]) for k in range(1, 10) if row[f"monster{k}"] != "0"))


# Encounter types. The SNES picks a battle's type at its start (C2/2E3A) from the formation's aux byte 0
# (CF5900 + 4 f; C2/3150 stores it XOR $F0 at $2F48): a set bit there disables a type, bit 4 front, 5 back,
# 6 pincer, 7 side (C2/5247 weighs the types still allowed with the table at C2/5279: side, pincer, back,
# front). The PR holds them per party as battle_pattern1-4 (front, back, pincer, side; 5 preemptive,
# 6 the PR's enemy preemptive): matched against vanilla's 576 formations, 236 random parties allow all four,
# 132 front/back/side. A mod that changes a formation's mask (e.g. the Figaro chase's two Magitek Armor,
# vanilla 34, a mod 47, aux 0x43 -> 0xE3, front only, where the PR forces a back attack; salapimp's report,
# 2026-11-28) changes what its battles may open with.
FORMATION_AUX = 0x0F5900
PATTERNS = ("front", "back", "pincer", "side")   # battle_pattern1-4


def formation_ids(rom, f):
    """Every SNES monster formation f holds, hidden slots too (formation() lists only those shown at the start)."""
    decoded = S.extended(rom, "formation_monsters")
    if decoded and f in decoded:
        return {e for e, *_ in decoded[f]}
    r = formation_raw(rom, f)
    return {r[2 + s] | ((r[14] >> s & 1) << 8) for s in range(6)} - {0x1FF} if r else set()


def encounter_mask(rom, f):
    """Formation f's allowed types, bit k = battle_pattern(k+1) (front 1, back 2, pincer 4, side 8).
    A mask allowing nothing opens as a front attack (C2/5247's sum is 0: type 0)."""
    at, size, count = S.extended(rom, "formation_flags") or (FORMATION_AUX, 4, 576)
    if not 0 <= f < count:
        return None
    m = ((rom.data[at + size * f] ^ 0xF0) >> 4) & 15
    return m or 1


def pattern_mask(row):
    return sum(1 << k for k in range(4) if row.get(f"battle_pattern{k + 1}", "0") not in ("0", ""))


GENERIC_BATTLE_SCRIPTS = {"0", "8010"}   # monster_party.script_name of plain fights (no PR battle routine)


def added_types(before, after):
    """The types `after` allows that `before` doesn't, front not counted where `before` has no pincer or side
    (their parties place monsters on both sides / around the party: the Cranes' pincer): a back attack opening
    as a front one only turns the party round (the Figaro chase)."""
    return after & ~before & ~(0 if before & 12 else 1)


def port_encounter_types(van, mod, mp, formations, log=print):
    """Each party in `formations` ({PR party: the mod's SNES formation it stands for}: the SNES AI data's map,
    port_ai.snes_ai_data) takes that formation's encounter types (battle_pattern1-4; 5-6 stay the PR's) where
    the mod's mask differs from vanilla's for the formation the party stood for in vanilla (idmap.party_formation;
    a party of the porter's own has none: the mod's mask). Where the mod kept vanilla's mask the PR's own choice
    stays (it forces a few: the Figaro chase's back attack). A mask that only takes types away always ports; one
    that adds types ports only to plain fights (no boss monster, a GENERIC_BATTLE_SCRIPTS script): a mod clears
    the mask of most of its bosses (aux 0x03: all four), but the PR's boss routines (Ultros, Wrexsoul, the
    Tentacles...) place their monsters for a front attack, so those keep the PR's (SNES_PR_DISCREPANCIES.md).
    A party whose mod formation holds none of its monsters keeps the PR's too: the map paired it by number
    with a slot the mod emptied or gave another fight (a mod's 111/117/406, empty: all four types, the mine
    cart's Mag Roaders opening as side attacks on the tracks; 2026-11-29). Returns the parties changed."""
    pf = M.party_formation()
    boss = {int(r["id"]) for r in P.Table("monster") if r.get("boss", "0") not in ("0", "")}
    ch, shown, kept, stray = set(), [], [], []
    for p, f in sorted(formations.items()):
        row = mp.rows.get(p)
        bm = encounter_mask(mod, f)
        if row is None or bm is None:
            continue
        mem = set(party_members(row))
        if mem and not mem.intersection(M.monster(e) for e in formation_ids(mod, f)):
            stray.append(p)
            continue
        vf = pf.get(p)
        if vf is not None and encounter_mask(van, vf) == bm:
            continue
        before = pattern_mask(row)
        if before == bm:
            continue
        plain = row.get("script_name", "0") in GENERIC_BATTLE_SCRIPTS and \
            not any(int(row.get(f"monster{k}", "0") or 0) in boss for k in range(1, 10))
        if added_types(before, bm) and not plain:
            kept.append(p)
            continue
        for k in range(4):
            row[f"battle_pattern{k + 1}"] = "1" if bm >> k & 1 else "0"
        if bm & 4 and one_sided(row):   # a pincer the PR's layout wasn't made for: sides from the SNES
            set_pincer_groups(row, [(mod, f), (van, vf)])
        ch.add(p)
        if len(shown) < 12:
            shown.append(f"{p} (f {f}): {'/'.join(PATTERNS[k] for k in range(4) if before >> k & 1) or '-'} -> "
                         f"{'/'.join(PATTERNS[k] for k in range(4) if bm >> k & 1)}")
    log(f"encounter types: {len(ch)} parties take the mod's" + (f"; e.g. {', '.join(shown)}" if shown else ""))
    if kept:
        log(f"  kept the PR's (the mod adds types to a boss or scripted fight): {len(kept)} parties {kept}")
    if stray:
        log(f"  kept the PR's (the mod's formation holds none of the party's monsters): {len(stray)} parties {stray}")
    return ch


class EncounterPorter:
    def __init__(self, van, bnw, tables, log):
        self.van, self.bnw, self.log = van, bnw, log
        self.mp = tables.setdefault("monster_party", P.Table("monster_party"))
        self.ms = tables.setdefault("monster_set", P.Table("monster_set"))
        self.vmp = P.Table("monster_party")
        self.changed = {"monster_party": set(), "monster_set": set()}
        self.layouts = {}
        for r in self.vmp:  # vanilla layouts by line-up
            members = party_members(r)
            if members and members not in self.layouts:
                self.layouts[members] = r

    # --- matching -----------------------------------------------------------------
    def pack_fingerprint(self, rom, p):
        return tuple(sorted(tuple(sorted(M.monster(e) for e, _, _ in formation(rom, f))) for f in pack(rom, p)))

    def set_to_pack(self):
        by_fp = defaultdict(list)
        for p in range(256):
            by_fp[self.pack_fingerprint(self.van, p)].append(p)
        out = {}
        for r in self.ms:
            fp = tuple(sorted(party_members(self.vmp[int(r[f"monster_set{k}"])]) if int(r[f"monster_set{k}"]) in self.vmp.rows
                              else () for k in range(1, 5)))
            if any(fp) and len(by_fp.get(fp, [])) == 1:
                out[int(r["id"])] = by_fp[fp][0]
        return out

    # --- new parties for mod formations -----------------------------------------------
    def feet(self, e, x, y):
        """SNES pixel where mod monster e drawn from tile (x, y) stands: the bottom-centre of its picture's
        opaque box (the vanilla monster's box where the mod's image has no picture of it); None if neither."""
        if not hasattr(self, "_boxes"):
            self._boxes, self._sprites = {}, monster_sprites(self.bnw)
        if e not in self._boxes:
            try:
                self._boxes[e] = self._sprites.sprite(e).bbox() if self._sprites else None
            except Exception:
                self._boxes[e] = None
            if not self._boxes[e]:
                self._boxes[e] = vanilla_box(e)
        b = self._boxes[e]
        return (8 * x + (b[0] + b[2]) / 2, 8 * y + b[3]) if b else None

    def party_for(self, f, template_row):
        """The party fighting formation f with the template's look (the set's background and
        music): one per formation and look."""
        look = tuple(template_row[c] for c in LOOK)
        for pid in party_ids(f, self.mp.rows):
            if tuple(self.mp.rows[pid][c] for c in LOOK) == look:
                return pid
        made = party_ids(f, self.mp.rows)
        pid = next_party_id(f, self.mp.rows, self.vmp.rows)
        if made:
            self.stats["parties for another look"] += 1
        row = self.party_row(f, template_row, pid)
        self.mp.rows[pid] = row
        self.changed["monster_party"].add(pid)
        self.stats["new parties"] += 1
        self.stats["layout copied" if self.last_layout else "layout from grid"] += 1
        return pid

    def party_row(self, f, template_row, pid):
        """A party row for formation f as the mod has it: the template's other columns (look,
        battle script, escape...), the formation's monsters on a vanilla party's hand-tuned layout
        when one has the same line-up, else each in the free grid cell nearest its SNES position;
        the formation's magic points (get_value). port_events builds its event parties with it."""
        enemies = formation(self.bnw, f)
        members = tuple(sorted(M.monster(e) for e, _, _ in enemies))
        row = dict(template_row, id=str(pid))
        layout = self.layouts.get(members)
        self.last_layout = layout
        for k in range(1, 10):
            for col, val in (("", "0"), ("_x_position", "0"), ("_y_position", "0"), ("_group", "1")):
                row[f"monster{k}{col}"] = val
        if layout:  # a vanilla formation with the same line-up: copy its hand-tuned layout
            for k in range(1, 10):
                for col in ("", "_x_position", "_y_position", "_group"):
                    row[f"monster{k}{col}"] = layout[f"monster{k}{col}"]
        else:  # place each enemy in the free grid cell nearest its SNES position, its feet where the SNES's are
            free = set(CELL_XY)
            for e, x, y in sorted(enemies, key=lambda t: (-t[1], t[2])):
                if not free:
                    break
                cell = min(free, key=lambda c: (CELL_XY[c][0] - x) ** 2 + (CELL_XY[c][1] - y) ** 2)
                free.discard(cell)
                row[f"monster{cell}"] = str(M.monster(e))
                row[f"monster{cell}_group"] = "2" if x < PINCER_SPLIT_X else "1"   # pincer side
                feet = self.feet(e, x, y)
                if feet:
                    ox, oy = feet_offsets(cell, feet)
                    row[f"monster{cell}_x_position"], row[f"monster{cell}_y_position"] = str(ox), str(oy)
        if layout and one_sided(row):   # a copied layout keeps the PR's pincer sides where it has them
            set_pincer_groups(row, [(self.bnw, f)])
        row["get_value"] = str(formation_ap(self.bnw, f))
        PARTY_FEET[pid] = snes_slots(row, enemies, self.feet)
        return row

    def port(self):
        self.stats = Counter()
        vloc, bloc = locations(self.van), locations(self.bnw)
        # a place the mod gives a pack with an empty formation holds no battles (a mod's pack 0: its
        # unused maps and its world terrains with no encounters, rate code 3): it has no say in which
        # pack a PR set takes (a mod's pack 0 had outvoted the real one in 13 sets, which kept vanilla's)
        empty = {p for p in set(bloc.values()) if any(not formation(self.bnw, f) for f in pack(self.bnw, p))}
        places = defaultdict(list)
        for place, p in vloc.items():
            places[p].append(place)
        for sid, p in self.set_to_pack().items():
            bnw_packs = Counter(bloc[pl] for pl in places.get(p, []) if pl in bloc and bloc[pl] not in empty)
            if not bnw_packs:
                self.stats["set unused on SNES maps"] += 1
                continue
            p2, votes = bnw_packs.most_common(1)[0]
            if votes * 2 < sum(bnw_packs.values()):
                self.stats["no clear BNW pack (kept)"] += 1
                continue
            new_forms = pack(self.bnw, p2)
            if any(not formation(self.bnw, f) for f in new_forms):
                self.stats["BNW pack has an empty formation (kept)"] += 1  # likely "no encounters"; never send an empty battle
                continue
            if [x for x in new_forms] == pack(self.van, p) and all(formation(self.bnw, f) == formation(self.van, f) for f in new_forms):
                self.stats["unchanged"] += 1
                continue
            srow = self.ms[sid]
            template = self.vmp[int(srow["monster_set1"])] if int(srow["monster_set1"]) in self.vmp.rows else next(iter(self.vmp))
            for k, f in enumerate(new_forms, 1):
                srow[f"monster_set{k}"] = str(self.party_for(f, template))
            self.changed["monster_set"].add(sid)
            self.stats["sets refilled"] += 1
        self.party_odds()
        self.log(f"encounters: {dict(self.stats)}")
        return self.changed

    def party_odds(self):
        """The mod's odds for a random battle's 4 parties (port_encounter_rates.party_odds: a mod 80/80/48/48 of
        256, vanilla 80/80/80/16) as the weights of the PR sets random battles use (maps' and world areas'):
        the kit's encounter hook draws 1-256 against them, the PR's own draw (1-1000) keeps its 25.6%."""
        import port_encounter_rates as R
        odds = R.party_odds(self.bnw)
        world = {int(r[c]) for r in P.Table("encount_area") for c in r if c.endswith("_monster_set")}
        maps = {int(r["monster_set_id"]) for r in P.Table("map")}
        for kind, sets in (("world", world), ("map", maps)):
            w = odds[kind]
            if tuple(w) == R.VANILLA_ODDS:
                continue
            for sid in sorted(sets):
                row = self.ms.rows.get(sid)
                if row is None or tuple(int(row[f"monster_set{k}_rate"]) for k in range(1, 5)) != R.VANILLA_ODDS \
                        or not all(int(row[f"monster_set{k}"]) for k in range(1, 5)):
                    continue
                for k in range(4):
                    row[f"monster_set{k + 1}_rate"] = str(w[k])
                self.changed["monster_set"].add(sid)
                self.stats[f"{kind} sets at the mod's party odds"] += 1
