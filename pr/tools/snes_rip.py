"""Read (and write) a SNES game's data tables from a disassembly's asset list (kit tool, any game).

everything8215's disassemblies (ff4, ff5, ff6) each ship a ROM description, e.g.
`vanilla/ff4-en-rip.json`: every data asset with its SNES address range, record size, pointer
table and field layout, plus the game's character tables. This module interprets that file, so a
porter reads a table by name instead of by hand-typed offsets:

    import snes_rip as R
    rip = R.Rip.load("build/ff4-disasm/vanilla/ff4-en-rip.json")
    rom = R.Image(open("game.sfc", "rb").read(), rip)
    rom.records("shopProperties")[3]          # bytes of shop 3
    rom.read("shopProperties")[3]["item1"]    # its fields, decoded from the asset's layout
    rom.texts("itemNames")                    # names, with the game's own character table
    rom.texts("eventDialog1")                 # dialogue (DTE pairs read from the ROM's own table)

What it covers: fixed-size arrays (`range` + `itemLength`), pointer-table arrays (`pointerTable`,
mapped or relative), terminated lists, `itemRanges`, sequential blocks (arrays of arrays behind one
pointer table), properties (`begin`, `mask`, `length`, `msb`, `offset`, `multiplier`, `bool`) and
the text encodings (`charTable` entries, multi-byte codes, parameter codes like `\\song[`).
A record `format` the file names (e.g. FF IV's variable-length monsters) is a game's own: pass a
decoder in `Image(..., formats={...})`. `external` fields (another asset's values) are left to the
caller.

Writing (`put`, `encode`) exists for tests: synthetic ROMs built from the same layout.
"""
import json
import os
import re

# --- addresses ------------------------------------------------------------------------------------


def num(text):
    """'0x0F8000' / '0F8000' / 12 -> int."""
    if isinstance(text, int):
        return text
    t = str(text).strip()
    return int(t, 16) if t.lower().startswith("0x") else int(t, 0)


def lorom_file(addr):
    """LoROM SNES address -> file offset (banks $00-$7D and $80-$FF, $8000-$FFFF)."""
    return ((addr >> 16) & 0x7F) * 0x8000 + (addr & 0x7FFF)


