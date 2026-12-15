"""A Pixel Remaster's map chests and the SNES chests they stand for (kit tool, any PR game).

PR chests are entities in a map's entity_default.json (and an event's ev_*.json layer) with action_id 6:
content_id (content.csv; 1 = gil, content_num the amount), flag_id (the PR's own numbering: not the SNES
chest's), script_id (a scripted chest: a monster-in-a-box, a gift). The PR keeps some places twice (a town's
two versions): the copies of one chest share its flag, so a chest is a flag, and every entity with it takes
the contents.

The PR renumbers chests and moves maps, so SNES and PR chests are matched by layout (align): for each SNES map
and PR map folder, the pixel offset under which the most chests with the same contents line up; every chest
of the map then takes the PR chest at its spot, the strongest alignments first (two chests or more agree),
then the weak ones (one chest agrees) nearest first and only where the contents agree. A game's porter reads
its own SNES chests and supplies a few rules (fits, where_ok ...).

    ents = pr_chests.scan(root)                         # the game's extracted data (or pr/vanilla)
    st = pr_chests.align(snes, ents, key)               # snes {id: {"map", "x", "y", ...}} in tiles
    found = pr_chests.copies(st, ents)                  # {SNES id: [PR entities of its flag]}
    pr_chests.set_props(doc, {obj id: {"content_id": 12, "content_num": 1}})
"""
import glob
import json
import os
from collections import Counter, defaultdict


def key_of(content_id, num):
    """A chest's contents as the matcher compares them: ("gil", amount) or ("content", content id)."""
    return ("gil", num) if content_id == 1 else ("content", content_id)


def scan(root):
    """Every chest entity under a game's data folder: {file (absolute), group (the map's asset group), obj, key,
    x, y (pixels), script, flag}. Kept per folder (prkit.gdcache: the game's own chests are the same every run)."""
    from prkit import gdcache
    out = gdcache.memo(root, "pr_chests", lambda: _scan(root), version=1)
    return [dict(e, key=tuple(e["key"])) for e in out]


def _scan(root):
    out = []
    files = glob.glob(os.path.join(root, "map_*", "**", "entity_default.json"), recursive=True) \
        + glob.glob(os.path.join(root, "map_*", "**", "ev_*.json"), recursive=True)
    for f in sorted(files):
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        if '"flag_id"' not in text or '"content_id"' not in text:
            continue
        for layer in json.loads(text).get("layers", []):
            for o in layer.get("objects", []) or []:
                p = {x["name"]: x["value"] for x in o.get("properties", [])}
                if p.get("action_id") == 6 and "content_id" in p:
                    group = os.path.relpath(f, root).replace("\\", "/").split("/")[0]
                    out.append({"file": f, "group": group, "obj": o["id"], "key": key_of(p["content_id"], p.get("content_num")),
                                "x": o.get("x", 0), "y": o.get("y", 0), "script": p.get("script_id", 0),
                                "flag": p.get("flag_id")})
    return out


class Claims:
    """Which SNES chest holds which PR flag, per PR file (a flag's copy in another file may belong to another
    SNES chest: a place's two versions)."""

    def __init__(self, snes):
        self.snes = snes
        self.claim, self.owner, self.groups, self.first = {}, {}, defaultdict(set), {}

    def take(self, sid, e, f):
        self.claim[sid], self.owner[(e["flag"], f)] = e["flag"], sid
        self.first.setdefault(e["flag"], sid)
        self.groups[self.snes[sid]["map"]].add(e["group"])

    def give(self, sid, flag, f, holder):
        """Hand the flag (in file f) from holder to sid."""
        del self.claim[holder]
        for k in [k for k, b in self.owner.items() if b == holder]:
            del self.owner[k]
        self.claim[sid], self.owner[(flag, f)] = flag, sid
        if self.first.get(flag) == holder:
            self.first[flag] = sid


