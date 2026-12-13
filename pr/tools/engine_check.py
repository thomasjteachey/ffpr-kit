"""Check the kit's 65816 core against the SNES: the same battle-engine routine, the same inputs, the same
outputs (kit tool; plugin/PrKit/Engine, pr/docs/one-button-porting.md "Battle engine code").

    python tools/engine_check.py ff6 MOD.sfc steal [--cases 200] [--seed 1] [--force] [--json out.json]

Cases are random inputs for the dialect routine (data/snes_engine_dialect_<game>.json) plus a random-number
index. The SNES side (snes_harness, windowless Snes9x) boots a scratch copy of the ROM, and on one NMI per
case a stub in work RAM the game leaves alone writes the dialect's RAM defaults and the inputs, calls the routine at its vanilla entry with the dialect's entry
state and copies the outputs aside. Each case starts from one save state. (The copy gets a 6-byte return gadget in the routine's bank: SEP #$20,
one PLA per stack byte, RTL. It is deleted after.) The kit side runs the port's package (engine_package.py)
on plugin/Engine.Tests with the same random bytes (the SNES's own table, read from the ROM here; never
shipped). `--graft VANILLA.sfc` runs the SNES side on the vanilla ROM with the package's code written in
(the harness's Snes9x core doesn't boot an 8 MB ExHiROM). `--force` packages the routine even when the mod left it vanilla (a check of the core itself).
"""
import argparse
import json
import os
import random
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import engine_package as EP  # noqa: E402
import engine_routines as ER  # noqa: E402

PR = os.path.dirname(HERE)
RUNNER = os.path.join(PR, "plugin", "Engine.Tests")

# per game: where the random table is and which work RAM is free for the stub and its results
GAME = {
    "ff6": {"rng_table": 0xC0FD00, "rng_index": 0x0000BE, "nmi_jump": 0x1500},
}

