"""SNES assembly patch catalogue: which known code patches a mod's ROM carries, and what the
Pixel Remaster port does about each (kit tool; pr/MODDING.md "Known SNES patches").

Most FF6 hacks are built from the same patches (bug fixes, community engine changes, a big mod's
own code reused by the next). Each one the kit has already met is a catalogue entry
(data/snes_patches.json) with its fingerprint and its PR answer: the PR already behaves that way,
a PrKit feature does it (and with which data), a mod plugin does it, or nothing yet. A new mod's
ROM is scanned against the catalogue, so its engine work starts as a list of known patches with
their answers plus the changed code nothing explains, instead of a read of the whole disassembly.

    python tools/patch_catalog.py scan MOD.sfc [--base us|jp] [--json out.json] [--all]
    python tools/patch_catalog.py harvest-asm BUILT.sfc ASM_DIR --prefix bnw [--per file|section]
    python tools/patch_catalog.py harvest-wc --prefix wc -- <wc.py arguments with -i and -o>
    python tools/patch_catalog.py merge CANDIDATES.json        # into data/snes_patches.json
    python tools/patch_catalog.py show ID

Fingerprints. An entry has `sites` (bytes at a fixed vanilla address: the hooks a patch writes
over the game's own code) and `bodies` (code a patch puts in free space, matched anywhere in the
ROM, since every mod places it somewhere else). Pattern bytes are hex, `??` = any byte: an
operand that points into a patch's own added code or tables (JSL/JML/JSR/JMP targets, long and
absolute table reads) is a wildcard, so a relocated copy still matches. Harvesting makes the
patterns from a built ROM and its source's labels (a mod's own Reserve/Allocate descriptions; an
assembly source's `org` blocks and comments); entries keep their reviewed `pr` answer across a
re-harvest.

An entry's `pr`: {"status": "pr-native" | "prkit" | "mod-plugin" | "missing" | "data" |
"unreviewed", "feature": "PrKit.Ff6.<Class>" or a mod plugin class, "data": {...} (the values the
feature needs from the mod), "evidence": "doc / test / probe"}. Mod-specific values stay in the
mod's data (AGENTS.md); the catalogue only says which shared feature and which inputs.

Scan results per entry: present (every site and body found), partial (some: another version of
the patch, or a mod that changed it further), absent. Pieces made of generic bytes (fills,
counters, tile-index runs, short repeats, or a body vanilla already has) don't count either way
(informative(); the row's `uninformative` says how many). `unclaimed` = changed spans vs vanilla in
the engine code banks (C0-C3, EE by default) or in vanilla's free space, that no present or
partial entry covers: the code to review by hand, and the next catalogue entries once reviewed.

Where entries live. The kit ships data/snes_patches.json: per-game entries for vanilla fixes and
patches many mods reuse. A mod's own patches live in that mod's repository, in a file of the same
shape, which the mod's tools register before a scan or a port (add_catalog(path), the
PRKIT_PATCH_CATALOGS environment variable: paths joined by os.pathsep, or `scan --extra PATH`).
A checkout that holds several mods' sources keeps their files beside the kit's, named
data/snes_patches_<mod>.json (harvest-known writes them there, KNOWN_CATALOG): those are read
too, so its tools see every entry; the kit publishes only data/snes_patches.json.
read_catalog() reads the kit's file, the files beside it and every registered one; a missing file is an error
(CatalogMissing), never an empty catalogue, and an id in two files is an error too. Writes
(harvest, merge, set) go to one file, `--catalog` (default: the kit's).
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
CATALOG = os.path.join(PR, "data", "snes_patches.json")
VANILLA = {
    "us": os.path.join(PROJECT, "rom", "vanilla", "Final Fantasy III (USA).sfc"),
    "jp": os.path.join(PROJECT, "rom", "vanilla", "Final Fantasy VI (Japan).sfc"),
}
ENGINE_BANKS = (0xC0, 0xC1, 0xC2, 0xC3, 0xEE)
STATUSES = ("pr-native", "prkit", "mod-plugin", "missing", "data", "unreviewed")
MIN_BODY_CONCRETE = 8      # a body with fewer fixed bytes matches by chance too often
GAP = 4                    # equal bytes allowed inside one changed span
MIN_PRESENT = 3            # fixed bytes behind a "present" (a 3-byte JSR hook is a patch)
MIN_PARTIAL, PARTIAL_SHARE = 8, 0.2   # "partial": this many fixed bytes and this share of pieces
MIN_INFO, INFO_SHARE, INFO_PERIOD = 3, 0.2, 4   # informative(): a piece made of generic bytes isn't evidence

# opcodes whose 3-byte operand is a long address; whose 2-byte operand is an in-bank address
LONG_OPS = {0x22, 0x5C, 0xAF, 0xBF, 0x8F, 0x9F, 0x0F, 0x1F, 0x2F, 0x3F, 0x4F, 0x5F, 0x6F, 0x7F,
            0xCF, 0xDF, 0xEF, 0xFF}
ABS_OPS = {0x20, 0x4C, 0x6C, 0x7C, 0xFC, 0xAD, 0xBD, 0xB9, 0x2D, 0x3D, 0x39, 0x0D, 0x1D, 0x19,
           0x4D, 0x5D, 0x59, 0x6D, 0x7D, 0x79, 0xCD, 0xDD, 0xD9, 0xED, 0xFD, 0xF9, 0x2C, 0x3C,
           0x8D, 0x9D, 0x99, 0xAE, 0xBE, 0xAC, 0xBC, 0xEC, 0xCC}


# --- ROM bytes and addresses (HiROM / ExHiROM file offsets) -----------------------------------

def load(path):
    with open(path, "rb") as f:
        data = f.read()
    if len(data) % 0x8000 == 0x200:
        data = data[0x200:]
    return data


def vanilla(base):
    return load(VANILLA[base])


def snes(off):
    if off < 0x400000:
        return 0xC00000 + off
    return 0x400000 + (off - 0x400000)


def snes_str(off):
    a = snes(off)
    return f"{a >> 16:02X}/{a & 0xFFFF:04X}"


def offset(text):
    """'C2/232D', 'C2232D', '$C2232D' or a file offset ('0x2232D') -> file offset."""
    t = str(text).strip().lstrip("$").replace("/", "").replace(":", "")
    if t.lower().startswith("0x"):
        return int(t, 16)
    a = int(t, 16)
    bank = a >> 16
    if bank >= 0xC0:
        return a - 0xC00000
    if 0x40 <= bank < 0x7E:
        return 0x400000 + (a - 0x400000)
    raise ValueError(f"{text}: not a HiROM address")


def diff_spans(base, rom, start=0, end=None, gap=GAP):
    """[(start, end)) runs where rom differs from base; bytes past base's end count as changed."""
    end = len(rom) if end is None else min(end, len(rom))
    spans, cur = [], None
    last = -10
    for i in range(start, end):
        changed = i >= len(base) or base[i] != rom[i]
        if not changed:
            continue
        if cur is not None and i - last <= gap + 1:
            cur[1] = i + 1
        else:
            if cur:
                spans.append(tuple(cur))
            cur = [i, i + 1]
        last = i
    if cur:
        spans.append(tuple(cur))
    return spans


