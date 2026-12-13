"""SNES assembly patches as byte writes (kit tool, any game): the data side of an asar source.

A mod or randomizer may hand its changes over as asar text, not as a ROM or an IPS/BPS patch: mostly `org` and
`db` lines (a seed's patch from a generator). This reads that text into writes {file offset: bytes} without asar,
so a porter can apply it to the mod's base ROM image (snes_patch.load takes a .asm too). Never run asar itself.

    import snes_asm
    p = snes_asm.read(text)                       # or read_file(path): incsrc follows the files
    rom = p.apply(base_rom)                       # bytes, with every data write made
    p.writes, p.code, p.problems                  # [(offset, bytes)], [(offset, size, line)], [str]

What it does: hirom / lorom, org, base, skip, pushpc / pullpc, labels (global, .sub, + and -), !defines (with
`!name = value`, `!name ?= value` and `!name #= expression`), if / elseif / else / endif, while (closed by
endwhile or, as older asar, endif), incsrc, db / dw / dl / dd (numbers, labels,
expressions, "ASCII text"), pad / padbyte, fill / fillbyte, warnpc. 65816 instructions are sized, not encoded:
each takes its bytes in `code` (so labels after it land right), and a size it can't tell (a label operand an
instruction could reach as 2 or 3 bytes) stops placing writes until the next org (a problem is noted). Macros,
tables, incbin and freespace are noted as problems and skipped.
"""
import ast
import os
import re

import snes_rip as R

BRANCHES = {"BPL", "BMI", "BVC", "BVS", "BCC", "BCS", "BNE", "BEQ", "BRA"}
LONG_ONLY = {"JSL", "JML"}
FIXED = {"BRL": 3, "PER": 3, "PEA": 3, "PEI": 2, "REP": 2, "SEP": 2, "COP": 2, "BRK": 2, "WDM": 2,
         "MVN": 3, "MVP": 3, "JSL": 4}
IMPLIED = set("""CLC CLD CLI CLV DEX DEY INX INY NOP PHA PHB PHD PHK PHP PHX PHY PLA PLB PLD PLP PLX PLY RTI RTL RTS
SEC SED SEI STP TAX TAY TCD TCS TDC TSC TSX TXA TXS TXY TYA TYX WAI XBA XCE""".split())
ACC_OK = {"ASL", "LSR", "ROL", "ROR", "INC", "DEC"}
MNEMONICS = IMPLIED | BRANCHES | set(FIXED) | ACC_OK | set("""ADC AND BIT CMP CPX CPY EOR JMP JML JSR LDA LDX LDY ORA
SBC STA STX STY STZ TRB TSB""".split())
DATA = {"db": 1, "dw": 2, "dl": 3, "dd": 4}
WHILE_LIMIT = 65536    # a while loop that never ends is a problem, not a hang


class Unknown(Exception):
    """A value or size that can't be told yet (a label not seen so far)."""


class Patch:
    def __init__(self, mapper="hirom"):
        self.mode = mapper
        self.writes = []      # (file offset, bytes)
        self.code = []        # (file offset, size, source line): instructions, sized but not encoded
        self.problems = []
        self.labels = {}

    def apply(self, rom):
        out = bytearray(rom)
        for off, data in self.writes:
            end = off + len(data)
            if end > len(out):
                out.extend(b"\0" * (end - len(out)))
            out[off:end] = data
        return bytes(out)

    def written(self):
        """{file offset: byte} of every data write, the last write to an offset winning."""
        out = {}
        for off, data in self.writes:
            for i, b in enumerate(data):
                out[off + i] = b
        return out


def _split(text, sep=","):
    """Split on sep outside quotes and brackets."""
    parts, cur, q, depth = [], "", None, 0
    for ch in text:
        if q:
            cur += ch
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            cur += ch
        elif ch in "([":
            depth += 1
            cur += ch
        elif ch in ")]":
            depth -= 1
            cur += ch
        elif ch == sep and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _strip_comment(line):
    q = None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == ";":
            return line[:i]
    return line