def align(snes, ents, key, tol=8, fits=None, where_ok=None, weak_ok=None, skip_weak=None, size_off=None, tile=16):
    """Claims of SNES chests on PR chest entities by layout (see the module notes).

    snes: {id: {"map": SNES map, "x", "y": tiles, ...}}; ents: scan()'s entities, each with its "flag";
    key(chest): the SNES chest's contents as key_of has them (None: a box, nothing to vote with).
    Rules a game may add: fits(chest, entity) (a box only on a box), where_ok(id, file) (the chest's area),
    weak_ok(id, chest, entity, keyed) (a weak alignment's claim; default: the contents agree), skip_weak(id, chest),
    size_off(map, folder) (the weak alignments' tie-break after distance)."""
    fits = fits or (lambda c, e: True)
    where_ok = where_ok or (lambda sid, f: True)
    weak_ok = weak_ok or (lambda sid, c, e, keyed: e["key"] == key(c))
    skip_weak = skip_weak or (lambda sid, c: False)
    size_off = size_off or (lambda m, d: 0)
    # a map's offset is voted over all its layers (a PR map folder); a flag is still claimed per file
    by_dir = defaultdict(list)
    for e in ents:
        by_dir[os.path.dirname(e["file"])].append(e)
    by_map = defaultdict(list)
    for sid, c in snes.items():
        by_map[c["map"]].append((sid, c))
    cands = []
    for m, chests in by_map.items():
        keyed = [(sid, c) for sid, c in chests if key(c)]
        for d, fe in by_dir.items():
            offs = Counter()
            for sid, c in keyed:
                for e in fe:
                    if e["key"] == key(c):
                        offs[(e["x"] - tile * c["x"], e["y"] - tile * c["y"])] += 1
            for (dx, dy), n in offs.most_common(2):
                cands.append((n, m, d, dx, dy, len(keyed)))
    cands.sort(key=lambda t: -t[0])
    st = Claims(snes)
    for strong in (True, False):
        for n, m, d, dx, dy, keyed in (cands if strong else sorted(cands, key=lambda t: (abs(t[3]) + abs(t[4]), size_off(t[1], t[2])))):
            if (n >= 2) != strong:
                continue
            for sid, c in by_map[m]:
                if not strong and skip_weak(sid, c):
                    continue
                x, y = tile * c["x"] + dx, tile * c["y"] + dy
                near = [e for e in by_dir[d] if abs(e["x"] - x) <= tol and abs(e["y"] - y) <= tol and e["flag"] is not None
                        and fits(c, e)]
                if not near:
                    continue
                # a folder may hold a place's two versions on the same spots: an entity no one claimed yet, the
                # one whose contents agree
                pool = [e for e in near if (e["flag"], e["file"]) not in st.owner] or near
                e = min(pool, key=lambda e: (e["key"] != key(c), abs(e["x"] - x) + abs(e["y"] - y)))
                f = e["file"]
                if sid in st.claim or (e["flag"], f) in st.owner or not where_ok(sid, f):
                    continue
                if not strong and not weak_ok(sid, c, e, keyed):
                    continue
                st.take(sid, e, f)
    return st


def flag_order(st, snes, ents, key, span=3, slack=4, passes=4):
    """flag_order_pass until nothing moves (a repaired chest is the next one's neighbour). {id: (old, new)}"""
    moved = {}
    for _ in range(passes):
        m = flag_order_pass(st, snes, ents, key, span, slack)
        if not m:
            break
        for sid, (a, b) in m.items():
            moved[sid] = (moved[sid][0] if sid in moved else a, b)
    return {sid: ab for sid, ab in moved.items() if ab[0] != ab[1]}