def is_free(base, s, e):
    """Vanilla's free space (or past its end): where patches put new code."""
    if s >= len(base):
        return True
    chunk = base[s:min(e, len(base))]
    return sum(b == 0xFF for b in chunk) >= 0.9 * len(chunk) or (e > len(base))


# --- patterns ----------------------------------------------------------------------------------

def make_pattern(data, off, added):
    """data (bytes at file offset off) -> hex with ?? where an operand points into `added`
    (a sorted list of (start, end) file-offset ranges: the patch set's own code and tables)."""
    def inside(o):
        return any(s <= o < e for s, e in added)

    wild = [False] * len(data)
    for i, b in enumerate(data):
        if b in LONG_OPS and i + 3 < len(data):
            val = data[i + 1] | data[i + 2] << 8 | data[i + 3] << 16
            try:
                if inside(offset(f"{val:06X}")):
                    wild[i + 1:i + 4] = [True] * 3
                    continue
            except ValueError:
                pass
        if b in ABS_OPS and i + 2 < len(data):
            val = data[i + 1] | data[i + 2] << 8
            if inside((off + i) & ~0xFFFF | val):   # same bank (HiROM: the whole 64K)
                wild[i + 1:i + 3] = [True] * 2
    return " ".join("??" if w else f"{b:02X}" for b, w in zip(data, wild))


def parse_pattern(text):
    return [None if t == "??" else int(t, 16) for t in text.split()]


# A piece (one site or body) is {"bytes": pattern} or, past LONG bytes, {"head", "tail", "len"}: the
# first and last HEAD bytes and the length between, which is fingerprint enough and keeps the
# catalogue small (it never holds a patch's graphics or tables whole).
LONG, HEAD = 64, 32


def compact(tokens):
    if len(tokens) <= LONG:
        return {"bytes": " ".join(tokens)}
    return {"head": " ".join(tokens[:HEAD]), "tail": " ".join(tokens[-HEAD:]), "len": len(tokens)}


def piece_len(p):
    return p["len"] if "len" in p else len(p["bytes"].split())


def piece_concrete(p):
    return sum(b is not None for k in ("bytes", "head", "tail") if k in p for b in parse_pattern(p[k]))


def piece_runs(p):
    """The piece's patterns: its bytes, or its head and its tail (not adjacent: a run never spans them)."""
    return [parse_pattern(p[k]) for k in ("bytes", "head", "tail") if k in p]


def unpredicted(pat):
    """Fixed bytes outside runs. A run is 3 or more fixed bytes k apart (k = 1..INFO_PERIOD) with
    one constant step: fills (step 0), counters and tile-index runs (step 1), interleaved pointer
    tables (k = 2) and short repeated steps (k = 3, 4). Wildcards break a run."""
    in_run = [False] * len(pat)
    for k in range(1, INFO_PERIOD + 1):
        for i in range(len(pat) - 2 * k):
            a, b, c = pat[i], pat[i + k], pat[i + 2 * k]
            if None not in (a, b, c) and (b - a) % 256 == (c - b) % 256:
                in_run[i] = in_run[i + k] = in_run[i + 2 * k] = True
    return sum(b is not None and not r for b, r in zip(pat, in_run))


