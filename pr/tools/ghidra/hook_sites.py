"""The hooks that never run: a plugin's patches, checked against the game's own machine code.

    pr/.venv/Scripts/python pr/tools/ghidra/hook_sites.py <mod> [<mod> ...]
    pr/.venv/Scripts/python pr/tools/ghidra/hook_sites.py --game ff5 <folder> [<folder> ...]

<mod> is a plugin project: its .csproj, its folder, or a mod repository with one plugin. The game is the project's
PrGame, and what is read is what the project compiles: its own sources and the kit files PrKit.props takes for that
game, without the #if lines of other games. A plain folder of sources is read whole, for --game (default ff6). The
game's listing and DLL are found as callers.py finds them.

IL2CPP copies small methods into their callers, so a Harmony patch on such a method installs without an error and
never runs (2026-12-26: a rule for thrown weapons sat on CalcExecuteCorrection.GetHawkEyeCorrectionValue). Reported:

  dead       no call or jump reaches it anywhere in the game, and no delegate is made of it
  off        Hooks.Patch refuses it at run time: tiny code, or code another class's method has
  missing    the game has no such method (or type): the patch is logged "not found" and does nothing
  ambiguous  one method is looked up by a name several overloads have, none of them without parameters
  shared     a Harmony instance's own Patch on code other methods have: it runs for all of them
  unread     a patch call whose target can't be worked out from the source

Also listed, to judge by: methods the game only calls through a delegate, and a class's own twins (methods of the
same class with the same code). Virtual methods and Unity's messages are never "dead": the engine calls them without a
call in the code. --callers adds, under each patched method, who calls it: a method with callers can still be copied
into the one caller that matters, so for a rule that doesn't work in game read them.

For a project, a patch its plugin doesn't install (another game's, or in a method the plugin's own sources never get
to) is only named (--all checks those too). The source can't show every branch: a patch behind a setting counts as installed.

A comment "hook-audit: <why>" on the patch call's line or the 3 lines above accepts a finding. Exit 1 if any is left.

To check the reading itself: run the game with the mod, give the harness the command `hooks` once (it logs every method
Harmony really patched), and pass that log as --patched. A game method the mod patched in the run that no patch call
here names is left to settle: the source wrote it in a way hook_scan.py doesn't read. Other plugins' patches in the
same run are only listed."""
import argparse
import bisect
import collections
import json
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.dirname(HERE))
import callers  # noqa: E402
import hook_audit  # noqa: E402
import hook_scan  # noqa: E402

UNITY = {"Awake", "Start", "Update", "LateUpdate", "FixedUpdate", "OnEnable", "OnDisable", "OnDestroy", "OnGUI",
         "OnRenderObject", "OnApplicationQuit", "OnApplicationFocus", "OnApplicationPause", "OnValidate", "Reset"}
UNITY_BASES = {"MonoBehaviour", "Behaviour", "UIBehaviour", "Graphic", "MaskableGraphic", "Selectable"}
FINDINGS = ("dead", "off", "missing", "ambiguous", "shared", "unread")

Target = collections.namedtuple("Target", "site entries kind note")
PATCHED = re.compile(r"\[hooks\] (\S+)::(\S+) ?(.*)$")   # HarnessHookTime's `hooks` command


def parameters(signature):
    """How many parameters a dump.cs method line has."""
    inside = signature[signature.index("(") + 1:signature.rindex(")")]
    return len(hook_scan.split(inside))


def lookup(dump, site):
    """The dump entries a site patches, and why there are none."""
    classes = dump.find_classes(site.type, site.usings, site.aliases)
    if not classes:
        return [], f"no type {site.type}"
    entries = [e for c in classes for e in dump.methods(c, site.method, site.prefix)]
    if not entries and any((c, site.method) in dump.abstract for c in classes):
        return [], "abstract: it has no code, only its overrides do"
    if site.argc is not None:
        entries = [e for e in entries if parameters(e[2]) == site.argc]
    if not entries:
        return [], "no such method" + (f" with {site.argc} parameters" if site.argc is not None else "")
    return list(dict.fromkeys(entries)), ""


