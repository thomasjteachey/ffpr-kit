"""A FF6 SNES mod's own songs for the kit's SNES music player, for any mod (kit tool; pr/MODDING.md
"SNES music player", pr/docs/porter.md "Songs and art").

    python tools/snes_music.py drivers MOD.sfc                   # where the mod's sound driver keeps its tables
    python tools/snes_music.py port MOD.sfc --out DIR             # the song pack + what plays where (no port)

    import snes_music as SM
    drivers = SM.find_drivers(rom)                 # every copy of FF6's driver loader in the ROM
    got = SM.read(rom, drivers[0])                 # {"songs", "samples", "count"} (tools/snes_songs.py's form)
    summary = SM.port(out_dir, mod, vanilla, log)  # port.py's step: pack, bgm.json, song_bgm.json

**Where the tables are.** FF6's sound code (C5) copies a song to the SPC with long-operand readers, e.g.
`LDA $C53E96,X` for the song pointers. A mod that moves a table rewrites that operand, the way
tools/snes_tables.py finds moved game tables; a mod that copies the whole driver (one mod's second driver
in bank 43) has the same readers again at another place. So every reader is looked for by the code around
it (the operand masked), anywhere in the ROM: readers at the same distance from vanilla's are one copy of
the driver, and their operands are its tables. Nothing is read at a fixed table address. The signatures
are a few bytes of FF6's code (READERS), so this runs without a vanilla ROM too (a mod's ROM-free
generator).

**Which songs are the mod's.** A song is one of vanilla's when its bytes are vanilla's song in the same slot
(or the same length with at most 5% of the bytes changed: a few notes fixed), or exactly vanilla's song in
any slot (a mod that moved it). Vanilla's songs keep the game's own tracks; every other song (a new song, or
a vanilla slot the mod filled with its own music) goes in the pack.

**What plays where** (`bgm.json`, PrKit/Snes BgmRules):
- `tracks`: the mod's song n has PR bgm id 1000 + n (new maps, the events' PlayBGM); a vanilla slot the mod
  filled with its own music also takes over the PR track of vanilla's song there (wherever the SNES plays
  song n, the mod's song n plays);
- `songs`: each slot's name, and `pr_bgm` for a slot holding one of vanilla's songs (the game's track plays);
- `maps`: PR rooms whose SNES map plays another song than vanilla's (data/snes_pr_maps.json's pairs, surest
  first; rooms that keep the song inherit their area's);
- `battles` / `fanfares`: monster parties whose formation plays another battle song or victory fanfare;
- `pause_songs`: the driver's list of songs that keep the song they interrupt.
`song_bgm.json` {SNES song: PR bgm id} is the same for the event translator (event_translate.use_mod_songs).

Mods' music tools read their drivers through this module
and share its map rules; each keeps only what is its own (its tracklist, names, new maps and
per-formation song tables).
"""
import argparse
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import snes_songs as SS  # noqa: E402

# FF6's driver loader's readers (US v1.0): key -> (file offset of the instruction, the 7 bytes before its operand
# (opcode last), the 2 bytes after). The operand is a table's address (song ... adsr, pause), or the song count's
# own address (count: CMP $C53C5E).
READERS = {
    "song": (0x50538, "1865e2aae220bf", "8510"),
    "inst": (0x501E2, "aa692000851cbf", "9210"),
    "brr": (0x50221, "1865e2aae220bf", "8510"),
    "loop": (0x5041B, "10e610e610187f", "9210"),
    "pitch": (0x5049B, "b900143a0aaabf", "8d42"),
    "adsr": (0x504DD, "b900143a0aaabf", "8d42"),
    "count": (0x50188, "a501c505f0e9cf", "b0e3"),
    "pause": (0x5062B, "14b010a20000bf", "300d"),
}
# The pause list's reader as a common rewrite has it, looked for near vanilla's reader in each copy: LDX #$FFFF; INX;
# LDA list,X, then BEQ (a 0-terminated list in some mods) or BMI (up to an id
# >= $80: a randomizer's music patch)
PAUSE_LONG = ("a505f012a2ffffe8bf", {"f008": "zero", "3008": "high"})
PAUSE_LIST = 0x506F9      # vanilla's pause list (C5/06F9)
TABLES = ("song", "inst", "brr", "loop", "pitch", "adsr")
QUORUM = 5               # readers that must agree on a copy of the driver (7 tables + count)
BGM_BASE = 1000          # a mod song's PR bgm id: 1000 + its song number (pr/MODDING.md: new songs)
FANFARE = 0x2F           # FF6's victory fanfare
FANFARE_TRACK = 7        # the PR's victory fanfare track (BgmRules "fanfare_track")

