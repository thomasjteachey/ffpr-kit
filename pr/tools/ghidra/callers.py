"""Which methods of the PR's GameAssembly.dll call the given methods directly.

    pr/.venv/Scripts/python pr/tools/ghidra/callers.py [--game ff5] <rva> [<rva> ...]

--game: whose code (default ff6). Each game has its own listing (Il2CppDumper's output, out of git): tools/il2cpp_out
for FF VI, tools/il2cpp_out_<game> for the others, in this project or in the workshop above or beside it (--dumps, or
PRKIT_DUMPS, names the folder holding them). The DLL is the Steam install's (--dll, or FF5_GAME_DLL and so on).

An RVA is a method's address from the game's dump.cs ("// RVA: 0xA8C760 ..."). Ghidra
runs here without auto-analysis (Il2CppDecompile.java), so it has no cross-references; this
scans the DLL's code for E8 / E9 rel32 (call / jmp) whose target is the RVA and names each
caller from script.json's method addresses (the method at or before the call site). The
managed code is in the "il2cpp" section, not .text. Virtual calls (vtable slots) and calls
through method pointers don't show up: a non-virtual wrapper (e.g. a Provider's method) does.
Found this way (2026-11-06): EquipmentAbilityProvider.GetTwoHandedMagnification is called by
PlayerCharacterParameter.ConfirmedAttack and GetArmConfirmedAttack (the two-handed grip)."""
import argparse
import bisect
import collections
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(1, os.path.dirname(HERE))
from prkit import games  # noqa: E402

Paths = collections.namedtuple("Paths", "game dll dumps dump script strings")


def dump_folder(game):
    return "il2cpp_out" if game == "ff6" else f"il2cpp_out_{game}"


def find_dumps(game):
    """The tools/ folder holding this game's listing: the project's, else a workshop's above or beside it."""
    folder, at = ROOT, []
    while True:
        at += [os.path.join(folder, "tools"), os.path.join(folder, "workshop", "tools")]
        up = os.path.dirname(folder)
        if up == folder:
            break
        folder = up
    return next((t for t in at if os.path.exists(os.path.join(t, dump_folder(game), "dump.cs"))), os.path.join(ROOT, "tools"))


def paths(game="ff6", dumps=None, dll=None):
    """Where a game's GameAssembly.dll and listing are (the files may not exist: the caller says so)."""
    game = games.resolve_id(game)
    dll = dll or os.environ.get(f"{game.upper()}_GAME_DLL")
    if not dll:
        install = games.get(game).install
        dll = os.path.join(install, "GameAssembly.dll") if install else f"<{game} isn't installed>"
    tools = dumps or os.environ.get("PRKIT_DUMPS") or find_dumps(game)
    out = os.path.join(tools, dump_folder(game))
    return Paths(game, dll, out, os.path.join(out, "dump.cs"), os.path.join(out, "script.json"),
                 os.path.join(out, "stringliteral.json"))


def need(found):
    """Stop, saying what to make, when a game's DLL or listing is missing."""
    for file in (found.dll, found.dump, found.script):
        if not os.path.exists(file):
            sys.exit(f"{found.game}: no {file}\nThe listing is Il2CppDumper's output on the game's GameAssembly.dll and "
                     f"global-metadata.dat (pr/docs/testing.md), in {found.dumps}.")
    return found


DLL, SCRIPT = paths()[1], paths()[4]     # FF VI's, for strrefs.py


def sections(data):
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    n = struct.unpack_from("<H", data, pe + 6)[0]
    opt = struct.unpack_from("<H", data, pe + 20)[0]
    sec = pe + 24 + opt
    for i in range(n):
        name = data[sec + 40 * i: sec + 40 * i + 8].rstrip(b"\0").decode()
        vsize, va, rsize, raw = struct.unpack_from("<IIII", data, sec + 40 * i + 8)
        yield name, va, raw, rsize


def main(rvas, found):
    data = open(found.dll, "rb").read()
    js = json.load(open(found.script, encoding="utf-8"))
    methods = sorted((m["Address"], m["Name"]) for m in js["ScriptMethod"])
    addrs = [a for a, _ in methods]

    def owner(rva):
        i = bisect.bisect_right(addrs, rva) - 1
        return methods[i] if i >= 0 else (0, "?")

    targets = {int(a, 16): a for a in rvas}
    hits = {t: [] for t in targets}
    for name, va, raw, size in sections(data):
        if name not in (".text", "il2cpp"):
            continue
        code = data[raw:raw + size]
        for op in (0xE8, 0xE9):
            start = 0
            while True:
                k = code.find(bytes([op]), start)
                if k < 0 or k + 5 > len(code):
                    break
                start = k + 1
                site = va + k
                dest = site + 5 + struct.unpack_from("<i", code, k + 1)[0]
                if dest in targets:
                    hits[dest].append((site, op))
    for t, sites in hits.items():
        print(f"== {targets[t]} {owner(t)[1]}: {len(sites)} call sites")
        seen = set()
        for site, op in sites:
            a, name = owner(site)
            if (a, name) not in seen:
                seen.add((a, name))
                print(f"   {'call' if op == 0xE8 else 'jmp '} from {name} (method {a:#x}, site +{site - a:#x})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("rva", nargs="+")
    ap.add_argument("--game", default="ff6")
    ap.add_argument("--dumps", help="the folder holding il2cpp_out*")
    ap.add_argument("--dll")
    a = ap.parse_args()
    main(a.rva, need(paths(a.game, a.dumps, a.dll)))
