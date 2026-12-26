"""ROM-free inputs for a porter (kit tool, any game): which bytes of its ROM images a run reads, and those bytes alone
packed as a data file, so the same run works where no ROM is (an in-game seed generator on a player's machine).

    import snes_basedata as BD
    imgs = {"vanilla": BD.Traced(van, "vanilla"), "mod": BD.Traced(mod, "mod")}
    run(imgs["vanilla"], imgs["mod"])                  # anything that reads bytes: a port, a table reader
    reads = BD.reads()                                 # {label: {who: set of offsets}}
    regs = BD.regions(set().union(*reads["mod"].values()))    # [(start, end)], small gaps joined
    BD.write(path, {"vanilla": (len(van), van_regions, van), "mod": (len(mod), mod_regions, mod)})
    images = BD.load(path)                             # {label: bytes}: the image's size, the regions, zeros elsewhere

Reads are noted by indexing, slicing and the searching methods (find, index, count, startswith, `in`); a whole-image
operation (==, bytes(x)) is noted as the whole image; C code given the buffer (re, struct, zlib) isn't noted. A data file holds only the
regions given: a game's own spec decides them (and cuts code, graphics or text it must not ship), and a parity check
(the run on the loaded images gives the same output as on the ROMs: manifest(folder) of each,
the first under NoRom) is what proves them.

Facts: what a code scanner finds (where the code reads a table, which known patch is in, a mod's own commands) needs
the game's code, which a data file doesn't carry. A scanner decorated @fact is recorded (record(): its result by
function and arguments, an image argument by its label) and replayed from the file (replay(facts)) instead of run;
a call that wasn't recorded raises KeyError (the data file is out of date). Reads inside a recorded fact aren't
noted. Undecorated use (mode None) is unchanged.
"""
import ast
import builtins
import collections
import functools
import hashlib
import json
import os
import struct
import sys
import zlib

MAGIC = b"SNESBD1\0"
_LOG = collections.defaultdict(lambda: collections.defaultdict(set))
_SKIP = (os.path.basename(__file__),)
_MODE = None          # None | "record" | "replay"
_FACTS = {}
_IN_FACT = [0]


class Labeled(bytes):
    """bytes with a label ("vanilla", "mod"): facts key an image argument by it"""

    def __new__(cls, data, label):
        self = bytes.__new__(cls, data)
        self.label = label
        return self


def _arg_key(a):
    if isinstance(a, Labeled):
        return f"<{a.label}>"
    if isinstance(a, (bytes, bytearray)):
        return f"<bytes {hashlib.sha1(a).hexdigest()[:16]}>"
    return repr(a)


def fact(fn):
    """a code scanner whose result is recorded / replayed (module docstring)"""
    name = f"{fn.__module__}.{fn.__qualname__}"

    @functools.wraps(fn)
    def run(*args, **kw):
        if _MODE is None:
            return fn(*args, **kw)
        key = name + "(" + ", ".join([_arg_key(a) for a in args] +
                                     [f"{k}={_arg_key(v)}" for k, v in sorted(kw.items())]) + ")"
        if _MODE == "replay":
            if key not in _FACTS:
                raise KeyError(f"no recorded fact {key}: the base data file is out of date")
            return ast.literal_eval(_FACTS[key])
        _IN_FACT[0] += 1
        try:
            r = fn(*args, **kw)
        finally:
            _IN_FACT[0] -= 1
        _FACTS[key] = repr(r)
        return r
    return run


def record():
    """facts from now on are recorded (facts() returns them)"""
    global _MODE
    _MODE = "record"
    _FACTS.clear()


def replay(facts):
    global _MODE
    _MODE = "replay"
    _FACTS.clear()
    _FACTS.update(facts)


def off():
    global _MODE
    _MODE = None


def facts():
    return dict(_FACTS)


def _who():
    f = sys._getframe(2)
    while f is not None:
        fn = os.path.basename(f.f_code.co_filename)
        if fn not in _SKIP:
            return f"{fn}:{f.f_code.co_name}"
        f = f.f_back
    return "?"


