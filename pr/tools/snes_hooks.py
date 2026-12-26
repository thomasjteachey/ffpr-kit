"""The code hooks a mod's patch installs, read from its bytes against the vanilla ROM (kit tool, any SNES game).

A hook is where the mod sends the game's own code into code of its own:

  * a JML or JSL (5C / 22) the mod wrote over the game's code (not over free space: bytes the vanilla ROM keeps as
    00 or FF), whose target is code the mod changed or added;
  * a changed entry of one of the game's handler tables (a jump table the game dispatches through: FF V's event
    commands), whose new target is code the mod changed or added.

A port that leaves a hook out leaves that part of the mod out: gate G2's `mod-hooks` rule (kit.py port-check --static)
asks for every hook to be listed in the mod's own classification file (data/port_check/mod_hooks/<mod>.json) as
ported, with the port output that proves it, or as not ported, with a reason. Those not-ported rows are the mod's
"Known limits".

    .venv/Scripts/python tools/snes_hooks.py MOD.sfc VANILLA.sfc --banks C0 C1 C2 --table C0A508:112   # lists them
    .venv/Scripts/python tools/snes_hooks.py --limits data/port_check/mod_hooks/<mod>.json   # release notes' list
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import snes_disasm as D  # noqa: E402

FREE = (0x00, 0xFF)


def _rom(data, mapper=None):
    return D.Rom(bytes(data), mapper or ("hirom" if len(data) <= 0x400000 else "exhirom"))


def _offset(rom, addr):
    try:
        return rom.offset(addr)
    except Exception:
        return None


def _changed_code(mod, van, mrom, addr, n=4):
    """True when the n bytes at SNES address addr are the mod's own (past the vanilla ROM's end, or different)."""
    o = _offset(mrom, addr)
    if o is None or o + n > len(mod.data):
        return False
    return o + n > len(van.data) or mod.data[o:o + n] != van.data[o:o + n]


def long_hooks(mod, van, banks):
    """[{"at", "kind", "target"}]: the JML/JSL the mod wrote over the vanilla code of `banks` (SNES bank numbers)."""
    out = []
    for bank in banks:
        start = _offset(mod, bank << 16)
        if start is None:
            continue
        i = 0
        while i < 0x10000 - 3:
            o = start + i
            if o + 4 > len(mod.data) or o + 4 > len(van.data):
                break
            b = mod.data[o]
            if (b in (0x5C, 0x22) and b != van.data[o] and mod.data[o + 1:o + 4] != van.data[o + 1:o + 4]
                    and not all(x in FREE for x in van.data[o:o + 4])):
                target = int.from_bytes(mod.data[o + 1:o + 4], "little")
                if _changed_code(mod, van, mod, target):
                    out.append({"at": f"{bank << 16 | i:06X}", "kind": "JML" if b == 0x5C else "JSL",
                                "target": f"{target:06X}"})
                    i += 4
                    continue
            i += 1
    return out


def table_hooks(mod, van, tables):
    """[{"at", "kind": "table", "name", "target"}]: the changed entries of the game's handler tables. A table:
    {"at": SNES address, "count": entries, "size": 2 (a 16-bit pointer in "bank") or 3, "bank": the code's bank,
    "name": what an entry is, "keys": [the key of each entry, e.g. its command code] (default the index)}."""
    out = []
    for t in tables:
        at = int(str(t["at"]).replace("/", ""), 16)
        size, bank = int(t.get("size", 2)), int(str(t.get("bank", f"{at >> 16:X}")), 16)
        keys = t.get("keys") or list(range(int(t["count"])))
        base = _offset(mod, at)
        for k in range(int(t["count"])):
            o = base + size * k
            m, v = mod.data[o:o + size], van.data[o:o + size]
            if m == v:
                continue
            target = int.from_bytes(m, "little") | (bank << 16 if size == 2 else 0)
            if _changed_code(mod, van, mod, target, 2):
                key = keys[k] if k < len(keys) else k
                out.append({"at": f"{at + size * k:06X}", "kind": "table",
                            "name": f"{t.get('name', 'entry')} {key:02X}" if isinstance(key, int) else f"{t.get('name')} {key}",
                            "target": f"{target:06X}"})
    return out


def hooks(mod_data, van_data, banks, tables=(), mapper=None):
    """Every hook: long_hooks over `banks`, then table_hooks."""
    mod, van = _rom(mod_data, mapper), _rom(van_data, mapper)
    return long_hooks(mod, van, banks) + table_hooks(mod, van, tables)


def load_classes(path):
    """A mod's classification file: {"mod", "match": [globs of port/mod names], "hooks": {address: row}} where a row
    is {"status": "ported", "by": "<port file>#<json key>" (or a list; the port must ship a non-empty value),
    "what", "proof" (what showed it works, if anything did)} or {"status": "not ported", "what", "reason"}."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def known_limits(doc):
    """Markdown bullets of a classification file's rows that aren't fully ported (a release's "Known limits"):
    the partly ported first."""
    rows = [r for _, r in sorted((doc.get("hooks") or {}).items()) if r.get("status") != "ported"]
    rows.sort(key=lambda r: r.get("status") != "partly")
    out = []
    for r in rows:
        what = r.get("what", "")
        state = "partly ported" if r.get("status") == "partly" else "not ported"
        out.append(f"- {what[:1].upper()}{what[1:]}: {state} ({r.get('reason', '')}).")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mod", nargs="?")
    ap.add_argument("vanilla", nargs="?")
    ap.add_argument("--banks", nargs="+", default=["C0", "C1", "C2", "C3", "C4"])
    ap.add_argument("--table", nargs="*", default=[], help="ADDR:COUNT (16-bit entries in the address's bank)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--limits", metavar="CLASSES", help="print a classification file's not-ported rows as Markdown")
    a = ap.parse_args(argv)
    if a.limits:
        with open(a.limits, encoding="utf-8") as f:
            print("\n".join(known_limits(json.load(f))))
        return
    mod, van = open(a.mod, "rb").read(), open(a.vanilla, "rb").read()
    tables = [{"at": t.split(":")[0], "count": int(t.split(":")[1])} for t in a.table]
    hs = hooks(mod, van, [int(b, 16) for b in a.banks], tables)
    if a.json:
        print(json.dumps(hs, indent=1))
    else:
        for h in hs:
            print(f"{h['at']} {h['kind']:5} -> {h['target']} {h.get('name', '')}")
        print(f"{len(hs)} hooks")


if __name__ == "__main__":
    main()