def flag_order_pass(st, snes, ents, key, span=3, slack=4):
    """A repair pass for a game whose PR numbered chest flags in the SNES chests' order, give or take a map's
    reordering: a chest whose flag lies far from its neighbours' (flag - id more than `slack` off the median of
    the `span` chests before it, of those after it, and off the nearest chest's on each side), or that has none, takes the one flag with its contents that fits,
    if that flag is free or held by another such chest. Layout can't tell two chests with the same contents
    apart (a swapped pair), nor place a room the PR re-laid out. Unmatched chests then take the one free PR chest
    with their contents, if there is exactly one. Returns {id: (old flag, new flag)}."""
    order = sorted(snes)
    off0 = {sid: fl - sid for sid, fl in st.claim.items()}

    def median(ds):
        ds = sorted(ds)
        return (ds[(len(ds) - 1) // 2] + ds[len(ds) // 2]) / 2 if ds else None
    # each side's own run (a map's chests end one run and start another)
    exp = {}
    for i, sid in enumerate(order):
        before = [off0[n] for n in order[:i] if n in off0]
        after = [off0[n] for n in order[i + 1:] if n in off0]
        exp[sid] = [m for m in (median(before[-span:]), median(after[:span]),     # each side's run, and the
                                before[-1] if before else None, after[0] if after else None)   # nearest chest's
                    if m is not None]
    ok = lambda sid, fl: any(abs(fl - sid - m) <= slack for m in exp[sid])
    by_flag = defaultdict(list)
    for e in ents:
        if e["flag"] is not None:
            by_flag[e["flag"]].append(e)
    holders = defaultdict(set)
    for sid, fl in st.claim.items():
        holders[fl].add(sid)
    bad = {sid for sid in order if key(snes[sid]) and (sid not in st.claim or not ok(sid, st.claim[sid]))}
    plan = {}
    for sid in bad:
        k = key(snes[sid])
        fits = {fl for fl, es in by_flag.items() if ok(sid, fl) and any(e["key"] == k for e in es)
                and holders[fl] <= bad}
        if len(fits) == 1:
            plan[sid] = fits.pop()
    n = Counter(plan.values())
    plan = {sid: fl for sid, fl in plan.items() if n[fl] == 1 and st.claim.get(sid) != fl}

    def release(sid):
        if sid in st.claim:
            fl = st.claim.pop(sid)
            for k in [k for k, b in st.owner.items() if b == sid]:
                del st.owner[k]
            if st.first.get(fl) == sid:
                del st.first[fl]
    moved = {sid: (st.claim.get(sid), fl) for sid, fl in plan.items()}
    for sid, fl in plan.items():
        release(sid)
        for h in list(holders[fl]):
            if h not in plan:
                moved[h] = (fl, None)
            release(h)
    for sid, fl in plan.items():
        e = next(e for e in by_flag[fl] if e["key"] == key(snes[sid]))
        st.take(sid, e, e["file"])
    # the last ones: an unmatched chest takes the only free PR chest with its contents
    free = defaultdict(list)
    taken = set(st.claim.values())
    for fl, es in by_flag.items():
        if fl not in taken:
            for k in {e["key"] for e in es}:
                free[k].append(fl)
    for sid in order:
        k = key(snes[sid])
        if sid not in st.claim and k and len(free.get(k, ())) == 1 and sum(1 for s in order if s not in st.claim and key(snes[s]) == k) == 1:
            fl = free[k][0]
            e = next(e for e in by_flag[fl] if e["key"] == k)
            st.take(sid, e, e["file"])
            moved[sid] = (moved.get(sid, (None,))[0], fl)
    return moved


def copies(st, ents, where_ok=None):
    """{SNES id: [the PR entities of its flag]}: the copies in files it claimed, and a copy no SNES chest claimed
    (a place's other version) for the flag's first claimant, where where_ok allows."""
    where_ok = where_ok or (lambda sid, f: True)
    instances = defaultdict(list)
    for e in ents:
        if e["flag"] is not None:
            instances[e["flag"]].append(e)
    out = {}
    for sid, fl in st.claim.items():
        out[sid] = [e for e in instances[fl]
                    if st.owner.get((fl, e["file"])) == sid
                    or ((fl, e["file"]) not in st.owner and st.first.get(fl) == sid and where_ok(sid, e["file"]))]
    return out


def message_key(current, gil):
    """A chest's "obtained" line for its contents: the PR keys it T000n_01_01 for an item, weapon, armor or
    ability and T000n_03_01 for gil (n: the chest's look); other keys are kept."""
    import re
    m = re.fullmatch(r"(T\d{4})_0[13]_01", current or "")
    return f"{m.group(1)}_{'03' if gil else '01'}_01" if m else current


def is_chest(o):
    """A map object that is a chest (action 6 with contents), as scan finds them."""
    p = {x["name"]: x["value"] for x in o.get("properties", [])}
    return p.get("action_id") == 6 and "content_id" in p


def entity_props(doc, obj, only=None):
    """{property: value} of object obj in a map document. The PR reuses object ids within a room's files (a chest
    and a trigger or a staircase may share one): only (an object test, e.g. is_chest) picks the one meant."""
    o = next(o for layer in doc.get("layers", []) for o in (layer.get("objects") or [])
             if o["id"] == obj and (only is None or only(o)))
    return {x["name"]: x["value"] for x in o.get("properties", [])}


def max_entity_id(room):
    """The highest entity_id (and object id) in a room folder's entity layers: a script finds an entity (a chest
    to open) by its entity_id, which a plain chest may lack (0)."""
    top = 0
    for f in glob.glob(os.path.join(room, "entity_default.json")) + glob.glob(os.path.join(room, "ev_*.json")):
        with open(f, encoding="utf-8") as fh:
            doc = json.load(fh)
        for layer in doc.get("layers", []):
            for o in layer.get("objects", []) or []:
                p = {x["name"]: x["value"] for x in o.get("properties", [])}
                top = max(top, o["id"], p.get("entity_id") or 0)
    return top


def set_props(doc, objs, only=None):
    """Set entity properties in a map document: objs {object id: {property: value}} (added when missing); only
    (an object test, e.g. is_chest) limits it to the objects meant, since object ids repeat within a room.
    Returns how many entities changed."""
    n = 0
    for layer in doc.get("layers", []):
        for o in layer.get("objects", []) or []:
            if o["id"] in objs and (only is None or only(o)):
                want = objs[o["id"]]
                props = o.setdefault("properties", [])
                for prop in props:
                    if prop["name"] in want:
                        prop["value"] = want[prop["name"]]
                have = {prop["name"] for prop in props}
                for k, val in want.items():
                    if k not in have:
                        props.append({"name": k, "type": "string" if isinstance(val, str) else "int", "value": val})
                n += 1
    return n