def is_unity(dump, entry):
    """A message the engine sends a component by name."""
    if entry[1] not in UNITY:
        return False
    cls, seen = entry[0], set()
    while cls and cls not in seen:
        seen.add(cls)
        base = dump.bases.get(cls, [""])[0]
        if base.split(".")[-1] in UNITY_BASES:
            return True
        cls = next(iter(dump.find_classes(base, [cls.rsplit(".", 1)[0]])), None) if base else None
    return False


class Code:
    """The DLL's calls: who calls or jumps to the given methods, and who makes a delegate of them."""

    def __init__(self, data, rvas, script=None, sections=None):
        self.calls = collections.defaultdict(list)      # rva -> [call site]
        self.delegates = collections.defaultdict(list)  # rva -> [site loading its MethodInfo]
        script = script or {}
        slots = {m["Address"]: m["MethodAddress"] for m in script.get("ScriptMetadataMethod", [])
                 if m["MethodAddress"] in rvas}
        self.methods = sorted((m["Address"], m["Name"]) for m in script.get("ScriptMethod", []))
        self.addresses = [a for a, _ in self.methods]
        # mov/lea reg,[rip+disp32] of a MethodInfo's slot: how code gets a method to make a delegate of
        load = re.compile(rb"(?=[\x48\x4c][\x8b\x8d][\x05\x0d\x15\x1d\x25\x2d\x35\x3d])")
        for name, va, raw, size in sections or callers.sections(data):
            if name not in (".text", "il2cpp"):
                continue
            code = data[raw:raw + size]
            for op in (b"\xe8", b"\xe9"):
                k = code.find(op)
                while 0 <= k <= len(code) - 5:
                    to = va + k + 5 + struct.unpack_from("<i", code, k + 1)[0]
                    if to in rvas:
                        self.calls[to].append(va + k)
                    k = code.find(op, k + 1)
            if slots:
                for m in load.finditer(code):
                    k = m.start()
                    if k + 7 > len(code):
                        continue
                    to = va + k + 7 + struct.unpack_from("<i", code, k + 3)[0]
                    if to in slots:
                        self.delegates[slots[to]].append(va + k)

    def names(self, sites):
        out = []
        for site in sites:
            i = bisect.bisect_right(self.addresses, site) - 1
            out.append(self.methods[i][1].replace("$$", ".") if i >= 0 else hex(site))
        return sorted(set(out))


def classify(dump, data, code, site, entries, why):
    """One patch's finding: (kind, note); kind "" if it runs, "delegate"/"twin" for what is only worth knowing."""
    if not entries:
        return "missing", why
    if not site.every and site.argc is None and not site.prefix:
        owners = collections.defaultdict(list)
        for e in entries:
            owners[e[0]].append(e)
        for rows in owners.values():
            if len(rows) > 1 and not any(parameters(e[2]) == 0 for e in rows):
                return "ambiguous", f"{len(rows)} overloads, no args:"
    note, kind = [], ""
    for cls, name, _sig, rva, off in entries:
        _, tiny, short = hook_audit.body(data, off)
        others = [e for e in dump.by_rva.get(rva, []) if e[0] != cls]
        twins = [e for e in dump.by_rva.get(rva, []) if e[0] == cls and e[1] != name]
        listed = ", ".join(f"{e[0].rsplit('.', 1)[-1]}.{e[1]}" for e in (others or twins)[:3])
        if site.how == "guarded" and (tiny or others):
            return "off", (f"tiny code ({tiny})" if tiny else f"code of {len(others)} other classes' methods too: {listed}")
        if site.how != "guarded" and (others or tiny or short):
            kind = "shared"
            note.append(f"code of {len(others)} other classes' methods too: {listed}" if others else
                        f"tiny code ({tiny})" if tiny else f"short code ({short})")
        elif twins and not kind:
            kind = "twin"
            note.append(f"same code as {listed}")
    runs = [e for e in entries if e in dump.virtual or is_unity(dump, e) or code.calls.get(e[3])]
    made = [e for e in entries if code.delegates.get(e[3])]
    if not runs and not made:
        return "dead", "; ".join(note)
    if not runs and kind != "shared":
        return "delegate", "made a delegate by " + ", ".join(code.names(sum((code.delegates[e[3]] for e in made), []))[:3])
    return kind, "; ".join(note)