def lorom_addr(off):
    """File offset -> LoROM SNES address (bank $00-$7F, $8000-$FFFF)."""
    return (off // 0x8000) << 16 | 0x8000 | (off & 0x7FFF)


def hirom_file(addr):
    return addr & 0x3FFFFF


def mapper_of(mode):
    return {"lorom": (lorom_file, lorom_addr), "hirom": (hirom_file, lambda o: 0xC00000 | o)}[mode.lower()]


def parse_range(text):
    a, b = text.split("-")
    return num(a), num(b)


# --- properties -----------------------------------------------------------------------------------


def _mask_info(spec):
    mask = num(spec.get("mask", "0xFF"))
    width = max(1, (mask.bit_length() + 7) // 8)
    if "length" in spec:
        width = num(spec["length"])
        if "mask" not in spec:
            mask = (1 << (8 * width)) - 1
    shift = (mask & -mask).bit_length() - 1 if mask else 0
    return mask, width, shift


def get_prop(spec, rec, fields=None):
    """A property's value from a record (bytes)."""
    mask, width, shift = _mask_info(spec)
    b = num(spec.get("begin", 0))
    raw = int.from_bytes(bytes(rec[b:b + width]).ljust(width, b"\0"), "little")
    v = (raw & mask) >> shift
    if spec.get("msb") and fields is not None:
        other = spec["msb"].split(".", 1)[1]
        v |= fields.get(other + "_raw", 0) << bin(mask >> shift).count("1")
    if spec.get("bool"):
        return bool(v)
    v += num(spec.get("offset", 0)) if not str(spec.get("offset", "0")).lower().startswith("0x") else 0
    return v * spec.get("multiplier", 1)


def set_prop(spec, rec, value):
    """Write a property into a bytearray record (inverse of get_prop, msb fields excepted)."""
    mask, width, shift = _mask_info(spec)
    b = num(spec.get("begin", 0))
    if spec.get("bool"):
        value = int(bool(value))
    else:
        value = value // spec.get("multiplier", 1)
        if not str(spec.get("offset", "0")).lower().startswith("0x"):
            value -= num(spec.get("offset", 0))
    raw = int.from_bytes(bytes(rec[b:b + width]).ljust(width, b"\0"), "little")
    raw = (raw & ~mask) | ((value << shift) & mask)
    rec[b:b + width] = raw.to_bytes(width, "little")


def props(layout, rec):
    """{field: value} for every plain property of an 'assembly' layout (externals skipped)."""
    out = {}
    fields = layout.get("assembly", {})
    for k, s in fields.items():
        if isinstance(s, dict) and s.get("type") == "property" and "external" not in s:
            raw_spec = dict(s, bool=False, multiplier=1, offset=0)
            out[k + "_raw"] = get_prop(raw_spec, rec)
    for k, s in fields.items():
        if isinstance(s, dict) and s.get("type") == "property" and "external" not in s:
            out[k] = get_prop(s, rec, out)
    return {k: v for k, v in out.items() if not k.endswith("_raw")}


# --- the description file -------------------------------------------------------------------------


class Rip:
    def __init__(self, doc):
        self.doc = doc
        self.assets = doc["assembly"]
        self.to_file, self.to_addr = mapper_of(doc.get("mode", "loROM"))
        self.length = num(doc.get("length", 0))
        self._codecs = {}

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f))

    def spec(self, name):
        return self.assets[name]

    def span(self, name):
        """(first, last+1) file offsets of an asset's data."""
        a, b = parse_range(self.assets[name]["range"])
        return self.to_file(a), self.to_file(b) + 1

    def char_table(self, encoding):
        """{byte sequence: text} for one of the file's text encodings (DTE pairs not included: those
        come from the ROM's own table when it has one, Image.codec)."""
        if encoding not in self._codecs:
            table = {}
            for name in self.doc["textEncoding"][encoding]["charTable"]:
                for code, text in self.doc["charTable"][name]["char"].items():
                    c = code[2:] if code.lower().startswith("0x") else code
                    table[bytes.fromhex(c)] = text
            self._codecs[encoding] = table
        return self._codecs[encoding]


# --- text -----------------------------------------------------------------------------------------


class Codec:
    """One text encoding: bytes <-> text with the game's escape codes (`\\n`, `\\char03`, `\\song[0C]`)."""

    def __init__(self, table, dte=None, terminator=None):
        self.table = dict(table)
        if dte:
            for code, text in dte.items():
                self.table.setdefault(bytes([code]), text)
        self.terminator = terminator
        self.longest = max((len(k) for k in self.table), default=1)
        self.rev = {}
        for k, v in sorted(self.table.items(), key=lambda kv: (len(kv[0]), kv[0])):
            if v not in ("\\0", "\\pad"):
                self.rev.setdefault(v, k)

    def decode(self, data, stop=True):
        out, i = [], 0
        while i < len(data):
            for n in range(min(self.longest, len(data) - i), 0, -1):
                t = self.table.get(bytes(data[i:i + n]))
                if t is not None:
                    break
            else:
                out.append(f"\\x{data[i]:02X}")
                i += 1
                continue
            i += n
            if t == "\\0":
                if stop:
                    break
                out.append("\\0")
                continue
            if t == "\\pad":
                continue
            if t.endswith("["):
                p = data[i] if i < len(data) else 0
                i += 1
                t = f"{t}{p:02X}]"
            out.append(t)
        return "".join(out)

    def encode(self, text, length=None, pad=0xFF, terminate=True):
        out = bytearray()
        i = 0
        keys = sorted(self.rev, key=len, reverse=True)
        while i < len(text):
            m = re.match(r"\\x([0-9A-Fa-f]{2})", text[i:])
            if m:
                out.append(int(m.group(1), 16)); i += m.end(); continue
            for k in keys:
                if text.startswith(k, i):
                    out += self.rev[k]
                    i += len(k)
                    if k.endswith("["):
                        p = re.match(r"([0-9A-Fa-f]{2})\]", text[i:])
                        out.append(int(p.group(1), 16)); i += p.end()
                    break
            else:
                raise ValueError(f"can't encode {text[i]!r} in {text!r}")
        if length is not None:
            return bytes((out + bytes([pad]) * length)[:length])
        if terminate and self.terminator is not None:
            out.append(self.terminator)
        return bytes(out)


