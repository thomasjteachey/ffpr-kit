"""SNES FF6 (US layout) dialogue decoder: dialogue i -> text.

Pointers at CC/E602 (3084 x 2 bytes; dialogues from the index stored at CC/E600 on are in bank
CE, the rest in CD), text in the dialogue encoding (a mod's asm/dialog.tbl: $20.. letters and
digits), $80-$FF = two-character pairs from the table at C0/DFA0, $00 end, $01 new line, $13 new
page ("\\n\\n"), $02-$0F character names, $10 pause, $11/$14/$16 + one argument (waits, tab), $12
(no argument), $19-$1C gil/item/spell placeholders ("*"). Used by dialog_align.py.

  .venv/Scripts/python tools/snes_dialog.py      (prints samples)
"""
import ff6snes as S
import prdata as P

CH = {}
for _c in range(26):
    CH[0x20 + _c] = chr(65 + _c)
    CH[0x3A + _c] = chr(97 + _c)
for _c in range(10):
    CH[0x54 + _c] = str(_c)
CH.update({0x5E: "!", 0x5F: "?", 0x60: "/", 0x61: ":", 0x62: '"', 0x63: "'", 0x64: "-", 0x65: ".", 0x66: ",",
           0x67: "...", 0x68: ";", 0x69: "#", 0x6A: "+", 0x6B: "(", 0x6C: ")", 0x6D: "%", 0x6E: "~", 0x7F: " "})
NAMES = ["Terra", "Locke", "Cyan", "Shadow", "Edgar", "Sabin", "Celes", "Strago", "Relm", "Setzer", "Mog", "Gau",
         "Gogo", "Umaro"]
COUNT = 3084


def dte(rom):
    d, base = rom.data, 0x00DFA0
    return {0x80 + i: CH.get(d[base + 2 * i], "") + CH.get(d[base + 2 * i + 1], "") for i in range(128)}


def dialogs(rom):
    d = rom.data
    split = d[0x0CE600] | d[0x0CE601] << 8
    pairs, out = dte(rom), []
    for i in range(COUNT):
        p = d[0x0CE602 + 2 * i] | d[0x0CE602 + 2 * i + 1] << 8
        k = (0x0D0000 if i < split else 0x0E0000) + p
        s, n = [], 0
        while n < 2000:
            c = d[k]
            k += 1
            n += 1
            if c == 0x00:
                break
            if c == 0x01:
                s.append("\n")
            elif 0x02 <= c <= 0x0F:
                s.append(NAMES[c - 2] if c - 2 < len(NAMES) else "")
            elif c == 0x10:
                s.append(" ")
            elif c == 0x13:
                s.append("\n\n")
            elif c in (0x11, 0x14, 0x16):
                k += 1
            elif c in (0x19, 0x1A, 0x1B, 0x1C):
                s.append("*")
            elif c in pairs:
                s.append(pairs[c])
            elif c in CH:
                s.append(CH[c])
        out.append("".join(s))
    return out


# --- any mod's dialogue: found by running the game's own reader -------------------------------------
# Event commands 4B/48 call C0/7FBF with the dialogue number in $D0; it leaves the text's address in
# $C9-$CB. Vanilla reads 2-byte pointers at CC/E602 (bank CD, or CE from the index at CC/E600 on);
# a mod that grows the script rewrites it (one mod: 3-byte pointers at CC/E600,
# bank + $40; another: 3-byte pointers at 5C/9CE0). Running the routine itself covers every layout
# without knowing it, and an instruction it can't run stops the reader loudly.
READER = 0x007FBF
VANILLA_READER = bytes.fromhex("a9cd85cbc220a5d00aaabf02e6cc85c9a5d0cf00e6cc9005")


class UnknownReader(Exception):
    pass


def file_offset(bank, addr, size):
    if size > 0x400000 and 0x40 <= bank < 0x7E:
        return 0x400000 + ((bank - 0x40) << 16) + addr
    if 0x7E <= bank <= 0x7F or (bank < 0xC0 and addr < 0x8000 and not 0x40 <= bank < 0x7E):
        return None                                   # RAM, or a bank-00-3F low half: not ROM
    return ((bank & 0x3F) << 16) + addr


