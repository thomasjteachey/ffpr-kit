"""Hook audit: every game method a plugin hooks with Harmony, checked against the game's machine code before a
game run. Dev only: it needs the game's GameAssembly.dll and Il2CppDumper's dump.cs (its RVAs and file offsets);
without them it says so and passes.

The two ways a hook breaks the game (PrKit/Hooks.cs, rules 1 and the short-code note):
  - shared code: the linker folds identical bodies (identical-code folding), so a hook on one method runs for every
    method with that body; one in another class hands the hook that class's objects. Hooks.Patch refuses it at run
    time (Hooks.SharedWith), so the hook is off; a raw Harmony call (harmony.Patch(...)) isn't checked at all
    (a mod's own tracker, 2026-11-21: a 4-byte setter body seventeen methods share).
  - tiny code (a ret, a jump, a ret in the first 6 bytes: Hooks.TinyNativeCode) and short code with a short jump
    inside it (Hooks.ShortNativeCode: a detour moves the jump into the padding).
Hook sites are read from the plugins' C# by hook_scan.py. "guarded" = it reaches Hooks.Patch (refused at run time:
the hook is off), "raw" = a Harmony instance's own Patch (nothing checks it). Whether anything calls a hooked method
is ghidra/hook_sites.py's question.

A finding exits 1. A comment "hook-audit: <why>" on the patch call's line or the 3 lines above it accepts it (a raw
hook on shared code whose hook checks its instance with Hooks.IsA, say).

    .venv/Scripts/python tools/hook_audit.py [--game ff5] [--dump dump.cs] [--dll GameAssembly.dll] [--plugins plugin] [-v]
"""
import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PR = os.path.dirname(HERE)
sys.path.insert(1, HERE)
import hook_scan  # noqa: E402

RVA = re.compile(r"// RVA: 0x([0-9A-Fa-f]+) Offset: 0x([0-9A-Fa-f]+)")
CLASS = re.compile(r"^(?:[a-z]+ )*(?:class|struct|interface|enum) ([^\s:]+)(?:\s*:\s*([^/{]+))?")


def strip_generic(name):
    return re.sub(r"<[^<>]*>$", "", name)


def interop_name(name):
    """A dump name as the interop assemblies have it: <SelectCommand>b__0 -> _SelectCommand_b__0."""
    return name if name in (".ctor", ".cctor") else re.sub(r"[<>.]", "_", name)


class Dump:
    """dump.cs: methods by (class, name) and by RVA. A class is "Namespace.Name"; a nested one is "Namespace.Outer.Inner"
    when its outer class is listed before it, else "Outer.Inner" (Il2CppDumper gives nested ones no namespace)."""

    def __init__(self, text):
        self.by_name, self.by_rva, self.classes, self.bases, self.virtual = {}, {}, set(), {}, set()
        self.abstract = set()                             # (class, name) with no code of their own
        ns, cls, pending, outers, slot, bare = "", None, None, {}, False, False
        for line in text.splitlines():
            if line.startswith("// Namespace:"):
                ns = line.split(":", 1)[1].strip()
                continue
            m = CLASS.match(line)
            if m:
                name = strip_generic(m.group(1))
                if "." in name:
                    space = ns or outers.get(name.split(".")[0], "")
                    name = ".".join(interop_name(p) for p in name.split("."))
                else:
                    space = ns
                    outers[name] = ns
                cls = (space + "." if space else "") + name
                self.classes.add(cls)
                if m.group(2):
                    self.bases[cls] = [strip_generic(b.strip()) for b in m.group(2).split(",")]
                continue
            m = RVA.search(line)
            if m:
                pending, slot = (int(m.group(1), 16), int(m.group(2), 16)), "Slot:" in line
                continue
            if "// RVA: -1" in line:
                pending, bare = None, True
                continue
            if bare and cls:
                n = re.search(r"([^\s(]+)\(", line)
                if n:
                    self.abstract.add((cls, interop_name(strip_generic(n.group(1)))))
                    bare = False
            if pending and cls:
                n = re.search(r"([^\s(]+)\(", line)
                if n:
                    name = interop_name(strip_generic(n.group(1)))
                    rva, off = pending
                    entry = (cls, name, line.strip(), rva, off)
                    self.by_name.setdefault((cls, name), []).append(entry)
                    self.by_rva.setdefault(rva, []).append(entry)
                    if slot:
                        self.virtual.add(entry)
                pending = None

    def methods(self, cls, name, prefix=False):
        """The entries of a class's method (or of every method starting with name), else its base classes'."""
        seen = set()
        while cls and cls not in seen:
            seen.add(cls)
            if prefix:
                found = [e for (c, n), rows in self.by_name.items() if c == cls and n.startswith(name) for e in rows]
            else:
                found = self.by_name.get((cls, name), [])
            if found:
                return found
            space = cls.rsplit(".", 1)[0]
            cls = next((c for base in self.bases.get(cls, [])[:1] for c in self.find_classes(base, [space])[:1]), None)
        return []

    def find_classes(self, name, usings=(), aliases=None):
        """The dump classes a C# type name can be: an alias's target (using X = A.B;), the full name, a nested class
        (Il2CppDumper lists Outer.Inner with no namespace: "Last.Interpreter.Instructions.External.Item" is
        "External.Item"), else every class of that short name (narrowed to the file's using namespaces when that
        leaves some)."""
        name = name.replace("global::", "")
        name = (aliases or {}).get(name, name)
        if "*" in name:                                    # an interpolated name: Serial.FF{n}.X
            pattern = re.compile(re.escape(name).replace(r"\*", r"\w*"))
            return [c for c in self.classes if pattern.fullmatch(c)]
        if name not in self.classes and name.startswith("Il2Cpp"):
            name = name[len("Il2Cpp"):]                    # interop's name for a game namespace starting "System"
        if name in self.classes:
            return [name]
        nested = [c for c in self.classes if name.endswith("." + c) and "." in c]
        if nested:
            return nested
        short = [c for c in self.classes if c.endswith("." + name) or c == name]
        narrowed = [c for c in short if c.rsplit(".", 1)[0] in usings]
        return narrowed or short