def informative(p, base=None):
    """Whether a match of this piece is evidence of the patch. Generic bytes turn up in any ROM:
    a fill, a counter (00 01 02 ..), a tile-index run, a short repeated animation step. A piece
    counts when its fixed bytes have at least 2 values, at least 3 of them (all, if fewer) are
    outside runs and that is a fifth of them or more. A body (matched anywhere) also must
    not occur in `base`, the vanilla ROM: what the game already has proves nothing. Sites skip that
    last test: their address is the evidence, and a hook like `22 ?? ?? ??` is everywhere."""
    runs = piece_runs(p)
    fixed = [b for r in runs for b in r if b is not None]
    if len(set(fixed)) < min(len(fixed), 2):
        return False
    if sum(unpredicted(r) for r in runs) < max(min(len(fixed), MIN_INFO), INFO_SHARE * len(fixed)):
        return False
    return not ("at" not in p and base is not None and piece_find(base, p) is not None)


def _fits(rom, off, pat):
    got = rom[off:off + len(pat)]
    return len(got) == len(pat) and all(q is None or q == g for q, g in zip(pat, got))


def piece_at(rom, off, p):
    if "bytes" in p:
        return _fits(rom, off, parse_pattern(p["bytes"]))
    tail = parse_pattern(p["tail"])
    return _fits(rom, off, parse_pattern(p["head"])) and _fits(rom, off + p["len"] - len(tail), tail)


_REGEX = {}


def piece_find(rom, p):
    key = p.get("bytes") or p["head"]
    rx = _REGEX.get(key)
    if rx is None:
        rx = _REGEX[key] = re.compile(b"".join(b"." if b is None else re.escape(bytes([b]))
                                               for b in parse_pattern(key)), re.DOTALL)
    for m in rx.finditer(rom):
        if "bytes" in p or piece_at(rom, m.start(), p):
            return m.start()
    return None


def site_state(rom, base, site):
    """'match', 'vanilla' (the game's own bytes there) or 'other'."""
    off = offset(site["at"])
    if piece_at(rom, off, site):
        return "match"
    n = piece_len(site)
    if base is not None and rom[off:off + n] == base[off:off + n]:
        return "vanilla"
    return "other"


# --- the catalogue -----------------------------------------------------------------------------

CATALOGS_ENV = "PRKIT_PATCH_CATALOGS"
_added = []         # catalogues a mod's tool registered (add_catalog)


class CatalogMissing(FileNotFoundError):
    """A catalogue file the scan or port needs isn't there: a scan without it would quietly find nothing."""


def add_catalog(path):
    """Register a mod's own catalogue file (same shape as data/snes_patches.json) for every later read_catalog()."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise CatalogMissing(f"patch catalogue {path} not found")
    if path not in _added:
        _added.append(path)
    return path


def beside_catalog():
    """Mod catalogues kept beside the kit's (data/snes_patches_<mod>.json): a checkout with several mods' sources."""
    folder = os.path.dirname(os.path.abspath(CATALOG))
    stem = os.path.splitext(os.path.basename(CATALOG))[0] + "_"
    return sorted(os.path.join(folder, f) for f in os.listdir(folder) if f.startswith(stem) and f.endswith(".json"))         if os.path.isdir(folder) else []


def catalog_paths():
    """The files read_catalog() reads: the kit's, the ones beside it, then the registered ones, then the environment's."""
    env = [os.path.abspath(p) for p in os.environ.get(CATALOGS_ENV, "").split(os.pathsep) if p.strip()]
    out = []
    for p in [os.path.abspath(CATALOG)] + beside_catalog() + _added + env:
        if p not in out:
            out.append(p)
    return out


def read_file(path, missing_ok=False):
    """One catalogue file. missing_ok: a write target not made yet (an empty catalogue); else CatalogMissing."""
    if not os.path.isfile(path):
        if missing_ok:
            return {"version": 1, "patches": []}
        raise CatalogMissing(f"patch catalogue {path} not found: the kit ships data/snes_patches.json; a mod's own "
                             f"file is registered with patch_catalog.add_catalog or {CATALOGS_ENV}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_catalog(extra=()):
    """Every entry the scan and the porters know: the kit's catalogue plus each registered mod catalogue (and
    `extra` paths). Each entry's `catalog` is the file it came from. Raises CatalogMissing for a missing file and
    ValueError for an id two files both define."""
    paths = catalog_paths()
    for p in extra:
        p = os.path.abspath(p)
        if p not in paths:
            paths.append(p)
    patches, seen = [], {}
    for path in paths:
        for p in read_file(path)["patches"]:
            if p["id"] in seen:
                raise ValueError(f"patch {p['id']} is in both {seen[p['id']]} and {path}")
            seen[p["id"]] = path
            patches.append(dict(p, catalog=path))
    return {"version": 1, "patches": patches, "files": paths}


def write_catalog(cat, path=CATALOG):
    cat["patches"].sort(key=lambda p: p["id"])
    text = json.dumps(cat, indent=1, ensure_ascii=False) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def merge(cat, candidates):
    """Add or refresh harvested entries; keep each existing entry's reviewed `pr` and notes."""
    by_id = {p["id"]: p for p in cat["patches"]}
    added = refreshed = 0
    for c in candidates:
        old = by_id.get(c["id"])
        if old:
            for key in ("pr", "notes", "aliases"):
                if key in old:
                    c[key] = old[key]
            refreshed += 1
        else:
            c.setdefault("pr", {"status": "unreviewed"})
            added += 1
        by_id[c["id"]] = c
    cat["patches"] = list(by_id.values())
    return added, refreshed


