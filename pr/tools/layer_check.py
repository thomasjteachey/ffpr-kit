"""The levels of the kit and its mods, checked: shared -> game -> mod (docs/layers.md).

    python tools/layer_check.py                                 the kit itself
    python kit/pr/tools/layer_check.py --repo .                 a mod's repository, against the kit it pins
    ... --kit DIR[@REV]                                         ... against another kit, or a revision of one
    ... --base origin/main                                      also: nothing worse than that revision
    ... --list [RULE]                                           every finding with its lines, known ones too
    ... --update                                                lower the known list to what is still there

What it finds, by rule:

  import          a tool imports a module that neither its own repository nor the kit has: another mod's, or one that
                  only sits beside it in the workshop
  shared-to-game  a shared part uses a game's: PrKit C# outside Ff4/Ff5/Ff6 that uses one of them, or a shared Python
                  tool that imports a game's
  game-to-game    one game's tool imports another game's
  game-type       Serial.FF<n>, a game's own code, named outside that game's folder; a C# file of one game (its name
                  says Ff<n>) kept in a shared folder
  kit-names-mod   the kit names a mod: in code, data, a test or a comment (documents, *.md, may)
  mod-names-mod   a mod's code names another mod (its comments may)
  copies-kit      a mod keeps a copy of the kit's: a tool or data file with the same name (it hides the kit's), or a
                  function whose body is the kit's, word for word

A repository's known breaches are in its pr/data/layer_baseline.json, each group with the reason it is still there. That
list may only shrink: a finding that isn't in it fails the check, and with --base so does a list that grew, or a finding
that wasn't there at that revision, whatever the list says. Exit 0: nothing new; 1: a breach; 2: the check couldn't run.
"""
import argparse
import ast
import bisect
import collections
import fnmatch
import functools
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tokenize

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.normpath(os.path.join(HERE, "..", ".."))
LEVELS = "pr/data/layers.json"
BASELINES = ("pr/data/layer_baseline.json", "layer_baseline.json")
OWN = {LEVELS, "pr/tools/layer_check.py", "pr/tests/test_layer_check.py", *BASELINES}   # these name what they look for
TEXT = (".py", ".cs", ".json", ".txt", ".sh", ".ps1", ".props", ".csproj", ".tbl", ".yml", ".cfg", ".toml")
CODE = (".py", ".cs", ".csproj", ".props", ".sh", ".ps1")
KIT_CS = "pr/plugin/PrKit/"
COPY_LINES = 8           # a function this long with the kit's own body is a copy, not a coincidence
Finding = collections.namedtuple("Finding", "rule file what line text")


# --- a repository's files ---------------------------------------------------------------------------------------------

def git(repo, *args, data=None):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, input=data)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def _wanted(path):
    parts = path.split("/")
    return path.endswith(TEXT) and not {"bin", "obj", "kit", "__pycache__"} & set(parts[:-1])


def _text(raw):
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n")


def working_files(repo):
    """{path: text} of what is there now: tracked files and new ones git doesn't ignore."""
    try:
        names = git(repo, "ls-files", "-z", "-c", "-o", "--exclude-standard").decode("utf-8").split("\0")
    except (RuntimeError, OSError):                   # not a git checkout
        names = [os.path.relpath(os.path.join(d, f), repo).replace(os.sep, "/")
                 for d, _dirs, files in os.walk(repo) for f in files]
    out = {}
    for name in sorted(set(filter(_wanted, names))):
        path = os.path.join(repo, *name.split("/"))
        if os.path.isfile(path):                      # (listed but deleted in the working tree: gone)
            with open(path, "rb") as f:
                out[name] = _text(f.read())
    return out


def files_at(repo, rev):
    """{path: text} of the repository at a revision."""
    want = []
    for row in git(repo, "ls-tree", "-r", "-z", rev).decode("utf-8").split("\0"):
        meta, _, name = row.partition("\t")
        if name and meta.split()[1] == "blob" and _wanted(name):
            want.append((meta.split()[2], name))
    raw = git(repo, "cat-file", "--batch", data="".join(f"{sha}\n" for sha, _ in want).encode())
    out, at = {}, 0
    for _, name in want:
        end = raw.index(b"\n", at)
        size = int(raw[at:end].split()[2])
        out[name] = _text(raw[end + 1:end + 1 + size])
        at = end + 1 + size + 1
    return out