def report(targets, unread, uncalled, code, dump, show_callers=False, log=print):
    """Prints the findings; how many aren't accepted."""
    left = 0
    by_kind = collections.defaultdict(list)
    for t in targets:
        by_kind[t.kind].append(t)

    def where(path, line):
        return f"{os.path.basename(path)}:{line}"

    for kind in FINDINGS[:-1] + ("delegate", "twin"):
        rows = by_kind.get(kind, [])
        if not rows:
            continue
        log(f"{kind} ({len(rows)}):")
        for t in rows:
            s = t.site
            accepted = f"  [accepted: {s.accepted}]" if s.accepted else ""
            left += kind in FINDINGS and not s.accepted
            log(f"  {where(s.path, s.line)} {s.type.split('.')[-1]}.{s.method}{'*' if s.prefix else ''}"
                f"{f' ({t.note})' if t.note else ''}{accepted}")
    if unread:
        log(f"unread ({len(unread)}):")
        for u in unread:
            left += not u.accepted
            log(f"  {where(u.path, u.line)} {u.text}" + (f"  [accepted: {u.accepted}]" if u.accepted else ""))
    if uncalled:
        log(f"not installed by this build: another game's, or in a method it never gets to ({len(uncalled)}): " +
            ", ".join(f"{where(u.path, u.line)} {u.text}" for u in uncalled))
    if show_callers:
        log("callers:")
        for t in targets:
            for cls, name, _sig, rva, _off in t.entries:
                names = code.names(code.calls.get(rva, []))
                virtual = " virtual" if any(e[3] == rva for e in dump.virtual) else ""
                log(f"  {where(t.site.path, t.site.line)} {cls.split('.')[-1]}.{name}{virtual}: " +
                    (", ".join(names[:8]) + (f" (+{len(names) - 8})" if len(names) > 8 else "") if names else "no calls"))
    return left


def patched_methods(lines):
    """The (type, method, owners) rows of the harness's `hooks` lines in a game run's log."""
    return list(dict.fromkeys(m.groups() for m in (PATCHED.search(line.rstrip()) for line in lines) if m))


def compare(dump, patched, targets, log=print):
    """A run's real patches against the ones read from the source -> how many the reading missed.

    A method nothing read names is missed when its Harmony owner is one this mod's matched hooks use, or the kit's
    ("prkit."); any other owner is another plugin's (Magicite, BepInEx) and only listed."""
    read = {(e[0], e[1]) for t in targets for e in t.entries}
    ran, ours, unmatched, other = set(), set(), [], []
    for type_name, method, owners in patched:
        who = set(filter(None, owners.strip().split(",")))
        classes = dump.find_classes(type_name.replace("+", "."))
        keys = {(e[0], e[1]) for c in classes for e in dump.methods(c, method)}
        row = f"{type_name}.{method} ({owners})"
        if not keys:
            other.append(row)
        elif keys & read:
            ran |= keys & read
            ours |= who
        else:
            unmatched.append((row, who))
    missed = [row for row, who in unmatched
              if not ours or not who or who & ours or any(o.startswith("prkit.") for o in who)]
    theirs = [row for row, _ in unmatched if row not in missed]
    log(f"the run patched {len(patched)} methods; {len(ran)} of the {len(read)} read from the source were among them")
    if missed:
        log(f"patched in the run, not read from the source ({len(missed)}):")
        for row in missed:
            log(f"  {row}")
    if theirs:
        log(f"another plugin's patches ({len(theirs)}): " + ", ".join(theirs))
    if other:
        log(f"patched in the run, not a method of the game ({len(other)}): " + ", ".join(other))
    if read - ran:
        log(f"read from the source, not patched in that run ({len(read - ran)}): " +
            ", ".join(sorted(f"{c.rsplit('.', 1)[-1]}.{n}" for c, n in read - ran)))
    return len(missed)