def check_entry(p):
    errors = []
    for key in ("id", "name", "base", "pr"):
        if key not in p:
            errors.append(f"{p.get('id')}: no {key}")
    st = p.get("pr", {}).get("status")
    if st not in STATUSES:
        errors.append(f"{p.get('id')}: pr.status {st!r}")
    if st in ("prkit", "mod-plugin") and not p["pr"].get("feature"):
        errors.append(f"{p['id']}: {st} without pr.feature")
    if not p.get("sites") and not p.get("bodies"):
        errors.append(f"{p['id']}: no sites or bodies")
    for s in p.get("sites", []) + p.get("bodies", []):
        if "at" in s:
            offset(s["at"])
        if not ("bytes" in s or {"head", "tail", "len"} <= s.keys()):
            errors.append(f"{p['id']}: a piece without bytes or head/tail/len")
    return errors


# --- scanning ----------------------------------------------------------------------------------

def scan(rom, base, cat, base_name="us"):
    """Every catalogue entry's state in rom, and the changed code nothing claims."""
    results, claimed = [], []
    for p in cat["patches"]:
        same_base = p.get("base", "us") == base_name
        all_sites = p.get("sites", []) if same_base else []
        all_bodies = [b for b in p.get("bodies", []) if piece_concrete(b) >= MIN_BODY_CONCRETE]
        # pieces made of generic bytes are left out, as if the entry didn't have them
        sites = [s for s in all_sites if informative(s)]
        bodies = [b for b in all_bodies if informative(b, base)]
        weak = len(all_sites) + len(all_bodies) - len(sites) - len(bodies)
        st = [site_state(rom, base, s) for s in sites]
        found = [piece_find(rom, b) for b in bodies]
        total = len(st) + len(found)
        hits = st.count("match") + sum(f is not None for f in found)
        if not total and not weak:
            continue
        # fixed bytes behind the hits: a few matching bytes out of many pieces is chance
        sure = sum(piece_concrete(x) for x, y in zip(sites, st) if y == "match") +             sum(piece_concrete(b) for b, f in zip(bodies, found) if f is not None)
        if total and hits == total and sure >= MIN_PRESENT:
            state = "present"
        elif hits and sure >= MIN_PARTIAL and hits / total >= PARTIAL_SHARE:
            state = "partial"
        else:
            state = "absent"
        row = {"id": p["id"], "name": p["name"], "state": state, "hits": f"{hits}/{total}",
               "pr": p.get("pr", {}).get("status", "unreviewed")}
        if p.get("pr", {}).get("feature"):
            row["feature"] = p["pr"]["feature"]
        if weak:
            row["uninformative"] = weak
        conflicts = [s["at"] for s, x in zip(sites, st) if x == "other"]
        if state != "absent" and conflicts:
            row["changed_sites"] = conflicts
        if state != "absent":
            for s, x in zip(sites, st):
                if x == "match":
                    o = offset(s["at"]); claimed.append((o, o + piece_len(s)))
            for b, f in zip(bodies, found):
                if f is not None:
                    row.setdefault("bodies_at", []).append(snes_str(f))
                    claimed.append((f, f + piece_len(b)))
        results.append(row)
    return results, claimed


def unclaimed(rom, base, claimed, banks=ENGINE_BANKS):
    claimed = sorted(claimed)
    out = []
    for s, e in diff_spans(base, rom):
        free = is_free(base, s, e)
        engine = (snes(s) >> 16) in banks
        if not free and not engine:
            continue
        region = "engine" if not free else "engine-free" if engine else "free"
        # cut the claimed parts out
        pieces, cur = [], s
        for cs, ce in claimed:
            if ce <= cur or cs >= e:
                continue
            if cs > cur:
                pieces.append((cur, cs))
            cur = max(cur, ce)
        if cur < e:
            pieces.append((cur, e))
        for ps, pe in pieces:
            if pe - ps >= 2:
                out.append({"at": snes_str(ps), "size": pe - ps, "region": region})
    return out


def summary(results, spans):
    by = defaultdict(lambda: defaultdict(int))
    for r in results:
        by[r["state"]][r["pr"]] += 1
    lines = []
    for state in ("present", "partial"):
        if by[state]:
            parts = ", ".join(f"{n} {k}" for k, n in sorted(by[state].items()))
            lines.append(f"{state}: {sum(by[state].values())} ({parts})")
    size = defaultdict(int); count = defaultdict(int)
    for s in spans:
        size[s["region"]] += s["size"]; count[s["region"]] += 1
    lines.append(f"unclaimed engine code: {count['engine']} spans / {size['engine']} bytes changed in "
                 f"C0-C3+EE, {count['engine-free']} / {size['engine-free']} bytes added in their free space; "
                 f"{size['free']} bytes added elsewhere (expanded ROM, other banks: code or data)")
    return lines


# --- harvesting --------------------------------------------------------------------------------

def blocks_from(base, rom, starts, limit=0x800):
    """For each (file offset, label, size cap or None): the changed block a patch wrote there:
    the first changed run from the start, cut at the cap (+4 slack), the next start and `limit`."""
    order = sorted({st[0] for st in starts})
    nxt = {o: (order[i + 1] if i + 1 < len(order) else o + limit) for i, o in enumerate(order)}
    out = []
    for o, label, cap in starts:
        end = min(nxt[o], o + limit, len(rom))
        if cap is not None:
            end = min(end, o + max(cap, 1) + 4)
        spans = diff_spans(base, rom, o, end)
        if not spans or spans[0][0] - o > 8:
            continue
        out.append((o, spans[0][1], label))      # the first changed run: the next one may be another patch's
    return out


