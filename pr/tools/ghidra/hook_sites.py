"""The hooks that never run: patches on game methods nothing calls.

    pr/.venv/Scripts/python pr/tools/ghidra/hook_sites.py <plugin folder> [<plugin folder> ...]

IL2CPP copies small methods into their callers. A Harmony patch on such a method installs without an error and never
runs (2026-12-26: a rule for thrown weapons sat on CalcExecuteCorrection.GetHawkEyeCorrectionValue). This reads
every Hooks.Patch(harmony, typeof(Type), "Method" ...) of the sources and looks in GameAssembly.dll for calls to that
method, as callers.py does. Listed: methods with no call that the engine doesn't call by itself (virtual methods and
Unity's messages are left out). A method used only through a delegate has no call either, so look before you remove one.
Also listed: methods that share their code with others (the linker keeps one copy of identical ones): the patch runs for
all of them."""
import collections
import os
import re
import struct
import sys

import callers

DUMP = os.path.join(callers.ROOT, "tools", "il2cpp_out", "dump.cs")
UNITY = {"Awake", "Start", "Update", "LateUpdate", "FixedUpdate", "OnEnable", "OnDisable", "OnDestroy", "OnGUI", "OnRenderObject",
         "OnApplicationQuit", "OnApplicationFocus", "OnApplicationPause", "OnValidate", "Reset"}
METHOD = r"(?:nameof\(\s*[\w.]*?(\w+)\s*\)|\"([\w.<>|]+)\")"


def game_methods():
    """{class: {method: [(rva, virtual, line)]}}, {rva: names}, from Il2CppDumper's dump.cs"""
    out, shared = collections.defaultdict(lambda: collections.defaultdict(list)), collections.defaultdict(list)
    name = rva = None
    space, virtual = "", False
    with open(DUMP, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("// Namespace:"):
                space = line[13:].strip()
                continue
            m = re.match(r"(?:\w+ )*(?:class|struct|interface|enum) ([\w.<>`]+)", line)
            if m:
                name = ".".join(x for x in (space, re.sub(r"<.*", "", m[1])) if x)
                continue
            m = re.search(r"// RVA: 0x([0-9A-F]+) Offset", line)
            if m and line.startswith("\t//"):
                rva, virtual = int(m[1], 16), "Slot:" in line
                continue
            if rva is not None and "(" in line and name:
                m = re.search(r"([\w.]+)\(", line)
                if m:
                    out[name][m[1]].append((rva, virtual))
                    shared[rva].append(f"{name.split('.')[-1]}.{m[1]}")
                rva = None
    return out, shared


def hooks(folders):
    """[(file, line, class, method)] of every patch whose type and method the source names."""
    for folder in folders:
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d not in ("bin", "obj")]
            for file in files:
                if not file.endswith(".cs"):
                    continue
                path = os.path.join(root, file)
                text = open(path, encoding="utf-8-sig").read()
                names = dict(re.findall(r"(?:var|Type)\s+(\w+)\s*=\s*typeof\(([\w.]+)\)", text))
                aliases = dict(re.findall(r"using\s+(\w+)\s*=\s*([\w.]+);", text))
                for m in re.finditer(r"(?:Hooks\.Patch|AccessTools\.(?:Declared)?Method)\(\s*(?:\w+,\s*)?(?:typeof\(([\w.:]+)\)|(\w+)),\s*" + METHOD, text):
                    kind = m[1] or names.get(m[2])
                    if kind:
                        kind = aliases.get(kind, kind).split(":")[-1]
                        yield os.path.relpath(path, folder), text.count("\n", 0, m.start()) + 1, kind, m[3] or m[4]


def called(rvas):
    data, found = open(callers.DLL, "rb").read(), set()
    for name, va, raw, size in callers.sections(data):
        if name not in (".text", "il2cpp"):
            continue
        code = data[raw:raw + size]
        for op in (b"\xe8", b"\xe9"):
            k = code.find(op)
            while 0 <= k <= len(code) - 5:
                to = va + k + 5 + struct.unpack_from("<i", code, k + 1)[0]
                if to in rvas:
                    found.add(to)
                k = code.find(op, k + 1)
    return found


def main(folders):
    methods, shared = game_methods()
    tails = collections.defaultdict(list)          # a source may leave the namespace out: then every class of the name counts
    for name in methods:
        tails[name.split(".")[-1]].append(name)
    seen, todo = [], set()
    for file, line, kind, method in hooks(folders):
        near = [n for n in tails[kind.split(".")[-1]] if n == kind or n.endswith("." + kind)] or tails[kind.split(".")[-1]]
        rows = [row for n in near for row in methods[n].get(method, [])]
        seen.append((file, line, kind, method, rows))
        todo |= {rva for rva, virtual in rows if not virtual}
    found = called(todo)
    dead = [s for s in seen if s[4] and s[3] not in UNITY and not any(virtual or rva in found for rva, virtual in s[4])]
    print(f"{len(seen)} patches read, {sum(1 for s in seen if not s[4])} on methods dump.cs doesn't list (properties, lambdas, other games)")
    print(f"{len(dead)} on methods nothing calls:")
    for file, line, kind, method, rows in dead:
        print(f"  {file}:{line} {kind}.{method}")
    alike = [(s, max(len(shared[rva]) for rva, _ in s[4])) for s in seen if s[4] and max(len(shared[rva]) for rva, _ in s[4]) > 1]
    print(f"{len(alike)} on code shared with other methods:")
    for (file, line, kind, method, rows), n in alike:
        others = [x for rva, _ in rows for x in shared[rva] if x != f"{kind}.{method}"]
        print(f"  {file}:{line} {kind}.{method} (and {n - 1} others: {', '.join(others[:3])})")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
