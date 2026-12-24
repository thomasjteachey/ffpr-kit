"""A mod's own offline tools and tests as audits: what they report becomes findings, so they sit under the same
baseline and the same gate as the kit's audits (and the train runs them: many were only ever run by hand).

    checks.unittests("tests", "tests.test_wc", cwd=PR)                 each failing test is a finding
    checks.command("state", [PY, "tools/wc_state_audit.py", "--json"], cwd=PR, parse=fn)
                                                                       fn(stdout, port) -> [finding]; without parse,
                                                                       a non-zero exit is one finding

In a command's arguments and environment, "{dir}" is the port's folder, "{port}" its files' folder and "{seed}",
"{flags}"... a field of the seed's record (*_seed.json). once=True runs a check on the first port only: a check
of the mod's base, the same for every seed.
"""
import os
import re
import subprocess
import sys

from .model import finding

AUDIT = "checks"
TEST = re.compile(r"^(FAIL|ERROR): (\S+) \(([^)]+)\)", re.M)
PY = [sys.executable, "-B", "-X", "utf8"]


def _fill(text, port):
    fields = dict(port.info or {}, dir=port.dir, port=port.port, name=port.name)
    try:
        return text.format(**fields)
    except (KeyError, IndexError, ValueError):
        return text


def _run(argv, cwd, env, port, timeout):
    e = dict(os.environ, PYTHONIOENCODING="utf-8")
    e.update({k: _fill(v, port) for k, v in (env or {}).items()})
    try:
        p = subprocess.run([_fill(a, port) for a in argv], cwd=cwd, env=e, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as x:
        return -1, x.stdout or "", f"timed out after {timeout} s"


def _once(fn, once):
    done = []

    def audit(port):
        if once and done:
            return []
        done.append(1)
        return fn(port)
    return audit


def command(name, argv, cwd, env=None, parse=None, once=False, timeout=1800, severity="high"):
    """An audit that runs a command. parse(stdout, port) -> [finding] reads its report; a non-zero exit that parse
    explains with no finding of its own is still one."""
    def audit(port):
        code, out, err = _run(argv, cwd, env, port, timeout)
        found = list(parse(out, port)) if parse else []
        if code and not found:
            tail = " | ".join((out + "\n" + err).strip().splitlines()[-4:])[-400:]
            found.append(finding(AUDIT, name, "exit", severity, f"{name}: exit {code}: {tail}", code=code))
        return found
    return _once(audit, once)


def unittests(name, module, cwd, env=None, once=False, timeout=3600):
    """An audit that runs a unittest module (python -m unittest MODULE): a finding for each failing test, keyed by
    the test, so one known failure doesn't hide a new one."""
    def audit(port):
        code, out, err = _run(PY + ["-m", "unittest", module], cwd, env, port, timeout)
        text = out + "\n" + err
        found = [finding(AUDIT, name, f"{cls}.{test}", "high", f"{name}: {kind.lower()} in {cls}.{test}",
                         test=test, cls=cls) for kind, test, cls in TEST.findall(text)]
        if code and not found:
            tail = " | ".join(text.strip().splitlines()[-4:])[-400:]
            found.append(finding(AUDIT, name, "exit", "high", f"{name}: exit {code}: {tail}", code=code))
        return found
    return _once(audit, once)


def log_clean(name, file, bad=(r"Traceback \(most recent call last\)", r"^\s*warning:", r"^\s*error:"), allow=()):
    """An audit of a log beside the port (a generator's, which may fail a step and still exit 0): each line matching
    `bad` and none of `allow` is a finding, keyed by the line without its numbers."""
    pats, oks = [re.compile(b, re.I | re.M) for b in bad], [re.compile(a, re.I) for a in allow]

    def audit(port):
        path = os.path.join(port.dir, file)
        if not os.path.exists(path):
            return []
        out, seen = [], set()
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip()
                if any(p.search(line) for p in pats) and not any(o.search(line) for o in oks):
                    key = re.sub(r"\d+", "N", line.strip())[:80]
                    if key not in seen:
                        seen.add(key)
                        out.append(finding(AUDIT, name, key, "medium", f"{file}: {line.strip()[:200]}"))
        return out
    return audit