def entries_from_blocks(base, rom, groups, prefix, source):
    """groups: {key: {"name", "notes", "blocks": [(start, end)]}} -> catalogue candidates."""
    added = sorted((s, e) for g in groups.values() for s, e in g["blocks"] if is_free(base, s, e))
    out = []
    for key, g in groups.items():
        sites, bodies = [], []
        for s, e in sorted(set(g["blocks"])):
            toks = make_pattern(rom[s:e], s, added).split()
            # the game's own bytes are never stored: equal to vanilla = any byte
            same = [s + i < len(base) and rom[s + i] == base[s + i] for i in range(len(toks))]
            toks = ["??" if q else t for q, t in zip(same, toks)]
            while toks and same[0]:          # trim the game's bytes at the ends (not a hook's operand)
                toks.pop(0); same.pop(0); s += 1
            while toks and same[-1]:
                toks.pop(); same.pop()
            if sum(t != "??" for t in toks) == 0:
                continue
            if is_free(base, s, e):
                bodies.append({"from": snes_str(s), **compact(toks)})
            else:
                sites.append({"at": snes_str(s), **compact(toks)})
        if not sites and not bodies:
            continue
        engine = any(offset(x["at"]) >> 16 in [b - 0xC0 for b in ENGINE_BANKS] for x in sites) or bool(bodies)
        e = {"id": f"{prefix}/{key}", "name": g["name"], "base": "us", "from": [prefix],
             "kind": "code" if engine else "data",
             "source": f"{source}: {g.get('where', key)}", "sites": sites, "bodies": bodies}
        if g.get("notes"):
            e["about"] = g["notes"]
        out.append(e)
    return out


def read_ips(path, headered=False):
    """IPS records -> [(file offset, bytes)] (RLE records expanded)."""
    with open(path, "rb") as f:
        d = f.read()
    if d[:5] != b"PATCH":
        raise ValueError(f"{path}: not an IPS patch")
    i, recs = 5, []
    while d[i:i + 3] != b"EOF" and i < len(d):
        o = int.from_bytes(d[i:i + 3], "big"); n = int.from_bytes(d[i + 3:i + 5], "big"); i += 5
        if n == 0:
            n = int.from_bytes(d[i:i + 2], "big"); data = d[i + 2:i + 3] * n; i += 3
        else:
            data = d[i:i + n]; i += n
        recs.append((o - (0x200 if headered else 0), data))
    return recs


def apply_ips(data, recs):
    out = bytearray(data)
    for o, b in recs:
        if o + len(b) > len(out):
            out.extend(bytes([0xFF]) * (o + len(b) - len(out)))
        out[o:o + len(b)] = b
    return bytes(out)


def harvest_ips(paths, prefix, base_name="us", headered=False):
    """Each IPS file is one entry; its records are the exact extents (merged when GAP apart)."""
    base = vanilla(base_name)
    out = []
    for path in paths:
        recs = [r for r in read_ips(path, headered) if r[0] >= 0]
        rom = apply_ips(base, recs)
        spans = []
        for o, b in sorted(recs):
            e = o + len(b)
            if spans and o - spans[-1][1] <= GAP:
                spans[-1][1] = max(spans[-1][1], e)
            else:
                spans.append([o, e])
        # keep only what changes the game (an IPS often rewrites equal bytes around its change)
        blocks = []
        for s, e in spans:
            d = diff_spans(base, rom, s, e)
            if d:
                blocks.append((d[0][0], d[-1][1]))
        stem = os.path.splitext(os.path.basename(path))[0]
        slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")
        out += entries_from_blocks(base, rom, {slug: {"name": stem, "where": os.path.basename(path),
                                                       "blocks": blocks}}, prefix, "ips")
    return out




DEFINE = re.compile(r"^\s*(![A-Za-z0-9_]+)\s*=\s*\$([0-9A-Fa-f]{6})\b")
ORG_ANY = re.compile(r"^\s*org\s+(\$[0-9A-Fa-f]{6}|![A-Za-z0-9_]+)", re.I)
IMPLIED = set("""CLC CLD CLI CLV SEC SED SEI NOP TAX TAY TXA TYA TSX TXS TCD TDC TCS TSC TXY TYX XBA XCE
DEX DEY INX INY PHA PHP PHB PHD PHK PHX PHY PLA PLP PLB PLD PLX PLY RTS RTL RTI WAI STP""".split())


