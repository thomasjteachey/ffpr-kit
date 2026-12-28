"""A small 65816 interpreter for asking a ROM's own code a question, offline (kit tool, any SNES game).

    import snes_cpu, snes_disasm
    c = snes_cpu.Cpu(snes_disasm.Rom(data, "lorom"))
    c.ram[0x1701] = 1                         # the state the routine looks at ($7E:0000 up)
    c.run(0x00FC33, stop={0x00FC8B}, x8=False)
    c.ram[0x3D], c.a, c.x                     # what it left behind
    c.reads                                   # every ROM byte it read as data: [(instruction, address)]

A table reader that must follow a mod's changed code can run that code instead of guessing what a hook does: the
answer holds for a table that moved, a changed record size or a bank picked at run time. It runs one routine at a
time: no interrupts, no video, sound or DMA (their registers read 0 and take writes silently); the multiply and divide
registers work. A routine that needs more than that (a wait for v-blank) runs into `limit` and raises Stuck.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snes_disasm as D  # noqa: E402


class Stuck(RuntimeError):
    """The routine didn't come back: too many instructions, or code the interpreter won't run."""


class Cpu:
    def __init__(self, rom, ram=None):
        self.rom = rom
        self.ram = ram if ram is not None else bytearray(0x20000)
        self.a = self.x = self.y = 0
        self.d, self.s, self.db = 0, 0x1FFF, 0
        self.n = self.v = self.z = self.c = 0
        self.m8 = self.x8 = True
        self.pc = 0
        self.reads = []                 # (address of the instruction, ROM address) of every data byte read from ROM
        self.log_reads = True
        self.steps = 0
        self._at = 0
        self._ops = {}
        self._math = {0x4202: 0xFF, 0x4204: 0, 0x4205: 0}
        self._result = {0x4214: 0, 0x4215: 0, 0x4216: 0, 0x4217: 0}

    # --- memory -----------------------------------------------------------------------------------
    def _ram_at(self, addr):
        bank, low = addr >> 16, addr & 0xFFFF
        if bank in (0x7E, 0x7F):
            return (bank - 0x7E) << 16 | low
        if low < 0x2000 and bank & 0x7F < 0x40:
            return low
        return None

    def read(self, addr):
        addr &= 0xFFFFFF
        r = self._ram_at(addr)
        if r is not None:
            return self.ram[r]
        off = self.rom.offset(addr)
        if off is None:
            return self._result.get(addr & 0xFFFF, 0)
        if self.log_reads:
            self.reads.append((self._at, addr))
        return self.rom.data[off]

    def write(self, addr, v):
        addr &= 0xFFFFFF
        r = self._ram_at(addr)
        if r is not None:
            self.ram[r] = v & 0xFF
            return
        low = addr & 0xFFFF
        if low == 0x4203:
            self._set_result(0x4216, self._math[0x4202] * (v & 0xFF))
        elif low == 0x4206:
            n = self._math[0x4204] | self._math[0x4205] << 8
            q, m = divmod(n, v & 0xFF) if v & 0xFF else (0xFFFF, n)
            self._set_result(0x4214, q)
            self._set_result(0x4216, m)
        elif low in self._math:
            self._math[low] = v & 0xFF

    def _set_result(self, at, v):
        self._result[at], self._result[at + 1] = v & 0xFF, v >> 8 & 0xFF

    def word(self, addr):
        return self.read(addr) | self.read(addr + 1) << 8

    def ram_word(self, at):
        return self.ram[at] | self.ram[at + 1] << 8

    def _load(self, addr, wide):
        return self.word(addr) if wide else self.read(addr)

    def _store(self, addr, v, wide):
        self.write(addr, v)
        if wide:
            self.write(addr + 1, v >> 8)

    def push(self, v, n=1):
        for k in reversed(range(n)):
            self.ram[self.s] = v >> 8 * k & 0xFF
            self.s = self.s - 1 & 0xFFFF

    def pull(self, n=1):
        v = 0
        for k in range(n):
            self.s = self.s + 1 & 0xFFFF
            v |= self.ram[self.s] << 8 * k
        return v

    # --- flags ------------------------------------------------------------------------------------
    def _nz(self, v, wide):
        self.z = int(v & (0xFFFF if wide else 0xFF) == 0)
        self.n = v >> (15 if wide else 7) & 1

    @property
    def p(self):
        return self.n << 7 | self.v << 6 | self.m8 << 5 | self.x8 << 4 | self.z << 1 | self.c

    @p.setter
    def p(self, v):
        self.n, self.v, self.z, self.c = v >> 7 & 1, v >> 6 & 1, v >> 1 & 1, v & 1
        self.m8 = bool(v & 0x20)
        self._index_width(bool(v & 0x10))

    def _index_width(self, x8):
        self.x8 = x8
        if x8:
            self.x &= 0xFF
            self.y &= 0xFF

    # --- one instruction --------------------------------------------------------------------------
    def _address(self, i):
        """The effective address of a memory operand."""
        m, v = i.mode, i.value
        dp = lambda k=0: self.d + v + k & 0xFFFF  # noqa: E731
        if m == D.DP:
            return dp()
        if m == D.DPX:
            return dp(self.x)
        if m == D.DPY:
            return dp(self.y)
        if m == D.DPI:
            return self.db << 16 | self.word(dp())
        if m == D.DPIX:
            return self.db << 16 | self.word(dp(self.x))
        if m == D.DPIY:
            return (self.db << 16 | self.word(dp())) + self.y
        if m in (D.DPIL, D.DPILY):
            at = dp()
            return (self.word(at) | self.read(at + 2) << 16) + (self.y if m == D.DPILY else 0)
        if m == D.ABS:
            return self.db << 16 | v
        if m == D.ABSX:
            return (self.db << 16 | v) + self.x
        if m == D.ABSY:
            return (self.db << 16 | v) + self.y
        if m == D.LONG:
            return v
        if m == D.LONGX:
            return v + self.x
        if m == D.SR:
            return self.s + v & 0xFFFF
        if m == D.SRIY:
            return (self.db << 16 | self.word(self.s + v & 0xFFFF)) + self.y
        raise Stuck(f"{i}: no address for its mode")

    def _operand(self, i, wide):
        if i.mode in (D.IMM_M, D.IMM_X, D.IMM8, D.IMM16):
            return i.value
        return self._load(self._address(i), wide)

    def _set_a(self, v, wide):
        self.a = v & 0xFFFF if wide else self.a & 0xFF00 | v & 0xFF

    def _add(self, v, wide):
        size, mask = (16, 0xFFFF) if wide else (8, 0xFF)
        a = self.a & mask
        r = a + (v & mask) + self.c
        self.c = r >> size & 1
        self.v = (~(a ^ v) & (a ^ r)) >> size - 1 & 1
        self._set_a(r, wide)
        self._nz(r, wide)

    def _compare(self, reg, v, wide):
        mask = 0xFFFF if wide else 0xFF
        r = (reg & mask) - (v & mask)
        self.c = int(r >= 0)
        self._nz(r, wide)

    def _shift(self, mn, v, wide):
        top, mask = (15, 0xFFFF) if wide else (7, 0xFF)
        c = self.c
        if mn in ("ASL", "ROL"):
            self.c = v >> top & 1
            v = v << 1 | (c if mn == "ROL" else 0)
        else:
            self.c = v & 1
            v = v >> 1 | (c << top if mn == "ROR" else 0)
        v &= mask
        self._nz(v, wide)
        return v

    def step(self):
        key = (self.pc, self.m8, self.x8)
        i = self._ops.get(key)
        if i is None:
            try:
                i = self._ops[key] = D.decode(self.rom, self.pc, self.m8, self.x8)
            except ValueError as e:
                raise Stuck(str(e)) from None
        self._at = i.addr
        self.steps += 1
        nxt = i.next
        mn, mode = i.mn, i.mode
        ma, ix = not self.m8, not self.x8
        amask, xmask = (0xFFFF if ma else 0xFF), (0xFFFF if ix else 0xFF)
        if mn == "LDA":
            v = self._operand(i, ma); self._set_a(v, ma); self._nz(v, ma)
        elif mn == "LDX":
            self.x = self._operand(i, ix); self._nz(self.x, ix)
        elif mn == "LDY":
            self.y = self._operand(i, ix); self._nz(self.y, ix)
        elif mn == "STA":
            self._store(self._address(i), self.a, ma)
        elif mn == "STX":
            self._store(self._address(i), self.x, ix)
        elif mn == "STY":
            self._store(self._address(i), self.y, ix)
        elif mn == "STZ":
            self._store(self._address(i), 0, ma)
        elif mn == "ADC":
            self._add(self._operand(i, ma), ma)
        elif mn == "SBC":
            self._add(self._operand(i, ma) ^ amask, ma)
        elif mn == "CMP":
            self._compare(self.a, self._operand(i, ma), ma)
        elif mn == "CPX":
            self._compare(self.x, self._operand(i, ix), ix)
        elif mn == "CPY":
            self._compare(self.y, self._operand(i, ix), ix)
        elif mn in ("AND", "ORA", "EOR"):
            v, a = self._operand(i, ma), self.a & amask
            v = a & v if mn == "AND" else a | v if mn == "ORA" else a ^ v
            self._set_a(v, ma); self._nz(v, ma)
        elif mn == "BIT":
            v = self._operand(i, ma)
            self.z = int(self.a & v & amask == 0)
            if mode != D.IMM_M:
                self.n, self.v = v >> (15 if ma else 7) & 1, v >> (14 if ma else 6) & 1
        elif mn in ("TSB", "TRB"):
            at = self._address(i)
            v, a = self._load(at, ma), self.a & amask
            self.z = int(a & v == 0)
            self._store(at, v | a if mn == "TSB" else v & ~a, ma)
        elif mn in ("ASL", "LSR", "ROL", "ROR", "INC", "DEC"):
            at = None if mode == D.ACC else self._address(i)
            v = self.a & amask if at is None else self._load(at, ma)
            if mn in ("INC", "DEC"):
                v = v + (1 if mn == "INC" else -1) & amask
                self._nz(v, ma)
            else:
                v = self._shift(mn, v, ma)
            if at is None:
                self._set_a(v, ma)
            else:
                self._store(at, v, ma)
        elif mn in ("INX", "DEX", "INY", "DEY"):
            r = "x" if mn[2] == "X" else "y"
            v = getattr(self, r) + (1 if mn[:2] == "IN" else -1) & xmask
            setattr(self, r, v); self._nz(v, ix)
        elif mn in ("TAX", "TAY"):
            v = self.a & xmask
            setattr(self, mn[2].lower(), v); self._nz(v, ix)
        elif mn in ("TXA", "TYA"):
            v = (self.x if mn == "TXA" else self.y) & amask
            self._set_a(v, ma); self._nz(v, ma)
        elif mn in ("TXY", "TYX"):
            v = self.x if mn == "TXY" else self.y
            setattr(self, mn[2].lower(), v); self._nz(v, ix)
        elif mn in ("TCD", "TDC", "TCS", "TSC", "TSX", "TXS"):
            if mn == "TCD":
                self.d = self.a; self._nz(self.a, True)
            elif mn == "TDC":
                self.a = self.d; self._nz(self.a, True)
            elif mn == "TCS":
                self.s = self.a
            elif mn == "TSC":
                self.a = self.s; self._nz(self.a, True)
            elif mn == "TSX":
                self.x = self.s & xmask; self._nz(self.x, ix)
            else:
                self.s = self.x
        elif mn == "XBA":
            self.a = (self.a >> 8 | self.a << 8) & 0xFFFF; self._nz(self.a, False)
        elif mn in D.BRANCHES:
            take = {"BPL": not self.n, "BMI": self.n, "BVC": not self.v, "BVS": self.v, "BCC": not self.c,
                    "BCS": self.c, "BNE": not self.z, "BEQ": self.z}[mn]
            if take:
                nxt = i.target
        elif mn in D.ALWAYS:
            nxt = i.target
        elif mn in ("JMP", "JML"):
            if mode in (D.ABS, D.LONG):
                nxt = i.target
            elif mode == D.ABSI:
                nxt = self.pc & 0xFF0000 | self.word(i.value)
            elif mode == D.ABSIX:
                nxt = self.pc & 0xFF0000 | self.word(self.pc & 0xFF0000 | (i.value + self.x & 0xFFFF))
            else:
                nxt = self.word(i.value) | self.read(i.value + 2) << 16
        elif mn == "JSR":
            self.push(i.next - 1 & 0xFFFF, 2)
            nxt = i.target if mode == D.ABS else \
                self.pc & 0xFF0000 | self.word(self.pc & 0xFF0000 | (i.value + self.x & 0xFFFF))
        elif mn == "JSL":
            self.push(self.pc >> 16)
            self.push(i.next - 1 & 0xFFFF, 2)
            nxt = i.target
        elif mn == "RTS":
            nxt = self.pc & 0xFF0000 | self.pull(2) + 1 & 0xFFFF
        elif mn == "RTL":
            low = self.pull(2) + 1 & 0xFFFF
            nxt = self.pull() << 16 | low
        elif mn == "REP" or mn == "SEP":
            keep = self.p
            self.p = keep & ~i.value if mn == "REP" else keep | i.value
        elif mn in ("PHA", "PHX", "PHY"):
            r, wide = {"PHA": (self.a, ma), "PHX": (self.x, ix), "PHY": (self.y, ix)}[mn]
            self.push(r, 2 if wide else 1)
        elif mn == "PLA":
            v = self.pull(2 if ma else 1); self._set_a(v, ma); self._nz(v, ma)
        elif mn in ("PLX", "PLY"):
            v = self.pull(2 if ix else 1); setattr(self, mn[2].lower(), v); self._nz(v, ix)
        elif mn == "PHP":
            self.push(self.p)
        elif mn == "PLP":
            self.p = self.pull()
        elif mn == "PHB":
            self.push(self.db)
        elif mn == "PLB":
            self.db = self.pull(); self._nz(self.db, False)
        elif mn == "PHK":
            self.push(self.pc >> 16)
        elif mn == "PHD":
            self.push(self.d, 2)
        elif mn == "PLD":
            self.d = self.pull(2); self._nz(self.d, True)
        elif mn == "PEA":
            self.push(i.value, 2)
        elif mn == "PEI":
            self.push(self.word(self.d + i.value & 0xFFFF), 2)
        elif mn == "PER":
            self.push(i.target & 0xFFFF, 2)
        elif mn in ("MVN", "MVP"):
            src, dst = i.value >> 8, i.value & 0xFF
            step = 1 if mn == "MVN" else -1
            for _ in range((self.a & 0xFFFF) + 1):
                self.write(dst << 16 | self.y, self.read(src << 16 | self.x))
                self.x, self.y = self.x + step & xmask, self.y + step & xmask
            self.a, self.db = 0xFFFF, dst
        elif mn == "CLC" or mn == "SEC":
            self.c = int(mn == "SEC")
        elif mn == "CLV":
            self.v = 0
        elif mn in ("NOP", "CLI", "SEI", "CLD", "WDM"):
            pass
        else:
            raise Stuck(f"{i}: not run by this interpreter")
        self.pc = nxt

    # --- a routine --------------------------------------------------------------------------------
    def run(self, start, stop=(), limit=200000, m8=True, x8=False, near=None):
        """Run from `start` until an address in `stop` is reached or the routine returns to its caller.
        near: it ends with RTS (True) or RTL (False); None accepts both. Returns the address it stopped at."""
        self.pc, self.m8 = start, m8
        self._index_width(x8)
        top = self.s
        self.push(0xFFFFFF, 3)
        end = self.steps + limit
        stop = frozenset(stop)
        while self.pc not in stop:
            if self.steps >= end:
                raise Stuck(f"{D.snes_str(start)}: not back after {limit} instructions (at {D.snes_str(self.pc)})")
            i = self.rom.offset(self.pc)
            if i is None:
                raise Stuck(f"{D.snes_str(start)}: jumped to {D.snes_str(self.pc)}, not ROM")
            op = self.rom.data[i]
            if op in (0x60, 0x6B) and self.s == top - 3 and near in (None, op == 0x60):
                break
            self.step()
        self.s = top
        return self.pc