def check(files, symbols, found, show_callers=False, log=print, roots=None, patched=None):
    """Reads the files' patches, checks them against a game (callers.paths) -> findings not accepted."""
    sites, unread, uncalled = hook_scan.scan(files, symbols, roots)
    with open(found.dump, encoding="utf-8", errors="replace") as f:
        dump = hook_audit.Dump(f.read())
    with open(found.dll, "rb") as f:
        data = f.read()
    with open(found.script, encoding="utf-8") as f:
        script = json.load(f)
    looked = [(s,) + lookup(dump, s) for s in sites]
    # a loop picking from several names takes the ones that are there, and a lookup with a fallback for the same
    # name (args: first, else any overload) is as good as the one that finds it
    some = {(s.path, s.line, s.type) for s, entries, _ in looked if s.every and entries}
    found_names = {(s.path, s.line, s.type, s.method) for s, entries, _ in looked if entries}
    looked = [(s, e, why) for s, e, why in looked
              if e or ((s.path, s.line, s.type, s.method) not in found_names
                       and not (s.every and (s.path, s.line, s.type) in some))]
    code = Code(data, {e[3] for _, entries, _ in looked for e in entries}, script)
    targets = [Target(s, entries, *classify(dump, data, code, s, entries, why)) for s, entries, why in looked]
    log(f"{found.game}: {len(sites)} patches in {len({s.path for s in sites})} of {len(files)} files "
        f"({len(unread)} calls unread)")
    left = report(targets, unread, uncalled, code, dump, show_callers, log)
    if patched is not None:
        left += compare(dump, patched, targets, log)
    log(f"{left} to settle" if left else "nothing to settle")
    return left


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mods", nargs="+", help="plugin projects (.csproj, folder or mod repository), or folders of sources")
    ap.add_argument("--game", help="for plain folders (default ff6); a project says its own")
    ap.add_argument("--kit", help="the folder holding PrKit/ (default: as the project finds it)")
    ap.add_argument("--dumps", help="the folder holding il2cpp_out*")
    ap.add_argument("--dll")
    ap.add_argument("--callers", action="store_true", help="also list each patched method's callers")
    ap.add_argument("--all", action="store_true", help="check every patch compiled, installed by the plugin or not")
    ap.add_argument("--patched", metavar="LOG", help="a game run's log with the harness's `hooks` lines, for one mod")
    a = ap.parse_args(argv)
    patched = None
    if a.patched:
        with open(a.patched, encoding="utf-8", errors="replace") as f:
            patched = patched_methods(f)
        if not patched:
            ap.error(f"{a.patched} has no [hooks] lines: give the harness the command `hooks` in the run")
    runs, folders = [], []
    for mod in a.mods:
        try:
            game, files, symbols = hook_scan.project(mod, a.kit)
            if a.game and callers.games.resolve_id(a.game) != game:
                ap.error(f"{mod} is a {game} plugin, not {a.game}")
            own = hook_scan.cs_files(os.path.dirname(hook_scan.find_project(mod)))
            runs.append((mod, game, files, symbols, own))
        except ValueError:
            if not os.path.isdir(mod) or not hook_scan.cs_files(mod):
                raise
            folders += hook_scan.cs_files(mod)
    if folders:
        runs.append(("folders", a.game or "ff6", folders, None, None))
    if patched is not None and len(runs) != 1:
        ap.error("--patched is one mod's run")
    left = 0
    for name, game, files, symbols, own in runs:
        found = callers.need(callers.paths(game, a.dumps, a.dll))
        if os.path.getmtime(found.dump) < os.path.getmtime(found.dll):
            print(f"warning: {found.dump} is older than the game's DLL (the game was updated? make the listing again)")
        print(f"== {name}")
        left += check(files, symbols, found, a.callers, roots=None if a.all else own, patched=patched)
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