def asm_size(lines):
    """Bytes a run of assembly lines assembles to (asar syntax), or None if it can't tell
    (macros, incbin, expressions it doesn't follow): a cap for the block harvested there."""
    n = 0
    for ln in lines:
        s = ln.split(";")[0].strip()
        for part in [p.strip() for p in s.split(" : ")] if s else []:
            part = re.sub(r"^[.A-Za-z_][A-Za-z0-9_.]*:\s*", "", part)   # a label
            if not part or part.startswith(("!", "if", "else", "endif", "warnpc", "padbyte", "fillbyte",
                                            "table", "cleartable", "assert", "print", "namespace",
                                            "arch", "hirom", "lorom", "math", "reset", "pushpc", "pullpc")):
                continue
            if part[0] in ".+-" or part.endswith(":"):
                continue
            words = part.split(None, 1)
            op, arg = words[0].upper(), (words[1] if len(words) > 1 else "").strip()
            if op.startswith("%") or op in ("INCBIN", "INCSRC", "PAD", "FILL", "BASE"):
                return None
            if op == "SKIP":
                try:
                    n += int(arg.lstrip("$"), 16 if arg.startswith("$") else 10)
                except ValueError:
                    return None
                continue
            if op in ("DB", "DW", "DL", "DD"):
                unit = {"DB": 1, "DW": 2, "DL": 3, "DD": 4}[op]
                for item in re.findall(r'"[^"]*"|[^,]+', arg):
                    item = item.strip()
                    n += len(item) - 2 if item.startswith('"') else unit
                continue
            base_op, _, suffix = op.partition(".")
            if len(base_op) != 3:
                return None
            if base_op in IMPLIED or not arg or arg.upper() == "A":
                n += 1
            elif base_op in ("BRA", "BEQ", "BNE", "BCC", "BCS", "BPL", "BMI", "BVC", "BVS", "COP", "BRK", "REP", "SEP"):
                n += 2
            elif base_op in ("BRL", "PER", "PEA", "MVN", "MVP"):
                n += 3
            elif base_op in ("JSL", "JML"):
                n += 4
            elif suffix:
                n += {"B": 2, "W": 3, "L": 4}.get(suffix, 3)
            else:
                lit = re.match(r"[#(\[]?\$([0-9A-Fa-f]+)", arg)
                if lit:
                    n += 1 + (len(lit.group(1)) + 1) // 2
                elif arg.startswith("#"):
                    n += 3                              # a symbolic immediate: assume 16-bit (a cap)
                else:
                    n += 3                              # a label: absolute
    return n


def asm_groups(path, per):
    """One assembly file -> {key: {"name", "notes", "where", "starts": [(offset, size cap or None)]}}."""
    stem = os.path.splitext(os.path.basename(path))[0]
    slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    groups, comment, head, key, defines = {}, [], None, None, {}
    cur = None                                          # (group, offset, [lines]) being collected

    def close():
        if cur:
            g, o, body = cur
            g["starts"].append((o, asm_size(body)))

    for ln in lines:
        s = ln.strip()
        if s.startswith(";"):
            text = s.lstrip(";").strip()
            if text and not set(text) <= set("-#=*"):
                comment.append(text)
            continue
        d = DEFINE.match(ln)
        if d:
            defines[d.group(1)] = d.group(2)
        if head is None and s:
            head = comment[:]                           # the file's opening comment
        m = ORG_ANY.match(ln)
        if m:
            close(); cur = None
            ref = m.group(1)
            addr = ref[1:].upper() if ref.startswith("$") else defines.get(ref, "").upper()
            if not addr:
                comment = []
                continue
            if per == "file":
                key = slug
                g = groups.setdefault(key, {"name": stem.replace("_", " "), "notes": " ".join(head or [])[:300],
                                            "where": os.path.basename(path), "starts": []})
            else:
                if comment or key is None:              # a new comment block starts a new section
                    key = f"{slug}/{addr}"
                g = groups.setdefault(key, {"name": (comment[0] if comment else f"{stem} ${addr}")[:80],
                                            "notes": " ".join(comment)[:300],
                                            "where": f"{os.path.basename(path)} org ${addr}", "starts": []})
            try:
                cur = (g, offset(addr), [ln.split(":", 1)[1] if " : " in ln else ""])
            except ValueError:
                cur = None
            comment = []
            continue
        if cur is not None and s:
            if s.lower().startswith(("pad ", "warnpc")):
                close(); cur = None
            else:
                cur[2].append(ln)
        if s:
            comment = []
    close()
    return groups


def harvest_asm(rom_path, asm_dir, prefix, per="file", base_name="us", exclude=(), pre_ips=None):
    """exclude: fnmatch patterns of files the built ROM doesn't carry (alternate versions).
    pre_ips: the IPS the source assembles over (for example rom/source_rom.ips), so a block's extent
    is what the assembly changed, not what the base ROM already had there."""
    import fnmatch
    base, rom = vanilla(base_name), load(rom_path)
    extent_base = apply_ips(base, read_ips(pre_ips)) if pre_ips else base
    files = [os.path.join(asm_dir, f) for f in sorted(os.listdir(asm_dir)) if f.lower().endswith(".asm")
             and not any(fnmatch.fnmatch(f.lower(), x.lower()) for x in exclude)]
    groups = {}
    for f in files:
        for key, g in asm_groups(f, per).items():
            groups.setdefault(key, {**g, "starts": []})["starts"] += g["starts"]
    starts = [(o, k, cap) for k, g in groups.items() for o, cap in g["starts"]]
    blocks = defaultdict(list)
    for s, e, k in blocks_from(extent_base, rom, starts):
        blocks[k].append((s, e))
    for k, g in groups.items():
        g["blocks"] = blocks.get(k, [])
    src = os.path.relpath(asm_dir, PROJECT).replace("\\", "/")
    return entries_from_blocks(base, rom, groups, prefix, src)


