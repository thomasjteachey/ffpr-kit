"""The SNES tables the porter reads, and where a mod's ROM really keeps them (kit tool;
pr/docs/porter.md "Moved tables").

Every porter reads FF6's tables at the US v1.0 file offsets. A mod that moved a table (to grow it,
or to make room in an expanded ROM) is ported from what's left at the old place, usually vanilla's
data, with no error. This module finds moved tables from the game's own code: each table's
readers in vanilla (an instruction whose long operand points into the table, e.g. `LDA $CFC050,X`)
are looked up at the same place in the mod. The same operand means the table stayed; a new
operand is where the mod reads it now (the same field of the record, so the new start is the new
operand minus the field's offset); different code there means the mod rewrote that reader.

    python tools/snes_tables.py MOD.sfc [--json out.json]        # the verdict per table
    python tools/snes_tables.py MOD.sfc --table enemy_names      # one table's evidence

    import snes_tables as T
    rep = T.detect(mod_bytes, vanilla_bytes)          # {name: Verdict}
    image, followed, problems = T.follow(mod_bytes, vanilla_bytes, rep)

Verdicts: kept, moved (new start agreed by the readers), split (readers disagree: some still read
the old place), rewritten (every reader's code changed: can't tell), unreferenced (no long-operand
reader in vanilla's code banks: can't tell). Name tables also get a record-size check: the stride
whose records decode as clean menu names (`stride`), which catches a mod that lengthened its names.

`follow()` makes a US-layout image: each moved fixed-size table copied back to its vanilla offset
(read from the mod's bytes, never from the image, so tables moved into each other's old space
stay right). The porters then read the image unchanged (port.py registers it in ff6snes.MEMORY).
What it can't follow (a split, a table that grew past its vanilla space, a variable-length table, a
changed name length) is returned as a problem: port.py stops on those unless told to go on.
"""
import argparse
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snes_disasm as D  # noqa: E402

# name, file offset (US v1.0), record size, count, kind ("names" = menu text; "var" = variable-length
# data reached through a pointer table, not followable by copying), what reads it
TABLES = [
    ("char_init", 0x2D7CA0, 22, 64, "data", "ff6snes.characters"),
    ("char_names", 0x0478C0, 6, 64, "names", "ff6snes.characters, port_names"),
    ("items", 0x185000, 30, 256, "data", "ff6snes.items"),
    ("item_names", 0x12B300, 13, 256, "names", "ff6snes.items"),
    ("spells", 0x046AC0, 14, 256, "data", "ff6snes.spells"),
    ("magic_names", 0x26F567, 7, 54, "names", "ff6snes.spell_names"),
    ("esper_names", 0x26F6E1, 8, 27, "names", "ff6snes.espers, spell_names"),
    ("skill_names", 0x26F7B9, 10, 175, "names", "ff6snes.spell_names"),
    ("bushido_names", 0x0F3C40, 12, 8, "names", "port_spells"),
    ("espers", 0x186E00, 11, 27, "data", "ff6snes.espers"),
    ("enemies", 0x0F0000, 32, 384, "data", "ff6snes.enemies"),
    ("enemy_items", 0x0F3000, 4, 384, "data", "ff6snes.enemies"),
    ("enemy_names", 0x0FC050, 10, 384, "names", "ff6snes.enemies"),
    ("special_names", 0x0FD0D0, 10, 384, "names", "port_specials"),
    ("sketches", 0x0F4300, 2, 384, "data", "port_skills"),
    ("rages", 0x0F4600, 2, 256, "data", "port_effects"),
    ("dances", 0x0FFE80, 4, 8, "data", "port_dances"),
    ("shops", 0x047AC0, 9, 128, "data", "port_merchants"),
    ("morph_sets", 0x047F40, 4, 26, "data", "port_procs"),
    ("packs", 0x0F4800, 8, 256, "data", "port_encounters"),
    ("event_packs", 0x0F5000, 4, 256, "data", "port_chests"),
    ("zones_wob", 0x0F5400, 4, 64, "data", "port_encounters"),
    ("zones_wor", 0x0F5500, 4, 64, "data", "port_encounters"),
    ("map_packs", 0x0F5600, 1, 416, "data", "port_encounters"),
    ("world_rates", 0x0F5800, 1, 128, "data", "port_encounter_rates"),
    ("map_rates", 0x0F5880, 1, 128, "data", "port_encounter_rates"),
    ("formation_aux", 0x0F5900, 4, 576, "data", "port_encounters, port_veldt"),
    ("formations", 0x0F6200, 15, 576, "data", "port_encounters"),
    ("battle_songs", 0x02BF3B, 1, 8, "data", "snes_music"),
    ("ai_ptrs", 0x0F8400, 2, 384, "data", "snes_ai"),
    ("ai_data", 0x0F8700, 1, 0x3950, "var", "snes_ai"),
    ("monster_gfx", 0x127000, 5, 384, "data", "port_sprites"),
    ("ap_table", 0x1FB400, 1, 512, "data", "port.py"),
    ("exp_table", 0x2D8220, 2, 99, "data", "port.py"),
    ("chest_ptrs", 0x2D82F4, 2, 416, "data", "port_chests"),
    ("chest_data", 0x2D8634, 5, 450, "var", "port_chests"),
    ("map_props", 0x2D8F00, 33, 416, "data", "port_chests, port_encounters"),
    ("growth_hp", 0x26F4A0, 1, 98, "data", "port.py"),
    ("growth_mp", 0x26F502, 1, 98, "data", "port.py"),
    ("natural_magic", 0x2CE3C0, 2, 32, "data", "port_spells"),
    ("sprite_gfx_offs", 0x00D0F2, 2, 165, "data", "snes_mod_art"),
    ("sprite_gfx_banks", 0x00D23C, 2, 165, "data", "snes_mod_art"),
    ("char_palettes", 0x268000, 32, 9, "data", "snes_mod_art"),
    ("char_pal_index", 0x02CE2B, 1, 22, "data", "snes_mod_art"),
    ("portrait_gfx", 0x2D1D00, 0x320, 19, "data", "snes_mod_art"),
    ("portrait_pals", 0x2D5860, 32, 19, "data", "snes_mod_art"),
]
BY_NAME = {t[0]: t for t in TABLES}