class _Cpu:
    """Just enough of a 65816 for a short routine: A/X/Y, the M/X width flags, carry/zero, a stack,
    RAM as a dict, long reads from the ROM. Direct page and data bank are 0."""

    def __init__(self, data):
        self.d, self.ram, self.stack = data, {}, []
        self.a = self.x = self.y = 0
        self.m8, self.x8, self.c, self.z = True, False, False, False

    def rom(self, bank, addr, n):
        off = file_offset(bank, addr, len(self.d))
        if off is None:
            return self.mem(addr, n)
        if not 0 <= off <= len(self.d) - n:
            raise UnknownReader(f"reads outside the ROM ({bank:02X}/{addr:04X})")
        return int.from_bytes(self.d[off:off + n], "little")

    def indexed(self, lng):
        """long,X: X carries into the bank (RotDS's pointers run from CC/E600 on past CC/FFFF)."""
        full = (lng[0] << 16 | lng[1]) + self.x
        return full >> 16 & 0xFF, full & 0xFFFF

    def mem(self, addr, n):
        return sum(self.ram.get(addr + i, 0) << 8 * i for i in range(n))

    def put(self, addr, v, n):
        for i in range(n):
            self.ram[addr + i] = v >> 8 * i & 0xFF

    def width(self):
        return 1 if self.m8 else 2

    def get_a(self):
        return self.a & (0xFF if self.m8 else 0xFFFF)

    def set_a(self, v):
        v &= 0xFF if self.m8 else 0xFFFF
        self.a = (self.a & 0xFF00 | v) if self.m8 else v
        self.z = v == 0

    def adc(self, v):
        s = self.get_a() + v + self.c
        self.c = s > (0xFF if self.m8 else 0xFFFF)
        self.set_a(s)

    def sbc(self, v):
        s = self.get_a() - v - (not self.c)
        self.c = s >= 0
        self.set_a(s)

    def cmp(self, v):
        a = self.get_a()
        self.c, self.z = a >= v, a == v

    def setx(self, v, reg="x"):
        v &= 0xFF if self.x8 else 0xFFFF
        setattr(self, reg, v)
        self.z = v == 0

    def run(self, pc, steps=400):
        d = self.d
        for _ in range(steps):
            op = d[pc]
            w = self.width()
            imm = int.from_bytes(d[pc + 1:pc + 1 + w], "little")
            b1, w2 = d[pc + 1], int.from_bytes(d[pc + 1:pc + 3], "little")
            lng = (d[pc + 3], w2)
            if op in (0x60, 0x6B):                                   # RTS / RTL
                return
            elif op == 0xA9: self.set_a(imm); pc += 1 + w            # noqa: E701 (an opcode table)
            elif op == 0xA5: self.set_a(self.mem(b1, w)); pc += 2     # noqa: E701
            elif op == 0xAD: self.set_a(self.mem(w2, w)); pc += 3     # noqa: E701
            elif op == 0xAF: self.set_a(self.rom(*lng, w)); pc += 4   # noqa: E701
            elif op == 0xBF: self.set_a(self.rom(*self.indexed(lng), w)); pc += 4  # noqa: E701
            elif op == 0xB7:                                          # LDA [dp],Y
                p = self.mem(b1, 3)
                self.set_a(self.rom(p >> 16, (p + self.y) & 0xFFFF, w)); pc += 2  # noqa: E702
            elif op == 0x85: self.put(b1, self.get_a(), w); pc += 2   # noqa: E701
            elif op == 0x8D: self.put(w2, self.get_a(), w); pc += 3   # noqa: E701
            elif op == 0x64: self.put(b1, 0, w); pc += 2              # noqa: E701
            elif op == 0x9C: self.put(w2, 0, w); pc += 3              # noqa: E701
            elif op == 0x86: self.put(b1, self.x, 1 if self.x8 else 2); pc += 2  # noqa: E701
            elif op == 0xC2:
                self.m8 = self.m8 and not b1 & 0x20
                self.x8 = self.x8 and not b1 & 0x10
                self.c = self.c and not b1 & 1; pc += 2               # noqa: E702
            elif op == 0xE2:
                self.m8, self.x8 = self.m8 or bool(b1 & 0x20), self.x8 or bool(b1 & 0x10)
                self.c = self.c or bool(b1 & 1); pc += 2              # noqa: E702
            elif op == 0x0A: a = self.get_a(); self.c = bool(a >> (8 * w - 1) & 1); self.set_a(a << 1); pc += 1  # noqa: E701,E702
            elif op == 0x4A: a = self.get_a(); self.c = bool(a & 1); self.set_a(a >> 1); pc += 1  # noqa: E701,E702
            elif op == 0x3A: self.set_a(self.get_a() - 1); pc += 1    # noqa: E701
            elif op == 0x1A: self.set_a(self.get_a() + 1); pc += 1    # noqa: E701
            elif op == 0x18: self.c = False; pc += 1                  # noqa: E701,E702
            elif op == 0x38: self.c = True; pc += 1                   # noqa: E701,E702
            elif op == 0x69: self.adc(imm); pc += 1 + w               # noqa: E701
            elif op == 0x65: self.adc(self.mem(b1, w)); pc += 2       # noqa: E701
            elif op == 0x6D: self.adc(self.mem(w2, w)); pc += 3       # noqa: E701
            elif op == 0x6F: self.adc(self.rom(*lng, w)); pc += 4     # noqa: E701
            elif op == 0xE9: self.sbc(imm); pc += 1 + w               # noqa: E701
            elif op == 0xE5: self.sbc(self.mem(b1, w)); pc += 2       # noqa: E701
            elif op == 0x29: self.set_a(self.get_a() & imm); pc += 1 + w  # noqa: E701
            elif op == 0x09: self.set_a(self.get_a() | imm); pc += 1 + w  # noqa: E701
            elif op == 0xC9: self.cmp(imm); pc += 1 + w               # noqa: E701
            elif op == 0xC5: self.cmp(self.mem(b1, w)); pc += 2       # noqa: E701
            elif op == 0xCF: self.cmp(self.rom(*lng, w)); pc += 4     # noqa: E701
            elif op == 0xDF: self.cmp(self.rom(*self.indexed(lng), w)); pc += 4  # noqa: E701
            elif op == 0xAA: self.setx(self.a if not self.x8 else self.a & 0xFF); pc += 1  # noqa: E701
            elif op == 0xA8: self.setx(self.a if not self.x8 else self.a & 0xFF, "y"); pc += 1  # noqa: E701
            elif op == 0x8A: self.set_a(self.x); pc += 1              # noqa: E701
            elif op == 0x98: self.set_a(self.y); pc += 1              # noqa: E701
            elif op == 0x9B: self.setx(self.x, "y"); pc += 1          # noqa: E701
            elif op == 0x7B: self.a = 0; self.z = True; pc += 1       # noqa: E701,E702
            elif op == 0xEB: self.a = (self.a >> 8 | self.a << 8) & 0xFFFF; pc += 1  # noqa: E701,E702
            elif op == 0xE6: self.put(b1, self.mem(b1, w) + 1, w); pc += 2  # noqa: E701
            elif op == 0xC6: self.put(b1, self.mem(b1, w) - 1, w); pc += 2  # noqa: E701
            elif op == 0xE8: self.setx(self.x + 1); pc += 1           # noqa: E701
            elif op == 0xC8: self.setx(self.y + 1, "y"); pc += 1      # noqa: E701
            elif op == 0x48: self.stack.append(self.a); pc += 1       # noqa: E701
            elif op == 0x68: self.set_a(self.stack.pop()); pc += 1    # noqa: E701
            elif op == 0xDA: self.stack.append(self.x); pc += 1       # noqa: E701
            elif op == 0xFA: self.setx(self.stack.pop()); pc += 1     # noqa: E701
            elif op == 0x08: self.stack.append((self.m8, self.x8, self.c)); pc += 1  # noqa: E701
            elif op == 0x28: self.m8, self.x8, self.c = self.stack.pop(); pc += 1  # noqa: E701
            elif op == 0xEA: pc += 1                                  # noqa: E701
            elif op in (0x90, 0xB0, 0xF0, 0xD0, 0x80):
                take = {0x90: not self.c, 0xB0: self.c, 0xF0: self.z, 0xD0: not self.z, 0x80: True}[op]
                pc += 2 + ((b1 - 256 if b1 > 127 else b1) if take else 0)
            elif op == 0x4C: pc = w2                                  # noqa: E701 (JMP in bank C0)
            else:
                raise UnknownReader(f"the dialogue reader runs {op:02X} at C0/{pc & 0xFFFF:04X}, which the porter's "
                                    f"model doesn't run yet (tools/snes_dialog.py _Cpu)")
        raise UnknownReader("the dialogue reader didn't return")