# --- a ROM read through the description ----------------------------------------------------------


class Image:
    """A ROM (bytes, unheadered) read through a Rip. formats: {format name: decode(bytes) -> bytes}
    for variable-length records the description marks with `format`."""

    def __init__(self, data, rip, formats=None, dte=None):
        if len(data) % 0x8000 == 0x200:
            data = data[0x200:]
        self.data = data
        self.rip = rip
        self.formats = formats or {}
        self.dte_asset = dte              # name of the asset holding DTE pairs (e.g. "dteTable")
        self._codecs = {}

    # raw access
    def at(self, addr, n):
        o = self.rip.to_file(addr)
        return self.data[o:o + n]

    def word(self, off):
        return self.data[off] | self.data[off + 1] << 8

    def _pointers(self, spec, count):
        pt = spec["pointerTable"]
        a, b = parse_range(pt["range"])
        start = self.rip.to_file(a)
        size = num(pt.get("pointerSize", 2))
        n = min(count, (self.rip.to_file(b) + 1 - start) // size)
        base = num(pt.get("offset", 0))
        out = []
        for k in range(n):
            p = int.from_bytes(self.data[start + k * size:start + (k + 1) * size], "little")
            if pt.get("isMapped"):
                out.append(self.rip.to_file((base & ~0xFFFF) | p) if size == 2 else self.rip.to_file(p))
            else:
                out.append(self.rip.to_file(base) + p)
        return out

    def offsets(self, name):
        """[(start, end)] file offsets of each record of an array asset."""
        spec = self.rip.spec(name)
        count = num(spec.get("arrayLength", 0)) or num(spec.get("array", {}).get("length", 0))
        if "itemRanges" in spec:
            return [(self.rip.to_file(a), self.rip.to_file(b) + 1) for a, b in map(parse_range, spec["itemRanges"])]
        lo, hi = self.rip.span(name)
        if "pointerTable" in spec:
            starts = self._pointers(spec, count)
            order = sorted(set(starts + [hi]))
            nxt = {s: next((t for t in order if t > s), hi) for s in set(starts)}
            return [(s, nxt[s]) for s in starts]
        rec = num(spec.get("itemLength", 0))
        if rec:
            return [(lo + k * rec, lo + (k + 1) * rec) for k in range(count)]
        term = spec.get("terminator")
        if term is not None:
            t = 0 if term in ("\\0", 0) else num(term)
            out, s = [], lo
            for _ in range(count):
                e = self.data.index(bytes([t]), s, hi) + 1 if bytes([t]) in self.data[s:hi] else hi
                out.append((s, e))
                s = e
            return out
        raise ValueError(f"{name}: no record layout (range/itemLength, pointerTable or terminator)")

    def records(self, name):
        """Each record's bytes (variable-length records decoded with their `format`)."""
        spec = self.rip.spec(name)
        fmt = spec.get("assembly", {}).get("format")
        out = []
        for s, e in self.offsets(name):
            raw = self.data[s:e]
            if fmt and fmt in self.formats:
                raw = self.formats[fmt](self.data[s:])
            out.append(bytes(raw))
        return out

    def read(self, name):
        """Each record's plain fields: a dict per record (assembly) or a value (property)."""
        spec = self.rip.spec(name)
        layout = spec.get("assembly", {})
        recs = self.records(name)
        if layout.get("type") == "property":
            return [get_prop(layout, r) for r in recs]
        if layout.get("type") == "assembly":
            return [props(layout, r) for r in recs]
        if layout.get("type") == "array":       # each record a list of sub-records
            inner = layout.get("assembly", {})
            n = num(layout.get("itemLength", 1))
            fmt = layout.get("format", "")
            out = []
            for r in recs:
                if fmt.startswith("terminated("):
                    t = num(fmt[len("terminated("):-1])
                    if t in r:
                        r = r[:r.index(t) if n == 1 else _term_at(r, t, n)]
                subs = [r[k:k + n] for k in range(0, len(r) - n + 1, n)]
                if inner.get("type") == "property":
                    out.append([get_prop(inner, s) for s in subs])
                else:
                    out.append([props(inner, s) for s in subs])
            return out
        return recs

    # text
    def codec(self, encoding):
        if encoding not in self._codecs:
            table = self.rip.char_table(encoding)
            dte = None
            if self.dte_asset and any(c == "dte" for c in self.rip.doc["textEncoding"][encoding]["charTable"]):
                dte = self.dte_pairs()
                table = {k: v for k, v in table.items()
                         if not (len(k) == 1 and k[0] in dte)}   # the ROM's pairs win
            term = 0 if any(v == "\\0" for v in table.values()) else None
            self._codecs[encoding] = Codec(table, dte, term)
        return self._codecs[encoding]

    def dte_pairs(self):
        """{code: text} from the ROM's own DTE table (code 0x80 + k = bytes 2k, 2k+1)."""
        base = self.rip.char_table("nullTerminated")
        s, e = self.rip.span(self.dte_asset)
        raw = self.data[s:e]
        out = {}
        for k in range(len(raw) // 2):
            code = 0x80 + k
            a, b = raw[2 * k], raw[2 * k + 1]
            if a == 0 and b == 0:
                continue
            txt = "".join(base.get(bytes([x]), "") if x not in (0,) else "" for x in (a, b))
            txt = txt.replace("\\0", "")
            if txt and not txt.startswith("\\"):
                if bytes([code]) in base and len(base[bytes([code])]) == 1 and b == 0:
                    continue      # a plain character (digit, punctuation) sitting in the table
                out[code] = txt
        return out

    def texts(self, name, encoding=None):
        """An asset's strings. Arrays of messages (map dialogue) give a list per record."""
        spec = self.rip.spec(name)
        layout = spec.get("assembly", {})
        if layout.get("type") == "array" and layout.get("assembly", {}).get("type") == "text":
            enc = encoding or layout["assembly"].get("encoding", "nullTerminated")
            c = self.codec(enc)
            out = []
            for s, e in self.offsets(name):
                msgs = c.decode(self.data[s:e], stop=False).split("\\0")
                if msgs and msgs[-1] == "":
                    msgs.pop()
                out.append(msgs)
            return out
        enc = encoding or layout.get("encoding", "fixedLength")
        c = self.codec(enc)
        out = []
        sub = layout.get("assembly") if layout.get("type") == "assembly" else None
        for s, e in self.offsets(name):
            raw = self.data[s:e]
            if sub:      # names with a symbol byte in front (item / spell names)
                sym = next((v for v in sub.values() if isinstance(v, dict) and v.get("name") == "Symbol"), None)
                if sym is not None:
                    raw = raw[1:]
            out.append(c.decode(raw).rstrip())
        return out

    def symbols(self, name):
        """The icon byte in front of each name of an asset with a Symbol field (item/spell names)."""
        return [self.data[s] for s, _ in self.offsets(name)]


def _term_at(r, t, n):
    for k in range(0, len(r), n):
        if r[k] == t:
            return k
    return len(r)


# --- writing (synthetic ROMs for tests) -----------------------------------------------------------


def put(data, rip, name, index, values=None, raw=None):
    """Write record `index` of a fixed-size asset into a bytearray: raw bytes, or fields by name."""
    spec = rip.spec(name)
    lo, _ = rip.span(name)
    rec = num(spec["itemLength"])
    s = lo + index * rec
    if raw is not None:
        data[s:s + rec] = bytes(raw)[:rec].ljust(rec, b"\0")
    if values:
        r = bytearray(data[s:s + rec])
        layout = spec["assembly"]
        for k, v in values.items():
            set_prop(layout if layout.get("type") == "property" else layout["assembly"][k], r, v)
        data[s:s + rec] = r


def put_name(data, rip, name, index, text, symbol=None):
    """A fixed-length name (with its symbol byte when the asset has one)."""
    spec = rip.spec(name)
    lo, _ = rip.span(name)
    rec = num(spec["itemLength"])
    has_sym = spec["assembly"].get("type") == "assembly"
    c = Codec(rip.char_table("fixedLength"))
    body = c.encode(text, length=rec - (1 if has_sym else 0))
    s = lo + index * rec
    data[s:s + rec] = (bytes([symbol if symbol is not None else 0xFF]) if has_sym else b"") + body


def default_rip_path(game):
    """The asset list for a game in the project's disassembly checkout (build/<game>-disasm)."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(here, "..", "build", f"{game}-disasm", "vanilla", f"{game}-en-rip.json"))


_ASSETS = {}   # game -> an asset table (RipList.table) standing in for the disassembly (set_assets)


def default_disasm_root(game):
    if game in _ASSETS:
        return _ASSETS[game]
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(here, "..", "build", f"{game}-disasm"))


def set_assets(game, path):
    """RipLists of `game` read this asset table (RipList.table, written by a mod's own tools) instead of the
    disassembly: a build that ships without the disassembly's files. None: the disassembly again."""
    if path is None:
        _ASSETS.pop(game, None)
    else:
        _ASSETS[game] = os.path.abspath(path)


# --- the newer asset lists: tools/rip_list_<lang>.json -------------------------------------------

_PARAM = re.compile(r"^\{(\w+):b\}$")


def _norm_token(text):
    """A char_table entry -> the Codec's spelling: {0} ends a string, {pad} fills, {x:b} takes a byte.
    A list gives alternative spellings of one code; the first is the one decoding writes."""
    if isinstance(text, list):
        text = text[0]
    if text == "{0}":
        return "\\0"
    if text == "{pad}":
        return "\\pad"
    m = _PARAM.match(text)
    return f"\\{m.group(1)}[" if m else text


class RipList:
    """The asset list of the newer disassemblies (ff5 and later), which give address ranges but no
    field layouts:

        tools/rip_list_<lang>.json   {"text": [...], "data": [...], "array": [...]}, each entry an
                                     asset_range, optionally a ptr_range (+ ptr_offset) or item_size
        src/text/<stem>.json         a text asset's item_size, char_tables, is_sequential
        tools/char_table/<name>.json {"0x60": "A", "0xA6A7": "Bla", "0x00": "{0}", ...}

    Record layouts stay in the game's module. Text assets are named by their file stem
    (`item_name_en`); `texts("item_name")` tries the list's languages in order.

    `root` may instead be an asset table (a .json file RipList.table wrote): the ranges, text layouts and decoded
    character tables only, in the kit's own form, so a build can leave the disassembly out. RipList.seen names the
    assets any RipList read since it was cleared (which data assets a table needs).

        rl = RipList(default_disasm_root("ff5"), langs=("en",))
        rl.texts(rom, "item_name")      # 256 names, as the ROM spells them
        rl.span("monster_prop")         # (first, last+1) file offsets of a data asset
    """

    TABLE_FORMAT = "snes-asset-table-1"
    seen = set()          # ("data"|"text", stem) read by span/spans/codec, by any RipList

    def __init__(self, root, langs=("en",), mode="hiROM"):
        self.root = root
        self.langs = tuple(langs)
        self.to_file, self.to_addr = mapper_of(mode)
        self.text, self.data = {}, {}
        self._tables, self._codecs = {}, {}
        if os.path.isfile(root):
            self._load_table(root)
            return
        # text from the chosen languages; data assets from every list (the languages' own first)
        others = sorted(f[len("rip_list_"):-len(".json")] for f in os.listdir(os.path.join(root, "tools"))
                        if f.startswith("rip_list_") and f.endswith(".json"))
        for lang in self.langs + tuple(o for o in others if o not in self.langs):
            path = os.path.join(root, "tools", f"rip_list_{lang}.json")
            if not os.path.exists(path):
                continue
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
            for e in doc.get("data", []) + doc.get("array", []):
                p = e.get("file_path") or e.get("bin_path") or ""
                stem = os.path.basename(p).split(".")[0].replace("_%s", "")
                self.data.setdefault(stem, e)
            if lang not in self.langs:
                continue
            for e in doc.get("text", []):
                stem = os.path.splitext(os.path.basename(e["json_path"]))[0]
                spec = dict(e)
                meta = os.path.join(root, e["json_path"])
                if os.path.exists(meta):
                    with open(meta, encoding="utf-8") as f:
                        spec.update({k: v for k, v in json.load(f).items() if k != "text"})
                self.text.setdefault(stem, spec)

    def _name(self, name, table):
        if name in table:
            return name
        for lang in self.langs:
            if f"{name}_{lang}" in table:
                return f"{name}_{lang}"
        raise KeyError(name)

    def _load_table(self, path):
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        if doc.get("format") != self.TABLE_FORMAT:
            raise ValueError(f"{path}: not an asset table ({doc.get('format')!r})")
        self.text = dict(doc["text"])          # (the table's own languages)
        self.data = dict(doc["data"])
        self._tables = {name: {bytes.fromhex(k): v for k, v in pairs} for name, pairs in doc["char_tables"].items()}

    def table(self, data=None):
        """this list as an asset table (the kit's own form; set_assets): every text asset of its languages, with the
        character tables they decode with, and the data assets named (default: those RipList.seen)"""
        keep = ("asset_range", "ptr_range", "ptr_offset", "item_size", "char_tables", "is_sequential")
        data = sorted(data if data is not None else {n for k, n in self.seen if k == "data" and n in self.data})
        text = {k: {f: v[f] for f in keep if f in v} for k, v in sorted(self.text.items())}
        tables = sorted({t for v in text.values() for t in v.get("char_tables", [])})
        return {"format": self.TABLE_FORMAT, "langs": list(self.langs),
                "text": text, "data": {k: {"asset_range": self.data[k]["asset_range"]} for k in data},
                "char_tables": {t: [[k.hex(), v] for k, v in sorted(self.char_table(t).items())] for t in tables}}

    def span(self, name):
        if name in self.data or any(f"{name}_{l}" in self.data for l in self.langs):
            stem = self._name(name, self.data)
            e = self.data[stem]
            RipList.seen.add(("data", stem))
        else:
            stem = self._name(name, self.text)
            e = self.text[stem]
            RipList.seen.add(("text", stem))
        a, b = parse_range(e["asset_range"])
        return self.to_file(a), self.to_file(b) + 1

    def char_table(self, name):
        if name not in self._tables:
            with open(os.path.join(self.root, "tools", "char_table", f"{name}.json"), encoding="utf-8") as f:
                raw = json.load(f)
            self._tables[name] = {bytes.fromhex(k[2:] if k.lower().startswith("0x") else k): _norm_token(v)
                                  for k, v in raw.items()}
        return self._tables[name]

    def codec(self, name):
        stem = self._name(name, self.text)
        if stem not in self._codecs:
            table = {}
            for t in self.text[stem].get("char_tables", []):
                for k, v in self.char_table(t).items():
                    table.setdefault(k, v)
            self._codecs[stem] = Codec(table)
        return self._codecs[stem]

    def texts(self, rom, name):
        """Every string of a text asset: fixed-size records, or a pointer table (2-byte pointers plus
        ptr_offset, or 3-byte absolute ones when the entry gives no offset)."""
        if len(rom) % 0x8000 == 0x200:
            rom = rom[0x200:]
        stem = self._name(name, self.text)
        codec = self.codec(stem)
        out = [codec.decode(rom[s:e]) if s is not None else "" for s, e in self.spans(rom, stem)]
        return [t.rstrip() for t in out] if self.text[stem].get("item_size") else out

    def spans(self, rom, name):
        """[(start, end)] file offsets of each string of a text asset, as texts() reads them ((None, None): a pointer
        outside the asset, an empty string)."""
        if len(rom) % 0x8000 == 0x200:
            rom = rom[0x200:]
        stem = self._name(name, self.text)
        spec = self.text[stem]
        lo, hi = self.span(stem)
        size = spec.get("item_size")
        if size:
            return [(s, s + size) for s in range(lo, hi - size + 1, size)]
        if "ptr_range" not in spec:
            return [(lo, hi)]
        pa, pb = parse_range(spec["ptr_range"])
        pa, pb = self.to_file(pa), self.to_file(pb) + 1
        if "ptr_offset" in spec:
            base = num(spec["ptr_offset"])
            ptrs = [self.to_file(base + int.from_bytes(rom[p:p + 2], "little")) for p in range(pa, pb - 1, 2)]
        else:
            ptrs = [self.to_file(int.from_bytes(rom[p:p + 3], "little")) for p in range(pa, pb - 2, 3)]
        out = []
        for k, s in enumerate(ptrs):
            end = min([e for e in ptrs[k + 1:] if e > s] + [hi])
            out.append((s, end) if lo <= s < hi else (None, None))
        return out