# game tables the rules read, at the US layout (port.py copies a moved table back: tools/snes_tables.py,
# "battle_songs" and "formation_aux" among them)
MAP_SONGS = 0x2D8F00 + 0x1C      # + map * 0x21: a map's song
MAP_SIZE = 0x21
FORM_AUX = 0xF5900               # + formation * 4: byte 3 bits 3-5 = battle song index, bit 7 = keep music;
                                 # byte 1 bit 1 = no victory fanfare
BATTLE_SONGS = 0x2BF3B           # the 8 battle songs the index picks from (C2/BF3B)
# the battle song's reader (C2/BDB7: LSR x3; TAX; LDA $C2BF3B,X; CMP #$FF): a mod that rewrote it picks its battle songs
# (and maybe reuses the fanfare bit) another way, so its formations' music isn't read
BATTLE_READER = (0x2BDB7, "29384a4a4aaabf", "c9ff")
FORMATIONS = 576


def _say(log, m):
    if log:
        log(m)


# --- the driver's tables ---------------------------------------------------------------------------------

def _operand(rom, at):
    return rom[at] | rom[at + 1] << 8 | rom[at + 2] << 16


def find_drivers(rom):
    """Every copy of FF6's driver loader in `rom` (unheadered bytes), surest first (vanilla's place first among
    equals): [{"delta": file distance from vanilla's, "pointers": {key: where the operand is (table keys), or
    "count": the count byte's address}, "readers": n found, "count": songs, "pause": the pause list's file offset}].
    Pointers are snes_songs.read_songs's `pointers` (count included)."""
    rom = SS.unheader(bytes(rom))
    votes = {}
    for key, (site, pre, post) in READERS.items():
        pre, post = bytes.fromhex(pre), bytes.fromhex(post)
        i = rom.find(pre)
        while i >= 0:
            op = i + len(pre)
            if rom[op + 3:op + 5] == post:
                votes.setdefault(op - (site + 1), {})[key] = op
            i = rom.find(pre, i + 1)
    out = []
    for delta, found in votes.items():
        if len(found) < QUORUM or not all(k in found for k in ("song", "inst", "brr")):
            continue
        ptrs = {k: found[k] for k in TABLES if k in found}
        if len(ptrs) < len(TABLES):
            continue          # a copy without its sample tables can't be read
        count = 0x100
        if "count" in found:
            ptrs["count"] = _operand(rom, found["count"])
            c = rom[SS.rom_offset(ptrs["count"])] if SS.rom_offset(ptrs["count"]) < len(rom) else 0
            count = c or 0x100
        else:
            ptrs["count"] = None
        d = {"delta": delta, "pointers": ptrs, "readers": len(found), "count": count,
             "pause": SS.rom_offset(_operand(rom, found["pause"])) if "pause" in found else None, "pause_end": "vanilla"}
        if d["pause"] is None:
            site = READERS["pause"][0] + delta
            pre = bytes.fromhex(PAUSE_LONG[0])
            i = rom.find(pre, max(0, site - 0x80), site + 0x80)
            end = PAUSE_LONG[1].get(rom[i + len(pre) + 3:i + len(pre) + 5].hex()) if i >= 0 else None
            if end:
                d["pause"], d["pause_end"] = SS.rom_offset(_operand(rom, i + len(pre))), end
        out.append(d)
    out.sort(key=lambda d: (-d["readers"], d["delta"] != 0, abs(d["delta"])))
    return out


def main_driver(rom, drivers=None):
    """The driver the field and the events play through: the copy at vanilla's place, else the surest."""
    drivers = find_drivers(rom) if drivers is None else drivers
    if not drivers:
        raise ValueError("no copy of FF6's sound driver loader found (rewritten sound code)")
    return next((d for d in drivers if d["delta"] == 0), drivers[0])


def home_driver(rom):
    """The driver at FF6's own place, by its known addresses: for data that has the driver's tables but not its code (a
    generator that runs without a ROM). A ROM whose sound code may have been moved or rewritten: main_driver."""
    rom = SS.unheader(bytes(rom))
    return {"delta": 0, "pointers": dict(SS.FF6_POINTERS), "readers": 0,
            "count": rom[SS.rom_offset(SS.FF6_POINTERS["count"])] or 0x100, "pause": PAUSE_LIST, "pause_end": "vanilla"}