# per routine kind: how to make random inputs (the dialect's input names)
def steal_case(rnd):
    attacker = rnd.choice([0, 2, 4, 6])
    target = rnd.choice(range(8, 20, 2))
    rare, common = rnd.choice([(0xA1, 0xC0), (0xFF, 0xC0), (0xA1, 0xFF), (0xFF, 0xFF), (0xA1, 0xC0)])
    lv = lambda: rnd.choice([1, 5, 12, 25, 40, rnd.randint(1, 99), rnd.randint(1, 99), 99])
    return {"attacker": attacker, "target": target, "attacker.level": lv(), "target.level": lv(),
            "attacker.relics2": rnd.choice([0, 0, 1]), "attacker.bit": 1 << (attacker // 2),
            "target.rare": rare, "target.common": common}


CASES = {"steal": steal_case}


def rom_bytes(rom, mapper, a, n):
    off = ER.file_of(mapper, a >> 16, a & 0xFFFF, len(rom))
    return rom[off:off + n]


def find_free(rom, mapper, bank, n):
    """A run of n 0xFF bytes in `bank` (a scratch ROM copy's room for the return gadget)."""
    lo, hi = ER.bank_range(mapper, bank, len(rom))
    i = rom.find(b"\xff" * (n + 16), lo, hi)
    if i < 0:
        raise RuntimeError(f"no free bytes in bank {bank:02X} for the return gadget")
    return i + 8


def stub(spec, values, gadget, entry, game, be, back, defaults=()):
    """65816 code in work RAM that runs the routine once and puts its outputs at GAME[game]['out']."""
    g = GAME[game]
    V = lambda name: 0 if not name else int(name) if str(name).isdigit() else values.get(name, 0)
    b = bytearray()
    lng = lambda op, a: b.extend([op, a & 0xFF, a >> 8 & 0xFF, a >> 16 & 0xFF])
    here = g["stub_at"]
    b += bytes([0xC2, 0x30, 0x48, 0xDA, 0x5A, 0x8B, 0x0B])        # REP #$30, push A X Y B D
    b += bytes([0xE2, 0x30])                                       # SEP #$30
    for i, v in enumerate(back):                                   # put the NMI jump back: this runs once
        b += bytes([0xA9, v]); lng(0x8F, g["nmi_jump"] + 1 + i)
    for at, fill, length in defaults:                              # the dialect's battle RAM defaults, as the core
        for k in range(length):
            b += bytes([0xA9, fill]); lng(0x8F, at + k)
    for name, at, index, width in inputs(spec):
        a, v = at + V(index), V(name)
        for k in range(width):
            b += bytes([0xA9, v >> 8 * k & 0xFF]); lng(0x8F, a + k)
    b += bytes([0xA9, be]); lng(0x8F, g["rng_index"])
    db = int(spec.get("db", "7E"), 16)
    b += bytes([0xA9, db, 0x48, 0xAB])                             # DB
    dp = int(spec.get("dp", "0"), 16)
    b += bytes([0xF4, dp & 0xFF, dp >> 8, 0x2B])                   # PEA dp, PLD
    flags = spec.get("flags", "m8x8")
    regs = spec.get("regs", {})
    b += bytes([0xA2, V(regs.get("X")) & 0xFF, 0xA0, V(regs.get("Y")) & 0xFF, 0xA9, V(regs.get("A")) & 0xFF])
    ret_at = None
    b += bytes([0x4B])                                             # PHK: the gadget's RTL comes back here
    pea_at = len(b)
    b += bytes([0xF4, 0, 0])                                       # PEA ret-1 (filled below)
    for name in reversed(spec.get("stack", [])):
        b += bytes([0xA9, V(name) & 0xFF, 0x48])
    g1 = ER.addr_of("hirom", gadget) - 1
    b += bytes([0xF4, g1 & 0xFF, g1 >> 8 & 0xFF])                 # the routine's RTS lands on the gadget
    rep = (0x20 if "m8" not in flags else 0) | (0x10 if "x8" not in flags else 0)
    sep = (0x20 if "m8" in flags else 0) | (0x10 if "x8" in flags else 0)
    if rep:
        b += bytes([0xC2, rep])
    b += bytes([0xE2, sep])
    lng(0x5C, entry)                                               # JML the routine
    ret_at = len(b)
    r = here + ret_at - 1
    b[pea_at + 1], b[pea_at + 2] = r & 0xFF, r >> 8 & 0xFF
    b += bytes([0xE2, 0x30])
    for i, (name, at, index, width) in enumerate(outputs(spec)):
        for k in range(width):
            lng(0xAF, at + V(index) + k); lng(0x8F, g["out_at"] + 2 * i + k)
    b += bytes([0xA9, 0x01]); lng(0x8F, g["out_at"] - 1)           # done
    b += bytes([0xC2, 0x30, 0x2B, 0xAB, 0x7A, 0xFA, 0x68])         # pull D B Y X A
    b += bytes([0x5C]) + bytes(back)                               # on to the game's own NMI
    return bytes(b)


def fields(spec, key):
    for x in spec.get(key, []):
        yield x["name"], int(x["at"], 16), x.get("index", ""), x.get("width", 1)


def inputs(spec):
    return list(fields(spec, "inputs"))


def outputs(spec):
    return list(fields(spec, "outputs"))


def quiet_ram(s, frames=240, size=0x400):
    """A block of work RAM the running game leaves alone (the stub and its results go there)."""
    snaps = []
    for _ in range(4):
        snaps.append(bytes(s.ram[:0x20000]))
        s.run(frames // 4)
    for start in range(0x1F000, 0x2000, -0x100):
        if all(sn[start:start + size] == snaps[0][start:start + size] for sn in snaps) and                 len(set(snaps[0][start:start + size])) == 1:
            return 0x7E0000 + start
    raise RuntimeError("no quiet work RAM for the stub")


def snes_side(game, rom_path, spec, cases, defaults=(), graft=None):
    from snes_harness import Snes
    mapper = ER.GAMES[game]["mapper"]
    rom = bytearray(ER.load(rom_path))
    for c in (graft or {}).get("code", []):            # the package's code written into the base ROM's copy
        a = int(c["at"], 16)
        off = ER.file_of(mapper, a >> 16, a & 0xFFFF, len(rom))
        b = bytes.fromhex(c["hex"])
        rom[off:off + len(b)] = b
    entry = int(spec["vanilla"], 16)
    gadget = find_free(rom, mapper, entry >> 16, 8)
    n = len(spec.get("stack", []))
    rom[gadget:gadget + 3 + n] = bytes([0xE2, 0x20] + [0x68] * n + [0x6B])
    handle, path = tempfile.mkstemp(suffix=".sfc")
    os.write(handle, bytes(rom))
    os.close(handle)
    g = dict(GAME[game])
    s = Snes(path)
    out = []
    try:
        for _ in range(60 * 30):
            s.run()
            if s.rd(g["nmi_jump"]) == 0x5C and s.frame > 120:
                break
        else:
            raise RuntimeError("the game never set its NMI jump")
        quiet = quiet_ram(s)
        g["out_at"], g["stub_at"] = quiet + 0x20, quiet + 0x100
        GAME[game].update(out_at=g["out_at"], stub_at=g["stub_at"])
        outs = outputs(spec)
        state = path + ".state"
        s.save_state(state)                           # each case starts here: the routine's writes don't carry over
        for c in cases:
            s.load_state(state)
            back = [s.rd(g["nmi_jump"] + 1 + i) for i in range(3)]
            code = stub(spec, c["values"], gadget, entry, game, c["be"], back, defaults)
            base = g["stub_at"] - 0x7E0000
            for i, v in enumerate(code):
                s.wr(base + i, v)
            s.wr(g["out_at"] - 1 - 0x7E0000, 0)
            st = g["stub_at"]
            for _ in range(240):                      # the game may set its NMI jump again or run with NMI off
                if s.rd(g["out_at"] - 1 - 0x7E0000) == 1:
                    break
                if s.rd(g["nmi_jump"]) == 0x5C and s.rd(g["nmi_jump"] + 3) != st >> 16:
                    back[:] = [s.rd(g["nmi_jump"] + 1 + i) for i in range(3)]
                    code = stub(spec, c["values"], gadget, entry, game, c["be"], back, defaults)
                    for i, v in enumerate(code):
                        s.wr(base + i, v)
                    s.wr(g["nmi_jump"] + 1, st & 0xFF); s.wr(g["nmi_jump"] + 2, st >> 8 & 0xFF); s.wr(g["nmi_jump"] + 3, st >> 16)
                s.run()
            else:
                out.append({"error": "the stub never ran"})
                continue
            o = {}
            for i, (name, at, index, width) in enumerate(outs):
                a = g["out_at"] - 0x7E0000 + 2 * i
                o[name] = s.rd(a) | (s.rd(a + 1) << 8 if width > 1 else 0)
            out.append({"outputs": o})
    finally:
        s.close()
        os.remove(path)
        if os.path.exists(path + ".state"):
            os.remove(path + ".state")
    return out


def kit_side(dialect_file, package_file, cases):
    dll = os.path.join(RUNNER, "bin", "Release", "net6.0", "Engine.Tests.dll")
    r = subprocess.run(["dotnet", "build", "-c", "Release", "-nologo", "-v", "q", RUNNER], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("Engine.Tests didn't build:\n" + r.stdout[-2000:])
    handle, path = tempfile.mkstemp(suffix=".json")
    os.close(handle)
    with open(path, "w") as f:
        json.dump([{"routine": c["routine"], "values": c["values"], "rng": c["rng"]} for c in cases], f)
    try:
        r = subprocess.run(["dotnet", dll, "cases", dialect_file, package_file, path], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr[-2000:])
        return json.loads(r.stdout)
    finally:
        os.remove(path)


# --- every routine at once, from a whole battle RAM (--all) ----------------------------------------------------

def boot_ff6(s):
    """New Game, A mashed and up held until the first battle's NMI handler (bank C1) is in place."""
    while s.rd(0x1503) != 0xC1:
        k = s.frame % 40
        if k < 2:
            s.press("a")
        elif 10 <= k < 30 and (s.frame // 2000) % 2:
            s.press("up")
        else:
            s.release()
        s.run(1)
        if s.frame > 60 * 60 * 30:
            raise RuntimeError("no battle within 30 minutes of play")
    s.release()


BOOT = {"ff6": boot_ff6}
ALL = {
    # the NMI jump (JML at nmi_jump, target after it),
    # the random table (C0/FD00: the kit gets a copy for the check; never shipped)
    "ff6": {"nmi_jump": 0x1500, "rng_table": 0xC0FD00, "rng_len": 0x200, "settle": 30},
}


def asm_long(op, a):
    return bytes([op, a & 0xFF, a >> 8 & 0xFF, a >> 16 & 0xFF])


PARK = 0x300


def park_code(q):
    """At the NMI: interrupts off, S kept at q+0x10, flag q+0x12; spin until q+0x13 is set, then JML q+0x40.
    The code itself goes at q+PARK (clear of the results at q+0x10..)."""
    b = bytearray()
    b += bytes([0xE2, 0x30, 0xA9, 0x00]) + asm_long(0x8F, 0x004200)
    b += bytes([0xC2, 0x30, 0x3B]) + asm_long(0x8F, q + 0x10)
    b += bytes([0xE2, 0x20, 0xA9, 0x01]) + asm_long(0x8F, q + 0x12)
    loop = len(b)
    b += asm_long(0xAF, q + 0x13) + bytes([0xF0, (loop - (len(b) + 6)) & 0xFF])
    b += asm_long(0x5C, q + 0x40)
    return bytes(b)


def capture_code(q, marker):
    """Registers to q+0x20.. (A X Y 16-bit, P, S), then q+0x14 = marker, and spin."""
    b = bytearray([0x08, 0xC2, 0x30])
    b += asm_long(0x8F, q + 0x20) + b"\x8A" + asm_long(0x8F, q + 0x22) + b"\x98" + asm_long(0x8F, q + 0x24)
    b += bytes([0xE2, 0x20, 0x68]) + asm_long(0x8F, q + 0x26)
    b += bytes([0xC2, 0x20, 0x3B]) + asm_long(0x8F, q + 0x28)
    b += bytes([0xE2, 0x20, 0xA9, marker]) + asm_long(0x8F, q + 0x14)
    b += bytes([0x80, 0xFE])
    return bytes(b)


def case_code(entry, m8, x8, a, x, y, db, dp, stack, gadget):
    b = bytearray([0xE2, 0x20, 0xA9, db, 0x48, 0xAB])                       # DB
    b += bytes([0xC2, 0x20, 0xA9, dp & 0xFF, dp >> 8, 0x5B])                 # DP
    b += bytes([0xE2, 0x20])
    for v in reversed(stack):
        b += bytes([0xA9, v & 0xFF, 0x48])
    g1 = (gadget - 1) & 0xFFFF
    b += bytes([0xF4, g1 & 0xFF, g1 >> 8])                                  # the routine's RTS lands on the gadget
    b += bytes([0xC2, 0x30, 0xA9, a & 0xFF, a >> 8 & 0xFF, 0xA2, x & 0xFF, x >> 8 & 0xFF, 0xA0, y & 0xFF, y >> 8 & 0xFF])
    b += bytes([0xC2, 0xCB, 0xE2, 0x04 | (0x20 if m8 else 0) | (0x10 if x8 else 0)])
    b += asm_long(0x5C, entry)
    return bytes(b)


def snes_rom_for(game, rom_path, dialect, pkg, graft, q):
    """The ROMs the SNES side runs: the mod's (or the vanilla one with the package's code written in) with a return
    gadget (JML to the return capture) in each routine's bank, to boot; and the same with the dialect's screen
    primitives made to return at once and exit primitives jumping to the exit capture, for the cases (they load the
    booted ROM's save state). Returns (boot bytes, case bytes, {bank: gadget address})."""
    mapper = ER.GAMES[game]["mapper"]
    rom = bytearray(ER.load(graft or rom_path))
    if graft:
        need = 0
        for c in pkg["code"]:
            a = int(c["at"], 16)
            need = max(need, (ER.file_of(mapper, a >> 16, a & 0xFFFF, 1 << 24) or 0) + len(c["hex"]) // 2)
        if need > len(rom):
            size = 1 << max(need - 1, 1).bit_length()
            rom += b"\xff" * (size - len(rom))
    plain = bytes(rom)                   # the fixture boots this one: the game itself (padded to the same size)
    if graft:
        for c in pkg["code"]:
            a = int(c["at"], 16)
            off = ER.file_of(mapper, a >> 16, a & 0xFFFF, len(rom))
            b = bytes.fromhex(c["hex"])
            rom[off:off + len(b)] = b
    if q is None:
        return plain, None, None
    gadgets = {}
    for name, r in pkg["routines"].items():
        bank = int(r["entry"], 16) >> 16
        if bank in gadgets:
            continue
        g = find_free(rom, mapper, bank, 8)
        rom[g:g + 4] = asm_long(0x5C, q + 0x100)
        gadgets[bank] = ER.addr_of(mapper, g)
    for a, spec in dialect.get("primitives", {}).items():
        a = int(a, 16)
        off = ER.file_of(mapper, a >> 16, a & 0xFFFF, len(rom))
        if spec["op"] == "screen":
            rom[off] = 0x6B if spec.get("ret") == "rtl" else 0x60
        elif spec["op"] == "exit":
            rom[off:off + 4] = asm_long(0x5C, q + 0x180)
    return plain, bytes(rom), gadgets


def fixture(game, rom_bytes, cache_dir):
    """Boot to the first battle, park the CPU at the NMI in a work RAM block the battle leaves alone; a save state
    there, the work RAM, the parked S and the block's address."""
    import hashlib
    from snes_harness import Snes
    key = hashlib.sha1(rom_bytes).hexdigest()[:16]
    os.makedirs(cache_dir, exist_ok=True)
    state, image, meta = (os.path.join(cache_dir, f"{game}_{key}.{x}") for x in ("state", "wram", "json"))
    rom_file = os.path.join(cache_dir, f"{game}_{key}.sfc")
    with open(rom_file, "wb") as f:
        f.write(rom_bytes)
    if os.path.exists(state) and os.path.exists(image) and os.path.exists(meta):
        with open(meta) as f:
            return rom_file, state, image, json.load(f)
    g = ALL[game]
    s = Snes(rom_file)
    try:
        boot = os.path.join(cache_dir, f"{game}_{key}.boot.state")
        if os.path.exists(boot):                      # the first battle, reached once (the boot is minutes of play)
            s.load_state(boot)
        else:
            BOOT[game](s)
            s.run(g["settle"])
            s.save_state(boot)
        q = quiet_ram(s, frames=60)
        base = q - 0x7E0000
        code = park_code(q)
        for i, v in enumerate(code):
            s.wr(base + PARK + i, v)
        for off, c in ((0x100, capture_code(q, 1)), (0x180, capture_code(q, 2))):
            for i, v in enumerate(c):
                s.wr(base + off + i, v)
        nj = g["nmi_jump"]
        p = q + PARK
        s.wr(nj + 1, p & 0xFF); s.wr(nj + 2, p >> 8 & 0xFF); s.wr(nj + 3, p >> 16)
        for _ in range(120):
            s.run(1)
            if s.rd(base + 0x12) == 1:
                break
        else:
            raise RuntimeError("the CPU never parked at the NMI stub")
        s.run(2)
        s.save_state(state)
        with open(image, "wb") as f:
            f.write(bytes(s.ram[:0x20000]))
        m = {"s": s.rd16(base + 0x10), "frame": s.frame, "q": q}
        with open(meta, "w") as f:
            json.dump(m, f)
        return rom_file, state, image, m
    finally:
        s.close()


def fuzz_case(rnd, fz, wram):
    """A random attacker X, target Y, A, and bytes rewritten in their per-unit blocks and the listed regions."""
    units = fz["units"]
    x, y = rnd.choice(units), rnd.choice(units)
    patch = {}
    for lo, hi in fz.get("unit_blocks", []):
        lo, hi = int(lo, 16) - 0x7E0000, int(hi, 16) - 0x7E0000
        for blk in range(lo, hi + 1, fz.get("block", 20)):
            for u in {x, y}:
                for k in (0, 1):
                    a = blk + u + k
                    if a <= hi and rnd.random() < fz.get("unit_p", 0.1):
                        patch[a] = rnd.randrange(256)
    for lo, hi, p in fz.get("bytes", []):
        for a in range(int(lo, 16) - 0x7E0000, int(hi, 16) - 0x7E0000 + 1):
            if rnd.random() < p:
                patch[a] = rnd.randrange(256)
    return x, y, rnd.randrange(0x10000), {a: v for a, v in patch.items() if wram[a] != v}


def check_all(game, rom_path, routines=None, cases=40, seed=1, graft=None, force=False, json_out=None, show=4):
    dialect_file = EP.dialect_path(game)
    with open(dialect_file) as f:
        dialect = json.load(f)
    pkg = EP.build(game, rom_path, dialect_file, force=force, only=routines if force else None)
    names = [n for n in pkg["routines"] if not routines or n in routines]
    if not names:
        print("nothing to check: the package carries none of", routines)
        return 1
    g = ALL[game]
    cache = os.path.join(PR, "build", "engine_vm", "fixtures")
    boot_bytes = snes_rom_for(game, rom_path, dialect, pkg, graft, None)[0]
    _, state, image_file, meta = fixture(game, boot_bytes, cache)
    q = meta["q"]
    _, case_bytes, gadgets = snes_rom_for(game, rom_path, dialect, pkg, graft, q)
    rom_file = os.path.join(cache, f"{game}_cases.sfc")
    with open(rom_file, "wb") as f:
        f.write(case_bytes)
    with open(image_file, "rb") as f:
        image = f.read()
    mapper = ER.GAMES[game]["mapper"]
    table_src = ER.load(graft or rom_path)
    table = rom_bytes_at(table_src, mapper, g["rng_table"], g["rng_len"]).hex().upper()
    s0 = meta["s"]
    rnd = random.Random(seed)
    work = []                                        # (routine, case dict, patch, regs)
    for name in names:
        r = pkg["routines"][name]
        spec = dialect.get("routines", {}).get(name)
        if spec:
            m8, x8 = "m8" in spec.get("flags", "m8x8"), "x8" in spec.get("flags", "m8x8")
        else:
            m8, x8 = "m8" in r["flags"], "x8" in r["flags"]
        for _ in range(cases):
            x, y, a, patch = fuzz_case(rnd, dialect["fuzz"], image)
            vals = {"attacker": x, "target": y, "A": a, "X": x, "Y": y}
            V = lambda n: int(n) if str(n).isdigit() else vals.get(n, 0)
            if spec:
                regs = spec.get("regs", {})
                ra, rx, ry = V(regs.get("A", "A")), V(regs.get("X", "X")), V(regs.get("Y", "Y"))
                stack = [V(b) for b in spec.get("stack", [])]
            else:
                ra, rx, ry, stack = a, x, y, []
            if x8:
                rx, ry = rx & 0xFF, ry & 0xFF
            work.append((name, {"entry": r["entry"], "m8": m8, "x8": x8, "a": ra, "x": rx, "y": ry, "s": s0,
                                "db": int(spec.get("db", "7E"), 16) if spec else 0x7E,
                                "dp": int(spec.get("dp", "0"), 16) if spec else 0,
                                "stack": stack, "base": image_file, "table": table,
                                "patch": sorted(patch.items())}))
    # the kit's side
    handle, package_file = tempfile.mkstemp(suffix=".json")
    os.close(handle)
    with open(package_file, "w") as f:
        json.dump(pkg, f)
    try:
        kit = kit_side_wram(dialect_file, package_file, [c for _, c in work])
    finally:
        os.remove(package_file)
    # the SNES's side
    snes = snes_side_wram(rom_file, state, image, q, gadgets, [c for _, c in work], meta)
    lo_ex, hi_ex = (q - 0x7E0000, q - 0x7E0000 + 0x400), (s0 - 0x100, s0 + 1)
    report = {}
    for (name, c), k, sn in zip(work, kit, snes):
        rep = report.setdefault(name, {"same": 0, "cases": 0, "kit_stopped": {}, "snes_hung": 0, "differ": 0,
                                       "examples": [], "exits": 0})
        rep["cases"] += 1
        if sn.get("error"):
            rep["snes_hung"] += 1
            continue
        if k.get("error"):
            key = f"{k['missing']:06X}" if k.get("missing", -1) >= 0 else k["error"][:60]
            rep["kit_stopped"][key] = rep["kit_stopped"].get(key, 0) + 1
            continue
        pre = bytearray(image)
        for a, v in c["patch"]:
            pre[a] = v
        kd = {a: v for a, v in k["diff"]}
        sd = sn["diff"]
        bad = []
        for a in sorted(set(kd) | set(sd)):
            if lo_ex[0] <= a < lo_ex[1] or hi_ex[0] <= a < hi_ex[1]:
                continue
            kv, sv = kd.get(a, pre[a]), sd.get(a, pre[a])
            if kv != sv:
                bad.append((a, kv, sv))
        exited = sn["marker"] == 2
        if exited != bool(k.get("exited")):
            bad.append(("exit", bool(k.get("exited")), exited))
        mask = 0xFF if c["m8"] else 0xFFFF
        xmask = 0xFF if c["x8"] else 0xFFFF
        regs_k = (k["a"] & mask, k["x"] & xmask, k["y"] & xmask, k["p"])
        regs_s = (sn["a"] & mask, sn["x"] & xmask, sn["y"] & xmask, sn["p"])
        if regs_k != regs_s:
            bad.append(("regs A X Y P", tuple(hex(v) for v in regs_k), tuple(hex(v) for v in regs_s)))
        if exited:
            rep["exits"] += 1
        if bad:
            rep["differ"] += 1
            if len(rep["examples"]) < show:
                rep["examples"].append({"x": c["x"], "y": c["y"], "a": c["a"], "bad": [
                    (f"7E{b[0]:04X}" if isinstance(b[0], int) and b[0] < 0x10000 else
                     (f"7F{b[0] - 0x10000:04X}" if isinstance(b[0], int) else b[0]), b[1], b[2]) for b in bad[:8]],
                    "trace": k.get("trace", [])[:8]})
        else:
            rep["same"] += 1
    total_same = sum(r["same"] for r in report.values())
    print(f"{game} {os.path.basename(rom_path)}{' grafted onto ' + os.path.basename(graft) if graft else ''}: "
          f"{len(report)} routines, {total_same} of {len(work)} cases the same on the kit's core and the SNES")
    for name, rep in report.items():
        r = pkg["routines"][name]
        stopped = sum(rep["kit_stopped"].values())
        line = (f"  {name:10} {r.get('name', '')[:34]:34} same {rep['same']:3}/{rep['cases']}"
                f"  differ {rep['differ']:3}  kit stopped {stopped:3}  snes hung {rep['snes_hung']:3}  exits {rep['exits']}")
        print(line)
        if rep["kit_stopped"]:
            print("      stopped at:", dict(sorted(rep["kit_stopped"].items(), key=lambda kv: -kv[1])[:6]))
        for e in rep["examples"][:2]:
            print("      differs:", e)
    if json_out:
        with open(json_out, "w") as f:
            json.dump({"rom": os.path.basename(rom_path), "graft": graft and os.path.basename(graft), "seed": seed,
                       "cases": cases, "report": report, "needs": pkg["needs"], "no_point": pkg.get("no_point", [])},
                      f, indent=1)
    return 0 if total_same == len(work) else 1


def rom_bytes_at(rom, mapper, a, n):
    off = ER.file_of(mapper, a >> 16, a & 0xFFFF, len(rom))
    return rom[off:off + n]


def kit_side_wram(dialect_file, package_file, cases):
    dll = os.path.join(RUNNER, "bin", "Release", "net6.0", "Engine.Tests.dll")
    r = subprocess.run(["dotnet", "build", "-c", "Release", "-nologo", "-v", "q", RUNNER], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("Engine.Tests didn't build:\n" + r.stdout[-2000:])
    handle, path = tempfile.mkstemp(suffix=".json")
    os.close(handle)
    with open(path, "w") as f:
        json.dump([dict(c, patch=[[a, v] for a, v in c["patch"]]) for c in cases], f)
    try:
        r = subprocess.run(["dotnet", dll, "wram", dialect_file, package_file, path], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr[-2000:])
        return json.loads(r.stdout)
    finally:
        os.remove(path)


def snes_side_wram(rom_file, state, image, q, gadgets, cases, meta, frames=120):
    from snes_harness import Snes
    s = Snes(rom_file)
    out = []
    base = q - 0x7E0000
    try:
        for c in cases:
            s.load_state(state)
            for a, v in c["patch"]:
                s.wr(a, v)
            entry = int(c["entry"], 16)
            code = case_code(entry, c["m8"], c["x8"], c["a"], c["x"], c["y"], c["db"], c["dp"], c["stack"],
                             gadgets[entry >> 16])
            for i, v in enumerate(code):
                s.wr(base + 0x40 + i, v)
            pre = bytes(s.ram[:0x20000])
            s.wr(base + 0x13, 1)
            for _ in range(frames):
                s.run(1)
                if s.rd(base + 0x14):
                    break
            else:
                out.append({"error": "the routine never returned"})
                continue
            post = bytes(s.ram[:0x20000])
            diff = {i: post[i] for i in range(0x20000) if post[i] != pre[i]}
            out.append({"diff": diff, "marker": s.rd(base + 0x14), "a": s.rd16(base + 0x20), "x": s.rd16(base + 0x22),
                        "y": s.rd16(base + 0x24), "p": s.rd(base + 0x26), "s": s.rd16(base + 0x28)})
    finally:
        s.close()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("game", choices=sorted(GAME))
    ap.add_argument("rom")
    ap.add_argument("routine", nargs="?", help="a calculation point (the old per-point check); omit with --all")
    ap.add_argument("--all", action="store_true", help="every routine the package carries (or --only), from a whole "
                                                        "battle RAM: all bytes and registers compared")
    ap.add_argument("--only", nargs="*", help="with --all: these routines (C2/0B83 ..., or a point's name)")
    ap.add_argument("--cases", type=int, default=200)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--force", action="store_true", help="package the routine even if the mod left it vanilla")
    ap.add_argument("--graft", help="run the SNES side on this ROM (the game's vanilla one) with the package's code "
                                    "written in: for a mod ROM the harness's core can't boot (8 MB ExHiROM)")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    if a.all:
        return check_all(a.game, a.rom, a.only, a.cases, a.seed, a.graft, a.force, a.json)
    dialect_file = EP.dialect_path(a.game)
    with open(dialect_file) as f:
        spec = json.load(f)["routines"][a.routine]
    pkg = EP.build(a.game, a.rom, dialect_file, force=a.force)
    if a.routine not in pkg["routines"]:
        print(f"{a.routine}: the mod left it vanilla (use --force to check the core on it)")
        return 1
    handle, package_file = tempfile.mkstemp(suffix=".json")
    os.close(handle)
    with open(package_file, "w") as f:
        json.dump(pkg, f)
    mapper = ER.GAMES[a.game]["mapper"]
    rom = ER.load(a.rom)
    table = rom_bytes(ER.load(a.graft) if a.graft else rom, mapper, GAME[a.game]["rng_table"], 256)
    rnd = random.Random(a.seed)
    cases = []
    for _ in range(a.cases):
        be = rnd.randrange(256)
        cases.append({"routine": a.routine, "values": CASES[a.routine](rnd), "be": be,
                      "rng": [table[(be + k) & 0xFF] for k in range(1, 17)]})
    try:
        kit = kit_side(dialect_file, package_file, cases)
    finally:
        os.remove(package_file)
    with open(dialect_file) as f:
        defaults = [(int(d["at"], 16), int(d["fill"], 16), d["length"]) for d in json.load(f).get("ram_defaults", [])]
    snes = snes_side(a.game, a.graft or a.rom, spec, cases, defaults, pkg if a.graft else None)
    names = [n for n, *_ in outputs(spec)]
    same, diffs, errors = 0, [], 0
    for c, k, s in zip(cases, kit, snes):
        if k.get("error") or s.get("error"):
            errors += 1
            diffs.append({"case": c["values"], "be": c["be"], "kit_error": k.get("error"), "snes_error": s.get("error")})
            continue
        ko = {n: k["outputs"][n] for n in names}
        if ko == s["outputs"]:
            same += 1
        else:
            diffs.append({"case": c["values"], "be": c["be"], "kit": ko, "snes": s["outputs"]})
    print(f"{a.routine} on {os.path.basename(a.rom)}{' (grafted onto ' + os.path.basename(a.graft) + ')' if a.graft else ''}: {same} of {len(cases)} cases give the same outputs on the kit's core "
          f"and the SNES; {errors} errors")
    tally = {}
    for k in kit:
        if not k.get("error"):
            tally[k["outputs"].get("message")] = tally.get(k["outputs"].get("message"), 0) + 1
    print(f"  outcomes (message): {dict(sorted(tally.items()))}")
    for d in diffs[:5]:
        print("  differs:", d)
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"rom": os.path.basename(a.rom), "graft": a.graft and os.path.basename(a.graft), "same": same, "cases": len(cases), "errors": errors, "diffs": diffs, "tally": tally}, f, indent=1)
    return 0 if same == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