class Traced(Labeled):
    """bytes that note which offsets are read, by which module:function (reads())."""

    def _mark(self, start, stop):
        if not _IN_FACT[0]:
            _LOG[self.label][_who()].update(range(max(0, start), min(len(self), stop)))

    def _span(self, args):
        start = args[1] if len(args) > 1 and args[1] is not None else 0
        stop = args[2] if len(args) > 2 and args[2] is not None else len(self)
        start, stop, _ = slice(start, stop).indices(len(self))
        return start, stop

    def __getitem__(self, i):
        if _IN_FACT[0]:
            return bytes.__getitem__(self, i)
        if isinstance(i, slice):
            start, stop, step = i.indices(len(self))
            if step == 1:
                self._mark(start, stop)
            else:
                _LOG[self.label][_who()].update(range(start, stop, step))
        else:
            j = i if i >= 0 else len(self) + i
            _LOG[self.label][_who()].add(j)
        return bytes.__getitem__(self, i)

    def find(self, *a):
        self._mark(*self._span(a))
        return bytes.find(self, *a)

    def rfind(self, *a):
        self._mark(*self._span(a))
        return bytes.rfind(self, *a)

    def index(self, *a):
        self._mark(*self._span(a))
        return bytes.index(self, *a)

    def count(self, *a):
        self._mark(*self._span(a))
        return bytes.count(self, *a)

    def startswith(self, prefix, *a):
        s, e = self._span((None,) + a)
        self._mark(s, min(e, s + (max(map(len, prefix)) if isinstance(prefix, tuple) else len(prefix))))
        return bytes.startswith(self, prefix, *a)

    def __contains__(self, x):
        self._mark(0, len(self))
        return bytes.__contains__(self, x)

    def __eq__(self, other):
        self._mark(0, len(self))
        return bytes.__eq__(self, other)

    def __ne__(self, other):
        return not self.__eq__(other)

    __hash__ = bytes.__hash__

    def __bytes__(self):
        self._mark(0, len(self))
        return bytes.__getitem__(self, slice(None))


def reset():
    _LOG.clear()


def reads():
    """{label: {who: set of offsets}} since the last reset()"""
    return {k: dict(v) for k, v in _LOG.items()}


def regions(offsets, join=16):
    """sorted offsets -> [(start, end)], gaps of `join` bytes or less joined"""
    out = []
    for x in sorted(offsets):
        if out and x <= out[-1][1] + join:
            out[-1][1] = max(out[-1][1], x + 1)
        else:
            out.append([x, x + 1])
    return [tuple(r) for r in out]


def cut(regs, holes):
    """regions less the holes ([(start, end)])"""
    out = []
    for s, e in regs:
        parts = [(s, e)]
        for hs, he in holes:
            nxt = []
            for a, b in parts:
                if he <= a or hs >= b:
                    nxt.append((a, b))
                    continue
                if a < hs:
                    nxt.append((a, hs))
                if he < b:
                    nxt.append((he, b))
            parts = nxt
        out += parts
    return out


def write(path, images, facts=None):
    """images: {label: (size, [(start, end)], data)}, facts ({key: repr}) -> one compressed file"""
    body = bytearray(struct.pack("<I", len(images)))
    for label, (size, regs, data) in images.items():
        name = label.encode("utf-8")
        body += struct.pack("<B", len(name)) + name + struct.pack("<II", size, len(regs))
        for s, e in regs:
            body += struct.pack("<II", s, e - s) + bytes(memoryview(data)[s:e])
    body += json.dumps(facts or {}, sort_keys=True).encode("utf-8")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(MAGIC + zlib.compress(bytes(body), 9))
    return os.path.getsize(path)


def load(path, sparse=False):
    """({label: Labeled bytes} (each its size, zeros outside the regions), facts); sparse=True: images as
    {label: (size, [(start, bytes)])}"""
    with open(path, "rb") as f:
        raw = f.read()
    if not raw.startswith(MAGIC):
        raise ValueError(f"not a base data file: {path}")
    body = zlib.decompress(raw[len(MAGIC):])
    (n,), at, out = struct.unpack_from("<I", body, 0), 4, {}
    for _ in range(n):
        ln = body[at]
        label = body[at + 1:at + 1 + ln].decode("utf-8")
        at += 1 + ln
        size, count = struct.unpack_from("<II", body, at)
        at += 8
        regs = []
        for _ in range(count):
            s, k = struct.unpack_from("<II", body, at)
            at += 8
            regs.append((s, body[at:at + k]))
            at += k
        if sparse:
            out[label] = (size, regs)
        else:
            buf = bytearray(size)
            for s, d in regs:
                buf[s:s + len(d)] = d
            out[label] = Labeled(bytes(buf), label)
    return out, json.loads(body[at:].decode("utf-8") or "{}")


# --- text the data file mustn't carry: vanilla's records zeroed, and the mod's equal to them ---------------------------