def read(rom, driver, slots=None, slot_offset=0, sample_offset=0):
    """snes_songs.read_songs through a driver's own readers: {"songs", "samples", "count"}."""
    ptrs = dict(driver["pointers"])
    tables = {}
    if ptrs.get("count") is None:
        ptrs.pop("count")
        tables["count"] = driver["count"]
    elif driver["count"] == 0x100:
        tables["count"] = 0x100
    rom = SS.unheader(bytes(rom))
    got = SS.read_songs(rom, pointers=ptrs, slots=slots, slot_offset=slot_offset, sample_offset=sample_offset)
    if tables:
        got = SS.read_songs(rom, pointers=ptrs, tables=tables, slots=slots, slot_offset=slot_offset,
                            sample_offset=sample_offset)
    return got


def pause_songs(rom, driver=None):
    """The songs after which the interrupted song resumes (the driver's list, C5/06F9 in vanilla: up to 8, to the first
    id >= $80 or $00; a rewritten reader's: to its terminator, $00 or an id >= $80)."""
    rom = SS.unheader(bytes(rom))
    driver = driver or main_driver(rom)
    at = driver.get("pause")
    out = []
    if at is None:
        return out
    end = driver.get("pause_end", "vanilla")
    for b in rom[at:at + (8 if end == "vanilla" else 64)]:
        if b == 0 or (end != "zero" and b >= 0x80):
            break
        out.append(b)
    return out


# --- which songs are the mod's ---------------------------------------------------------------------------------