# vanilla's code banks (file offsets): field C0, battle C1/C2, menus C3, world map EE
CODE = [(0x000000, 0x040000), (0x2E0000, 0x2F0000)]
LONG_READS = {0xAF, 0xBF, 0x8F, 0x9F, 0x0F, 0x1F, 0x2F, 0x3F, 0x4F, 0x5F, 0x6F, 0x7F, 0xCF, 0xDF, 0xEF, 0xFF}

# the menu font's name characters (ff6snes._NAME), padding and icons
NAME_OK = set(range(0x80, 0x100)) | {0x00}


@dataclass
class Verdict:
    name: str
    offset: int
    rec: int
    count: int
    kind: str
    state: str = "unreferenced"
    new: int = None                     # the moved table's file offset
    sites: list = field(default_factory=list)   # (site, field offset, "kept"/"moved:<off>"/"rewritten")
    changed: float = 0.0                # share of the vanilla span's bytes the mod changed
    stride: int = None                  # names: the record size that decodes best, if not rec
    notes: list = field(default_factory=list)

    @property
    def span(self):
        return self.rec * self.count

    def row(self):
        d = {"table": self.name, "state": self.state, "at": hex(self.offset), "changed": round(self.changed, 3),
             "readers": len(self.sites), "votes": dict(Counter(s[2] if not s[2].startswith("moved") else "moved"
                                                               for s in self.sites))}
        if self.new is not None:
            d["moved_to"] = hex(self.new)
        if self.stride:
            d["stride"] = self.stride
        if self.notes:
            d["notes"] = self.notes
        return d


def _rom(data):
    return D.Rom(data)          # HiROM / ExHiROM from the size: maps a mod's long operands right