# --- reading code -----------------------------------------------------------------------------------------------------

def module_of(path):
    """the name a Python file is imported by: tools/prkit/games.py is prkit's."""
    parts = path.split("/")
    if "tools" in parts and len(parts) - parts.index("tools") > 2:
        return parts[parts.index("tools") + 1]
    return parts[-1][:-3]


@functools.lru_cache(maxsize=None)
def imports(text):
    """[(module, line)] of every import, a dynamic one with its name written out included"""
    try:
        return list(_imports(ast.parse(text))) if "import" in text else []
    except SyntaxError:
        return []


def _imports(tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                yield a.name.split(".")[0], n.lineno
        elif isinstance(n, ast.ImportFrom) and not n.level and n.module:
            yield n.module.split(".")[0], n.lineno
        elif isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant) \
                and isinstance(n.args[0].value, str) \
                and getattr(n.func, "attr", getattr(n.func, "id", "")) in ("import_module", "__import__"):
            yield n.args[0].value.split(".")[0], n.lineno


def _cs_line(line):
    """a C# line without its // comment (a // inside a string stays)"""
    if "//" not in line:
        return line
    quoted = False
    for i, c in enumerate(line):
        if c == '"' and line[i - 1:i] != "\\":
            quoted = not quoted
        elif c == "/" and not quoted and line[i:i + 2] == "//":
            return line[:i]
    return line


def code_lines(path, text):
    """{line number: the line's code}: comments and docstrings left out"""
    if path.endswith(".cs"):
        return {i: _cs_line(l) for i, l in enumerate(text.split("\n"), 1)}
    lines = text.split("\n")
    if not path.endswith(".py"):
        return {i: l for i, l in enumerate(lines, 1) if not l.lstrip().startswith(("#", "<!--"))}
    drop, cut = set(), {}
    try:
        for n in ast.walk(ast.parse(text)):
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                drop.update(range(n.lineno, n.end_lineno + 1))
        for t in tokenize.generate_tokens(io.StringIO(text).readline):
            if t.type == tokenize.COMMENT:
                cut[t.start[0]] = t.start[1]
    except (SyntaxError, tokenize.TokenError):
        pass
    return {i: l[:cut[i]] if i in cut else l for i, l in enumerate(lines, 1) if i not in drop}


_CS_METHOD = re.compile(r"^(\s+)(?:\[[^\]]*\]\s*)?(?:(?:public|internal|private|protected|static|override|async|sealed)\s+)*"
                        r"[\w<>\[\],.? ()]+\s(\w+)\(.*\)\s*$")


def bodies(path, text):
    """(name, line, a hash of the body) of every function long enough to count as a copy"""
    if path.endswith(".py"):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = n.body
                if isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
                    body = body[1:]                   # the docstring says what it does, not how
                if body and n.end_lineno - body[0].lineno + 1 >= COPY_LINES:
                    yield n.name, n.lineno, hashlib.md5("".join(ast.dump(x) for x in body).encode()).hexdigest()
    elif path.endswith(".cs"):
        lines = text.split("\n")
        for i, line in enumerate(lines[:-1]):
            m = _CS_METHOD.match(line)
            if not m or lines[i + 1].rstrip() != m.group(1) + "{":
                continue
            end = i + 2
            while end < len(lines) and lines[end].rstrip() != m.group(1) + "}":
                end += 1
            if end - i - 2 >= COPY_LINES:
                body = re.sub(r"\s+", "", "\n".join(_cs_line(l) for l in lines[i + 2:end]))
                yield m.group(2), i + 1, hashlib.md5(body.encode()).hexdigest()


# --- the rules --------------------------------------------------------------------------------------------------------