def harvest_wc(wc_args, prefix="wc", skip=("event", "data", "objectives", "music", "graphics")):
    """Run a mod's own main with its Space writes recorded (cwd = the mod's folder).
    Each module that writes code is one entry, named from its first space's description."""
    import inspect
    wc = os.getcwd()
    sys.path.insert(0, wc)
    import memory.space as space
    owners = {}
    original = space.Space.__init__

    def init(self, *a, **k):
        original(self, *a, **k)
        for fr in inspect.stack()[1:]:
            rel = os.path.relpath(fr.filename, wc).replace("\\", "/")
            if rel.startswith(("memory/", "utils/", "instruction/", "..")) or rel.startswith("<"):
                continue
            owners[id(self)] = (rel, fr.function)
            break

    space.Space.__init__ = init
    out_path = wc_args[wc_args.index("-o") + 1]
    in_path = wc_args[wc_args.index("-i") + 1]
    sys.argv = ["wc.py"] + list(wc_args)
    import wc as wcmain
    wcmain.main()
    rom = load(out_path)
    base = load(in_path)
    groups = {}
    for sp in space.Space.spaces:
        rel, fn = owners.get(id(sp), ("?", "?"))
        top = rel.split("/")[0]
        if top in skip or rel == "?":
            continue
        s, e = sp.start_address, max(sp.next_address, sp.start_address)
        if e <= s:
            continue
        key = rel[:-3] if rel.endswith(".py") else rel
        g = groups.setdefault(key, {"name": sp.description, "notes": "", "where": rel, "blocks": []})
        g["blocks"].append((s, e))
        if sp.description not in g["notes"] and len(g["notes"]) < 300:
            g["notes"] = (g["notes"] + "; " if g["notes"] else "") + sp.description
    return entries_from_blocks(base, rom, groups, prefix, "worlds-collide")


# The project's known patch sources (paths from the project root; a missing one is skipped):
# what `harvest-known` re-reads. Add a mod's here when its source or patches arrive.
# KNOWN_CATALOG: the file (in data/) a source's entries are written to when it isn't the kit's own
# catalogue: a mod whose source isn't public keeps its entries in its own file, which the kit doesn't ship.
BNW = "mods/brave-new-world/source"
KNOWN_CATALOG = {"bnw": "snes_patches_bnw.json", "bnw-base": "snes_patches_bnw.json",
                 "bnw-post21": "snes_patches_bnw.json", "bnw-optional": "snes_patches_bnw.json"}
KNOWN = [
    ("asm", "bnw", "build/brave-new-world/Brave New World 3.0 FRC.sfc", f"{BNW}/bnw 3.0/asm",
     {"exclude": ["vnw*"], "pre_ips": f"{BNW}/bnw 3.0/rom/source_rom.ips"}),
    ("ips", "bnw-base", [f"{BNW}/bnw 3.0/rom/source rom content"]),
    ("ips", "community", [f"{BNW}/BNW-post-2.1-modifications-main/ips/misc.ips content"]),
    ("ips", "bnw-post21", [f"{BNW}/BNW-post-2.1-modifications-main/ips"]),
    ("ips", "bnw-optional", [f"{BNW}/bnw 3.0/optional/Accessibility", f"{BNW}/bnw 3.0/optional/Gameplay"]),
    ("wc", "wc", "mods/worlds-collide",
     ["-s", "harvest1", "-fs", "-fe", "-fvd", "-fr", "-fj", "-fbs", "-fedc", "-fc"]),
]


def ips_paths(items):
    out = []
    for x in items:
        out += sorted(os.path.join(x, f) for f in os.listdir(x) if f.lower().endswith(".ips"))             if os.path.isdir(x) else [x]
    return out


def known_target(prefix):
    """The catalogue file a KNOWN source's entries go to (KNOWN_CATALOG, else the kit's)."""
    return os.path.join(PR, "data", KNOWN_CATALOG[prefix]) if prefix in KNOWN_CATALOG else CATALOG


def harvest_known(work):
    """Every KNOWN source -> {catalogue file: candidates} (known_target; WC runs its generator in its own folder,
    in a child process)."""
    import subprocess
    cands = {}
    for src in KNOWN:
        kind, prefix = src[0], src[1]
        here = lambda q: os.path.join(PROJECT, q)
        if kind == "asm":
            rom, asm, opts = here(src[2]), here(src[3]), dict(src[4])
            if not (os.path.exists(rom) and os.path.isdir(asm)):
                print("skip", prefix, "(source missing)"); continue
            if opts.get("pre_ips"):
                opts["pre_ips"] = here(opts["pre_ips"])
            got = harvest_asm(rom, asm, prefix, **opts)
        elif kind == "ips":
            dirs = [here(q) for q in src[2] if os.path.exists(here(q))]
            if not dirs:
                print("skip", prefix, "(source missing)"); continue
            got = harvest_ips(ips_paths(dirs), prefix)
        else:
            wc = here(src[2])
            if not os.path.isdir(wc):
                print("skip", prefix, "(source missing)"); continue
            out = os.path.join(work, f"{prefix}_cands.json")
            rom = os.path.join(work, f"{prefix}_harvest.sfc")
            subprocess.run([sys.executable, os.path.abspath(__file__), "harvest-wc", "--prefix", prefix, "--out", out,
                            "--", "-i", VANILLA["us"], "-o", rom] + src[3], cwd=wc, check=True,
                           stdout=subprocess.DEVNULL)
            with open(out, encoding="utf-8") as f:
                got = json.load(f)
        print(f"{prefix}: {len(got)} -> {os.path.basename(known_target(prefix))}")
        cands.setdefault(known_target(prefix), []).extend(got)
    return cands