def references(vanilla):
    """{table name: [(site file offset, field offset)]}: vanilla code reading each table long."""
    vrom = _rom(vanilla)
    spans = sorted((t[1], t[1] + t[2] * t[3], t[0]) for t in TABLES)
    out = {t[0]: [] for t in TABLES}
    for lo, hi in CODE:
        for i in range(lo, min(hi, len(vanilla) - 3)):
            if vanilla[i] not in LONG_READS:
                continue
            addr = vanilla[i + 1] | vanilla[i + 2] << 8 | vanilla[i + 3] << 16
            if addr >> 16 < 0xC0:
                continue
            off = vrom.offset(addr)
            if off is None:
                continue
            for s, e, name in spans:
                if s <= off < e:
                    t = BY_NAME[name]
                    # a reader indexes from the table's start (+ the field): far into the table is
                    # a fixed record read, or chance bytes that only look like an instruction
                    if off - s < max(t[2], 16):
                        out[name].append((i, off - s))
                    break
    return out


def name_score(data, start, rec, count):
    """Share of records that look like menu names at this stride (clean bytes, FF-padded or full)."""
    good = 0
    n = min(count, max(0, (len(data) - start) // rec))
    for k in range(n):
        r = data[start + k * rec:start + (k + 1) * rec]
        if r and all(b in NAME_OK for b in r[1:]) and (r[-1] == 0xFF or r[0] != 0xFF):
            good += 1
    return good / max(1, n)


def best_stride(data, start, rec, count):
    """The record size (rec-3 .. rec+6) whose records look most like names, if clearly better than rec.
    The first ~(count) records at the right stride end in padding at the same column; at a wrong one
    the padding drifts across records."""
    def aligned(r):
        n = min(count, (len(data) - start) // r)
        rows = [data[start + k * r:start + (k + 1) * r] for k in range(n)]
        if not rows:
            return 0
        # the first byte may be an icon from anywhere in the font (e.g. low tiles, 0x6B for espers)
        clean = sum(all(b in NAME_OK for b in x[1:]) for x in rows) / len(rows)
        # names are padded at the end: the last byte is padding (or a letter for a full name), and a
        # record never starts with the previous record's padding
        tail = sum(x[-1] == 0xFF for x in rows) / len(rows)
        head = sum(x[0] != 0xFF for x in rows) / len(rows)
        return clean * (0.5 * tail + 0.5 * head)

    scores = {r: aligned(r) for r in range(max(3, rec - 3), rec + 7)}
    best = max(scores, key=scores.get)
    if best != rec and scores[best] >= 0.8 and scores[best] - scores[rec] >= 0.25:
        return best, scores
    return None, scores


def detect(mod, vanilla, refs=None):
    """{table name: Verdict} for the mod's bytes against vanilla's."""
    refs = refs if refs is not None else references(vanilla)
    mrom = _rom(mod)
    out = {}
    for name, off, rec, count, kind, _ in TABLES:
        v = Verdict(name, off, rec, count, kind)
        span = rec * count
        a, b = vanilla[off:off + span], mod[off:off + span]
        v.changed = sum(x != y for x, y in zip(a, b)) / max(1, span)
        votes = Counter()
        for site, fo in refs[name]:
            if site + 4 > len(mod) or mod[site] != vanilla[site]:
                v.sites.append((site, fo, "rewritten")); continue
            addr = mod[site + 1] | mod[site + 2] << 8 | mod[site + 3] << 16
            if addr == (vanilla[site + 1] | vanilla[site + 2] << 8 | vanilla[site + 3] << 16):
                v.sites.append((site, fo, "kept")); votes["kept"] += 1; continue
            new = mrom.offset(addr)
            if new is None:                          # now reads RAM or a register: the reader changed
                v.sites.append((site, fo, "rewritten")); continue
            v.sites.append((site, fo, f"moved:{new - fo:#x}")); votes[new - fo] += 1
        moved = {k: n for k, n in votes.items() if k != "kept"}
        if not votes:
            v.state = "rewritten" if v.sites else "unreferenced"
        elif not moved:
            v.state = "kept"
        elif len(moved) == 1 and not votes["kept"]:
            v.state, v.new = "moved", next(iter(moved))
        else:
            top, n = max(moved.items(), key=lambda kv: kv[1])
            total = sum(votes.values())
            # most readers agree (a mod often leaves a stray reader, or moves a field too): moved
            v.state, v.new = ("moved" if n >= 2 and 2 * n >= total else "split"), top
            v.notes.append(f"readers disagree: {votes['kept']} read the old place, "
                           + ", ".join(f"{c} read {k:#x}" for k, c in moved.items()))
        if kind == "names":
            at = v.new if v.new is not None else off
            s, _ = best_stride(mod, at, rec, count)
            if s:
                v.stride = s
                v.notes.append(f"names at {at:#x} decode as {s}-byte records, not {rec}: the mod changed the name length")
        if v.state in ("unreferenced", "rewritten") and v.changed == 0 and _mod_is_big(mod, vanilla):
            v.notes.append("unchanged from vanilla in a mod that changed much else: check it isn't kept elsewhere")
        out[name] = v
    return out


_BIG = {}


def _mod_is_big(mod, vanilla):
    key = id(mod)
    if key not in _BIG:
        n = min(len(mod), len(vanilla))
        step = 64
        _BIG[key] = len(mod) > len(vanilla) or sum(mod[i] != vanilla[i] for i in range(0, n, step)) > n // step // 10
    return _BIG[key]


def problems(report):
    """What a port can't follow by itself: [(table, why)]."""
    out = []
    for v in report.values():
        if v.state == "split":
            out.append((v.name, "; ".join(v.notes)))
        elif v.state == "moved" and v.kind == "var":
            out.append((v.name, f"moved to {v.new:#x}: variable-length data (copying it back may not fit; "
                                "the porter that reads it needs the new place)"))
        if v.stride:
            out.append((v.name, f"record size {v.stride}, not {v.rec}: a profile layout must read it"))
    return out


def follow(mod, vanilla, report):
    """(US-layout image, [followed table names], problems): moved fixed-size tables copied back."""
    image = bytearray(mod)
    done, extra = [], []
    # where each table lives in the mod now: a copy back must not land on one of them
    live = {v.name: ((v.new, v.new + v.rec * v.count) if v.state == "moved" else (v.offset, v.offset + v.span))
            for v in report.values()}
    for v in report.values():
        if v.state == "moved" and v.kind != "var" and not v.stride:
            if v.new + v.span > len(mod):
                extra.append((v.name, f"moved to {v.new:#x}, past the ROM's end")); continue
            hit = [n for n, (s, e) in live.items() if n != v.name and s < v.offset + v.span and v.offset < e]
            if hit:
                extra.append((v.name, f"its US place now holds {', '.join(hit)}: can't copy it back"))
                continue
            image[v.offset:v.offset + v.span] = mod[v.new:v.new + v.span]
            done.append(v.name)
    return bytes(image), done, problems(report) + extra


def summary(report):
    by = Counter(v.state for v in report.values())
    lines = [", ".join(f"{n} {k}" for k, n in sorted(by.items()))]
    for v in report.values():
        if v.state in ("moved", "split") or v.stride or v.notes:
            where = f" -> {v.new:#x}" if v.new is not None else ""
            lines.append(f"  {v.name:14} {v.state:12}{where}  changed {v.changed:.0%}  "
                         f"readers {len(v.sites)}" + ("; " + "; ".join(v.notes) if v.notes else ""))
    return lines


def load(path):
    with open(path, "rb") as f:
        data = f.read()
    return data[0x200:] if len(data) % 0x8000 == 0x200 else data


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("rom")
    ap.add_argument("--vanilla", default=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "rom", "vanilla", "Final Fantasy III (USA).sfc"))
    ap.add_argument("--table")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    mod, van = load(a.rom), load(a.vanilla)
    rep = detect(mod, van)
    if a.table:
        v = rep[a.table]
        print(json.dumps(v.row(), indent=1))
        for site, fo, st in v.sites:
            print(f"  reader {D.snes_str(0xC00000 + site) if site < 0x400000 else hex(site)} +{fo}: {st}")
        return 0
    for line in summary(rep):
        print(line)
    for t, why in problems(rep):
        print(f"PROBLEM {t}: {why}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"rom": os.path.basename(a.rom), "tables": [v.row() for v in rep.values()],
                       "problems": problems(rep)}, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
