"""Which vanilla battle-engine routines a mod's code changes, and what kind each one is (kit tool;
pr/docs/one-button-porting.md "Battle engine code").

A mod's engine work is (1) bytes it rewrites inside the game's own code banks and (2) new code
those banks jump to (JSL/JML/JSR/JMP into free space or an expanded ROM). This tool puts both on
the vanilla routine they belong to, using a disassembly listing's routine boundaries, and sorts
the routines into three classes:

    formula  numbers from battle RAM: damage, hit and evade, steal, status odds, stats, XP and gil,
             level-up, and the per-hit special effects that only change those numbers
    flow     battle flow and commands: the main loop, ATB, queues, commands, AI, targeting, init
    screen   screen, menu and animation code (battle graphics, menus, the field and world map)

    python tools/engine_routines.py ff6 MOD.sfc [--scan scan.json] [--json out.json]
    python tools/engine_routines.py ff4 MOD.sfc [--json out.json]

`--scan` takes `patch_catalog.py scan --json`: FF6 spans a known patch already explains are left
out (that scan's "unclaimed engine code"). Without it every changed byte counts.

Per game (GAMES below, data): the vanilla ROM, the mapper, the listing (everything8215's
`notes/ff3u.asm` for FF6, `notes/ff4j-sfc.asm` for FF IV: Japanese addresses, so routines are
found in the US ROM by their bytes), the code banks, and the class rules (listing section and
routine-name keywords; for FF IV the disassembly source file a routine is in).
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
PR = os.path.dirname(HERE)
PROJECT = os.path.dirname(PR)
FF6_DISASM = os.path.join(PR, "build", "deploy-porter", "ultima-bookkeeping-ff6-disasm")
FF4_DISASM = os.path.join(PR, "build", "ff4-disasm")

# class rules: first match wins; (field, regex, class). field "section" = the listing's section
# header, "name" = the routine's header, "file" = the disassembly source file holding it.
FF6_RULES = [
    ("section", r"^Battle Graphics|^Cinematic|^Menu|^Field|^World|^Sound|^SNES", "screen"),
    ("name", r"[Aa]nimation|[Gg]raphics|[Pp]alette|[Ss]prite|Display|[Mm]essage|[Dd]ialog|Name Type", "screen"),
    ("section", r"^Battle: Victory", "formula"),
    ("section", r"^Battle: Attack Special Effects|^Battle: Status Changes", "formula"),
    ("name", r"[Dd]amage|Dmg|Hit|[Ee]vade|MBlock|Critical|Steal|Sketch/Control Success|Level|"
             r"Battle Stats|Fraction|Multiplier|Atma|Boost|Atlas|Item Effect|Immunity|Experience|"
             r"\bGP\b|Gil|Random Weapon Spellcast|Runic Effect|Special Effect|Morph Counter|Stat", "formula"),
    ("section", r"^Battle", "flow"),
]
FF4_RULES = [
    ("bank", r"^0[0-2]$", "screen"),            # field, menu, battle graphics (JP listing banks)
    ("file", r"btlgfx|menu|field|cutscene", "screen"),
    ("name", r"[Gg]raphics|[Aa]nimation|[Pp]alette|[Ss]prite|[Dd]raw|[Mm]essage|[Dd]ialog|vram|[Tt]ilemap", "screen"),
    ("file", r"battle/(damage|equip|win|attack|retal)\.asm", "formula"),
    ("name", r"damage|hit|evade|evasion|critical|steal|level|exp|gil|gp|multiply|divide|random|"
             r"status|resist|weak|defense|attack power|magic power|stats", "formula"),
    ("file", r"battle/", "flow"),
]

GAMES = {
    "ff6": {
        "base": os.path.join(PROJECT, "rom", "vanilla", "Final Fantasy III (USA).sfc"),
        "mapper": "hirom",
        "listing": os.path.join(FF6_DISASM, "notes", "ff3u.asm"),
        "source": None,
        "code_banks": [0xC0, 0xC1, 0xC2, 0xC3, 0xEE],
        "rules": FF6_RULES,
        "rebase": False,                  # the listing is the US 1.0 ROM itself
    },
    "ff4": {
        "base": os.path.join(PROJECT, "rom", "vanilla", "Final Fantasy II (USA) (Rev 1).sfc"),
        "mapper": "lorom",
        "listing": os.path.join(FF4_DISASM, "notes", "ff4j-sfc.asm"),
        "source": FF4_DISASM,             # ca65 source: routine label @addr per file (JP addresses)
        "code_banks": [0x00, 0x01, 0x02, 0x03],
        "rules": FF4_RULES,
        "rebase": True,                   # JP listing: routines are found in the US ROM by their bytes
    },
}

LINE = re.compile(r"^([0-9A-F]{2})/([0-9A-F]{4}):((?: [0-9A-F]{2})+)?\s")
SECTION = re.compile(r"^; -+\[ *(.*?) *\]-+")
HEADER = re.compile(r"^; \[ *(.*?) *\]\s*$")


# --- addresses ----------------------------------------------------------------------------------

def file_of(mapper, bank, addr, size):
    """SNES bank/address -> file offset, or None (RAM, registers, outside the ROM)."""
    if mapper == "lorom":
        if addr < 0x8000 or (bank & 0x7F) >= 0x7E:
            return None
        off = (bank & 0x7F) * 0x8000 + (addr & 0x7FFF)
    else:
        if bank >= 0xC0:
            off = (bank - 0xC0) << 16 | addr
        elif 0x40 <= bank < 0x7E:
            off = bank << 16 | addr                       # ExHiROM upper half
        elif bank < 0x40 and addr >= 0x8000:
            off = bank << 16 | addr                       # mirror of C0-FF's upper half
            off &= 0x3FFFFF
        else:
            return None
    return off if 0 <= off < size else None


def addr_of(mapper, off):
    if mapper == "lorom":
        return (off // 0x8000) << 16 | 0x8000 | (off & 0x7FFF)
    return (0xC00000 | off) if off < 0x400000 else off


def addr_str(mapper, off):
    a = addr_of(mapper, off)
    return f"{a >> 16:02X}/{a & 0xFFFF:04X}"


def load(path):
    with open(path, "rb") as f:
        d = f.read()
    return d[0x200:] if len(d) % 0x8000 == 0x200 else d


# --- 65816 instruction lengths (shared with the kit's C# core: PrKit/Cpu/Cpu65816.cs) -------------

def _lengths():
    """Instruction length per opcode; "m" / "x" = 2 or 3 by the M or X width flag."""
    t = []
    for op in range(256):
        hi, lo = op >> 4, op & 0xF
        if lo in (0x8, 0xA, 0xB):
            n = 1
        elif lo == 0x9:
            n = "m" if hi % 2 == 0 else 3
        elif lo in (0xC, 0xD, 0xE):
            n = 3
        elif lo == 0xF:
            n = 4
        else:
            n = 2
        t.append(n)
    special = {0x20: 3, 0x22: 4, 0x40: 1, 0x44: 3, 0x54: 3, 0x60: 1, 0x62: 3, 0x82: 3, 0xF4: 3,
               0xA0: "x", 0xA2: "x", 0xC0: "x", 0xE0: "x", 0x89: "m"}
    for op, n in special.items():
        t[op] = n
    return t


_LEN = _lengths()


def op_len(op, m8, x8):
    c = _LEN[op]
    if c == "m":
        return 2 if m8 else 3
    if c == "x":
        return 2 if x8 else 3
    return c


BRANCH = {0x10, 0x30, 0x50, 0x70, 0x90, 0xB0, 0xD0, 0xF0, 0x80}
STOP = {0x60, 0x6B, 0x40, 0xDB, 0xCB}       # RTS RTL RTI STP WAI


FILL = (bytes([0xFF]) * 8, bytes(8))     # vanilla free space
BAD = {0x00, 0x02, 0x42, 0xDB}               # BRK COP WDM STP: a walk that meets one is reading data


def walk(rom, mapper, start, is_new, m8=True, x8=False, limit=20000):
    """Recursive descent from file offset `start` through new code (is_new(off)): (bytes reached,
    bad paths). A path that meets BRK/COP/WDM/STP stops there and counts as bad (data, or the wrong
    width flags); past `limit` bytes the walk is a runaway (bad = -1)."""
    seen, bad = set(), 0
    todo = [(start, m8, x8)]
    visited = set()
    size = len(rom)
    while todo:
        pc, m, x = todo.pop()
        while True:
            if (pc, m, x) in visited or not (0 <= pc < size) or not is_new(pc):
                break
            visited.add((pc, m, x))
            op = rom[pc]
            if len(seen) > limit:
                return seen, -1
            if op in BAD:
                bad += 1
                break
            n = op_len(op, m, x)
            seen.update(range(pc, min(size, pc + n)))
            bank = addr_of(mapper, pc) >> 16
            arg = rom[pc + 1] if pc + 1 < size else 0
            w = rom[pc + 1] | rom[pc + 2] << 8 if pc + 2 < size else 0
            if op == 0xC2:
                m, x = (False if arg & 0x20 else m), (False if arg & 0x10 else x)
            elif op == 0xE2:
                m, x = (True if arg & 0x20 else m), (True if arg & 0x10 else x)
            if op in STOP:
                break
            if op in BRANCH:
                todo.append((pc + 2 + (arg - 256 if arg > 127 else arg), m, x))
                if op == 0x80:
                    break
            elif op == 0x82:                         # BRL
                todo.append((pc + 3 + (w - 0x10000 if w > 0x7FFF else w), m, x))
                break
            elif op in (0x20, 0x4C):                 # JSR / JMP in bank
                t = file_of(mapper, bank, w, size)
                if t is not None:
                    todo.append((t, m, x))
                if op == 0x4C:
                    break
            elif op in (0x22, 0x5C):                 # JSL / JML
                t = file_of(mapper, rom[pc + 3] if pc + 3 < size else 0, w, size)
                if t is not None:
                    todo.append((t, m, x))
                if op == 0x5C:
                    break
            elif op in (0x6C, 0x7C, 0xDC, 0xFC):     # indirect: target unknown
                if op != 0xFC:
                    break
            pc += n
    return seen, bad


def best_walk(rom, mapper, start, is_new):
    """The caller's width flags aren't known: try each, keep the cleanest (fewest bad paths, then
    the most code). None when every guess reads data from the first instructions on."""
    best = None
    for m8, x8 in ((True, False), (True, True), (False, False), (False, True)):
        seen, bad = walk(rom, mapper, start, is_new, m8, x8)
        if bad < 0:
            continue
        key = (bad > 0, bad, -len(seen))
        if best is None or key < best[0]:
            best = (key, seen, bad)
    if best is None or (best[2] > 0 and len(best[1]) < 24):
        return None
    return best[1]


# --- the listing: routine boundaries ------------------------------------------------------------

FREE = re.compile(r"[Uu]nused|Debug|Free [Ss]pace")


def parse_listing(path):
    """[{bank, addr, section, name, code: {addr: byte}, lines: [(addr, is_data)]}] in listing order."""
    routines, cur, section, pending = [], None, "", None
    with open(path, encoding="latin-1") as f:
        for line in f:
            m = SECTION.match(line)
            if m:
                section = m.group(1)
                continue
            m = HEADER.match(line)
            if m:
                pending = m.group(1) or "(unnamed)"
                continue
            m = LINE.match(line)
            if not m:
                continue
            bank, addr = int(m.group(1), 16), int(m.group(2), 16)
            bts = [int(b, 16) for b in (m.group(3) or "").split()]
            is_data = ".D" in line or not bts
            if pending is not None or cur is None or cur["bank"] != bank:
                cur = {"bank": bank, "addr": addr, "section": section, "name": pending or "(between routines)",
                       "code": {}, "lines": [], "end": addr}
                routines.append(cur)
                pending = None
            cur["lines"].append((addr, is_data))
            for i, b in enumerate(bts):
                cur["code"][addr + i] = b
            cur["end"] = max(cur["end"], addr + max(len(bts), 1))
    return routines


IMM_M = {0x09, 0x29, 0x49, 0x69, 0x89, 0xA9, 0xC9, 0xE9}     # immediate operands as wide as A
IMM_X = {0xA0, 0xA2, 0xC0, 0xE0}                             # as wide as X and Y


def entry_flags(r, index=None):
    """(m8, x8): the register widths a routine expects on entry, read from the listing's own decoding (an
    immediate operand's length before a REP/SEP sets that flag). A REP/SEP inside a PHP ... PLP pair doesn't count
    (the caller's widths come back), and with `index` ({(bank, line address): routine}, from line_index) the walk follows
    BRA/BRL/JMP into the routine they land in. A width nothing depends on is taken as 8 bits."""
    m = x = None
    saved = []
    cur, a, seen = r, None, set()
    lines = [b for b, d in r["lines"] if not d]
    pos = 0
    while pos < len(lines) and len(seen) < 400:
        a = lines[pos]
        if a not in cur["code"] or a in seen:
            break
        seen.add(a)
        op = cur["code"][a]
        n = lines[pos + 1] - a if pos + 1 < len(lines) else None
        if op == 0x08:
            saved.append((m, x))
        elif op == 0x28 and saved:
            m, x = saved.pop()
        elif op in (0xC2, 0xE2):
            v = cur["code"].get(a + 1, 0)
            if m is None and v & 0x20:
                m = "set"
            if x is None and v & 0x10:
                x = "set"
        elif op in IMM_M and m is None and n in (2, 3):
            m = n == 2
        elif op in IMM_X and x is None and n in (2, 3):
            x = n == 2
        if m not in (None, "set") and x not in (None, "set"):
            break
        target = None
        if op == 0x80 and a + 1 in cur["code"]:
            target = a + 2 + ((cur["code"][a + 1] ^ 0x80) - 0x80)
        elif op == 0x82 and a + 2 in cur["code"]:
            target = a + 3 + ((cur["code"][a + 1] | cur["code"][a + 2] << 8) ^ 0x8000) - 0x8000
        elif op == 0x4C and a + 2 in cur["code"]:
            target = (a & 0xFF0000) | cur["code"][a + 1] | cur["code"][a + 2] << 8
        if op in (0x60, 0x6B, 0x5C, 0x40) or (op in (0x80, 0x82, 0x4C) and (index is None or (cur["bank"], target) not in index)):
            break
        if target is not None:
            cur = index[(cur["bank"], target)]
            lines = [b for b, d in cur["lines"] if not d]
            pos = lines.index(target)
            continue
        pos += 1
    return (True if m in (None, "set") else m), (True if x in (None, "set") else x)


def line_index(routines):
    """{(bank, code line address): routine} over a listing's routines (entry_flags follows jumps with it)."""
    out = {}
    for r in routines:
        for b, d in r["lines"]:
            if not d:
                out[(r["bank"], b)] = r
    return out


def source_files(src_root):
    """{(module dir, @addr): 'dir/file.asm'} from the ca65 source's `@xxxx:` labels."""
    out = {}
    if not src_root:
        return out
    for d in ("battle", "btlgfx", "menu", "field", "cutscene"):
        p = os.path.join(src_root, d)
        if not os.path.isdir(p):
            continue
        for fn in os.listdir(p):
            if not fn.endswith(".asm"):
                continue
            with open(os.path.join(p, fn), encoding="latin-1") as f:
                for line in f:
                    m = re.match(r"^@([0-9a-f]{4}):", line)
                    if m:
                        out.setdefault((d, int(m.group(1), 16)), f"{d}/{fn}")
    return out


FF4_BANK_DIR = {0x00: "field", 0x01: "menu", 0x02: "btlgfx", 0x03: "battle"}


def place(routines, game, base):
    """Each routine's file offset in the base ROM and its extent (to the next routine). Listing =
    base ROM: its own address. Otherwise the routine's first code bytes are searched for in the base
    ROM near the listing's bank (unique match only)."""
    g = GAMES[game]
    mapper = g["mapper"]
    size = len(base)
    placed = []
    for r in routines:
        off = file_of(mapper, r["bank"], r["addr"], size)
        if off is None:
            continue
        if g["rebase"]:
            run = []
            for a in range(r["addr"], r["addr"] + 16):
                if a not in r["code"]:
                    break
                run.append(r["code"][a])
            if len(run) < 6:
                continue
            key = bytes(run)
            lo, hi = max(0, off - 0x8000), min(size, off + 0x10000)
            i = base.find(key, lo, hi)
            if i < 0 or base.find(key, i + 1, hi) >= 0:
                continue
            off = i
        r["off"] = off
        placed.append(r)
    placed.sort(key=lambda r: r["off"])
    for i, r in enumerate(placed):
        nxt = placed[i + 1]["off"] if i + 1 < len(placed) else size
        own = max(1, r["end"] - r["addr"])
        r["off_end"] = nxt if nxt - r["off"] <= max(own, 0x100) * 4 else r["off"] + own
        r["free"] = bool(FREE.search(r["name"]) or FREE.search(r.get("section", "")))
    return placed


def data_at(r, off):
    """Is this byte of routine r a data line in the listing (a table living in a code bank)?"""
    a = r["addr"] + (off - r["off"])
    kind = None
    for la, d in r["lines"]:
        if la > a:
            break
        kind = d
    return bool(kind)


def classify(r, rules, files):
    fields = {"section": r.get("section", ""), "name": r.get("name", ""),
              "file": files.get((FF4_BANK_DIR.get(r["bank"], ""), r["addr"]), ""),
              "bank": f"{r['bank']:02X}"}
    r["file"] = fields["file"]
    for field, rx, cls in rules:
        if re.search(rx, fields[field]):
            return cls
    return "flow" if r["bank"] in (0xC2, 0x03) else "screen"


# --- the mod: changed bytes and hooks -----------------------------------------------------------

def diff_spans(base, rom, lo, hi, gap=4):
    spans, cur, last = [], None, -10
    for i in range(lo, min(hi, len(rom))):
        if i < len(base) and base[i] == rom[i]:
            continue
        if cur and i - last <= gap + 1:
            cur[1] = i + 1
        else:
            if cur:
                spans.append(tuple(cur))
            cur = [i, i + 1]
        last = i
    if cur:
        spans.append(tuple(cur))
    return spans


def bank_range(mapper, bank, size):
    if mapper == "lorom":
        lo = bank * 0x8000
        return lo, min(size, lo + 0x8000)
    lo = (bank - 0xC0) << 16
    return lo, min(size, lo + 0x10000)


def measure(game, rom_path, scan_path=None):
    import bisect
    g = GAMES[game]
    mapper = g["mapper"]
    base, rom = load(g["base"]), load(rom_path)
    size = len(rom)
    routines = place(parse_listing(g["listing"]), game, base)
    files = source_files(g["source"])
    for r in routines:
        r["cls"] = classify(r, g["rules"], files)
    starts = [r["off"] for r in routines]

    def routine_at(off):
        i = bisect.bisect_right(starts, off) - 1
        if i >= 0 and off < routines[i]["off_end"]:
            return routines[i]
        return None

    # the code banks' own changed bytes (FF6: minus what a known patch explains)
    if scan_path:
        with open(scan_path) as f:
            scan = json.load(f)
        spans = []
        for s in scan["unclaimed"]:
            if s["region"] not in ("engine", "engine-free"):
                continue
            o = file_of(mapper, int(s["at"][:2], 16), int(s["at"][3:], 16), size)
            spans.append((o, o + s["size"]))
    else:
        spans = []
        for bank in g["code_banks"]:
            lo, hi = bank_range(mapper, bank, size)
            spans += diff_spans(base, rom, lo, hi)
    code_ranges = [bank_range(mapper, b, size) for b in g["code_banks"]]

    def in_code_banks(off):
        return any(lo <= off < hi for lo, hi in code_ranges)

    def is_new(off):
        """New code: changed, and outside vanilla's code (another bank, vanilla's free space, or a
        routine vanilla never runs: unused and debug code)."""
        if off >= len(base):
            return True
        if base[off] == rom[off] and in_code_banks(off):
            r = routine_at(off)
            return bool(r and r["free"] and False)
        if not in_code_banks(off):
            return base[off] != rom[off] or off >= len(base)
        r = routine_at(off)
        return r is None or r["free"] or base[off:off + 8] in FILL

    per = {}
    other = defaultdict(int)          # changed bytes not in a used routine's code
    hooks = []
    for s, e in spans:
        for o in range(s, e):
            if not in_code_banks(o):
                other["past the code banks (a span running into a data bank)"] += 1
                continue
            r = routine_at(o)
            if o < len(base) and base[o:o + 8] in FILL or r is not None and r["free"]:
                other["vanilla free, unused or debug space (new code counted from its hook, or data)"] += 1
                continue
            if r is None:
                other["vanilla data the listing doesn't list (compressed code, tables)"] += 1
                continue
            if data_at(r, o):
                other["tables inside the code banks"] += 1
                if (o - s) % 2 == 0 and o + 1 < size:
                    t = file_of(mapper, addr_of(mapper, o) >> 16, rom[o] | rom[o + 1] << 8, size)
                    if t is not None and is_new(t):
                        hooks.append((o, t, r))
                continue
            v = per.setdefault(id(r), {"r": r, "inplace": 0, "new": 0, "hooks": 0})
            v["inplace"] += 1
        for o in range(max(0, s - 3), e):
            op = rom[o]
            if op in (0x22, 0x5C) and o + 3 < size:
                t = file_of(mapper, rom[o + 3], rom[o + 1] | rom[o + 2] << 8, size)
            elif op in (0x20, 0x4C) and o + 2 < size:
                t = file_of(mapper, addr_of(mapper, o) >> 16, rom[o + 1] | rom[o + 2] << 8, size)
            else:
                continue
            if t is None or not is_new(t) or not any(s <= k < e for k in range(o, o + 3)):
                continue
            r = routine_at(o)
            if r is None or r["free"] or data_at(r, o) or not in_code_banks(o):
                continue                      # data, or new code calling new code (counted from its hook)
            hooks.append((o, t, r))

    # new code reached from each hook, each byte counted once (first hook in ROM order)
    owned, hook_rows, rejected = set(), [], 0
    for o, t, r in sorted(hooks, key=lambda h: h[0]):
        reached = best_walk(rom, mapper, t, is_new)
        if not reached:
            rejected += 1
            continue
        mine = reached - owned
        owned |= reached
        if r is not None:
            v = per.setdefault(id(r), {"r": r, "inplace": 0, "new": 0, "hooks": 0})
            v["new"] += len(mine)
            v["hooks"] += 1
        else:
            other["new code from hooks outside routines"] += len(mine)
        hook_rows.append({"at": addr_str(mapper, o), "to": addr_str(mapper, t), "new_bytes": len(mine),
                          "routine": r["name"] if r else None, "cls": r["cls"] if r else "unknown",
                          "routine_at": addr_str(mapper, r["off"]) if r else None})

    rows = []
    for v in per.values():
        r = v["r"]
        rows.append({"routine": r["name"], "at": addr_str(mapper, r["off"]), "section": r.get("section", ""),
                     "file": r.get("file", ""), "cls": r["cls"], "inplace": v["inplace"], "new": v["new"],
                     "hooks": v["hooks"], "bytes": v["inplace"] + v["new"]})
    rows.sort(key=lambda x: -x["bytes"])
    totals = defaultdict(lambda: {"routines": 0, "bytes": 0, "inplace": 0, "new": 0, "hooks": 0})
    for x in rows:
        t = totals[x["cls"]]
        t["routines"] += 1
        for k in ("bytes", "inplace", "new", "hooks"):
            t[k] += x[k]
    where = defaultdict(int)
    for o in owned:
        where["in the code banks' free space" if in_code_banks(o) else "in other banks"] += 1
    return {"game": game, "rom": rom_path, "new_where": dict(where), "placed_routines": len(routines), "totals": dict(totals),
            "other": dict(other), "hooks": len(hook_rows), "hooks_rejected": rejected,
            "new_reached": len(owned), "changed_in_code_banks": sum(e - s for s, e in spans),
            "rows": rows, "hook_rows": hook_rows}


def report(res, top=25):
    out = [f"{res['game']}: {res['placed_routines']} vanilla routines placed; {res['changed_in_code_banks']} "
           f"changed bytes in the code banks; {res['hooks']} hooks into new code reach {res['new_reached']} "
           f"bytes ({res['hooks_rejected']} candidate jumps rejected: they walk into data); new code "
           + ", ".join(f"{n} {k}" for k, n in sorted(res["new_where"].items()))]
    for k, n in sorted(res["other"].items()):
        out.append(f"  not engine routines: {n:7} bytes  {k}")
    tb = sum(t["bytes"] for t in res["totals"].values()) or 1
    for cls in ("formula", "flow", "screen"):
        t = res["totals"].get(cls)
        if not t:
            continue
        out.append(f"  {cls:8} {t['routines']:4} routines  {t['bytes']:7} bytes ({100 * t['bytes'] / tb:4.1f}%)"
                   f"  in place {t['inplace']:6}  new {t['new']:6}  hooks {t['hooks']}")
    out.append(f"  top routines by bytes:")
    for x in res["rows"][:top]:
        out.append(f"    {x['at']} {x['cls']:8} {x['bytes']:6} ({x['inplace']} in place, {x['new']} new, "
                   f"{x['hooks']} hooks)  {x['routine'][:60]}  [{x['section'] or x['file']}]")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("game", choices=sorted(GAMES))
    ap.add_argument("rom")
    ap.add_argument("--scan", help="patch_catalog.py scan --json output (leave known patches out)")
    ap.add_argument("--json")
    ap.add_argument("--top", type=int, default=25)
    a = ap.parse_args(argv)
    res = measure(a.game, a.rom, a.scan)
    print("\n".join(report(res, a.top)))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(res, f, indent=1)
        print(f"wrote {a.json}")


if __name__ == "__main__":
    sys.exit(main())
