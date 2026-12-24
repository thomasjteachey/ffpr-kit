"""Two ports compared cell by cell: what a porter change, a kit pin or a release did to a mod's data.

    .venv/Scripts/python tools/port_diff.py A B [--show N] [--only GLOB ..] [--json OUT] [--exit-code]

A and B are each a port's folder (a Magicite mod folder: master/, message/, monster_ai/ ...) or a player zip (the
Magicite folder inside it is what's compared, so a release zip and a fresh port line up; two zips also compare the
files beside it, the plugin's data). The answer is in the game's terms, not in bytes:

  a master table (.csv)   rows added and removed by id, and each changed cell: id, column, A's value -> B's
  a text file (.txt)      message keys added, removed and changed
  a JSON file             the paths whose values differ (a file that only reformats is the same)
  anything else           same or different, with sizes

The porter's own reports (port_report.txt, port_misses.json) are left out unless --reports. Exit 0 unless
--exit-code is given and something differs (then 1). Reads only.
"""
import csv
import fnmatch
import io
import json
import os
import re
import sys
import zipfile

REPORTS = {"port_report.txt", "port_misses.json"}
MAGICITE_RE = re.compile(r"^(?:.*/)?[^/]+_Data/StreamingAssets/Magicite/([^/]+)/(.+)$")
SKIP_DIRS = {"__pycache__"}


class Source:
    """A port folder or a zip: .magicite {relative path: read()}, .other {path: read()} (a zip's files beside it)."""

    def __init__(self, path, mod=None):
        self.path = path
        self.magicite, self.other = {}, {}
        if os.path.isdir(path):
            self._folder(path, mod)
        elif zipfile.is_zipfile(path):
            self._zip(path, mod)
        else:
            raise FileNotFoundError(f"{path}: not a folder or a zip")

    def _folder(self, root, mod):
        found = {}
        for dirpath, dirnames, files in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for f in files:
                full = os.path.join(dirpath, f)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                found[rel] = (lambda p=full: open(p, "rb").read())
        self._split(found, mod, whole_is_port=True)

    def _zip(self, path, mod):
        z = zipfile.ZipFile(path)
        found = {n: (lambda n=n: z.read(n)) for n in z.namelist() if not n.endswith("/")}
        self._split(found, mod, whole_is_port=False)

    def _split(self, found, mod, whole_is_port):
        mods = sorted({m.group(1) for m in map(MAGICITE_RE.match, found) if m})
        if mods:
            if mod is None and len(mods) > 1:
                raise ValueError(f"{self.path}: Magicite folders {', '.join(mods)}: name one with --mod")
            pick = mod or mods[0]
            for name, read in found.items():
                m = MAGICITE_RE.match(name)
                if m and m.group(1) == pick:
                    self.magicite[m.group(2)] = read
                elif not m:
                    self.other[name] = read
        elif whole_is_port:
            self.magicite = found
        else:
            self.other = found


def _text(data):
    return data.decode("utf-8-sig", errors="replace")


def diff_csv(a, b):
    def load(data):
        rows = list(csv.reader(io.StringIO(_text(data))))
        if not rows:
            return [], {}
        cols = rows[0]
        key = cols.index("id") if "id" in cols else None
        out = {}
        for n, r in enumerate(rows[1:]):
            k = r[key] if key is not None and key < len(r) else f"#{n}"
            while k in out:              # (a table that repeats an id: keep each row, in order)
                k += "'"
            out[k] = dict(zip(cols, r))
        return cols, out

    ca, ra = load(a)
    cb, rb = load(b)
    cells = []
    for k in ra:
        if k in rb and ra[k] != rb[k]:
            for c in ca:
                if c in rb[k] and ra[k].get(c) != rb[k][c]:
                    cells.append([k, c, ra[k].get(c), rb[k][c]])
    return {"kind": "table", "rows_added": [k for k in rb if k not in ra], "rows_removed": [k for k in ra if k not in rb],
            "columns_added": [c for c in cb if c not in ca], "columns_removed": [c for c in ca if c not in cb],
            "cells": cells}


def diff_messages(a, b):
    def load(data):
        out = {}
        for line in _text(data).splitlines():
            k, sep, v = line.partition("\t")
            if k:
                out[k] = v
        return out

    ma, mb = load(a), load(b)
    return {"kind": "text", "added": sorted(k for k in mb if k not in ma), "removed": sorted(k for k in ma if k not in mb),
            "changed": [[k, ma[k], mb[k]] for k in sorted(ma) if k in mb and ma[k] != mb[k]]}


def _json_paths(a, b, path, out, cap):
    if len(out) >= cap or a == b:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a:
                out.append([f"{path}/{k}", None, "added"])
            elif k not in b:
                out.append([f"{path}/{k}", "removed", None])
            else:
                _json_paths(a[k], b[k], f"{path}/{k}", out, cap)
            if len(out) >= cap:
                return
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            _json_paths(x, y, f"{path}/{i}", out, cap)
            if len(out) >= cap:
                return
    else:
        short = lambda v: (json.dumps(v, ensure_ascii=False)[:80] if not isinstance(v, (dict, list))
                           else f"{type(v).__name__} of {len(v)}")
        out.append([path, short(a), short(b)])


def diff_json(a, b, cap=200):
    try:
        ja, jb = json.loads(_text(a)), json.loads(_text(b))
    except ValueError:
        return {"kind": "file", "sizes": [len(a), len(b)]}
    if ja == jb:
        return None                      # formatting only
    paths = []
    _json_paths(ja, jb, "", paths, cap)
    return {"kind": "json", "paths": paths, "capped": len(paths) >= cap}


