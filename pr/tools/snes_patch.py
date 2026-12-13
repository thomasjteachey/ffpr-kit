"""A SNES mod as a ROM image: a patched ROM as it is, or an IPS/BPS patch applied to the vanilla
ROM the player has, or an asar text patch's data writes (kit tool, any game). Copier headers (512 bytes)
are dropped.

    import snes_patch
    rom = snes_patch.load("mod.bps", vanilla_bytes)     # or "mod.ips", or "mod.sfc"
    rom = snes_patch.load("seed.asm", vanilla_bytes, base="base.ips", defines={"flag": 1})

A patch made for a mod's base rather than for vanilla (a randomizer's seed on its base patch) takes
`base`: the base image's file (a ROM, or a patch loaded on vanilla the same way) or its bytes. An .asm
patch is read by snes_asm (its data only: org/db and friends; instructions are sized, not encoded), with
`defines` for its !flags; asar itself never runs.
"""
import os
import zlib


def unheader(data):
    return data[0x200:] if len(data) % 0x8000 == 0x200 else data


def ips_records(d):
    """IPS -> [(offset, bytes)] (RLE records expanded) and the truncation length, if any."""
    if d[:5] != b"PATCH":
        raise ValueError("not an IPS patch")
    i, recs = 5, []
    while i < len(d) and d[i:i + 3] != b"EOF":
        o = int.from_bytes(d[i:i + 3], "big")
        n = int.from_bytes(d[i + 3:i + 5], "big")
        i += 5
        if n == 0:
            n = int.from_bytes(d[i:i + 2], "big")
            recs.append((o, d[i + 2:i + 3] * n))
            i += 3
        else:
            recs.append((o, d[i:i + n]))
            i += n
    i += 3
    trunc = int.from_bytes(d[i:i + 3], "big") if len(d) >= i + 3 else None
    return recs, trunc


def apply_ips(source, patch):
    recs, trunc = ips_records(patch)
    out = bytearray(source)
    for o, b in recs:
        if o + len(b) > len(out):
            out.extend(b"\0" * (o + len(b) - len(out)))
        out[o:o + len(b)] = b
    if trunc is not None:
        del out[trunc:]
    return bytes(out)


def _varint(d, i):
    v, shift = 0, 1
    while True:
        x = d[i]
        i += 1
        v += (x & 0x7F) * shift
        if x & 0x80:
            return v, i
        shift <<= 7
        v += shift


def apply_bps(source, patch, check=True):
    """BPS (beat): source/target/patch CRC32s checked when check is set."""
    if patch[:4] != b"BPS1":
        raise ValueError("not a BPS patch")
    if check and zlib.crc32(patch[:-4]) != int.from_bytes(patch[-4:], "little"):
        raise ValueError("BPS patch is damaged (patch CRC)")
    if check and zlib.crc32(source) != int.from_bytes(patch[-12:-8], "little"):
        raise ValueError("BPS patch was made for another ROM (source CRC)")
    i = 4
    src_size, i = _varint(patch, i)
    tgt_size, i = _varint(patch, i)
    meta, i = _varint(patch, i)
    i += meta
    out = bytearray()
    src_rel = tgt_rel = 0
    end = len(patch) - 12
    while i < end:
        v, i = _varint(patch, i)
        cmd, n = v & 3, (v >> 2) + 1
        if cmd == 0:                       # source read
            out += source[len(out):len(out) + n]
        elif cmd == 1:                     # target read
            out += patch[i:i + n]
            i += n
        else:
            off, i = _varint(patch, i)
            off = (-1 if off & 1 else 1) * (off >> 1)
            if cmd == 2:                   # source copy
                src_rel += off
                out += source[src_rel:src_rel + n]
                src_rel += n
            else:                          # target copy (may overlap what it writes)
                tgt_rel += off
                for _ in range(n):
                    out.append(out[tgt_rel])
                    tgt_rel += 1
    if len(out) != tgt_size:
        raise ValueError(f"BPS made {len(out)} bytes, expected {tgt_size}")
    if check and zlib.crc32(out) != int.from_bytes(patch[-8:-4], "little"):
        raise ValueError("BPS result does not match (target CRC)")
    return bytes(out)


def load(path, vanilla=None, base=None, defines=None):
    """The mod's ROM from a ROM file, or an .ips/.bps/.asm patch on vanilla (bytes, header or not) or on
    base (a path or bytes)."""
    if base is not None:
        vanilla = load(base, vanilla, defines=defines) if isinstance(base, str) else unheader(base)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".asm":
        if vanilla is None:
            raise ValueError(f"{path} is a patch: the ROM it applies to is needed")
        import snes_asm
        p = snes_asm.read_file(path, defines)
        return p.apply(unheader(vanilla))
    with open(path, "rb") as f:
        d = f.read()
    if ext in (".ips", ".bps") or d[:5] == b"PATCH" or d[:4] == b"BPS1":
        if vanilla is None:
            raise ValueError(f"{path} is a patch: the vanilla ROM is needed to apply it")
        if d[:4] == b"BPS1":
            try:
                return unheader(apply_bps(vanilla, d))
            except ValueError:
                if len(vanilla) % 0x8000 != 0x200:
                    raise
                return unheader(apply_bps(unheader(vanilla), d))
        # IPS offsets count a copier header when the patch was made against a headered ROM; the
        # record past the end of an unheadered ROM tells, or (a patch that also grows the ROM) a last
        # record ending 0x200 past a bank boundary beyond the base
        recs, _ = ips_records(d)
        base = unheader(vanilla)
        end = max((o + len(b) for o, b in recs), default=0)
        if end == len(base) + 0x200 or (end > len(base) and end % 0x8000 == 0x200):
            return unheader(apply_ips(b"\0" * 0x200 + base, d))
        return apply_ips(base, d)
    return unheader(d)


def defines(pairs):
    """["name=value", ...] (command-line --define) -> {name: value}; a bare name is 1."""
    out = {}
    for s in pairs or ():
        k, _, v = s.partition("=")
        out[k.strip().lstrip("!")] = v.strip() if _ else "1"
    return out
