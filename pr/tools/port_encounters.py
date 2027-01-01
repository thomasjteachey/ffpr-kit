"""Port a mod random encounters (formations, packs, where packs appear) to the PR.

PR model (learned from vanilla):
  * monster_party = a formation (vanilla PR party f+1 ~ SNES formation f).
  * monster_set = a pack: 4 parties at rates 80/80/80/16 (SNES 5/16 x3, 1/16), or up to 16 (pack_draws).
  * World map: the PR re-zoned the maps; areas 164-188 (WoB) / 264-297 (WoR)
    each use one set (401-425 / 451-484) that equals one SNES pack. Dungeon maps
    use map.monster_set_id. So PR locations are tied to vanilla packs, not to
    SNES zone numbers.
Port: match each PR set to its vanilla SNES pack (by enemy line-ups), find the
SNES places that used that pack, and refill the PR set with the mod's pack when the mod gives all
of those places the same one; where it gives them different packs, each place gets a set of its own
(place sets: the kit's encounter hook fights them). A mod formations get new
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
import port_specials as P_SPECIALS   # ROM_BITS: profiles.rom_battle_bits
import prdata as P

FORMATIONS, PACKS = 0x0F6200, 0x0F4800
EVENT_PACKS = 0xF5000  # the groups event code names: 2 formations x 2 bytes
ZONES = {"WoB": 0x0F5400, "WoR": 0x0F5500}  # 64 zones x 4 terrain packs
MAP_PACKS, MAPS = 0x0F5600, 416
NEW_PARTY_BASE = 2000
PLACE_SET_BASE = 3000   # a place's own set (EncounterPorter.make_place_sets): 3001 up (the PR's end at 484, port_monster_ext's 5001 up)
ROOM_SET_BASE = 4000    # a room of the mod's own (EncounterPorter.room_sets): 4001 up
ROOM_SETS = {}          # {PR map id: its monster set}: the last port's sets for the mod's own rooms (ff6snes.own_rooms)
LAST_EVENT_GROUPS = {}  # the last port's event groups with more battles than named (EncounterPorter.event_groups), likewise
LAST_PLACE_SETS = None  # the last port's place sets (port_encounter_rates.rules writes them for the kit's hook)
VARIANT_BASE, VARIANT_STRIDE = 4000, 600    # past vanilla's parties (to 3410)
EXT_FROM, EXT_BASE, EXT_STRIDE = 600, 30000, 1000   # formations 600+ (a mod's grown table): 30000 + 1000 k + f
LOOK = ("battle_background_asset_id", "battle_bgm_asset_id")
RULES = ("script_name",)     # a party's battle routine: a tower's "magic only", say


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


def picture(sprites, i):
    """What monster i's picture is in an image (monster_sprites' reader): its place, depth, stencil and tiles, not its
    palette. None where the reader can't say."""
    try:
        return sprites.picture(i)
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
    No formation matching (a vanilla party a mod's formation no longer fits), or one with no member left of
    PINCER_SPLIT_X (it would leave the pincer one-sided): the back half of the layout."""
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
            if not left and len(enemies) > 1:
                continue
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


def formation(rom, f, *, include_hidden=False):
    """[(SNES monster, x, y)] of formation f's members, shown at the start unless include_hidden is set.
    A profile can supply decoded formations as [(monster, x, y, shown)] for an extended monster table."""
    decoded = S.extended(rom, "formation_monsters")
    if decoded and f in decoded:
        return [(e, x, y) for e, x, y, shown in decoded[f] if shown or include_hidden]
    r = formation_raw(rom, f)
    if not r:
        return []
    members = []
    for slot in range(6):
        enemy = r[2 + slot] | ((r[14] >> slot & 1) << 8)
        if r[1] >> slot & 1 or (include_hidden and enemy not in (0xFF, 0x1FF)):
            pos = r[8 + slot]
            members.append((enemy, pos >> 4, pos & 15))
    return members


def formation_ap(rom, f):
    """Formation f's magic points (the US table holds 512; past it from a grown table, else 0)."""
    if f < 512:
        return rom.data[0x1FB400 + f]
    ext = S.extended(rom, "formation_ap")
    return rom.data[ext[0] + f] if ext and f < ext[2] else 0


def pack(rom, p):
    d = rom.data
    return [int.from_bytes(d[PACKS + 8 * p + 2 * i:PACKS + 8 * p + 2 * i + 2], "little") & 0x3FF for i in range(4)]


SLOT_RATES = (80, 80, 80, 16)   # of 256: UpdateBattleGrpRng's byte against the pack's four entries


def spread_formations(rom, f):
    """The battles a marked entry stands for: its formation and those of the next three that have a monster."""
    return [f] + [g for g in range(f + 1, f + 4) if formation(rom, g)]


def pack_draws(rom, p, odds=SLOT_RATES):
    """[(formation, rate)] of every battle pack p can give (odds: the four entries', of 256). An entry with bit 15 stands for its formation or one of the
    next three, each as likely (C2/310F takes the bit off and adds a random 0-3): a pack of such entries gives sixteen
    battles, which the remaster's monster_set has room for. A next one without a monster isn't fought."""
    d, out = rom.data, []
    for i, (f, rate) in enumerate(zip(pack(rom, p), odds)):
        spread = d[PACKS + 8 * p + 2 * i + 1] & 0x80
        out.append((spread_formations(rom, f) if spread else [f], rate))
    if all(len(forms) == 1 for forms, _ in out):
        return [(forms[0], rate) for forms, rate in out]
    parts = 12 if any(len(forms) == 3 for forms, _ in out) else 4
    return [(f, rate * parts // len(forms)) for forms, rate in out for f in forms]


def set_draws(row, draws, party):
    """Put a pack's battles ([(formation, rate)]) into a monster_set row: party(formation) is its party. The rates and
    the entries past the fourth are written only where the pack or the row has any (four entries: the row's own)."""
    for k, (f, rate) in enumerate(draws, 1):
        row[f"monster_set{k}"] = str(party(f))
    if len(draws) > 4 or int(row.get("monster_set5") or 0):
        for k in range(1, 17):
            f_rate = draws[k - 1][1] if k <= len(draws) else 0
            row[f"monster_set{k}_rate"] = str(f_rate)
            if k > len(draws):
                row[f"monster_set{k}"] = "0"


MAP_PROPS = 0x2D8F00  # 33 bytes per map; byte 5 bit 7 = random battles enabled


def locations(rom):
    """{place: pack id} for world zone/terrain slots and dungeon maps that have random battles (not the rooms a mod
    made on map numbers of its own: room_sets)."""
    out, own = {}, S.reused_maps(rom)
    for world, base in ZONES.items():
        for z in range(64):
            for t in range(4):
                out[(world, z, t)] = rom.data[base + 4 * z + t]
    for m in range(MAPS - 1):
        if rom.data[MAP_PROPS + 33 * m + 5] & 0x80 and m not in own:
            out[("map", m)] = rom.data[MAP_PACKS + m]
    return out



PAIR_RANK = {"manual": 0, "chests": 1, "exits": 2, "door": 2, "door-in": 2, "layout": 3, "tiles": 4}   # snes_pr_maps "how", surest first
SNES_PR_MAPS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "snes_pr_maps.json")


GAINED_MAPS = {}  # {PR map: its SNES maps} of the last port's maps with battles only in the mod (gained_maps)
MAX_TWINS = 4    # identical vanilla packs a set may stand for (more: the empty pack's many copies, no set)
WORLD_RANK = 5    # a world cell's evidence for a set's twin: surer than tile lookalikes, after map pairs


class SetPacks(dict):
    """{PR set: vanilla pack} (EncounterPorter.set_to_pack) with .twins: {set: every identical vanilla pack its
    places use}, for a set standing for more than one."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.twins = {}

    def packs(self, sid):
        """The vanilla packs set sid stands for: its twins, else its pack (an empty set when it has none)."""
        return self.twins.get(sid) or ({self[sid]} if sid in self else set())


def packs_of(s2p, sid):
    """The vanilla packs PR set sid stands for in a set_to_pack result (a plain dict: its one pack)."""
    return s2p.packs(sid) if isinstance(s2p, SetPacks) else ({s2p[sid]} if sid in s2p else set())


def name_pairs():
    """{PR map name: {rank: [SNES maps]}} from snes_pr_maps.json (rank: PAIR_RANK, tile lookalikes 9)."""
    with open(SNES_PR_MAPS, encoding="utf-8") as fh:
        pairs = json.load(fh)["maps"]
    by_name = defaultdict(lambda: defaultdict(list))   # PR map name -> rank -> SNES maps
    for m, rows in pairs.items():
        for e in rows:
            rank = 9 if e.get("lookalike") else PAIR_RANK.get(e.get("how"), 8)
            by_name[e["pr"]][rank].append(int(m))
    return by_name


def pr_map_places(van, s2p):
    """{PR map: [SNES maps]}: the SNES maps with random battles each PR map with a monster set stands for, so
    the map fights what the mod puts there. snes_pr_maps.json's pairs for the PR map's name (its pr_id is one
    of the map rows sharing a name: a room's story states), those whose vanilla pack is the PR map's set's
    (s2p: EncounterPorter.set_to_pack), of the surest kind found (by hand, chests, exits, layout, tiles; tile
    lookalikes last); with no such pair, every SNES map of that pack. A set standing for twin packs
    (SetPacks.twins) takes the pairs of any of them; with none, the SNES maps of its own pack."""
    by_name = name_pairs()
    vpack = {where[0]: p for (kind, *where), p in locations(van).items() if kind == "map"}
    of_pack = defaultdict(list)
    for m, p in vpack.items():
        of_pack[p].append(m)
    out = {}
    for r in P.Table("map"):
        pr, sid = int(r["id"]), int(r["monster_set_id"])
        if sid <= 0:
            continue
        p = s2p.get(sid)
        ps = packs_of(s2p, sid)
        ranks = by_name.get(r["map_name"], {})
        for rank in sorted(ranks):
            found = sorted({m for m in ranks[rank] if m in vpack and (p is None or vpack[m] in ps)})
            if found:
                break
        else:
            found = sorted(of_pack.get(p, [])) if p is not None else []
        if found:
            out[pr] = found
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


_BOSSES = []


def take_formation_types(row, mod, f):
    """A party the porter makes for mod formation f opens with f's encounter types (battle_pattern1-4; 5-6 stay
    the template's): the template party it was copied from (a set's first party, an event's) stood for another
    formation, and its types let fights open as side or pincer attacks the SNES never gives them. As in
    port_encounter_types, a boss or scripted fight keeps the template's types where f's would add some, and a
    pincer gets monsters on both sides (set_pincer_groups). Returns the mask the row opens with."""
    bm = encounter_mask(mod, f)
    if bm is None:
        return pattern_mask(row)
    if not _BOSSES:
        _BOSSES.append({int(r["id"]) for r in P.Table("monster") if r.get("boss", "0") not in ("0", "")})
    plain = (row.get("script_name", "0") in GENERIC_BATTLE_SCRIPTS and
             not any(int(row.get(f"monster{k}", "0") or 0) in _BOSSES[0] for k in range(1, 10)))
    if not plain and added_types(pattern_mask(row), bm):
        return pattern_mask(row)
    for k in range(4):
        row[f"battle_pattern{k + 1}"] = "1" if bm >> k & 1 else "0"
    if bm & 4 and one_sided(row):
        set_pincer_groups(row, [(mod, f)])
    return bm


class EncounterPorter:
    def __init__(self, van, mod, tables, log):
        self.van, self.mod, self.log = van, mod, log
        self.mp = tables.setdefault("monster_party", P.Table("monster_party"))
        self.ms = tables.setdefault("monster_set", P.Table("monster_set"))
        self.vmp = P.Table("monster_party")
        self.changed = {"monster_party": set(), "monster_set": set()}
        self.map_rows = {}   # {PR map: its map.csv row} where the mod adds battles (gained_maps)
        self.spread = {}     # {PR set: the mod's pack} where it holds more than four battles (pack_draws)
        self.layouts = {}
        for r in self.vmp:  # vanilla layouts by line-up
            members = party_members(r)
            if members and members not in self.layouts:
                self.layouts[members] = r

    # --- matching -----------------------------------------------------------------
    def pack_fingerprint(self, rom, p):
        return tuple(sorted(tuple(sorted(M.monster(e) for e, _, _ in formation(rom, f))) for f in pack(rom, p)))

    def set_to_pack(self):
        """{PR set: the vanilla pack it holds} (a SetPacks: .twins = {set: the twin packs its places use}).
        A set matches the pack with the same monsters; where vanilla has identical packs (twins: the same
        monsters at different places), the set's own places decide (resolve_twins)."""
        by_fp = defaultdict(list)
        for p in range(256):
            by_fp[self.pack_fingerprint(self.van, p)].append(p)
        out, twins = SetPacks(), {}
        for r in self.ms:
            fp = tuple(sorted(party_members(self.vmp[int(r[f"monster_set{k}"])]) if int(r[f"monster_set{k}"]) in self.vmp.rows
                              else () for k in range(1, 5)))
            if not any(fp):
                continue
            cands = by_fp.get(fp, [])
            if len(cands) == 1:
                out[int(r["id"])] = cands[0]
            elif 1 < len(cands) <= MAX_TWINS:
                twins[int(r["id"])] = cands
        if twins:
            self.resolve_twins(twins, out)
        return out

    def resolve_twins(self, twins, out):
        """Sets whose vanilla pack has identical twins ({set: twin packs}) get the twin their places use, into
        out (a SetPacks). A PR map's places are its SNES maps by name (pr_map_places' ranking, the surest kind
        with a twin), a world cell's the twin in its SNES zone and terrain group (the ground's group:
        port_encounter_rates.foot_groups; every group where it's unknown). A set's pack is the twin most of its
        places use; out.twins keeps every twin it uses. Where a twin group has as many sets as twins, each set
        takes its own: the surest evidence keeps a twin, and a set with none of its own takes the one left
        (the PR's Umaro's Cave: sets 225 and 226 are twins 167 and 168; map 496, Umaro's den, pairs with no
        SNES map of 168 by name, which is SNES map 283's)."""
        import port_encounter_rates as R
        vloc = locations(self.van)
        vpack = {where[0]: p for (kind, *where), p in vloc.items() if kind == "map"}
        names = name_pairs()
        votes, surest = {s: Counter() for s in twins}, {}
        for r in P.Table("map"):
            sid = int(r["monster_set_id"])
            if sid not in twins:
                continue
            ranks = names.get(r["map_name"], {})
            for rank in sorted(ranks):
                found = [vpack[m] for m in ranks[rank] if vpack.get(m) in twins[sid]]
                if found:
                    votes[sid].update(found)
                    surest[sid] = min(surest.get(sid, 99), rank)
                    break
        feet = R.foot_groups(self.van, out)
        for world, name in ((1, "WoB"), (2, "WoR")):
            for i, ft, sid in R.world_cells(world):
                if sid not in twins:
                    continue
                z = (i // 256 // 32) * 8 + (i % 256) // 32
                g = feet.get(world, {}).get(ft)
                for g in ([g] if g is not None else range(4)):
                    p = vloc.get((name, z, g))
                    if p in twins[sid]:
                        votes[sid][p] += 1
                        surest[sid] = min(surest.get(sid, 99), WORLD_RANK)
        groups = defaultdict(list)
        for sid, cands in twins.items():
            groups[tuple(cands)].append(sid)
        for cands, sids in groups.items():
            one_each = len(sids) == len(cands)
            claimed, got = {}, {}                      # twin -> the set that has it; set -> its pack
            for sid in sorted(sids, key=lambda s: (surest.get(s, 99), s)):
                v = votes[sid]
                mine = [p for p in v if not (one_each and p in claimed)]
                if not mine:
                    continue
                got[sid] = min(mine, key=lambda p: (-v[p], p))
                for p in mine:
                    claimed.setdefault(p, sid)
                if len(mine) > 1:
                    out.twins[sid] = set(mine)
            left = [p for p in cands if p not in claimed]
            rest = [s for s in sids if s not in got]
            if one_each and len(left) == 1 and len(rest) == 1:
                got[rest[0]] = left[0]
            out.update(got)

    # --- new parties for a mod formations -----------------------------------------------
    def vanilla_pictures(self):
        """{picture: the first vanilla monster that has it}."""
        if not hasattr(self, "_pictures"):
            van = monster_sprites(self.van)
            self._pictures = {key: j for j in reversed(range(384)) if (key := picture(van, j))}
        return self._pictures

    def box(self, e):
        """Mod monster e's picture's opaque box: vanilla_box of the vanilla monster whose picture it is (measured from
        the mod's image, a ROM-free generator's input gave a boss drawn as another monster its own old box: that
        input has the graphics entries, not the pictures), else measured from the mod's image, else vanilla monster
        e's. A profile whose seed shows other pictures than the image's says by which box each monster is drawn
        (ff6snes.extended "monster_boxes", {monster: box}): pictures pivoted to a box (pr_art.pivot) stand by that one."""
        given = S.extended(self.mod, "monster_boxes")
        if given is not None:
            return given.get(e)
        if not hasattr(self, "_boxes"):
            self._boxes, self._sprites = {}, monster_sprites(self.mod)
        if e not in self._boxes:
            try:
                j = self.vanilla_pictures().get(picture(self._sprites, e))
                self._boxes[e] = vanilla_box(j) if j is not None else None
                if not self._boxes[e]:
                    self._boxes[e] = self._sprites.sprite(e).bbox() if self._sprites else None
            except Exception:
                self._boxes[e] = None
            if not self._boxes[e]:
                self._boxes[e] = vanilla_box(e)
        return self._boxes[e]

    def feet(self, e, x, y):
        """SNES pixel where mod monster e drawn from tile (x, y) stands: the bottom-centre of its picture's
        opaque box (the vanilla monster's box where the mod's image has no picture of it); None if neither."""
        b = self.box(e)
        return (8 * x + (b[0] + b[2]) / 2, 8 * y + b[3]) if b else None

    def lineups(self):
        """{sorted PR monster line-up: the mod's first formation fighting it} (formations 0-575)."""
        if not hasattr(self, "_lineups"):
            self._lineups = {}
            for f in range(576):
                members = tuple(sorted(M.monster(e) for e, _, _ in formation(self.mod, f)))
                if members:
                    self._lineups.setdefault(members, f)
        return self._lineups

    def refit_changed_art(self, tables, n=384):
        """Stand each monster the mod draws with another shape on its SNES feet, in every party (vanilla's and
        the made ones): a party's place for a monster is the PR's hand-tuning for its vanilla picture. A mod's
        Purple-D (vanilla's Storm Dragon, a wide flier on the top row) drawn as the tall Blue Dragon kept that
        place and hung off the screen's top (the user's Deck screenshot, 2026-12-19). A monster counts when its
        PR picture changed (monster_asset_id) and the mod's SNES sprite's box isn't vanilla's (a recolor of its
        own shape keeps its place). Run after every porter that makes parties. -> {"monster_party": ids}."""
        mon, vmon = tables.get("monster") or P.Table("monster"), P.Table("monster")
        moved = {}
        for e in range(n):
            m = M.monster(e)
            row, vrow = mon.rows.get(m), vmon.rows.get(m)
            if not row or not vrow or row["monster_asset_id"] == vrow["monster_asset_id"]:
                continue
            b, v = self.box(e), vanilla_box(e)
            # more than a tile wider/narrower or taller/shorter: another shape, not a touch-up
            if b and v and (abs((b[2] - b[0]) - (v[2] - v[0])) > 8 or abs((b[3] - b[1]) - (v[3] - v[1])) > 8):
                moved[m] = e
        changed = set()
        if not moved:
            self.log("encounters: no monster drawn with another shape (no party refitted)")
            return {"monster_party": changed}
        pf = M.party_formation()
        notes = []
        for pid, row in self.mp.rows.items():
            if not any(row.get(f"monster{k}", "0") in {str(m) for m in moved} for k in range(1, 10)):
                continue
            slots = PARTY_FEET.get(pid)
            if slots is None and pid in pf:
                slots = snes_slots(row, formation(self.mod, pf[pid]), self.feet)
            slots = list(slots or ())
            placed = {s[0] for s in slots}
            if any(int(row.get(f"monster{k}", "0") or 0) in moved and k not in placed for k in range(1, 10)):
                # the mod fights this line-up in another formation and left the party's own one empty (a mod's
                # dragons: Purple-D 367 -> 389, Silver-D, Gold-D): the mod's formation with the same line-up
                f2 = self.lineups().get(party_members(row))
                if f2 is not None:
                    slots += [s for s in snes_slots(row, formation(self.mod, f2), self.feet) if s[0] not in placed]
            # a slot no formation of the mod's places keeps the PR's place: a guess from the boxes alone (the picture
            # drawn from vanilla's tile) put a mod's Shemp 71 px over the ground where the PR's place looks right
            for k, m, fx, fy in slots:
                if m not in moved:
                    continue
                x, y = feet_offsets(k, (fx, fy))
                old = (row[f"monster{k}_x_position"], row[f"monster{k}_y_position"])
                if old != (str(x), str(y)):
                    row[f"monster{k}_x_position"], row[f"monster{k}_y_position"] = str(x), str(y)
                    changed.add(pid)
                    notes.append(f"{pid} slot {k} monster {m}: {old[0]},{old[1]} -> {x},{y}")
        self.changed["monster_party"] |= changed
        self.log(f"encounters: {len(moved)} monsters drawn with another shape; {len(notes)} places refitted on "
                 f"their SNES feet ({'; '.join(notes[:12])}{', ...' if len(notes) > 12 else ''})")
        return {"monster_party": changed}

    def party_for(self, f, template_row, alike=None):
        """The party fighting formation f with the template's look (the set's background and
        music): one per formation and look. alike: the columns a party must share with the template to be taken
        (LOOK; with RULES where the battle's own rules matter too)."""
        alike = alike or LOOK
        look = tuple(template_row[c] for c in alike)
        for pid in party_ids(f, self.mp.rows):
            if tuple(self.mp.rows[pid][c] for c in alike) == look:
                return pid
        made = party_ids(f, self.mp.rows)
        pid = next_party_id(f, self.mp.rows, self.vmp.rows)
        if made:
            self.stats["parties for another look"] += 1
        row = self.party_row(f, template_row, pid)
        if row.get("not_escape") != "3" and "run" in P_SPECIALS.ROM_BITS:
            # running away as the formation's monsters say (SNES byte 19 bit 3, as port.port_escape), not as the
            # template's party: a mod's Cultists' Tower mages could not be run from, its Pug could (audit 2026-12-18)
            norun = any(self.mod.data[0x0F0000 + 32 * e + 19] & 0x08 for e, _, _ in formation(self.mod, f))
            row["not_escape"] = "2" if norun else "0"
        self.mp.rows[pid] = row
        self.changed["monster_party"].add(pid)
        self.stats["new parties"] += 1
        self.stats["layout copied" if self.last_layout else "layout from grid"] += 1
        return pid

    def note_feet(self, pid, f):
        """PARTY_FEET for a party another porter copied for formation f (port_chests.on_ground)."""
        PARTY_FEET[pid] = snes_slots(self.mp.rows[pid], formation(self.mod, f), self.feet)

    def party_row(self, f, template_row, pid, *, include_hidden=False):
        """A party row for formation f as the mod has it: the template's other columns (look,
        battle script, escape...), the formation's monsters on a vanilla party's hand-tuned layout
        when one has the same line-up, else each in the free grid cell nearest its SNES position;
        the formation's magic points (get_value). An AI-hosted fight can include its hidden
        members so they have assets, positions and targetable data ready when revealed."""
        enemies = formation(self.mod, f, include_hidden=include_hidden)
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
            set_pincer_groups(row, [(self.mod, f)])
        take_formation_types(row, self.mod, f)   # the formation's own types, not the template's
        row["get_value"] = str(formation_ap(self.mod, f))
        PARTY_FEET[pid] = snes_slots(row, enemies, self.feet)
        return row

    def namesakes(self):
        """The remaster's own parties that fight another monster of the same name and look where the SNES formation
        has a row of its own (party 486, the first fight at Narshe with Terra: three of the ordinary soldier, row 2,
        for the SNES's 377, row 378). In the unmodified game the two rows hold different numbers and nobody notices;
        a mod that gives either monster other numbers has to meet the SNES's. The rows keep their places."""
        monsters = P.Table("monster").rows
        same = lambda a, b: all(monsters[a][c] == monsters[b][c] for c in ("mes_id_name", "monster_asset_id"))
        record = lambda rom, e: (rom.data[0x0F0000 + 32 * e:0x0F0000 + 32 * e + 32])
        for pid, f in sorted(M.party_formation().items()):
            if pid not in self.vmp.rows or pid not in self.mp.rows:
                continue
            row = self.mp.rows[pid]
            have = {k: int(row[f"monster{k}"]) for k in range(1, 10) if int(row[f"monster{k}"])}
            want = Counter(M.monster(e) for e, _, _ in formation(self.mod, f))
            if len(have) != sum(want.values()) or have != {k: int(self.vmp[pid][f"monster{k}"]) for k in have}:
                continue
            left, stand_ins = want - Counter(have.values()), Counter(have.values()) - want
            put = {}
            for k, old in have.items():
                if not stand_ins[old]:
                    continue
                new = next((m for m in sorted(left.elements()) if m in monsters and old in monsters and same(old, m)), None)
                if new is None:
                    break
                stand_ins[old] -= 1
                left[new] -= 1
                put[k] = (old, new)
            if not put or any(stand_ins.values()):
                continue    # nobody stands in, or the remaster's fight is another one: as it is
            if not any(record(self.mod, pr - 1) != record(self.van, pr - 1) for pair in put.values() for pr in pair):
                continue
            for k, (_, new) in put.items():
                row[f"monster{k}"] = str(new)
            self.changed["monster_party"].add(pid)
            self.stats["the SNES's own monsters for namesakes"] += 1

    def same_as_vanilla(self, p, q):
        """True when the mod's pack q fights what vanilla's pack p does (the PR's own set needs no change)."""
        draws = pack_draws(self.mod, q)
        return draws == pack_draws(self.van, p) and all(formation(self.mod, f) == formation(self.van, f) for f, _ in draws)

    def template(self, sid):
        """The vanilla party whose look (background, music) PR set sid's new parties take: its vanilla first party."""
        if not hasattr(self, "_vms"):
            self._vms = P.Table("monster_set")
        vrow = self._vms.rows.get(sid) or self.ms[sid]
        return self.vmp[int(vrow["monster_set1"])] if int(vrow["monster_set1"]) in self.vmp.rows else next(iter(self.vmp))

    def fill(self, sid, srow, q, background=None):
        """Set row srow's parties: the mod's pack q with the look of PR set sid's vanilla parties (on another
        background row where the place has one of its own)."""
        template = self.template(sid)
        if background:
            template = dict(template, battle_background_asset_id=background)
        self.give(srow, q, lambda f: self.party_for(f, template))
        self.changed["monster_set"].add(int(srow["id"]))

    def give(self, row, q, party):
        """The mod's pack q as set row's battles."""
        draws = pack_draws(self.mod, q)
        set_draws(row, draws, party)
        self.spread.pop(int(row["id"]), None)
        if len(draws) > 4:
            self.spread[int(row["id"])] = q
            self.stats["sets with more than four battles"] += 1

    def make_place_sets(self, s2p, vloc, bloc, empty):
        """Each place's own set where its PR set doesn't hold the mod's pack there. -> {"world": {world: {zone:
        {PR set: set}}}, "maps": {PR map: {PR set: set}}}: on a world map (1 WoB, 2 WoR) a cell's PR set in the
        SNES zone the kit's hook counts the party in, on another map the map's set. The set is the one refilled
        with that pack on the same look, else a new one (PLACE_SET_BASE + n: the PR set's row, weights and look,
        the mod's pack's parties). Where a world cell's set's vanilla pack fills several terrain groups of its
        zone and the mod gives those groups different packs, the cell's ground picks the group (foot_groups).
        A map the mod gave another battle background (port_backdrops.map_look) has a set on it, its pack the same or
        not (the world's backgrounds go by the ground, not by the set)."""
        import port_backdrops
        import port_encounter_rates as R
        mine, made = {}, []                          # (pack, look) -> set holding it; the sets made
        for sid, q in self.refilled.items():
            mine.setdefault((q, self.look(sid)), sid)
        out = {"world": {}, "maps": {}}

        def set_for(sid, q, background=None):
            key = (q, self.look(sid, background))
            if key not in mine:
                new = PLACE_SET_BASE + 1 + len(made)
                if new in P.Table("monster_set").rows:
                    raise ValueError(f"monster set {new} would overwrite one of the game's")
                row = dict(self.ms[sid], id=str(new))
                self.fill(sid, row, q, background)
                self.ms.rows[new] = row
                mine[key] = new
                made.append(new)
                self.stats["place sets made"] += 1
            return mine[key]

        def wanted(sid, q, p, background=None):
            """The set a place with PR set sid (vanilla's pack p there) fights for the mod's pack q; None: its own."""
            if q is None or q in empty:
                return None
            if background and background != self.look(sid)[0]:
                self.stats["maps on the mod's own background"] += 1
                return set_for(sid, q, background)
            if sid in self.refilled:
                return None if self.refilled[sid] == q else set_for(sid, q)
            return None if self.same_as_vanilla(p, q) else set_for(sid, q)

        feet = R.foot_groups(self.van, s2p)
        for w, name in ((1, "WoB"), (2, "WoR")):
            for i, ft, sid in R.world_cells(w):
                if sid not in s2p:
                    continue
                z = (i // 256 // 32) * 8 + (i % 256) // 32
                p = s2p[sid]
                twins = packs_of(s2p, sid)
                groups = [g for g in range(4) if vloc.get((name, z, g)) in twins]
                qs = {bloc.get((name, z, g)) for g in groups} - empty
                if not groups or not qs:
                    continue
                if len(qs) > 1:
                    g = feet.get(w, {}).get(ft)
                    if g not in groups:
                        self.stats["world cells: ground's group unknown (kept)"] += 1
                        continue
                    qs, groups = {bloc.get((name, z, g))}, [g]
                here = {vloc[(name, z, g)] for g in groups}   # the twin this place has (vanilla's pack here)
                to = wanted(sid, next(iter(qs)), p if p in here else min(here))
                if to is None:
                    continue
                by_set = out["world"].setdefault(w, {}).setdefault(z, {})
                if by_set.setdefault(sid, to) != to:
                    self.stats["world cells: one set two packs in a zone (first kept)"] += 1
        for pr, snes in pr_map_places(self.van, s2p).items():
            sid = int(P.Table("map").rows[pr]["monster_set_id"])
            qs = {bloc.get(("map", m)) for m in snes}
            if len(qs) > 1:
                self.stats["maps: SNES maps disagree (kept)"] += 1
                self.log(f"encounters: PR map {pr} stands for SNES maps {snes} with packs {sorted(qs, key=str)}: kept its set {sid}")
                continue
            vps = {vloc.get(("map", m)) for m in snes}
            p = next(iter(vps)) if len(vps) == 1 and vps <= (packs_of(s2p, sid) or vps) else s2p.get(sid)
            if p is None:
                self.stats["maps: vanilla pack unknown (kept)"] += 1
                continue
            grounds = {port_backdrops.map_look(self.van, self.mod, m) for m in snes}
            if len(grounds) > 1:
                self.log(f"encounters: PR map {pr} stands for SNES maps {snes} on different backgrounds: kept its own")
            to = wanted(sid, next(iter(qs)), p, next(iter(grounds)) if len(grounds) == 1 else None)
            if to is not None:
                out["maps"][pr] = {sid: to}
        self.gained_maps(set_for, bloc, empty)
        if S.extended(self.mod, "place_sets_in_maps"):
            # a mod whose plugin leaves random battles to the game (no encounter hook): a map's own set is its map.csv
            # row's (a world zone's still needs the hook)
            import snes_rooms
            for pr, by_set in out["maps"].items():
                self.map_rows[pr] = snes_rooms.counts_steps(dict(P.Table("map").rows[pr],
                                                                 monster_set_id=str(next(iter(by_set.values())))))
        self.stats["places with their own set"] = sum(len(b) for z in out["world"].values() for b in z.values()) + len(out["maps"])
        global LAST_PLACE_SETS
        LAST_PLACE_SETS = out
        return out

    def gained_maps(self, set_for, bloc, empty):
        """Rooms with random battles only in the mod: a PR map with no monster set whose surest SNES maps by
        name (name_pairs) all have battles in the mod and none in vanilla, with one pack, gets a set of that
        pack (set_for: the look of a set on a map of its asset, else of its area, else the background the mod gives the
        room, where the profile registers its table: port_backdrops) and its map.csv row the set
        (self.map_rows; GAINED_MAPS: {PR map: its SNES maps}, for the rates)."""
        import port_backdrops
        import port_encounter_rates as R
        names = name_pairs()
        maps = P.Table("map")
        by_asset, by_area = defaultdict(list), defaultdict(list)
        for r in maps:
            if int(r["monster_set_id"]) > 0:
                by_asset[r["asset_name"]].append(r)
                by_area[r["area_id"]].append(r)
        music = Counter(self.look(int(x["monster_set_id"]))[1] for v in by_asset.values() for x in v)
        common = [x for v in by_asset.values() for x in v
                  if self.look(int(x["monster_set_id"]))[1] == music.most_common(1)[0][0]]
        self.map_rows = {}
        GAINED_MAPS.clear()
        reused = set(S.reused_maps(self.mod))
        for r in maps:
            if int(r["monster_set_id"]) > 0 or r["map_name"] not in names:
                continue
            ranks = names[r["map_name"]]
            if reused & set(ranks[min(ranks)]):
                continue             # the mod keeps another room under the SNES map's number: room_sets
            snes = sorted(set(ranks[min(ranks)]))
            gained = [m for m in snes if R.enabled(self.mod, m) and not R.enabled(self.van, m)]
            if not gained:
                continue
            qs = {bloc.get(("map", m)) for m in snes}
            if len(gained) < len(snes) or len(qs) > 1 or not qs - empty - {None}:
                self.stats["maps: battles only in the mod, mixed (left off)"] += 1
                self.log(f"encounters: PR map {r['id']} ({r['map_name']}) stands for SNES maps {snes}, battles only in "
                         f"the mod at {gained} (packs {sorted(qs, key=str)}): left without")
                continue
            like = by_asset.get(r["asset_name"]) or by_area.get(r["area_id"]) or []
            grounds = {port_backdrops.map_look(self.van, self.mod, m) for m in snes}
            if not like:             # no look to take: the background the mod gives the room, the commonest music
                grounds = {port_backdrops.room_row(self.mod, m) for m in snes}
                like = common if None not in grounds else []
            like = sorted(like, key=lambda x: int(x["id"]))
            if not like:
                self.stats["maps: battles only in the mod, no look (left off)"] += 1
                self.log(f"encounters: PR map {r['id']} ({r['map_name']}): battles only in the mod at {snes}, no map "
                         f"of its asset or area has a set to take the look from: left without")
                continue
            sid = set_for(int(like[0]["monster_set_id"]), next(iter(qs)), next(iter(grounds)) if len(grounds) == 1 else None)
            self.map_rows[int(r["id"])] = dict(r, monster_set_id=str(sid), subtract_steps=like[0]["subtract_steps"])
            GAINED_MAPS[int(r["id"])] = snes
            self.stats["maps: battles only in the mod (given a set)"] += 1
            self.log(f"encounters: PR map {r['id']} ({r['map_name']}) = SNES maps {snes}, battles only in the mod "
                     f"(pack {next(iter(qs))}): set {sid}, look of map {like[0]['id']}")

    def room_sets(self, empty, s2p):
        """A monster set for each room a mod's room step made (ff6snes.own_rooms) that has battles: the mod's pack
        there, with the look and battle rules of the set the source room has, on the battle background the mod gave
        the map (ground for a source room without battles too). A formation whose music carries on from the
        field (formation flags byte 3 bit 7) gets no battle song, as the PR's own have none. The sets are in ROOM_SETS
        ({PR map id: set}) for whoever writes the rooms' map.csv rows, and the rooms in GAINED_MAPS for their
        encounter rate."""
        import port_encounter_rates as R
        import port_monster_ext as X
        ROOM_SETS.clear()
        rooms = {m: r for m, r in S.own_rooms(self.mod).items() if R.enabled(self.mod, m)}
        if not rooms:
            return
        looks, maps, made = X.Looks(), {r["map_name"]: r for r in reversed(list(P.Table("map")))}, {}
        plain = next(int(r["monster_set_id"]) for r in P.Table("map") if int(r["monster_set_id"]) > 0 and
                     self.template(int(r["monster_set_id"]))["script_name"] in GENERIC_BATTLE_SCRIPTS)
        of_pack = {}
        for sid in sorted(s2p):
            for p in packs_of(s2p, sid):
                of_pack.setdefault(p, sid)
        for m, room in sorted(rooms.items()):
            q = self.mod.data[MAP_PACKS + m]
            if q in empty or any(not formation(self.mod, f) for f in pack(self.mod, q)):
                continue
            ground = looks.map_background(self.mod, m)
            for pr, source in room["pr"]:
                if source:
                    sid = int(maps[source]["monster_set_id"])
                else:                   # drawn from a lookalike: the set of the vanilla pack fought in the room itself
                    sid = of_pack.get(self.van.data[MAP_PACKS + room["source"]], 0) if R.enabled(self.van, room["source"]) else 0
                template = dict(self.template(sid if sid > 0 else plain))
                if ground and (sid <= 0 or looks.map_background(self.van, room["source"]) != ground):
                    template["battle_background_asset_id"] = ground
                key = (q, sid > 0) + tuple(template[c] for c in LOOK + RULES)
                if key not in made:
                    new = made[key] = ROOM_SET_BASE + 1 + len(made)
                    if new in P.Table("monster_set").rows:
                        raise ValueError(f"monster set {new} would overwrite one of the game's")
                    row = self.ms.rows[new] = dict(self.ms[sid if sid > 0 else plain], id=str(new))

                    def party(f):
                        music = self.mod.data[FORMATION_AUX + 4 * f + 3] >> 4
                        song = "0" if music & 8 else template["battle_bgm_asset_id"] if sid > 0 else \
                            looks.music.get(music, looks.default_music)
                        return self.party_for(f, dict(template, battle_bgm_asset_id=song), LOOK + RULES)

                    self.give(row, q, party)
                    self.changed["monster_set"].add(new)
                    self.stats["sets for the mod's own rooms"] += 1
                ROOM_SETS[pr] = made[key]
                GAINED_MAPS[pr] = [m]

    def look(self, sid, background=None):
        t = self.template(sid)
        return (background or t[LOOK[0]], *(t[c] for c in LOOK[1:]))

    def port(self):
        self.stats = Counter()
        vloc, bloc = locations(self.van), locations(self.mod)
        # a place the mod gives a pack with an empty formation holds no battles (a mod's pack 0: its
        # unused maps and its world terrains with no encounters, rate code 3): it has no say in which
        # pack a PR set takes (a mod's pack 0 had outvoted the real one in 13 sets, which kept vanilla's)
        empty = {p for p in set(bloc.values()) if any(not formation(self.mod, f) for f in pack(self.mod, p))}
        places = defaultdict(list)
        for place, p in vloc.items():
            places[p].append(place)
        # A PR set stands for one vanilla pack, which may be used at several SNES places; the mod may give those
        # places different packs. Each place whose pack the set doesn't hold gets a set of its own (place_sets: the
        # kit's encounter hook fights the place's set). Where the places differ, the shared set holds the pack most
        # of them use (ties: the lowest pack), only for a game without the kit's hook (a port with no plugin, the
        # PR's own encounters): its places decide nothing for the others. Before 2026-12-10 that majority was all
        # every place got: a mod's packs at two places of a shared set lost a 2-2 tie and were fought nowhere.
        s2p = self.set_to_pack()
        self.refilled = {}
        for sid, p in s2p.items():
            mod_packs = Counter(bloc[pl] for q in s2p.packs(sid) for pl in places.get(q, []) if pl in bloc and bloc[pl] not in empty)
            if not mod_packs:
                self.stats["set unused on SNES maps"] += 1
                continue
            p2 = min(mod_packs, key=lambda q: (-mod_packs[q], q))
            if len(mod_packs) > 1:
                self.stats["places differ (a set per place; the shared set: the most used)"] += 1
            if self.same_as_vanilla(p, p2):
                self.stats["unchanged"] += 1
                continue
            self.fill(sid, self.ms[sid], p2)
            self.refilled[sid] = p2
            self.stats["sets refilled"] += 1
        self.namesakes()
        self.place_sets = self.make_place_sets(s2p, vloc, bloc, empty)
        self.room_sets(empty, s2p)
        self.party_odds()
        self.event_groups()
        self.log(f"encounters: {dict(self.stats)}")
        return self.changed

    def event_groups(self):
        """{PR party a scene starts: [the parties it may be, each as likely]} for the mod's marked event groups (the
        same bit 15, on the two formations of a group event code names; vanilla marks none). The PR's scripts name
        the parties of vanilla's two formations, so each stands for its place in the group, and the kit's
        SnesEncounters draws when a script starts it. The new parties keep the scene's look and battle script."""
        global LAST_EVENT_GROUPS
        LAST_EVENT_GROUPS = out = {}
        d, parties = self.mod.data, defaultdict(list)
        for g in range(256):
            for i in range(2):
                a = EVENT_PACKS + 4 * g + 2 * i
                f = int.from_bytes(d[a:a + 2], "little")
                if f & 0x8000 and f & 0x7FFF < 576:
                    was = int.from_bytes(self.van.data[a:a + 2], "little") & 0x7FFF
                    parties[was].append((g, f & 0x7FFF))
        if not parties:
            return out
        for pid, was in sorted(M.party_formation().items()):
            entries = parties.get(was)
            if not entries or pid not in self.vmp.rows:
                continue
            if len({f for _, f in entries}) > 1:
                self.log(f"  event groups {[g for g, _ in entries]} hold party {pid}'s fight in more than one way: as the scene names it")
                continue
            f, row = entries[0][1], self.mp.rows[pid]
            same = formation(self.mod, f) == formation(self.van, was)
            out[pid] = list(dict.fromkeys(pid if g == f and same else self.party_for(g, row, LOOK + RULES)
                                          for g in spread_formations(self.mod, f)))
        self.stats["event battles drawn from more than one"] = len(out)
        return out

    def party_odds(self):
        """The mod's odds for a random battle's 4 parties (port_encounter_rates.party_odds: a mod 80/80/48/48 of
        256, vanilla 80/80/80/16) as the weights of the PR sets random battles use (maps' and world areas'):
        the kit's encounter hook draws 1-256 against them, the PR's own draw (1-1000) keeps its 25.6%."""
        import port_encounter_rates as R
        odds = R.party_odds(self.mod)
        world = {int(r[c]) for r in P.Table("encount_area") for c in r if c.endswith("_monster_set")}
        maps = {int(r["monster_set_id"]) for r in P.Table("map")}
        made = getattr(self, "place_sets", None) or {}
        world |= {s for z in made.get("world", {}).values() for by_set in z.values() for s in by_set.values()}
        maps |= {s for by_set in made.get("maps", {}).values() for s in by_set.values()}
        maps |= {int(r["monster_set_id"]) for r in self.map_rows.values()}   # sets given rooms the mod adds battles to
        maps |= set(ROOM_SETS.values())
        for kind, sets in (("world", world), ("map", maps)):
            w = odds[kind]
            if tuple(w) == R.VANILLA_ODDS:
                continue
            for sid in sorted(sets):
                row = self.ms.rows.get(sid)
                if row is not None and (sid in self.spread or int(row.get("monster_set5") or 0)):
                    # sixteen battles: the mod's odds for the entry each came from (the PR's own row: every fourth)
                    rates = [r for _, r in pack_draws(self.mod, self.spread[sid], w)] if sid in self.spread else \
                        [w[k % 4] for k in range(16) if int(row[f"monster_set{k + 1}"])]
                    for k, rate in enumerate(rates, 1):
                        row[f"monster_set{k}_rate"] = str(rate)
                    self.changed["monster_set"].add(sid)
                    self.stats[f"{kind} sets at the mod's party odds"] += 1
                    continue
                if row is None or tuple(int(row[f"monster_set{k}_rate"]) for k in range(1, 5)) != R.VANILLA_ODDS \
                        or not all(int(row[f"monster_set{k}"]) for k in range(1, 5)):
                    continue
                for k in range(4):
                    row[f"monster_set{k + 1}_rate"] = str(w[k])
                self.changed["monster_set"].add(sid)
                self.stats[f"{kind} sets at the mod's party odds"] += 1