_OPS = (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Div, ast.LShift, ast.RShift, ast.BitAnd, ast.BitOr,
        ast.BitXor, ast.Mod)


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd, ast.Invert)):
        v = _eval(node.operand)
        return -v if isinstance(node.op, ast.USub) else ~v if isinstance(node.op, ast.Invert) else v
    if isinstance(node, ast.BinOp) and isinstance(node.op, _OPS):
        a, b = _eval(node.left), _eval(node.right)
        return {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b, ast.FloorDiv: a // b if b else 0,
                ast.Div: a // b if b else 0, ast.LShift: a << b, ast.RShift: a >> b, ast.BitAnd: a & b,
                ast.BitOr: a | b, ast.BitXor: a ^ b, ast.Mod: a % b if b else 0}[type(node.op)]
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        a, b = _eval(node.left), _eval(node.comparators[0])
        op = type(node.ops[0])
        return int({ast.Eq: a == b, ast.NotEq: a != b, ast.Lt: a < b, ast.LtE: a <= b, ast.Gt: a > b,
                    ast.GtE: a >= b}[op])
    if isinstance(node, ast.BoolOp):
        vals = [_eval(v) for v in node.values]
        return int(all(vals) if isinstance(node.op, ast.And) else any(vals))
    raise ValueError("not an expression")