def locate(data, n):
    """File offset of dialogue n's text, as the game's own reader finds it (None: not in the ROM)."""
    cpu = _Cpu(data)
    cpu.put(0xD0, n, 2)
    cpu.run(READER)
    p = cpu.mem(0xC9, 3)
    off = file_offset(p >> 16, p & 0xFFFF, len(data))
    return off if off is not None and 0 <= off < len(data) else None


def is_vanilla_reader(data):
    return data[READER:READER + len(VANILLA_READER)] == VANILLA_READER


def table(data, limit=0x2000):
    """{dialogue number: file offset} for every dialogue: vanilla's 3084, or a rewritten reader's until
    the first number whose text isn't in the ROM or doesn't end."""
    if is_vanilla_reader(data):
        return {n: locate(data, n) for n in range(COUNT)}
    out = {}
    for n in range(limit):
        try:
            off = locate(data, n)
        except UnknownReader:
            if n == 0:
                raise
            break
        if off is None or 0 not in data[off:off + 4000]:
            if n == 0:
                continue                   # number 0 isn't a dialogue (a mod's reader counts from 1)
            break
        out[n] = off
    return out


def dte_base(data):
    """The two-character table the text reader uses (vanilla C0/DFA0): read from that reader's
    LDA $C0xxxx,X / LDA $C0xxxx+1,X pair near C0/8080."""
    for i in range(0x7F00, 0x8300):
        if data[i] == 0xBF and data[i + 3] == 0xC0:
            a = data[i + 1] | data[i + 2] << 8
            for j in range(i + 4, i + 64):
                if data[j] == 0xBF and data[j + 3] == 0xC0 and (data[j + 1] | data[j + 2] << 8) == a + 1:
                    return a
    return 0xDFA0