class Levels:
    def __init__(self, doc):
        self.doc = doc
        self.names = {m: (d["hints"], re.compile("|".join(d["names"]))) for m, d in doc["mods"].items()}

    def named(self, text, own=None):
        """{line number: [the mods it names]}"""
        out = collections.defaultdict(list)
        starts, small = None, text.lower()
        for mod, (hints, pattern) in self.names.items():
            if mod == own or not any(h in small for h in hints):
                continue
            for m in pattern.finditer(text):
                if starts is None:
                    starts = [0] + [x.end() for x in re.finditer("\n", text)]
                line = bisect.bisect_right(starts, m.start() + (m.group()[:1] == "\n"))
                if mod not in out[line]:
                    out[line].append(mod)
        return out

    def owner(self, module):
        return next((m for m, d in self.doc["mods"].items() if any(fnmatch.fnmatchcase(module, p) for p in d["modules"])), None)

    def level(self, module):
        for name in ("shared", "ff4", "ff5", "any_game"):
            if any(fnmatch.fnmatchcase(module, p) for p in self.doc[name]):
                return name
        return "ff6"


def tools_of(files):
    """the modules a repository's tools can import from one another"""
    py = [p for p in files if p.endswith(".py")]
    return {module_of(p) for p in py} | {p.split("/")[-1][:-3] for p in py}


def check_imports(files, known, levels, me=None):
    ok = set(sys.stdlib_module_names) | set(levels.doc["third_party"]) | {"kitpath"} | known   # kitpath: each mod's own
    for path, text in files.items():
        if path.endswith(".py"):
            for module, line in imports(text):
                if module not in ok:
                    who = levels.owner(module)
                    yield Finding("import", path, module, line, f"imports {module}, " + (
                        f"{levels.doc['mods'][who]['repo']}'s" if who not in (None, me) else
                        "which this repository doesn't have" if who else "which neither this repository nor the kit has"))


def kit_findings(files, levels):
    yield from check_imports(files, tools_of(files), levels)
    own = tools_of(p for p in files if p.startswith("pr/tools/"))
    for path, text in files.items():
        if path in OWN:
            continue
        if path.startswith("pr/tools/") and path.endswith(".py"):
            me = levels.level(module_of(path))
            for module, line in imports(text):
                if module not in own or module == module_of(path):
                    continue
                it = levels.level(module)
                if me == "shared" and it != "shared":
                    yield Finding("shared-to-game", path, module, line, f"a shared tool imports {module} ({it})")
                elif me in ("ff4", "ff5") and it not in ("shared", "any_game", me):
                    yield Finding("game-to-game", path, module, line, f"{me}'s tool imports {module} ({it})")
        if path.startswith(KIT_CS) and path.endswith(".cs"):
            folder = path[len(KIT_CS):].split("/")[0]
            game = folder[2:] if re.fullmatch(r"Ff\d", folder) else None
            named = re.search(r"Ff(\d)", path.split("/")[-1])
            if named and named.group(1) != game:
                yield Finding("game-type", path, f"Ff{named.group(1)}", 1, f"a file of FF {named.group(1)}'s outside Ff{named.group(1)}/")
            uses = re.search(r"Serial\.FF\d|\bFf\d\.\w", text)
            for i, code in code_lines(path, text).items() if uses else ():
                for m in re.finditer(r"Serial\.FF(\d)", code):
                    if m.group(1) != game:
                        yield Finding("game-type", path, m.group(0), i, f"{m.group(0)} outside Ff{m.group(1)}/")
                for m in re.finditer(r"\bFf(\d)\.\w", code):
                    if m.group(1) != game:
                        yield Finding("shared-to-game" if game is None else "game-to-game", path, f"Ff{m.group(1)}", i,
                                      f"uses PrKit.Ff{m.group(1)}")
        if not path.split("/")[-1].startswith("LICENSE"):          # (a licence names its author's work)
            lines = text.split("\n")
            for i, who in sorted(levels.named(text).items()):
                yield Finding("kit-names-mod", path, "", i, f"names {', '.join(who)}: {lines[i - 1].strip()[:110]}")