def _digest(k, b, norm):
    x = norm(k, bytes(b)) if norm else bytes(b)
    return hashlib.sha1(x.encode("utf-8") if isinstance(x, str) else x).hexdigest()[:16]


def zero_shared(van, mod, records, norm=None, same=None):
    """records: {key: ((van start, end), (mod start, end))} (a text asset's strings, both images) -> (van bytearray,
    mod bytearray, {key: digest}). Every vanilla record is zeroed (the data file carries none of vanilla's text), and
    a mod record equal to it too, so both read as empty and a port still sees it unchanged. The digest of the
    vanilla record tells a mod record that reads as it did (rezero). norm(key, bytes): what a port compares (the
    shown text), when that isn't the bytes. same(key, van bytes, mod bytes): is the mod's record vanilla's in all but
    a name? Then it is zeroed as an equal one is. What vanilla left behind a mod record's end (a shorter line written
    over a longer one) is zeroed too, unless another record of the mod's was put there."""
    v, m, kept = bytearray(van), bytearray(mod), {}
    own, tails = [], []
    for k, ((a, e), (c, d)) in records.items():
        if a is None or e <= a:
            continue
        kept[k] = _digest(k, van[a:e], norm)
        if c is not None and e - a == d - c and bytes(van[a:e]) == bytes(mod[c:d]):
            m[c:d] = bytes(d - c)
        elif c is not None:
            end = c + (bytes(mod[c:d]) + b"\0").index(0) if van[e - 1] == 0 else d
            if same and same(k, bytes(van[a:e]), bytes(mod[c:d])):
                tails.append((c, d))
            else:
                own.append((c, end))
                tails.append((end, d))
        v[a:e] = bytes(e - a)
    for c, d in cut([t for t in tails if t[0] < t[1]], own):
        m[c:d] = bytes(d - c)
    return v, m, kept


def rezero(mod, records, kept, norm=None):
    """mod (bytes) with every record that reads as vanilla's did (the same norm) zeroed, as zero_shared does"""
    m = None
    for k, digest in kept.items():
        r = records.get(k)
        if not r or r[1][0] is None:
            continue
        c, d = r[1]
        if any(mod[c:d]) and _digest(k, mod[c:d], norm) == digest:
            m = m if m is not None else bytearray(mod)
            m[c:d] = bytes(d - c)
    return mod if m is None else type(mod)(bytes(m), mod.label) if isinstance(mod, Labeled) else bytes(m)


def blanked(records, kept, written, norm=None):
    """The keys of the records a seed's patch deleted: it wrote the terminator (0) as the record's first byte while
    vanilla's record wasn't empty. On the base image such a record reads as empty, as a vanilla one that
    zero_shared zeroed does, so a port would take it for unchanged and show vanilla's text; these keys tell it the
    line is blank. written: {offset: byte} (the patch's own writes, snes_asm's Patch.written())."""
    out = []
    for k, digest in kept.items():
        r = records.get(k)
        if not r or r[1][0] is None:
            continue
        (a, e), _ = r
        if digest in (_digest(k, b"", norm), _digest(k, bytes(max(0, (e or 0) - (a or 0))), norm)):
            continue   # vanilla's was empty too
        if written.get(r[1][0]) == 0:
            out.append(k)
    return out


# --- the parity check: the run with no ROM gives the files the run on the ROMs does ------------------------------------

def manifest(folder):
    """{file (/): its sha256} of an output folder"""
    out = {}
    for r, _, fs in os.walk(folder):
        for f in fs:
            p = os.path.join(r, f)
            with open(p, "rb") as h:
                out[os.path.relpath(p, folder).replace(os.sep, "/")] = hashlib.sha256(h.read()).hexdigest()
    return out


class NoRom:
    """open() refuses SNES ROM files and the disassembly's files (the ROM-free run must read neither: the shipped
    generator has neither)"""

    def __enter__(self):
        self.real = builtins.open

        def guarded(f, *a, **k):
            if isinstance(f, (str, os.PathLike)) and str(f).lower().endswith((".sfc", ".smc")):
                raise PermissionError(f"ROM-free port opened a ROM: {f}")
            if isinstance(f, (str, os.PathLike)) and "-disasm" in str(f).replace("\\", "/").lower():
                raise PermissionError(f"ROM-free port opened a disassembly file: {f}")
            return self.real(f, *a, **k)
        builtins.open = guarded
        return self

    def __exit__(self, *exc):
        builtins.open = self.real