def diff_file(rel, a, b):
    """None when the two are the same in the game's terms, else what differs"""
    if a == b:
        return None
    low = rel.lower()
    if low.endswith(".csv"):
        d = diff_csv(a, b)
        if not (d["rows_added"] or d["rows_removed"] or d["columns_added"] or d["columns_removed"] or d["cells"]):
            return None
        return d
    if low.endswith(".txt") and "/message/" in "/" + low:
        d = diff_messages(a, b)
        return d if (d["added"] or d["removed"] or d["changed"]) else None
    if low.endswith(".json"):
        return diff_json(a, b)
    return {"kind": "file", "sizes": [len(a), len(b)]}


def compare(a, b, only=None, reports=False):
    """a, b: Source -> the diff as a dict"""
    def pick(files):
        return {k: v for k, v in files.items()
                if (reports or k.rsplit("/", 1)[-1] not in REPORTS)
                and (not only or any(fnmatch.fnmatch(k, g) or fnmatch.fnmatch(k.rsplit("/", 1)[-1], g) for g in only))}

    groups = [("", pick(a.magicite), pick(b.magicite))]
    if a.other and b.other:
        groups.append(("[beside]/", pick(a.other), pick(b.other)))
    files, only_a, only_b, same = {}, [], [], 0
    for prefix, fa, fb in groups:
        for rel in sorted(set(fa) | set(fb)):
            if rel not in fb:
                only_a.append(prefix + rel)
            elif rel not in fa:
                only_b.append(prefix + rel)
            else:
                d = diff_file(rel, fa[rel](), fb[rel]())
                if d is None:
                    same += 1
                else:
                    files[prefix + rel] = d
    cells = sum(len(d.get("cells", ())) for d in files.values())
    rows = sum(len(d.get("rows_added", ())) + len(d.get("rows_removed", ())) for d in files.values())
    lines = sum(len(d.get("added", ())) + len(d.get("removed", ())) + len(d.get("changed", ())) for d in files.values())
    return {"a": a.path, "b": b.path,
            "summary": {"same": same, "changed": len(files), "only_a": len(only_a), "only_b": len(only_b),
                        "cells": cells, "rows": rows, "text_lines": lines},
            "only_a": only_a, "only_b": only_b, "files": files}


def render(doc, show=12, out=print):
    s = doc["summary"]
    out(f"A {doc['a']}\nB {doc['b']}")
    out(f"{s['changed']} files differ ({s['cells']} cells, {s['rows']} rows added or removed, {s['text_lines']} text "
        f"lines), {s['only_a']} only in A, {s['only_b']} only in B, {s['same']} the same")
    for side, names in (("A", doc["only_a"]), ("B", doc["only_b"])):
        for n in names[:show]:
            out(f"  only in {side}: {n}")
        if len(names) > show:
            out(f"  only in {side}: ... {len(names) - show} more")
    for rel, d in doc["files"].items():
        name = rel.rsplit("/", 1)[-1]
        if d["kind"] == "table":
            out(f"{name}: {len(d['cells'])} cells, +{len(d['rows_added'])} -{len(d['rows_removed'])} rows"
                + (f", columns +{d['columns_added']} -{d['columns_removed']}" if d["columns_added"] or d["columns_removed"] else "")
                + f"  ({rel})")
            for k, c, x, y in d["cells"][:show]:
                out(f"  {k} {c}: {x} -> {y}")
            if len(d["cells"]) > show:
                out(f"  ... {len(d['cells']) - show} more cells")
            for label, ids in (("added", d["rows_added"]), ("removed", d["rows_removed"])):
                if ids:
                    out(f"  rows {label}: {', '.join(ids[:20])}" + (f" ... {len(ids) - 20} more" if len(ids) > 20 else ""))
        elif d["kind"] == "text":
            out(f"{name}: {len(d['changed'])} lines changed, +{len(d['added'])} -{len(d['removed'])}  ({rel})")
            for k, x, y in d["changed"][:show]:
                out(f"  {k}: {x[:60]!r} -> {y[:60]!r}")
            for label, ks in (("added", d["added"]), ("removed", d["removed"])):
                if ks:
                    out(f"  {label}: {', '.join(ks[:8])}" + (f" ... {len(ks) - 8} more" if len(ks) > 8 else ""))
        elif d["kind"] == "json":
            out(f"{name}: {len(d['paths'])}{'+' if d['capped'] else ''} values differ  ({rel})")
            for p, x, y in d["paths"][:show]:
                out(f"  {p}: {x} -> {y}")
        else:
            out(f"{name}: differs ({d['sizes'][0]} -> {d['sizes'][1]} bytes)  ({rel})")


def main(argv=None):
    import argparse
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("\n\n", 2)[2])
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--mod", help="the Magicite folder's name, for a zip that holds several")
    ap.add_argument("--only", nargs="+", metavar="GLOB", help="only these files (a path or file-name pattern: ability.csv, master/*)")
    ap.add_argument("--show", type=int, default=12, help="details listed per file (default 12)")
    ap.add_argument("--reports", action="store_true", help="compare the porter's own reports too")
    ap.add_argument("--json", metavar="OUT", help="write the whole diff there")
    ap.add_argument("--exit-code", action="store_true", help="exit 1 when anything differs")
    a = ap.parse_args(argv)
    try:
        doc = compare(Source(a.a, a.mod), Source(a.b, a.mod), a.only, a.reports)
    except (FileNotFoundError, ValueError) as e:
        print(f"port-diff: {e}")
        return 2
    render(doc, a.show)
    if a.json:
        with open(a.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, indent=1)
            f.write("\n")
    s = doc["summary"]
    return 1 if a.exit_code and (s["changed"] or s["only_a"] or s["only_b"]) else 0


if __name__ == "__main__":
    sys.exit(main())