# FF3usME's caption syntax (a mod's script dumps), so its dialog tool's turns/convert
# read a ROM's dialogue the same way they read the mod's scripts
def _glyph(c):
    if c == 0x67:
        return "_"
    if c == 0x6F:
        return "*"
    if c == 0x73:
        return '"'                    # the opening quote (FF3usME's "["; 0x62 closes)
    if c in CH:
        return CH[c]
    return f"<${c:02X}>"


def caption(data, off, pairs=None):
    pairs = pairs or _pairs(data)
    s, k, end = [], off, min(len(data), off + 4000)
    while k < end:
        c = data[k]
        k += 1
        if c == 0x00:
            break
        if c == 0x01:
            s.append("\n")
        elif 0x02 <= c <= 0x0F:
            s.append(f"<A{c - 2}>")
        elif c == 0x10:
            s.append("<D>")
        elif c == 0x11:
            s.append(f"<E${data[k]:02X}>")
            k += 1
        elif c == 0x12:
            pass
        elif c == 0x13:
            s.append("<EOP>\n")
        elif c == 0x14:
            s.append(" " * data[k])
            k += 1
        elif c == 0x15:
            s.append("<C>")
        elif c == 0x16:
            s.append(f"<D{data[k]}>")
            k += 1
        elif c == 0x19:
            s.append("<N>")
        elif c == 0x1A:
            s.append("<I>")
        elif c == 0x1B:
            s.append("<S>")
        elif c >= 0x80:
            s.append(pairs.get(c, ""))
        elif c >= 0x20:
            s.append(_glyph(c))
    return "".join(s).strip()


def _pairs(data):
    base = dte_base(data)
    return {0x80 + i: _glyph(data[base + 2 * i]) + _glyph(data[base + 2 * i + 1]) for i in range(128)}


def captions(data):
    """{dialogue number: caption} for every dialogue the game's reader finds."""
    pairs = _pairs(data)
    return {n: caption(data, off, pairs) for n, off in table(data).items() if off is not None}


def choices(data):
    """{dialogue number: choices drawn}, for snes_events' choice command (B6) on any layout."""
    import snes_events as E
    return {n: E._count_choices(data, off) for n, off in table(data).items() if off is not None}


if __name__ == "__main__":
    ds = dialogs(S.Rom(P.VANILLA_ROM))
    for i in (0, 2, 3, 343, 1000, 3083):
        print(i, repr(ds[i][:160]))