def mod_findings(files, config, kit_files, levels):
    me = config["mod"]
    pin = json.loads(files["kit.json"]) if "kit.json" in files else {}
    # copies that repository's own check keeps equal to the pinned kit: the C#, and the tools the pin lists
    vendored = (("plugin/PrKit/",) if pin.get("path") else ()) + tuple(pin.get("tools", {}))
    own = {p: t for p, t in files.items() if not p.startswith(vendored + tuple(config.get("generated", ())))}
    kit_tools = tools_of(p for p in kit_files if p.startswith("pr/tools/"))
    yield from check_imports(own, tools_of(own) | kit_tools | set(config.get("upstream_modules", ())), levels, me)
    kit_names = {p.split("/")[-1]: p for p in kit_files
                 if re.fullmatch(r"pr/tools/\w+\.(?:py|sh)|pr/data/[^/]+", p) and p not in OWN}
    kit_bodies = {h: (n, p) for p, t in kit_files.items() if p not in OWN for n, _, h in bodies(p, t)}
    for path, text in own.items():
        if path in OWN:
            continue
        copy = kit_names.get(path.split("/")[-1])
        if copy and re.search(r"(?:^|/)(?:tools|data)/[^/]+$", path):
            yield Finding("copies-kit", path, copy, 1, f"has the name of the kit's {copy}, and hides it")
        else:
            for name, line, h in bodies(path, text):
                if h in kit_bodies:
                    yield Finding("copies-kit", path, kit_bodies[h][1], line, f"{name}() is the kit's {kit_bodies[h][0]}() ({kit_bodies[h][1]})")
        if path.endswith(CODE):
            if levels.named(text, me):
                code = code_lines(path, text)
                lines = [code.get(i, "") for i in range(1, text.count("\n") + 2)]
                for i, who in sorted(levels.named("\n".join(lines), me).items()):
                    for m in who:
                        yield Finding("mod-names-mod", path, m, i, f"names {m}: {lines[i - 1].strip()[:110]}")


# --- the known list ---------------------------------------------------------------------------------------------------

def key(f):
    return f.rule, f.file + (f" -> {f.what}" if f.what else "")


def baseline(files):
    """-> (its path, the document, {(rule, where): count}, the part of those that open work may still bring)"""
    path = next((p for p in BASELINES if p in files), None)
    doc = json.loads(files[path]) if path else {}
    counts, arriving = {}, collections.Counter()
    for group in doc.get("known", ()):
        if not str(group.get("reason", "")).strip():
            raise ValueError(f"{path}: a group of {group.get('rule')} has no reason")
        for where, n in group["where"].items():
            counts[group["rule"], where] = counts.get((group["rule"], where), 0) + n
            if group.get("arriving"):
                arriving[group["rule"], where] += n
    return path, doc, counts, arriving


def grew(now, then):
    """[(key, before, now)] of the counts that rose. A file that moved keeps its breaches: a new place may take over what
    the same rule's vanished places had."""
    moved = collections.Counter()
    for k, n in then.items():
        if k not in now:
            moved[k[0]] += n
    out = []
    for k, n in sorted(now.items()):
        more = n - then.get(k, 0)
        if more > 0 and k not in then and moved[k[0]] >= more:
            moved[k[0]] -= more
        elif more > 0:
            out.append((k, then.get(k, 0), n))
    return out


def findings(files, kit_files, levels, config):
    found = kit_findings(files, levels) if config.get("mod") is None else mod_findings(files, config, kit_files, levels)
    out = collections.defaultdict(list)
    seen = set()
    for f in found:
        if (key(f), f.line, f.text) not in seen:
            seen.add((key(f), f.line, f.text))
            out[key(f)].append(f)
    return out


def judge(now, known, then=None, known_then=None, arriving=None):
    """-> (what fails, what is worth saying). then / known_then: the findings and the known list at the base. arriving:
    places where a change may still add what the list allows (work that was open when the list was made)."""
    bad, notes = [], []
    counts = {k: len(fs) for k, fs in now.items()}
    rose = {k: n for k, n, _ in grew(counts, {k: len(fs) for k, fs in then.items()})} if then is not None else None
    for k, n in sorted(counts.items()):
        allowed = known.get(k, 0)
        if n > allowed and (rose is None or k in rose):
            bad.append((k, now[k], allowed))
        elif n > allowed:                             # there before this change: the kit under it moved
            notes.append(f"{k[0]} {k[1]}: {n}, {allowed} known; it was there before this change")
        elif rose and k in rose and not (arriving or {}).get(k):
            bad.append((k, now[k], rose[k]))
    for k, n in sorted(known.items()):
        if len(now.get(k, ())) < n - (arriving or {}).get(k, 0):
            notes.append(f"{k[0]} {k[1]}: {n} known, {len(now.get(k, ()))} left: lower the list (--update)")
    more = grew(known, known_then) if known_then is not None else []
    return bad, notes, more