class _Reader:
    def __init__(self, defines=None, root=None):
        self.p = Patch()
        self.file_of, self.addr_of = R.mapper_of("hirom")
        self.defines = {k.lstrip("!"): str(v) for k, v in (defines or {}).items()}
        self.root = root
        self.pc = None          # SNES address, None = unknown (after an instruction of unknown size)
        self.base = None        # `base`: labels and pc as another address, writes still at the org
        self.stack = []
        self.padbyte = self.fillbyte = 0
        self.last_global = ""
        self.plus, self.minus = [], []    # anonymous labels: addresses in order
        self.pass_no = 1
        self.labels = {}

    # --- values ---------------------------------------------------------------------------------
    def subst(self, text):
        for _ in range(8):
            new = re.sub(r"!([A-Za-z0-9_]+)", lambda m: self.defines.get(m.group(1), m.group(0)), text)
            if new == text:
                break
            text = new
        return text

    def label_name(self, name):
        return self.last_global + name if name.startswith(".") else name

    def value(self, text):
        t = self.subst(text.strip())
        t = re.sub(r"\.([bwl])\b", "", t) if re.fullmatch(r"[^\s]+\.[bwl]", t) else t
        if re.search(r"![A-Za-z0-9_]", t):
            raise ValueError(f"undefined define in {text!r}")

        def name(m):
            n = m.group(0)
            full = self.label_name(n)
            if full in self.labels:
                return str(self.labels[full])
            if self.pass_no == 1:
                raise Unknown(n)
            raise ValueError(f"unknown label {n}")
        t = re.sub(r"\$([0-9A-Fa-f]+)", lambda m: str(int(m.group(1), 16)), t)
        t = re.sub(r"%([01]+)", lambda m: str(int(m.group(1), 2)), t)
        t = re.sub(r"(?<![0-9A-Za-z_])\.?[A-Za-z_][A-Za-z0-9_.]*", name, t)
        t = t.replace("<>", "!=")
        return _eval(ast.parse(t.replace("&&", " and ").replace("||", " or "), mode="eval"))

    # --- output ---------------------------------------------------------------------------------
    def here(self):
        return None if self.pc is None else (self.pc if self.base is None else self.base)

    def advance(self, n):
        if self.pc is not None:
            self.pc += n
        if self.base is not None:
            self.base += n

    def emit(self, data, line):
        if self.pc is None:
            if self.pass_no == 2:
                self.p.problems.append(f"{line}: data where the address is unknown (after an instruction of "
                                       f"unknown size): skipped")
            return
        if self.pass_no == 2 and data:
            self.p.writes.append((self.file_of(self.pc), bytes(data)))
        self.advance(len(data))

    # --- lines ----------------------------------------------------------------------------------
    def run_file(self, path):
        with open(path, encoding="utf-8", errors="replace") as f:
            self.run(f.read(), path)

    def run(self, text, path="<patch>"):
        self.run_lines(list(enumerate(text.splitlines(), 1)), path)

    def run_lines(self, lines, path):
        cond = []   # (taking now, any branch taken)
        i = 0
        while i < len(lines):
            n, raw = lines[i]
            i += 1
            where = f"{os.path.basename(path)}:{n}"
            line = _strip_comment(raw).strip()
            if not line:
                continue
            word = line.split(None, 1)[0].lower()
            rest = line[len(word):].strip()
            if word == "while":
                # the body runs to its endwhile (asar 1.9) or endif (older asar), nested blocks counted
                depth, j = 1, i
                while j < len(lines) and depth:
                    w = (_strip_comment(lines[j][1]).split(None, 1) or [""])[0].lower()
                    depth += 1 if w in ("if", "while") else -1 if w in ("endif", "endwhile") else 0
                    j += 1
                body, i = lines[i:j - 1], j
                if all(c[0] for c in cond):
                    for _ in range(WHILE_LIMIT):
                        if not self.try_value(rest, where):
                            break
                        self.run_lines(body, path)
                    else:
                        if self.pass_no == 2:
                            self.p.problems.append(f"{where}: while ran {WHILE_LIMIT} times: stopped")
                continue
            if word == "endwhile":
                continue
            if word == "if":
                active = all(c[0] for c in cond)
                take = active and bool(self.try_value(rest, where))
                cond.append([take, take])
                continue
            if word == "elseif":
                active = all(c[0] for c in cond[:-1])
                take = active and not cond[-1][1] and bool(self.try_value(rest, where))
                cond[-1] = [take, cond[-1][1] or take]
                continue
            if word == "else":
                active = all(c[0] for c in cond[:-1])
                cond[-1] = [active and not cond[-1][1], True]
                continue
            if word == "endif":
                cond.pop()
                continue
            if not all(c[0] for c in cond):
                continue
            try:
                self.line(line, where, path)
            except Unknown:
                self.pc = None if word not in DATA else self.pc
            except (ValueError, SyntaxError, KeyError, ZeroDivisionError) as e:
                if self.pass_no == 2:
                    self.p.problems.append(f"{where}: {e}: {line}")

    def try_value(self, text, where):
        # a condition may test equality with a single = (asar reads both)
        text = re.sub(r"(?<![=!<>])=(?!=)", "==", text)
        try:
            return self.value(text)
        except (Unknown, ValueError, SyntaxError):
            if self.pass_no == 2:
                self.p.problems.append(f"{where}: can't read the condition {text!r}: taken as false")
            return 0

    def line(self, line, where, path):
        # labels at the start of the line
        m = re.match(r"^([A-Za-z_.][A-Za-z0-9_.]*):\s*(.*)$", line) or re.match(r"^(\.[A-Za-z_][A-Za-z0-9_.]*)()$", line)
        if m and not m.group(1).lower() in ("db", "dw", "dl", "dd"):
            self.define_label(m.group(1))
            line = m.group(2).strip()
            if not line:
                return
        m = re.match(r"^([+-]+)\s*(.*)$", line)
        if m and (not m.group(2) or m.group(2)[0].isalpha()):
            if self.here() is not None:
                (self.plus if m.group(1)[0] == "+" else self.minus).append(self.here())
            line = m.group(2).strip()
            if not line:
                return
        m = re.match(r"^!([A-Za-z0-9_]+)\s*([?#]?=)\s*(.*)$", line)
        if m:
            if m.group(2) == "#=":                # evaluated now (a while loop's counter)
                self.defines[m.group(1)] = str(self.value(m.group(3)))
            elif m.group(2) == "=" or m.group(1) not in self.defines:
                self.defines[m.group(1)] = m.group(3).strip()
            return
        line = self.subst(line)
        word = line.split(None, 1)[0]
        lw, rest = word.lower(), line[len(word):].strip()
        if lw in ("hirom", "lorom", "exhirom"):
            self.p.mode = lw
            self.file_of, self.addr_of = R.mapper_of("hirom" if lw == "exhirom" else lw)
        elif lw == "org":
            self.pc, self.base = self.value(rest), None
        elif lw == "base":
            self.base = None if rest.lower() == "off" else self.value(rest)
        elif lw == "skip":
            self.advance(self.value(rest))
        elif lw == "pushpc":
            self.stack.append((self.pc, self.base))
        elif lw == "pullpc":
            self.pc, self.base = self.stack.pop()
        elif lw in DATA:
            self.data(DATA[lw], rest)
        elif lw == "padbyte":
            self.padbyte = self.value(rest) & 0xFF
        elif lw == "fillbyte":
            self.fillbyte = self.value(rest) & 0xFF
        elif lw == "pad":
            to = self.value(rest)
            if self.here() is not None and to > self.here():
                self.emit([self.padbyte] * (to - self.here()), where)
        elif lw == "fill":
            self.emit([self.fillbyte] * self.value(rest), where)
        elif lw == "warnpc":
            if self.pass_no == 2 and self.here() is not None and self.here() > self.value(rest):
                self.p.problems.append(f"{where}: warnpc {rest}: at ${self.here():06X}")
        elif lw == "incsrc":
            name = rest.strip().strip('"')
            inc = os.path.normpath(os.path.join(os.path.dirname(path), name))
            if not os.path.exists(inc):
                raise ValueError(f"incsrc {name}: no such file")
            self.run_file(inc)
        elif lw in ("print", "warn", "assert", "optimize", "math", "check", "arch", "namespace", "error"):
            pass
        elif word.upper().split(".")[0] in MNEMONICS:
            self.instruction(word, rest, line, where)
        else:
            raise ValueError(f"not read ({word})")

    def define_label(self, name):
        if not name.startswith("."):
            self.last_global = name
        full = self.label_name(name)
        if self.here() is not None:
            self.labels[full] = self.here()

    def data(self, size, rest):
        out = []
        for part in _split(rest):
            if part[:1] in "\"'":
                out += list(part[1:-1].encode("ascii", "replace"))
                continue
            try:
                v = self.value(part)
            except Unknown:      # first pass: a label further on; its size is all that counts now
                v = 0
            out += [(v >> (8 * i)) & 0xFF for i in range(size)]
        self.emit(out, rest)

    # --- instructions: sized only ---------------------------------------------------------------
    def instruction(self, word, operand, line, where):
        size = self.size(word, operand)
        if size is None:
            if self.pass_no == 2:
                self.p.problems.append(f"{where}: can't size {line!r}: writes skipped until the next org")
            self.pc = None
            return
        if self.pc is not None and self.pass_no == 2:
            self.p.code.append((self.file_of(self.pc), size, f"{where}: {line}"))
        self.advance(size)

    def size(self, word, operand):
        mn, _, suffix = word.upper().partition(".")
        op = operand.strip()
        if suffix:
            return 1 + {"B": 1, "W": 2, "L": 3}[suffix]
        if mn in BRANCHES:
            return 2
        if mn in FIXED:
            return FIXED[mn]
        if not op or op.upper() == "A":
            return 1
        if mn == "JML":
            return 3 if op.startswith("[") else 4
        if mn in ("JMP", "JSR"):
            if op.startswith("[") or op.startswith("("):
                return 3
            v = self.literal_width(op.split(",")[0])
            return 4 if v == 3 else 3
        if op.startswith("#"):
            w = self.literal_width(op[1:])
            if w is None:
                try:
                    w = 1 if self.value(op[1:]) < 0x100 else 2
                except Unknown:
                    w = 2
            return 1 + min(w, 2)
        if op.startswith("(") or op.startswith("["):
            return 2
        w = self.literal_width(op.split(",")[0])
        if w is None:
            return None
        return 1 + w

    def literal_width(self, text):
        """Bytes a literal operand takes from how it's written ($12 = 1, $1234 = 2, $123456 = 3); None for labels
        and expressions."""
        t = text.strip()
        m = re.fullmatch(r"\$([0-9A-Fa-f]+)", t)
        if m:
            return min(3, (len(m.group(1)) + 1) // 2)
        if re.fullmatch(r"[0-9]+", t):
            v = int(t)
            return 1 if v < 0x100 else 2 if v < 0x10000 else 3
        if re.fullmatch(r"[+-]+", t):
            return 2
        hexes = re.findall(r"\$([0-9A-Fa-f]+)", t)    # an expression of literals ($C0FAB0+1): its widest one
        if hexes and not re.search(r"(?<![$0-9A-Fa-f])[A-Za-z_.]", t.replace("$", " $")):
            return min(3, max((len(h) + 1) // 2 for h in hexes))
        return None


def _two_passes(go, defines, root):
    first = _Reader(defines, root)
    go(first)
    r = _Reader(defines, root)
    r.labels, r.pass_no = dict(first.labels), 2
    go(r)
    r.p.labels = dict(r.labels)
    return r.p


def read(text, defines=None):
    """A Patch from asar text (incsrc paths relative to the working directory)."""
    return _two_passes(lambda r: r.run(text), defines, None)


def read_file(path, defines=None):
    """A Patch from an asar source file, following its incsrc lines."""
    return _two_passes(lambda r: r.run_file(path), defines, os.path.dirname(path))
