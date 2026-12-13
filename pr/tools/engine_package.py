"""A port's battle-engine package: the mod's own code for each dialect routine it changed, for the kit's
65816 core (kit tool; plugin/PrKit/Engine, pr/docs/one-button-porting.md "Battle engine code").

    python tools/engine_package.py ff6 MOD.sfc --out mods/<Mod>/engine_vm.json [--dialect data/...json]

For each routine in the game's engine dialect (data/snes_engine_dialect_<game>.json), the code reachable
from its entry is traced in the mod's ROM (snes_disasm.trace; a call to one of the dialect's primitives returns untraced). The
package carries the bytes of every reached instruction that is the mod's: inside a vanilla routine the mod
changed, or new code. A routine whose reached code is all vanilla's is left out (the PR's own calculation
stays). A reached vanilla routine the mod didn't change, and that isn't a primitive, is listed under
"needs": its bytes are never shipped, and the core stops there (the PR's own result stands) until the
dialect gives it a primitive. A primitive the mod rewrote is listed under "changed_primitives" for review
(it still runs natively). The ROM itself is never shipped.

Besides the dialect's calculation points, every formula routine the classifier (engine_routines.measure) finds
changed goes in under its own address ("C2/0B83") with its entry widths ("flags"); "no_point" lists those no PR
calculation point runs yet, "moved" those whose vanilla entry the mod no longer enters (entry_alive).
--no-formulas keeps only the calculation points.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import engine_routines as ER  # noqa: E402
import snes_disasm as D  # noqa: E402

PR = os.path.dirname(HERE)
PACKAGE = "engine_vm.json"


def dialect_path(game):
    return os.path.join(PR, "data", f"snes_engine_dialect_{game}.json")


def addr(text):
    return int(str(text).replace("/", "").replace("$", ""), 16)


def _addr_set(mapper, routines, keep, size, base_len):
    """Every SNES address inside the routines `keep` selects (the code a trace stops at)."""
    out = set()
    for r in routines:
        if not keep(r):
            continue
        for off in range(r["off"], min(r["off_end"], base_len)):
            out.add(ER.addr_of(mapper, off))
    return out


def entry_alive(base, mod, mapper, entry):
    """Does the mod still reach this vanilla entry? A JSR/JMP to it in its bank, a JSL/JML anywhere, or a table word
    the mod kept where vanilla had it. A mod that rewrote a routine's start and called its new code from elsewhere
    leaves the old entry in the middle of other code (running it from there means nothing). Lenient: a word the mod
    wrote anywhere in the bank counts."""
    bank, lo, hi = entry >> 16, entry & 0xFF, entry >> 8 & 0xFF
    off = ER.file_of(mapper, bank, entry & 0xFFFF, len(mod))
    if off is not None and base[off:off + 3] == mod[off:off + 3]:
        return True                      # the routine still starts as vanilla's (reached by a branch or a fall-through)
    b0, b1 = ER.bank_range(mapper, bank, len(mod))
    seg, vseg = mod[b0:b1], base[b0:b1]
    if bytes([0x20, lo, hi]) in seg or bytes([0x4C, lo, hi]) in seg or bytes([0xFC, lo, hi]) in seg:
        return True
    if bytes([0x22, lo, hi, bank]) in mod or bytes([0x5C, lo, hi, bank]) in mod:
        return True
    word, i = bytes([lo, hi]), seg.find(bytes([lo, hi]))
    while i >= 0:                        # a table word vanilla had there too, or one the mod wrote (a moved table)
        if vseg[i:i + 2] == word or vseg[i:i + 2] != seg[i:i + 2]:
            return True
        i = seg.find(word, i + 1)
    return False


def build(game, rom_path, dialect_file=None, force=False, formulas=True, only=None):
    """The package for `rom_path`: the dialect's calculation points the mod changed, and (formulas) every formula
    routine the classifier finds changed (engine_routines.measure), each under its own address with its entry widths.
    `force`: treat every reached routine as the mod's (a check of the core on vanilla code); `only`: these routine
    addresses (C2/0B83 ...) instead of the classifier's list."""
    import bisect
    g = ER.GAMES[game]
    mapper = g["mapper"]
    dialect_file = dialect_file or dialect_path(game)
    with open(dialect_file) as f:
        dialect = json.load(f)
    base, mod = ER.load(g["base"]), ER.load(rom_path)
    routines = ER.place(ER.parse_listing(g["listing"]), game, base)
    starts = [r["off"] for r in routines]
    lines = ER.line_index(routines)
    size = len(mod)

    def routine_at(off):
        i = bisect.bisect_right(starts, off) - 1
        return routines[i] if i >= 0 and off < routines[i]["off_end"] else None

    cache = {}

    def changed(r):
        if id(r) not in cache:
            cache[id(r)] = force or any(base[o] != mod[o] for o in range(r["off"], min(r["off_end"], len(base))))
        return cache[id(r)]

    rom = D.Rom(mod, mapper)
    prims = {addr(a) for a in dialect.get("primitives", {})}
    # a trace stops in vanilla code the mod left alone (its bytes never ship): a call or jump there is a need
    stop = set() if force else _addr_set(mapper, routines, lambda r: not r.get("free") and not changed(r), size, len(base))
    stop -= prims
    out = {"dialect": os.path.basename(dialect_file), "game": game, "routines": {}, "code": [], "needs": {},
           "left_out": [], "no_point": [], "moved": []}
    entries = []                         # (name, entry, m8, x8, extra)
    for name, spec in dialect.get("routines", {}).items():
        flags = spec.get("flags", "m8x8")
        entries.append((name, addr(spec["vanilla"]), "m8" in flags, "x8" in flags, {}))
    point_entries = {addr(spec["vanilla"]): name for name, spec in dialect.get("routines", {}).items()}
    if formulas:
        if only:
            wanted = [(int(a[:2], 16), int(a[3:], 16)) for a in only]
            rows = []
            for bank, a in wanted:
                off = ER.file_of(mapper, bank, a, size)
                r = routine_at(off) if off is not None else None
                if r is not None:
                    rows.append({"at": ER.addr_str(mapper, r["off"]), "routine": r["name"], "cls": "formula"})
        else:
            rows = [x for x in ER.measure(game, rom_path)["rows"] if x["cls"] == "formula"]
        for x in rows:
            off = ER.file_of(mapper, int(x["at"][:2], 16), int(x["at"][3:], 16), size)
            r = routine_at(off)
            if r is None:
                continue
            entry = ER.addr_of(mapper, r["off"])
            if entry in point_entries:
                continue                 # a calculation point already
            if not force and not entry_alive(base, mod, mapper, entry):
                out["moved"].append(x["at"])
                continue                 # the mod no longer enters here (its new code is reached from its hooks)
            m8, x8 = ER.entry_flags(r, lines)
            entries.append((x["at"], entry, m8, x8, {"class": "formula", "name": r["name"],
                                                     "flags": f"m{8 if m8 else 16}x{8 if x8 else 16}"}))
    keep = set()
    reached_by_point = {}
    for name, entry, m8, x8, extra in entries:
        own_stop = stop - {entry}
        # a call into vanilla code returns (its need is answered natively); a jump there ends the path
        code = D.trace(rom, [(entry, m8, x8)], native=prims | own_stop, stop=own_stop)
        mine, needs = set(), {}
        for a, insn in code.insns.items():
            if a in prims or a in stop:
                continue
            off = ER.file_of(mapper, a >> 16, a & 0xFFFF, size)
            if off is None:
                continue
            r = routine_at(off)
            new = off + insn.size > len(base) or r is None or r.get("free") or \
                any(base[off + i] != mod[off + i] for i in range(insn.size))
            if new or (r is not None and changed(r)):
                mine.update(range(off, off + insn.size))
            # calls, jumps and fall-throughs into vanilla code the mod left alone
            succ = []
            if insn.target is not None and insn.mn not in ("PER",):
                succ.append(insn.target)
            if insn.kind in ("op", "branch", "call"):
                succ.append(insn.next)
            for t in succ:
                if t in stop and t not in prims:
                    toff = ER.file_of(mapper, t >> 16, t & 0xFFFF, size)
                    tr = routine_at(toff) if toff is not None else None
                    needs[f"{t:06X}"] = tr["name"] if tr else "?"
        if not mine:
            out["left_out"].append(name)
            continue
        keep |= mine
        if name in dialect.get("routines", {}):
            reached_by_point[name] = set(code.insns)
        row = {"entry": f"{entry:06X}", "bytes": len(mine), "instructions": len(code.insns)}
        row.update(extra)
        out["routines"][name] = row
        if needs:
            out["needs"][name] = needs
    # which calculation point runs each formula routine (the point's trace reaches its entry)
    for name, row in out["routines"].items():
        if row.get("class") != "formula":
            continue
        pts = sorted(p for p, reach in reached_by_point.items() if addr(row["entry"]) in reach)
        if pts:
            row["point"] = pts[0]
        else:
            out["no_point"].append(name)
    # a primitive the mod rewrote runs natively all the same: listed for review (its meaning may have changed)
    for a, spec in dialect.get("primitives", {}).items():
        off = ER.file_of(mapper, addr(a) >> 16, addr(a) & 0xFFFF, size)
        if off is not None and off + 8 <= len(base) and base[off:off + 8] != mod[off:off + 8]:
            out.setdefault("changed_primitives", {})[a] = spec.get("op", "")
    # contiguous runs, by SNES address
    run = None
    for off in sorted(keep):
        if run and off == run[0] + len(run[1]):
            run[1].append(mod[off])
        else:
            if run:
                out["code"].append({"at": f"{ER.addr_of(mapper, run[0]):06X}", "hex": bytes(run[1]).hex().upper()})
            run = [off, [mod[off]]]
    if run:
        out["code"].append({"at": f"{ER.addr_of(mapper, run[0]):06X}", "hex": bytes(run[1]).hex().upper()})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("game", choices=sorted(ER.GAMES))
    ap.add_argument("rom")
    ap.add_argument("--out", required=True)
    ap.add_argument("--dialect")
    ap.add_argument("--no-formulas", action="store_true", help="only the dialect's calculation points")
    a = ap.parse_args(argv)
    pkg = build(a.game, a.rom, a.dialect, formulas=not a.no_formulas)
    with open(a.out, "w") as f:
        json.dump(pkg, f, indent=1)
    for name, r in pkg["routines"].items():
        print(f"{name}: entry {r['entry']}, {r['bytes']} bytes of the mod's code ({r['instructions']} instructions reached)"
              + (f"; needs primitives for {pkg['needs'][name]}" if name in pkg["needs"] else ""))
    for at, op in pkg.get("changed_primitives", {}).items():
        print(f"primitive {at} ({op}): the mod changed it; it still runs natively (review what it does now)")
    for name in pkg["left_out"]:
        print(f"{name}: the mod's code is vanilla's: left to the PR")
    if pkg["no_point"]:
        print(f"{len(pkg['no_point'])} formula routines no calculation point runs yet: {', '.join(pkg['no_point'])}")
    print(f"wrote {a.out}")


if __name__ == "__main__":
    sys.exit(main())