def same_song(a, b):
    """The same piece: equal bytes, or equal length with at most 5% of the bytes changed."""
    a, b = bytes(a), bytes(b)
    return a == b or (len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= len(a) // 20)


def identify(songs, vanilla_songs):
    """{slot: vanilla's song number it is, or None (the mod's own)} for songs {slot: {"data"}}: vanilla's song in the
    same slot (same_song), else exactly one of vanilla's songs anywhere."""
    exact = {}
    for n, s in sorted(vanilla_songs.items()):
        exact.setdefault(bytes(s["data"]), n)
    out = {}
    for slot, s in songs.items():
        v = vanilla_songs.get(slot)
        if v is not None and same_song(v["data"], s["data"]):
            out[slot] = slot
        else:
            out[slot] = exact.get(bytes(s["data"]))
    return out


def silent(song):
    """No song at all: every voice runs off the song's end (a slot left with filler)."""
    scan = SS.scan_song(song["data"])
    return bool(scan["voices"]) and len(scan["bad"]) >= len(scan["voices"])


def samples_of(songs, samples):
    used = {i for s in songs.values() for i in s["instruments"] if i}
    return {k: v for k, v in samples.items() if k in used}


# --- maps -------------------------------------------------------------------------------------------------------

MAP_PAIRS_FILE = "bc_music_maps.json"    # a generator bundle's copy of the SNES -> PR map pairs (bundle_data)


def map_pairs():
    """{SNES map id (str): [{"pr_id": PR map id, "cross", "how", "coverage"}, ...]}: tools/snes_maps.py's
    table (data/snes_pr_maps.json with its hand-confirmed pairs first; less its lookalikes: a tiles/layout pair
    whose PR room is another place's, like Mobliz's inn on Thamasa's, or another room of the same basement), or a
    generator bundle's compact copy beside this file ([pr_id, cross, how, coverage] per pair; older copies' bare
    ids or manual flag still read)."""
    path = os.path.join(HERE, MAP_PAIRS_FILE)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        out = {}
        for k, v in d.items():
            out[k] = [{"pr_id": e} if isinstance(e, int) else
                      {"pr_id": e[0], "cross": bool(e[1]), "coverage": e[3],
                       "how": e[2] if isinstance(e[2], str) else ("manual" if e[2] else "")}
                      for e in v]
        return out
    if not os.path.exists(os.path.join(ROOT, "data", "snes_pr_maps.json")):
        return None
    import snes_maps as SM
    return {str(m): [dict(mt._asdict()) for mt in ms if mt.pr_id is not None and not getattr(mt, "lookalike", False)]
            for m, ms in SM.table().items()}


# how surely a pair is right, by how snes_maps found it (data/snes_pr_maps.json "_source"): hand-confirmed; by chest
# contents or by following exits; by vanilla's doors from a pair; by the layouts alone (many interiors share one); an
# event copy of another map's layout
HOW_RANK = {"manual": 0, "chests": 1, "exits": 1, "door": 2, "door-in": 2, "tiles": 3, "layout": 4}


def pair_rank(e):
    """How surely a PR map is this SNES map's room, for a PR map two SNES maps share (lower first): by how the pair
    was found (HOW_RANK), then by how much of the room matched."""
    return (HOW_RANK.get(e.get("how"), 5), -(e.get("coverage") or 0.0))


def same_world(cands):
    """A PR map's pairs [(rank, SNES map, entry)] less its cross pairs (snes_maps' "cross": the SNES map one world's
    alone, the PR map the other's alone, as each side's nearest world map by doors says) that a pair of the PR map's
    own world, found structurally (hand-confirmed, chests, exits, doors) and at least as surely, outweighs. The world
    tag is a hint (the airship isn't a door; Figaro Castle's basement is nearest the World of Ruin by its cave, though
    both worlds use it), so cross pairs stay when the PR map's only same-world pairs are lookalike layouts (the
    World of Balance basement, like its World of Ruin twin, takes the mod's basement song); World of Ruin Mobliz and
    Kohlingen, paired by exits with both SNES towns, take only the World of Ruin town's (seed 1234567890: the mod changed
    only the World of Balance towns')."""
    same = [c[0][0] for c in cands if not c[2].get("cross")]
    if not same or min(same) >= HOW_RANK["tiles"]:     # lookalike layouts never outweigh a pair
        return cands
    best = min(same)
    return [c for c in cands if not c[2].get("cross") or c[0][0] < best]


def installed_bgm():
    """({PR map id: bgm_id}, {PR map id: map name}) of the PR's own map.csv."""
    import csv
    import prdata as P
    bgm, names = {}, {}
    try:
        with open(os.path.join(P.VANILLA, "master", "Assets", "GameAssets", "Serial", "Data", "Master", "map.csv"),
                  encoding="utf-8") as f:
            for r in csv.DictReader(f):
                bgm[int(r["id"])] = int(r["bgm_id"] or 0)
                names[int(r["id"])] = r["map_name"]
    except OSError:
        pass
    return bgm, names


def map_overrides(vanilla, rom, log=None, event_maps=None, graph=None):
    """PR maps whose SNES map the mod gave another song: {pr map id: {"from": [PR bgm ids], "slot": s, "snes_map"}}.
    vanilla / rom: US-layout bytes (map songs at MAP_SONGS). event_maps {SNES map: (vanilla song its entrance event
    plays, the mod's song)}: songs the map table doesn't show (a mod's event changes). graph: door_graph()'s, when the
    mod has its own copy."""
    pairs = map_pairs()
    event_maps = event_maps or {}
    if pairs is None:
        _say(log, "music: no SNES -> PR map pairs (data/snes_pr_maps.json): no area songs")
        return {}
    bgm, names = installed_bgm()
    # a PR map two SNES maps share (a town's two worlds, rooms the PR merged, lookalike layouts) plays the song of
    # the SNES map that is surest its room (pair_rank), among those the mod changed, leaving out the cross-world pairs
    # a same-world pair outweighs (same_world)
    by_pr = {}
    for sm, lst in pairs.items():
        for e in lst:
            by_pr.setdefault(e["pr_id"], []).append((pair_rank(e), int(sm), e))
    out = {}
    for pid, cands in sorted(by_pr.items()):
        cands = same_world(cands)
        got = []
        for rank, sm, e in sorted(cands, key=lambda c: (c[0], c[1])):
            a = MAP_SONGS + sm * MAP_SIZE
            if a >= len(vanilla) or a >= len(rom):
                continue
            vs, bs = vanilla[a], rom[a]
            if sm in event_maps and rom[a] == event_maps[sm][0]:
                vs, bs = event_maps[sm]
            if vs == bs:
                continue
            f = set()
            if vs in SS.FF6_SONG_PR_BGM:
                f.add(SS.FF6_SONG_PR_BGM[vs])
            if bgm.get(pid):
                f.add(bgm[pid])
            if f:
                got.append((sm, bs or -1, f))
        if not got:
            continue
        sm, slot, f = got[0]
        for sm2, slot2, f2 in got[1:]:
            if slot2 == slot:
                f |= f2
            else:
                _say(log, f"music: PR map {pid} is SNES maps {sm:#x} (slot {slot:#x}) and {sm2:#x} (slot {slot2:#x}); "
                          f"{sm:#x}'s kept (its pair is surer)")
        out[pid] = {"from": sorted(f), "slot": slot, "snes_map": sm}
    return inherit_kept(out, by_pr, vanilla, rom, bgm, names, graph if graph is not None else door_graph(), log)


def door_graph():
    """{PR map name: {PR maps its vanilla doors lead to or come from}} (snes_maps.PrDoors, from the game's extract);
    None without the extract (a mod's generator on a player's machine passes its own copy: map_overrides' graph)."""
    import snes_maps
    try:
        return snes_maps.PrDoors().graph()
    except OSError:
        return None


def inherit_kept(out, by_pr, vanilla, rom, bgm, names, graph, log=None):
    """The area songs `out` plus the rooms that keep them: on the SNES a map whose song is 0 keeps the song that
    plays (Mobliz's houses keep the mod's town song), while the PR's room names its track again (Map_20111_4: the town's
    21) and the game asks for it, so without a rule of its own it would play the game's track. A PR room with no
    rule, a track of its own (not 0: the PR keeps the song itself), and real SNES pairs that all keep the song in
    the mod's game too, takes the rule of the rooms its doors join that play that track as an area song, when they
    agree on one slot (to a fixed point: a house's back room too)."""
    if not graph:
        return out
    ids = {n: i for i, n in names.items()}

    def keeps(cands):
        for _, sm, _ in cands:
            a = MAP_SONGS + sm * MAP_SIZE
            if a >= len(vanilla) or a >= len(rom) or vanilla[a] != 0 or rom[a] != 0:
                return False
        return bool(cands)
    kept = {pid for pid, cands in by_pr.items() if pid not in out and bgm.get(pid) and keeps(cands)}
    added = 0
    while True:
        new = {}
        for pid in kept - set(out):
            b = bgm[pid]
            slots = {out[n]["slot"] for n in (ids.get(x) for x in graph.get(names.get(pid), ())) if n in out and b in out[n]["from"]}
            if len(slots) == 1:
                src = next(n for n in (ids.get(x) for x in graph.get(names.get(pid), ())) if n in out and b in out[n]["from"])
                new[pid] = {"from": [b], "slot": slots.pop(), "snes_map": out[src].get("snes_map"), "kept_from": src}
        if not new:
            break
        out.update(new)
        added += len(new)
    if added:
        _say(log, f"music: {added} PR rooms keep their area's song (SNES song 0: the song that plays)")
    return out


# --- battles ----------------------------------------------------------------------------------------------------

def formation_song(rom, f):
    """(battle song or -1 = the field song goes on, victory fanfare played) of SNES formation f (US layout)."""
    d = rom[FORM_AUX + 4 * f:FORM_AUX + 4 * f + 4]
    slot = -1 if d[3] & 0x80 else rom[BATTLE_SONGS + ((d[3] >> 3) & 7)]
    return (-1 if slot == 0xFF else slot), not bool(d[1] & 0x02)


def battle_code_kept(rom):
    """The mod reads its battle songs as vanilla does (BATTLE_READER at its place, any operand)."""
    site, pre, post = BATTLE_READER
    pre, post = bytes.fromhex(pre), bytes.fromhex(post)
    return rom[site - len(pre) + 1:site + 1] == pre and rom[site + 4:site + 6] == post


def formations(rom, vanilla, always=()):
    """PR monster party -> {"slot", "fanfare", "snes"} where the mod's formation plays another battle song (or slot is
    one of `always`) or another fanfare than vanilla's (idmap.party: the PR party that fights it)."""
    import idmap
    out = {}
    for f in range(FORMATIONS):
        if FORM_AUX + 4 * f + 4 > min(len(rom), len(vanilla)):
            break
        d, vd = rom[FORM_AUX + 4 * f:FORM_AUX + 4 * f + 4], vanilla[FORM_AUX + 4 * f:FORM_AUX + 4 * f + 4]
        table, vtable = rom[BATTLE_SONGS:BATTLE_SONGS + 8], vanilla[BATTLE_SONGS:BATTLE_SONGS + 8]
        keep, vkeep = bool(d[3] & 0x80), bool(vd[3] & 0x80)
        slot = -1 if keep else table[(d[3] >> 3) & 7]
        vslot = -1 if vkeep else vtable[(vd[3] >> 3) & 7]
        row = {"slot": slot, "fanfare": not bool(d[1] & 0x02)}
        if slot != vslot or row["fanfare"] != (not bool(vd[1] & 0x02)) or slot in always:
            row["snes"] = f
            out[idmap.party(f)] = row
    return out


# --- the port's step --------------------------------------------------------------------------------------------

def rules(songs, ident, maps, forms, pause, names=None):
    """BgmRules for a mod: songs {slot: song} (all the driver's), ident {slot: vanilla song or None}, maps
    (map_overrides), forms (formations) -> the bgm.json dict."""
    names = names or {}
    pr_of = SS.pr_bgm_to_song()
    own = sorted(s for s, v in ident.items() if v is None and s in songs)
    tracks, info = {}, {}

    def name(s):
        return names.get(s) or "song %02X" % s

    for s in own:
        tracks[str(BGM_BASE + s)] = s
        info["%X" % s] = {"name": name(s), "title": ""}
    # a vanilla slot the mod filled with its own music: the PR's tracks of vanilla's song there play it
    for b, v in sorted(pr_of.items()):
        if v in own:
            tracks.setdefault(str(b), v)

    def use(s):
        """A slot the rules name: the pack's, the game's track of the vanilla song it holds, or None (no song)."""
        if s is None or s < 0:
            return s
        if s in own:
            return s
        v = ident.get(s)
        track = SS.FF6_SONG_PR_BGM.get(v) if v is not None else None
        if track is None:
            return None
        info.setdefault("%X" % s, {"name": name(s), "title": "", "pr_bgm": track})
        return s

    out_maps, out_battles, out_fanfares, skipped = {}, {}, {}, []
    for pid, m in sorted(maps.items()):
        s = use(m["slot"])
        if s is None:
            skipped.append(m["slot"])
            continue
        rule = {"from": sorted(set(m["from"]) | ({BGM_BASE + s} if s in own else set())), "slot": s}
        out_maps[str(pid)] = rule
    for party, r in sorted(forms.items()):
        s = use(r["slot"])
        if s is None:
            skipped.append(r["slot"])
        else:
            out_battles[str(party)] = {"slot": s}
        if not r.get("fanfare", True):
            out_fanfares[str(party)] = {"slot": -1}
    doc = {"about": "What plays where (PrKit/Snes BgmRules; tools/snes_music.py): the mod's song n has PR bgm id "
                    "1000 + n; a vanilla slot the mod filled takes over that song's PR tracks; vanilla's songs stay "
                    "the game's own tracks (songs.pr_bgm).",
           "tracks": tracks, "songs": info, "maps": out_maps, "battles": out_battles, "fanfares": out_fanfares,
           "pause_songs": list(pause)}
    if 0x3B in own:      # the PR's Dancing Mad parts 2 and 3 while slot $3B plays: its conditional jump
        doc["jumps"] = [[66, 0x3B], [67, 0x3B]]
    return doc, sorted(set(x for x in skipped if x is not None))


def song_bgm(ident, songs):
    """{SNES song: PR bgm id} for the event translator: the mod's own songs 1000 + n, vanilla's their PR track."""
    out = {}
    for s in sorted(songs):
        v = ident.get(s)
        if v is None:
            out[s] = BGM_BASE + s
        elif SS.FF6_SONG_PR_BGM.get(v) is not None:
            out[s] = SS.FF6_SONG_PR_BGM[v]
    return out


def port(out_dir, mod, vanilla, log=print, names=None, resident=True):
    """The mod's songs and what plays where into out_dir (a pack the kit's player loads: SnesModMusic.Load):
    songs.json + songs.bin (the mod's own songs, their samples, the driver's resident waveforms), bgm.json
    (BgmRules), song_bgm.json. mod / vanilla: US-layout bytes (port.py's image of the mod: moved formation and map
    tables copied back). Returns a summary dict, or None when the mod's songs are all vanilla's."""
    mod, vanilla = SS.unheader(bytes(mod)), SS.unheader(bytes(vanilla))
    drivers = find_drivers(mod)
    if not drivers:
        _say(log, "music: no FF6 sound driver loader found (the mod rewrote the sound code): the game's own music")
        return None
    main = main_driver(mod, drivers)
    got = read(mod, main)
    vgot = read(vanilla, main_driver(vanilla))
    songs = got["songs"]
    junk = sorted(s for s, x in songs.items() if silent(x))
    for s in junk:
        del songs[s]
    ident = identify(songs, vgot["songs"])
    own = {s: dict(x, name=(names or {}).get(s) or "song %02X" % s) for s, x in songs.items() if ident[s] is None}
    extra = [d for d in drivers if d is not main]
    if not own:
        _say(log, f"music: {len(songs)} songs, every one vanilla's: the game's own music")
        return None
    samples = samples_of(own, got["samples"])
    os.makedirs(out_dir, exist_ok=True)
    # lookahead_patch: mfvitools' driver patch, which a mod's songs are made for (PrKit/Snes/Ff6Driver.cs); an unpatched
    # driver (a second driver's) is said by that mod's own step
    SS.write_pack(out_dir, own, samples, {"lookahead_patch": True, "echo_delay": 5,
                                          "about": "A mod's own songs (tools/snes_music.py): slot = its song number."})
    if resident:
        SS.add_resident(out_dir, SS.read_resident(mod))
    maps = map_overrides(vanilla, mod, log)
    if battle_code_kept(mod):
        forms = formations(mod, vanilla)
    else:
        forms = {}
        _say(log, "music: the mod rewrote how a battle picks its song (C2/BDB7): battles keep the game's battle music "
                  "and fanfares (a vanilla slot the mod filled still plays its song through the tracks)")
    doc, skipped = rules(songs, ident, maps, forms, pause_songs(mod, main), names)
    with open(os.path.join(out_dir, "bgm.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    table = song_bgm(ident, songs)
    with open(os.path.join(out_dir, "song_bgm.json"), "w", encoding="utf-8") as f:
        json.dump({"about": "SNES song -> PR bgm id (tools/snes_music.py): the mod's own 1000 + n, vanilla's their "
                            "track; event_translate.use_mod_songs reads it.",
                   "songs": {str(k): v for k, v in table.items()}}, f, indent=1)
    replaced = sorted(s for s in own if s in vgot["songs"])
    size = sum(len(x["data"]) for x in own.values()) + sum(len(x["brr"]) for x in samples.values())
    summary = {"songs": len(songs), "own": len(own), "replaced_vanilla_slots": len(replaced), "samples": len(samples),
               "kb": round(size / 1024), "maps": len(doc["maps"]), "battles": len(doc["battles"]),
               "fanfares": len(doc["fanfares"]), "tracks": len(doc["tracks"]), "drivers": len(drivers),
               "tables": {k: hex(SS._ptr(mod, SS.rom_offset(main["pointers"][k]))) for k in TABLES}}
    _say(log, f"music: driver tables {' '.join(f'{k} {v}' for k, v in summary['tables'].items())}, {main['count']} songs"
              + (f"; {len(extra)} more copies of the driver (deltas {', '.join(hex(d['delta']) for d in extra)}: "
                 "a mod's own commands play them, not ported blind)" if extra else ""))
    _say(log, f"music: {len(own)} of {len(songs)} songs are the mod's own ({len(replaced)} in vanilla's slots), "
              f"{len(samples)} samples, {summary['kb']} KB; {len(doc['maps'])} PR rooms play another song, "
              f"{len(doc['battles'])} parties another battle song, {len(doc['fanfares'])} no fanfare"
              + (f"; left out as no song: {' '.join('%02X' % s for s in junk)}" if junk else "")
              + (f"; no song for {' '.join('%02X' % s for s in skipped)}" if skipped else ""))
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("drivers")
    d.add_argument("rom")
    p = sub.add_parser("port")
    p.add_argument("rom")
    p.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    import ff6snes as S
    import prdata as P
    rom = S.rom_bytes(a.rom)
    if a.cmd == "drivers":
        for drv in find_drivers(rom):
            t = {k: hex(SS._ptr(rom, SS.rom_offset(drv["pointers"][k]))) for k in TABLES}
            print(f"delta {drv['delta']:#x}: {drv['readers']} readers, {drv['count']} songs, tables {t}, "
                  f"pause list {drv['pause'] and hex(drv['pause'])}")
        return 0
    import snes_tables as T
    van = S.rom_bytes(P.VANILLA_ROM)
    image, _, _ = T.follow(rom, van, T.detect(rom, van))     # moved map / formation tables, as port.py reads them
    print(port(a.out, image, van))
    return 0


if __name__ == "__main__":
    sys.exit(main())