# --- command line ------------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--catalog", default=CATALOG, help="the file harvest, merge and set write (default: the kit's)")
    ap.add_argument("--extra", action="append", default=[],
                    help="a mod's own catalogue, read with the kit's by scan, show and check (repeatable; also "
                         f"{CATALOGS_ENV})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("scan")
    a.add_argument("rom")
    a.add_argument("--base", default="us", choices=sorted(VANILLA))
    a.add_argument("--json")
    a.add_argument("--all", action="store_true", help="list absent entries too")
    a = sub.add_parser("harvest-asm")
    a.add_argument("rom"); a.add_argument("asm_dir")
    a.add_argument("--prefix", required=True)
    a.add_argument("--per", default="file", choices=("file", "section"))
    a.add_argument("--exclude", action="append", default=[], help="asm files the ROM doesn't carry (glob)")
    a.add_argument("--out", help="candidates JSON (default: merge into the catalogue)")
    a.add_argument("--pre-ips", help="IPS the assembly was built over")
    a = sub.add_parser("harvest-ips")
    a.add_argument("ips", nargs="+", help="IPS files or folders of them")
    a.add_argument("--prefix", required=True)
    a.add_argument("--headered", action="store_true", help="offsets include a 512-byte copier header")
    a.add_argument("--out")
    a = sub.add_parser("harvest-wc")
    a.add_argument("--prefix", default="wc")
    a.add_argument("--out")
    a.add_argument("wc_args", nargs=argparse.REMAINDER)
    a = sub.add_parser("harvest-known", help="re-harvest every known source into the catalogue")
    a.add_argument("--work", default=os.path.join(PR, "build", "patch_catalog"))
    a = sub.add_parser("merge"); a.add_argument("candidates")
    a = sub.add_parser("check")
    a = sub.add_parser("show"); a.add_argument("id")
    a = sub.add_parser("set", help="record an entry's PR answer after review")
    a.add_argument("id")
    a.add_argument("--status", required=True, choices=STATUSES)
    a.add_argument("--feature", help="PrKit.Ff6.<Class> or the mod plugin's class")
    a.add_argument("--data", help="JSON: what the feature needs from the mod (its rules, table, ids)")
    a.add_argument("--evidence", required=True, help="doc, test or probe that shows it")
    a.add_argument("--notes")
    args = ap.parse_args(argv)

    if args.cmd == "scan":
        cat = read_catalog(args.extra)
        rom, base = load(args.rom), vanilla(args.base)
        results, claimed = scan(rom, base, cat, args.base)
        spans = unclaimed(rom, base, claimed)
        shown = [r for r in results if args.all or r["state"] != "absent"]
        for r in sorted(shown, key=lambda r: (r["state"], r["pr"], r["id"])):
            extra = f"  -> {r['feature']}" if r.get("feature") else ""
            print(f"{r['state']:8} {r['hits']:>7}  {r['pr']:11} {r['id']}: {r['name'][:60]}{extra}")
        for line in summary(results, spans):
            print(line)
        if args.json:
            with open(args.json, "w", encoding="utf-8") as f:
                json.dump({"rom": os.path.basename(args.rom), "base": args.base,
                           "patches": results, "unclaimed": spans}, f, indent=1)
            print("wrote", args.json)
        return 0
    if args.cmd in ("harvest-asm", "harvest-wc", "harvest-ips"):
        if args.cmd == "harvest-asm":
            cands = harvest_asm(args.rom, args.asm_dir, args.prefix, args.per, exclude=args.exclude,
                                pre_ips=args.pre_ips)
        elif args.cmd == "harvest-ips":
            cands = harvest_ips(ips_paths(args.ips), args.prefix, headered=args.headered)
        else:
            wa = args.wc_args[1:] if args.wc_args[:1] == ["--"] else args.wc_args
            cands = harvest_wc(wa, args.prefix)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(cands, f, indent=1)
            print(f"{len(cands)} candidates -> {args.out}")
        else:
            cat = read_file(args.catalog, missing_ok=True)
            n, r = merge(cat, cands)
            write_catalog(cat, args.catalog)
            print(f"{n} new, {r} refreshed -> {args.catalog}")
        return 0
    if args.cmd == "harvest-known":
        os.makedirs(args.work, exist_ok=True)
        for path, cands in harvest_known(args.work).items():
            cat = read_file(path, missing_ok=True)
            n, r = merge(cat, cands)
            write_catalog(cat, path)
            print(f"{n} new, {r} refreshed -> {path}")
        return 0
    if args.cmd == "merge":
        with open(args.candidates, encoding="utf-8") as f:
            cands = json.load(f)
        cat = read_file(args.catalog, missing_ok=True)
        n, r = merge(cat, cands)
        write_catalog(cat, args.catalog)
        print(f"{n} new, {r} refreshed -> {args.catalog}")
        return 0
    if args.cmd == "check":
        errs = [e for p in read_catalog(args.extra)["patches"] for e in check_entry(p)]
        print("\n".join(errs) or "catalogue ok")
        return 1 if errs else 0
    if args.cmd == "set":
        cat = read_file(args.catalog)
        for p in cat["patches"]:
            if p["id"] == args.id:
                pr = {"status": args.status, "evidence": args.evidence}
                if args.feature:
                    pr["feature"] = args.feature
                if args.data:
                    pr["data"] = json.loads(args.data)
                p["pr"] = pr
                if args.notes:
                    p["notes"] = args.notes
                errs = check_entry(p)
                if errs:
                    print("\n".join(errs)); return 1
                write_catalog(cat, args.catalog)
                print(args.id, "->", args.status)
                return 0
        print("no such entry")
        return 1
    if args.cmd == "show":
        for p in read_catalog(args.extra)["patches"]:
            if p["id"] == args.id:
                print(json.dumps(p, indent=1))
                return 0
        print("no such entry")
        return 1


if __name__ == "__main__":
    sys.exit(main())