def body(data, off):
    """(length up to its ret and padding, or None; tiny: Hooks.TinyNativeCode's reason; short: ShortNativeCode's)."""
    code = data[off:off + 64]
    if len(code) < 8:
        return None, None, None
    tiny = None
    if code[0] == 0xC3:
        tiny = "empty (ret)"
    elif code[0] in (0xE9, 0xEB) or code[:3] == b"\x48\xff\x25":
        tiny = "a jump"
    else:
        for i in range(1, 6):
            if code[i] == 0xC3:
                tiny = f"{i + 1} bytes"
                break
    length = next((i + 1 for i in range(len(code) - 1) if code[i] == 0xC3 and (code[i + 1] == 0xCC or (off + i + 1) % 16 == 0)), None)
    short = None
    end = next((i for i in range(1, 24) if code[i] == 0xC3 and code[i + 1] == 0xCC), -1)
    for i in range(0, max(end - 1, 0)):
        if 0x70 <= code[i] <= 0x7F or code[i] == 0xEB:
            to = i + 2 + (code[i + 1] - 256 if code[i + 1] > 127 else code[i + 1])
            if 0 < to <= end:
                short = f"{end + 1} bytes with a short jump at byte {i} to byte {to}"
                break
    return length, tiny, short


def sites(root):
    """Every hook site in the plugins: (file, line, how, type name, method name, (usings, aliases), accepted reason)."""
    found, _, _ = hook_scan.scan(hook_scan.cs_files(root))
    return [(s.path, s.line, s.how, s.type, s.method, (s.usings, s.aliases), s.accepted) for s in found]


def audit(dump, data, found, log=print, verbose=False):
    """Findings (strings) for the hook sites; the rest logged when verbose."""
    findings = []
    for path, ln, how, tname, mname, (usings, aliases), ok in found:
        where = f"{os.path.relpath(path, PR)}:{ln}"
        classes = dump.find_classes(tname, usings, aliases)
        entries = [e for c in classes for e in dump.by_name.get((c, mname), [])]
        if not entries:
            if verbose:
                log(f"  ?  {where} {how} {tname}.{mname}: not in the dump (inherited, or not a game method)")
            continue
        for cls, name, sig, rva, off in entries:
            length, tiny, short = body(data, off)
            others = [e for e in dump.by_rva.get(rva, []) if e[0] != cls]
            twins = [e for e in dump.by_rva.get(rva, []) if e[0] == cls and e[1] != name]
            problem = []
            if tiny:
                problem.append(f"tiny code ({tiny})")
            if others:
                problem.append(f"code shared with {len(others)} other classes' methods: " +
                               ", ".join(f"{e[0].rsplit('.', 1)[-1]}.{e[1]}" for e in others[:4]) + (" ..." if len(others) > 4 else ""))
            if short and how != "guarded":
                problem.append(f"short code ({short})")
            what = f"{where} {how} {cls}.{name} (RVA 0x{rva:X}, {length or '?'} bytes)"
            if not problem:
                if verbose:
                    note = f"; same-class twin {', '.join(e[1] for e in twins)}" if twins else ""
                    log(f"  ok {what}{note}")
                continue
            effect = "Hooks.Patch refuses it: the hook is off" if how == "guarded" and (tiny or others) else \
                "nothing checks a raw hook" if how == "raw" else "check the helper"
            line = f"{what}: {'; '.join(problem)} ({effect})"
            if ok:
                log(f"  accepted {line} [{ok}]")
            else:
                findings.append(line)
    return findings


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--game", default="ff6")
    ap.add_argument("--dump")
    ap.add_argument("--dll")
    ap.add_argument("--plugins", default=os.path.join(PR, "plugin"))
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    dll, listing = a.dll, a.dump
    if not (dll and listing):
        sys.path.insert(1, os.path.join(HERE, "ghidra"))
        import callers
        found = callers.paths(a.game, dll=dll)
        dll, listing = found.dll, listing or found.dump
    if not (os.path.exists(dll) and os.path.exists(listing)):
        print(f"hook audit skipped: needs the dump ({listing}) and GameAssembly.dll ({dll})")
        return 0
    with open(listing, encoding="utf-8", errors="replace") as fh:
        dump = Dump(fh.read())
    with open(dll, "rb") as fh:
        data = fh.read()
    found = sites(a.plugins)
    findings = audit(dump, data, found, verbose=a.verbose)
    for f in findings:
        print("  FINDING " + f)
    print(f"hook audit: {len(found)} hook sites, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
