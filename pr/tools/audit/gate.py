"""A mod's offline audit as one command: its set of ports made once and kept, every audit run on every port, and a
verdict against the mod's baseline of known findings.

A mod's tool (tools/<mod>_audit.py in its repository) builds a Profile and calls main(PROFILE):

    python -B tools/<mod>_audit.py seeds [--force] [--only NAME ...]   make the ports (kept until a tool changes)
    python -B tools/<mod>_audit.py run [--only NAME ...] [--audit A ...] [--all]
    python -B tools/<mod>_audit.py accept KEY "why" [KEY "why" ...]    list a finding in the baseline
    python -B tools/<mod>_audit.py accept --new "why"                  ... every new finding of the last run
    python -B tools/<mod>_audit.py list [--severity high]              every finding of the last run

`run` makes any port that is missing or stale, runs the audits, writes <work>/report.json and report.md, and exits 1
when a high or medium finding isn't in the baseline (data/audit/baseline.json). A baseline entry no port produces
any more is listed as FIXED: take it out. A finding is keyed by its place, not by its seed, wherever it is about the
mod's base, so one entry covers that place in every seed.

A port is made in a fresh process (`<tool> _make SPEC DEST`: the profile's `make`), several at a time, and kept under
a digest of the tools and data it depends on (the profile's `depends`).

The audits run at the same time too: a port's own (in order, in one process: a later one may read what an earlier one
found) beside the other ports' and beside the checks that are commands (checks.command, checks.unittests). The report is
the same as one at a time. PRKIT_AUDIT_JOBS: how many at once, ports made or audits run (1 = one after the other, in this
process; default a third of the machine's processors, 2 to 4 of them, fewer when little memory is free).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

GATING = ("high", "medium")
ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}


class Profile:
    """A mod's audit.

    name      the mod's short name (reports)
    tool      the mod's audit tool (its __file__): run again as `tool _make SPEC DEST` to make one port
    root      the mod's pr/ folder: the work folder is root/build/audit, the baseline root/data/audit/baseline.json
    seeds     [{"name": ..., ...}]: the ports to make; a spec is the maker's own business (a seed and its options;
              a fixed mod has one, {"name": "port"})
    make      make(spec, dest): writes the port (dest/port/, or dest itself) and what belongs beside it
    open      open(folder) -> the audits' port object (model.Port)
    audits    {name: audit(port) -> [finding]}, run in this order on each port
    depends   [(folder, lambda file name: bool)]: the files a port is made from; a port made under other contents
              is stale
    jobs      ports made at a time
    after     after(port, findings) -> findings, once a port's audits are done: evidence from outside the audits
              applied to them (the walker's: walker.after), or None
    port_name the mod name `make` ports under: the walker installs a port under it (its files carry it)
    party     the game's party module (party_ff5): the start states of the walker's `--starts`, or None
    build     the mod's own player build, when the walker plays in that and not in the host build (walker.Build), or None
    """

    def __init__(self, name, tool, root, seeds, make, open, audits, depends=(), jobs=4):
        self.name, self.tool, self.root = name, os.path.abspath(tool), os.path.abspath(root)
        self.seeds, self.make, self.open, self.audits = list(seeds), make, open, dict(audits)
        self.depends, self.jobs = list(depends), jobs
        self.after = None
        self.port_name = "Audit"
        self.party = None
        self.build = None
        self.work = os.path.join(self.root, "build", "audit")
        self.seed_dir = os.path.join(self.work, "seeds")
        self.baseline = os.path.join(self.root, "data", "audit", "baseline.json")


def at_once(ports=None):
    """How many ports are made, or audits run, at a time. ports: the profile's own number, for making them."""
    n = os.environ.get("PRKIT_AUDIT_JOBS")
    if n:
        return max(1, int(n))
    n = ports or min(4, max(2, (os.cpu_count() or 4) // 3))
    free = free_gb()
    return n if free is None else max(1, min(n, int(free / EACH_GB)))


EACH_GB = 0.8       # memory a port being made or audited takes, about


def free_gb():
    """The machine's free memory, None when this can't tell."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "free", "page", "page_free", "virtual", "virtual_free", "more")]
            m = Status(length=ctypes.sizeof(Status))
            return m.free / 2 ** 30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None
        with open("/proc/meminfo") as f:
            return next(int(line.split()[1]) for line in f if line.startswith("MemAvailable:")) / 2 ** 20
    except (OSError, StopIteration, ValueError):
        return None


# --- the ports -------------------------------------------------------------------------------------------------------

def digest(depends):
    """A digest of the files a port is made from (romjudge/ only reads ports: a change there makes none again)."""
    h = hashlib.sha256()
    for root, want in depends:
        if os.path.isfile(root):
            with open(root, "rb") as fh:
                h.update(hashlib.sha256(fh.read()).digest())
            continue
        for d, dirs, files in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x not in ("__pycache__", "build", ".git", "bin", "obj", "romjudge"))
            for f in sorted(files):
                if want(f):
                    p = os.path.join(d, f)
                    h.update(os.path.relpath(p, root).encode())
                    with open(p, "rb") as fh:
                        h.update(hashlib.sha256(fh.read()).digest())
    return h.hexdigest()[:16]


def _make_one(profile, spec, tools, force):
    """-> (folder, seconds or None when it was kept)"""
    dest = os.path.join(profile.seed_dir, spec["name"])
    key = hashlib.sha256(json.dumps([spec, tools], sort_keys=True).encode()).hexdigest()[:16]
    mark = os.path.join(dest, ".key")
    if not force and os.path.exists(mark):
        with open(mark) as f:
            if f.read().strip() == key:
                return dest, None
    shutil.rmtree(dest, ignore_errors=True)
    t = time.time()
    p = subprocess.run([sys.executable, "-B", "-X", "utf8", profile.tool, "_make", json.dumps(spec), dest],
                       cwd=profile.root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    if p.returncode:
        raise SystemExit(f"{profile.name} audit: making {spec['name']} failed:\n{(p.stdout + p.stderr)[-2500:]}")
    if not os.path.isdir(dest):
        raise SystemExit(f"{profile.name} audit: making {spec['name']} left no folder (the tool must end in "
                         f"gate.main(PROFILE)):\n{(p.stdout + p.stderr)[-1500:]}")
    with open(os.path.join(dest, "make.log"), "w", encoding="utf-8", newline="\n") as f:
        f.write(p.stdout + p.stderr)
    with open(mark, "w") as f:
        f.write(key)
    return dest, time.time() - t


def seeds(profile, only=None, force=False):
    """The profile's ports, made where missing or stale -> their folders."""
    specs = [s for s in profile.seeds if not only or s["name"] in only]
    if only and len(specs) != len(set(only)):
        raise SystemExit(f"{profile.name} audit: no such port in {sorted(set(only) - {s['name'] for s in profile.seeds})}")
    tools = digest(profile.depends)
    with ThreadPoolExecutor(max_workers=at_once(profile.jobs)) as ex:
        got = list(ex.map(lambda s: _make_one(profile, s, tools, force), specs))
    made = [(s["name"], t) for s, (_d, t) in zip(specs, got) if t is not None]
    if made:
        print("made: " + ", ".join(f"{n} {t:.0f} s" for n, t in made))
    return [d for d, _t in got]


# --- the audits ------------------------------------------------------------------------------------------------------

def baseline(profile):
    if not os.path.exists(profile.baseline):
        return {}
    with open(profile.baseline, encoding="utf-8") as f:
        return json.load(f).get("accepted", {})


def _stopped(audit, folder, kind, text, trace=""):
    """An audit that breaks is a finding, not the end of the run."""
    return [{"audit": audit, "rule": "crashed", "key": f"{audit}/crashed/{kind}", "severity": "high",
             "text": f"the {audit} audit stopped on {os.path.basename(folder)}: {text}", "detail": {"trace": trace[-1500:]}}]


def _audit(profile, name, port, folder):
    """-> ([finding], seconds)"""
    t = time.time()
    try:
        found = list(profile.audits[name](port))
    except Exception as x:  # noqa: BLE001
        found = _stopped(name, folder, type(x).__name__, f"{type(x).__name__}: {x}", traceback.format_exc())
    return found, time.time() - t


def _audits_apart(profile, folder, names):
    """A port's own audits in a process of theirs -> {audit: ([finding], seconds)}"""
    fd, out = tempfile.mkstemp(prefix="audit_", suffix=".json")
    os.close(fd)
    t = time.time()
    try:
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", profile.tool, "_audit", folder, out] + names,
                           cwd=profile.root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        try:
            with open(out, encoding="utf-8") as f:
                got = json.load(f)
        except ValueError:
            got = {}
        said = (p.stdout + p.stderr).strip()
        # (what the process never reported on is a finding: an audit that didn't run must not read as a clean one)
        return {a: tuple(got[a]) if a in got and not p.returncode else
                (_stopped(a, folder, "process", f"exit {p.returncode}: {said[-300:]}", said), time.time() - t) for a in names}
    finally:
        os.remove(out)


def _all_audits(profile, folders, names, jobs):
    """Every audit on every port -> [(port, {audit: ([finding], seconds)})], in the ports' order."""
    ports = [profile.open(f) for f in folders]
    if jobs == 1:
        return [(p, {a: _audit(profile, a, p, f) for a in names}) for p, f in zip(ports, folders)]
    own = [a for a in names if not getattr(profile.audits[a], "apart", False)]
    got = [{} for _ in folders]
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        todo = []
        # the checks of the mod's base first: they are the long ones
        for once in (True, False):
            for i, (port, folder) in enumerate(zip(ports, folders)):
                for a in names:
                    if a in own or getattr(profile.audits[a], "once", False) != once:
                        continue
                    if once and i:
                        got[i][a] = ([], 0.0)
                    else:
                        todo.append((i, a, ex.submit(_audit, profile, a, port, folder)))
        if own:
            todo += [(i, None, ex.submit(_audits_apart, profile, f, own)) for i, f in enumerate(folders)]
        for i, a, job in todo:
            got[i].update(job.result() if a is None else {a: job.result()})
    return list(zip(ports, got))


def run(profile, only=None, audits=None, show_all=False, limit=40):
    """Every audit on every port; the report; -> 1 when a gating finding is new."""
    t0 = time.time()
    names = list(audits or profile.audits)
    folders = seeds(profile, only)
    by_key, where, took = {}, defaultdict(list), Counter()
    for folder, (port, got) in zip(folders, _all_audits(profile, folders, names, at_once())):
        mine = []
        for a in names:
            found, seconds = got[a]
            mine += found
            took[a] += seconds
        if profile.after:
            mine = list(profile.after(port, mine))
        for f in mine:
            by_key.setdefault(f["key"], f)
            where[f["key"]].append(os.path.basename(folder))
    accepted = baseline(profile)
    new = sorted((f for f in by_key.values() if f["severity"] in GATING and f["key"] not in accepted),
                 key=lambda f: (ORDER[f["severity"]], f["key"]))
    known = [f for f in by_key.values() if f["key"] in accepted]
    partial = bool(only) or set(names) != set(profile.audits)
    fixed = [] if partial else sorted(k for k in accepted if k not in by_key)
    findings = sorted(by_key.values(), key=lambda f: (ORDER[f["severity"]], f["key"]))
    doc = {"mod": profile.name, "ports": [os.path.basename(f) for f in folders], "audits": names,
           "seconds": round(time.time() - t0, 1),
           "findings": [dict(f, ports=where[f["key"]], accepted=accepted.get(f["key"])) for f in findings],
           "new": [f["key"] for f in new], "fixed": fixed}
    os.makedirs(profile.work, exist_ok=True)
    with open(os.path.join(profile.work, "report.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)
    lines = [f"# {profile.name} offline audit: {len(folders)} port(s), {len(by_key)} findings, {len(new)} new", ""]
    for sev in ORDER:
        rows = [f for f in doc["findings"] if f["severity"] == sev]
        if rows:
            lines += [f"## {sev} ({len(rows)})", ""]
            lines += [f"- `{f['key']}`{' (known: ' + f['accepted'] + ')' if f['accepted'] else ''} "
                      f"[{len(f['ports'])}/{len(folders)}] {f['text']}" for f in rows] + [""]
    with open(os.path.join(profile.work, "report.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    print(f"{profile.name} audit: {len(folders)} port(s), {time.time() - t0:.0f} s ("
          + ", ".join(f"{a} {took[a]:.0f} s" for a in names) + ")")
    counts = Counter((f["audit"], f["rule"], f["severity"]) for f in by_key.values())
    for (a, rule, sev), n in sorted(counts.items(), key=lambda kv: (kv[0][0], ORDER[kv[0][2]], kv[0][1])):
        print(f"  {a:9} {rule:18} {sev:7} {n}")
    unseen = sorted((f for f in known if not looked_at(accepted[f["key"]])), key=lambda f: (ORDER[f["severity"]], f["key"]))
    print(f"known (baseline): {len(known)}, {len(unseen)} of them never looked at; fixed since the baseline: {len(fixed)}; new: {len(new)}")
    for f in unseen[:10]:
        print(f"  NOBODY LOOKED  {f['severity']:6} {f['key']}\n         {f['text']}")
    if len(unseen) > 10:
        print(f"  ... {len(unseen) - 10} more: run --all")
    for k in fixed[:20]:
        print(f"  FIXED (take it out of the baseline): {k}")
    shown = doc["findings"] if show_all else [f for f in doc["findings"] if f["key"] in set(doc["new"])]
    for f in shown[:limit]:
        print(f"  {'NEW ' if f['key'] in doc['new'] else ''}{f['severity']:6} {f['key']}  "
              f"[{len(f['ports'])}/{len(folders)}]\n         {f['text']}")
    if len(shown) > limit:
        print(f"  ... {len(shown) - limit} more in {os.path.join(profile.work, 'report.md')}")
    return 1 if new else 0


def looked_at(why):
    """Whether a baseline reason is one: "untriaged" and its like say that nobody checked."""
    return not re.search(r"\b(untriaged|not (yet )?(reviewed|checked|triaged)|unreviewed)\b", why, re.I)


def accept(profile, pairs, new=None):
    """Write findings into the baseline: KEY "why" pairs, or every new finding of the last run with one reason. A
    high one needs a reason that says somebody looked."""
    acc = baseline(profile)
    path = os.path.join(profile.work, "report.json")
    last = {"new": [], "findings": []}
    if new is not None or os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            last = json.load(f)
    if new is not None:
        pairs = [x for k in last["new"] for x in (k, new)]
    high = {f["key"] for f in last["findings"] if f["severity"] == "high"}
    if len(pairs) % 2:
        raise SystemExit('accept takes KEY "why" pairs')
    for k, why in zip(pairs[::2], pairs[1::2]):
        if k in high and not looked_at(why):
            raise SystemExit(f"{k} is high and \"{why}\" is no reason: look at it, then fix it or say why it is right")
        acc[k] = why
    os.makedirs(os.path.dirname(profile.baseline), exist_ok=True)
    with open(profile.baseline, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"about": f"Findings of the {profile.name} offline audit that are known, each with why. A finding "
                            "that is fixed must leave this file: the audit lists it as FIXED until it does.",
                   "accepted": dict(sorted(acc.items()))}, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"baseline: {len(acc)} accepted")
    return 0


def main(profile, argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_make"]:
        spec, dest = json.loads(argv[1]), argv[2]
        os.makedirs(dest, exist_ok=True)
        profile.make(spec, dest)
        return 0
    if argv[:1] == ["_audit"]:
        folder, out, names = argv[1], argv[2], argv[3:]
        port = profile.open(folder)
        got = {a: _audit(profile, a, port, folder) for a in names}
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(got, f, ensure_ascii=False)
        return 0
    ap = argparse.ArgumentParser(description=f"The {profile.name} offline audit (the kit's tools/audit/gate.py).")
    ap.add_argument("cmd", choices=("seeds", "run", "accept", "list"))
    ap.add_argument("args", nargs="*")
    ap.add_argument("--only", nargs="+", metavar="NAME")
    ap.add_argument("--audit", nargs="+", choices=list(profile.audits))
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--all", action="store_true", help="run: print every finding, not just the new ones")
    ap.add_argument("--new", metavar="WHY", help="accept: every new finding of the last run, with this reason")
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--severity")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")        # (the remaster names its objects in Japanese)
    if a.cmd == "seeds":
        for d in seeds(profile, a.only, a.force):
            print(d)
        return 0
    if a.cmd == "accept":
        return accept(profile, a.args, a.new)
    if a.cmd == "list":
        with open(os.path.join(profile.work, "report.json"), encoding="utf-8") as f:
            doc = json.load(f)
        for x in doc["findings"]:
            if not a.severity or x["severity"] == a.severity:
                print(f"{x['severity']:6} {x['key']}  [{len(x['ports'])}]\n       {x['text']}")
        return 0
    return run(profile, a.only, a.audit, a.all, a.limit)