def lowered(doc, now):
    """the known list cut down to what is still found; never up. What open work may still bring stays."""
    left = collections.Counter({k: len(v) for k, v in now.items()})
    groups = []
    for g in doc.get("known", ()):
        if g.get("arriving"):
            groups.append(g)
            continue
        where = {}
        for w, n in g["where"].items():
            keep = min(n, left[g["rule"], w])
            left[g["rule"], w] -= keep
            if keep:
                where[w] = keep
        if where:
            groups.append(dict(g, where=where))
    return dict(doc, known=groups)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=KIT, help="the repository to check (default: this kit)")
    ap.add_argument("--kit", default=KIT, metavar="DIR[@REV]", help="the kit a mod is checked against (default: this one)")
    ap.add_argument("--base", help="a revision the repository may not be worse than (a pull request's target)")
    ap.add_argument("--list", nargs="?", const="", metavar="RULE", help="print every finding, known ones too")
    ap.add_argument("--update", action="store_true", help="lower the known list to what is still there")
    a = ap.parse_args(argv)
    try:
        repo, (kit, _, rev) = os.path.abspath(a.repo), a.kit.partition("@")
        files = working_files(repo)
        kit_files = files if KIT_CS + "PrKit.props" in files else files_at(kit, rev) if rev else working_files(os.path.abspath(kit))
        levels = Levels(json.loads(kit_files[LEVELS]))
        path, doc, known, arriving = baseline(files)
        is_kit = KIT_CS + "PrKit.props" in files
        if not is_kit and doc.get("mod") not in levels.doc["mods"]:
            raise ValueError(f"{repo} has no {BASELINES[0]} naming its mod ({', '.join(levels.doc['mods'])})")
        now = findings(files, kit_files, levels, {} if is_kit else doc)
        then = known_then = None
        if a.base:
            old = files_at(repo, a.base)
            old_path, old_doc, old_known, _ = baseline(old)
            if old_path:                              # (the change that brings the list has nothing to compare it to)
                known_then = old_known
                then = findings(old, old if is_kit else kit_files, levels, {} if is_kit else old_doc)
    except (OSError, RuntimeError, ValueError, KeyError) as e:
        print(f"layer_check: can't run: {type(e).__name__}: {e}")
        return 2
    if a.update:
        with open(os.path.join(repo, *path.split("/")), "w", encoding="utf-8", newline="\n") as f:
            json.dump(lowered(doc, now), f, indent=1, ensure_ascii=False)
            f.write("\n")
    if a.list is not None:
        for (rule, where), fs in sorted(now.items()):
            if a.list in ("", rule):
                print(f"{rule} {where} ({len(fs)})")
                for f in fs:
                    print(f"  {f.file}:{f.line} {f.text}")
        return 0
    bad, notes, more = judge(now, known, then, known_then, arriving)
    for (rule, where), fs, allowed in bad:
        print(f"BREACH {rule} {where}: {len(fs)} now, {allowed} before")
        for f in fs[:12]:
            print(f"  {f.file}:{f.line} {f.text}")
    for (rule, where), n0, n in more:
        print(f"BREACH the known list grew: {rule} {where}: {n0} -> {n} (it may only shrink)")
    for n in notes:
        print(f"note: {n}")
    total = collections.Counter(k[0] for k, fs in now.items() for _ in fs)
    print(f"layer_check: {'the kit' if is_kit else levels.doc['mods'][doc['mod']]['repo']}: "
          + (f"{len(bad) + len(more)} NEW" if bad or more else "nothing new")
          + f"; known: {', '.join(f'{n} {r}' for r, n in sorted(total.items())) or 'none'}")
    if bad or more:
        print("The levels and what to do instead: the kit's pr/docs/layers.md")
    return 1 if bad or more else 0


if __name__ == "__main__":
    sys.exit(main())
