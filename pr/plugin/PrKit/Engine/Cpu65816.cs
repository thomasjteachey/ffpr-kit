using System;
using System.Collections.Generic;

namespace PrKit.Engine
{
    // Memory a 65816 core sees. Addresses are 24-bit SNES addresses.
    public interface ISnesBus
    {
        byte Read(int address);
        void Write(int address, byte value);
    }

    // A routine needed a ROM byte the package doesn't carry: code or a table the port didn't extract.
    public sealed class MissingRomException : Exception
    {
        public int Address { get; }
        public MissingRomException(int address, string what)
            : base($"{what} at {address >> 16:X2}/{address & 0xFFFF:X4} is not in the package") { Address = address; }
    }

    // A 65816 in native mode (emulation mode only as XCE leaves it), the whole instruction set, no timing.
    // Game-free: what memory holds and which addresses are traps comes from the caller (SnesEngine).
    public sealed class Cpu65816
    {
        public const int C = 0x01, Z = 0x02, I = 0x04, D = 0x08, XF = 0x10, MF = 0x20, V = 0x40, N = 0x80;

        public int A, X, Y, S = 0x1FF, DP, DB, PB, PC, P = MF | XF | I;
        public bool E;
        public long Steps;
        readonly ISnesBus bus;

        // Called with the address of each instruction before it runs; true = the handler ran it (a trap).
        public Func<int, bool> Trap;

        public Cpu65816(ISnesBus bus) { this.bus = bus; }

        public bool M8 => (P & MF) != 0;
        public bool X8 => (P & XF) != 0;
        public int PC24 => PB << 16 | PC;

        // --- memory --------------------------------------------------------------------------------

        public byte R8(int a) => bus.Read(a & 0xFFFFFF);
        public void W8(int a, int v) => bus.Write(a & 0xFFFFFF, (byte)v);
        public int R16(int a) => R8(a) | R8(a + 1) << 8;
        public void W16(int a, int v) { W8(a, v); W8(a + 1, v >> 8); }
        int R24(int a) => R8(a) | R8(a + 1) << 8 | R8(a + 2) << 16;
        int Fetch8() { int v = R8(PB << 16 | PC); PC = (PC + 1) & 0xFFFF; return v; }
        int Fetch16() { int v = Fetch8(); return v | Fetch8() << 8; }
        int Fetch24() { int v = Fetch16(); return v | Fetch8() << 16; }

        public void Push8(int v) { W8(S, v); S = E ? 0x100 | ((S - 1) & 0xFF) : (S - 1) & 0xFFFF; }
        public void Push16(int v) { Push8(v >> 8); Push8(v); }
        public int Pull8() { S = E ? 0x100 | ((S + 1) & 0xFF) : (S + 1) & 0xFFFF; return R8(S); }
        public int Pull16() { int v = Pull8(); return v | Pull8() << 8; }

        // --- flags and registers -----------------------------------------------------------------------

        public void SetNZ(int v, bool eight)
        {
            P &= ~(N | Z);
            if (eight) { if ((v & 0xFF) == 0) P |= Z; if ((v & 0x80) != 0) P |= N; }
            else { if ((v & 0xFFFF) == 0) P |= Z; if ((v & 0x8000) != 0) P |= N; }
        }

        public void Flag(int f, bool on) { if (on) P |= f; else P &= ~f; }
        public bool Has(int f) => (P & f) != 0;

        public int GetA() => M8 ? A & 0xFF : A & 0xFFFF;
        public void SetA(int v) { if (M8) A = (A & 0xFF00) | (v & 0xFF); else A = v & 0xFFFF; SetNZ(v, M8); }
        public int Ix(int v) => X8 ? v & 0xFF : v & 0xFFFF;

        public void SetP(int v)
        {
            P = v & 0xFF;
            if (E) P |= MF | XF;
            if (X8) { X &= 0xFF; Y &= 0xFF; }
        }

        // --- effective addresses --------------------------------------------------------------------

        int Dp(int off) => (DP + off) & 0xFFFF;
        int Bank(int a16) => (DB << 16) + a16;

        int Ea(int mode)
        {
            switch (mode)
            {
                case AM.Dp: return Dp(Fetch8());
                case AM.DpX: return Dp(Fetch8() + X);
                case AM.DpY: return Dp(Fetch8() + Y);
                case AM.DpInd: return Bank(R16(Dp(Fetch8())));
                case AM.DpXInd: return Bank(R16(Dp(Fetch8() + X)));
                case AM.DpIndY: return (Bank(R16(Dp(Fetch8()))) + Y) & 0xFFFFFF;
                case AM.DpLong: return R24(Dp(Fetch8()));
                case AM.DpLongY: return (R24(Dp(Fetch8())) + Y) & 0xFFFFFF;
                case AM.Abs: return Bank(Fetch16());
                case AM.AbsX: return (Bank(Fetch16()) + X) & 0xFFFFFF;
                case AM.AbsY: return (Bank(Fetch16()) + Y) & 0xFFFFFF;
                case AM.Long: return Fetch24();
                case AM.LongX: return (Fetch24() + X) & 0xFFFFFF;
                case AM.Sr: return (S + Fetch8()) & 0xFFFF;
                case AM.SrY: return (Bank(R16((S + Fetch8()) & 0xFFFF)) + Y) & 0xFFFFFF;
            }
            throw new InvalidOperationException("mode " + mode);
        }

        static class AM
        {
            public const int Imm = 0, Dp = 1, DpX = 2, DpY = 3, DpInd = 4, DpXInd = 5, DpIndY = 6, DpLong = 7, DpLongY = 8,
                             Abs = 9, AbsX = 10, AbsY = 11, Long = 12, LongX = 13, Sr = 14, SrY = 15, Acc = 16;
        }

        // the eight ALU ops' addressing modes by the opcode's low nibble (and whether the high nibble is odd)
        static int AluMode(int op)
        {
            bool odd = ((op >> 4) & 1) != 0;
            switch (op & 0xF)
            {
                case 0x1: return odd ? AM.DpIndY : AM.DpXInd;
                case 0x2: return odd ? AM.DpInd : -1;
                case 0x3: return odd ? AM.SrY : AM.Sr;
                case 0x5: return odd ? AM.DpX : AM.Dp;
                case 0x7: return odd ? AM.DpLongY : AM.DpLong;
                case 0x9: return odd ? AM.AbsY : AM.Imm;
                case 0xD: return odd ? AM.AbsX : AM.Abs;
                case 0xF: return odd ? AM.LongX : AM.Long;
            }
            return -1;
        }

        int ReadM(int mode) => mode == AM.Imm ? (M8 ? Fetch8() : Fetch16()) : ReadW(Ea(mode), M8);
        int ReadX(int mode) => mode == AM.Imm ? (X8 ? Fetch8() : Fetch16()) : ReadW(Ea(mode), X8);
        int ReadW(int a, bool eight) => eight ? R8(a) : R16(a);
        void WriteW(int a, int v, bool eight) { if (eight) W8(a, v); else W16(a, v); }

        // --- arithmetic ----------------------------------------------------------------------------

        void Adc(int v)
        {
            int a = GetA(), c = P & C, r;
            if (M8)
            {
                if (Has(D))
                {
                    r = (a & 0x0F) + (v & 0x0F) + c; if (r > 9) r += 6;
                    r = (a & 0xF0) + (v & 0xF0) + (r > 0x0F ? 0x10 : 0) + (r & 0x0F);
                }
                else r = a + v + c;
                Flag(V, ((~(a ^ v) & (a ^ r)) & 0x80) != 0);
                if (Has(D) && r > 0x9F) r += 0x60;
                Flag(C, r > 0xFF);
            }
            else
            {
                if (Has(D))
                {
                    r = (a & 0x000F) + (v & 0x000F) + c; if (r > 0x0009) r += 0x0006;
                    r = (a & 0x00F0) + (v & 0x00F0) + (r > 0x000F ? 0x10 : 0) + (r & 0x000F); if (r > 0x009F) r += 0x0060;
                    r = (a & 0x0F00) + (v & 0x0F00) + (r > 0x00FF ? 0x100 : 0) + (r & 0x00FF); if (r > 0x09FF) r += 0x0600;
                    r = (a & 0xF000) + (v & 0xF000) + (r > 0x0FFF ? 0x1000 : 0) + (r & 0x0FFF);
                }
                else r = a + v + c;
                Flag(V, ((~(a ^ v) & (a ^ r)) & 0x8000) != 0);
                if (Has(D) && r > 0x9FFF) r += 0x6000;
                Flag(C, r > 0xFFFF);
            }
            SetA(r);
        }

        void Sbc(int v)
        {
            if (!Has(D)) { Adc(~v & (M8 ? 0xFF : 0xFFFF)); return; }
            int a = GetA(), borrow = Has(C) ? 0 : 1, r;
            if (M8)
            {
                r = a - v - borrow;
                Flag(V, (((a ^ v) & (a ^ r)) & 0x80) != 0);
                int lo = (a & 0x0F) - (v & 0x0F) - borrow, hi = (a >> 4) - (v >> 4);
                if (lo < 0) { lo += 10; hi--; }
                if (hi < 0) hi += 10;
                Flag(C, r >= 0);
                SetA(hi << 4 | (lo & 0xF));
            }
            else
            {
                r = a - v - borrow;
                Flag(V, (((a ^ v) & (a ^ r)) & 0x8000) != 0);
                int res = 0, carry = borrow;
                for (int i = 0; i < 16; i += 4)
                {
                    int d = ((a >> i) & 0xF) - ((v >> i) & 0xF) - carry;
                    carry = d < 0 ? 1 : 0;
                    if (d < 0) d += 10;
                    res |= (d & 0xF) << i;
                }
                Flag(C, r >= 0);
                SetA(res);
            }
        }

        void Cmp(int reg, int v, bool eight)
        {
            int r = reg - v;
            Flag(C, reg >= v);
            SetNZ(r, eight);
        }

        int Shift(int kind, int v, bool eight)
        {
            int top = eight ? 0x80 : 0x8000, mask = eight ? 0xFF : 0xFFFF, r;
            bool c = Has(C);
            switch (kind)
            {
                case 0: Flag(C, (v & top) != 0); r = (v << 1) & mask; break;               // ASL
                case 1: Flag(C, (v & top) != 0); r = ((v << 1) | (c ? 1 : 0)) & mask; break;   // ROL
                case 2: Flag(C, (v & 1) != 0); r = v >> 1; break;                              // LSR
                default: Flag(C, (v & 1) != 0); r = (v >> 1) | (c ? top : 0); break;          // ROR
            }
            SetNZ(r, eight);
            return r;
        }

        void Branch(bool take)
        {
            int off = (sbyte)Fetch8();
            if (take) PC = (PC + off) & 0xFFFF;
        }

        // --- one instruction ----------------------------------------------------------------------

        public void Step()
        {
            if (Trap != null && Trap(PC24)) { Steps++; return; }
            Steps++;
            int op = Fetch8();
            int mode = AluMode(op);
            if (mode >= 0 && op != 0x89)
            {
                int kind = op >> 5;
                if (kind == 4)
                {
                    if (mode == AM.Imm) throw new InvalidOperationException("STA #imm");
                    WriteW(Ea(mode), GetA(), M8);
                    return;
                }
                int v = ReadM(mode);
                switch (kind)
                {
                    case 0: SetA(GetA() | v); break;
                    case 1: SetA(GetA() & v); break;
                    case 2: SetA(GetA() ^ v); break;
                    case 3: Adc(v); break;
                    case 5: SetA(v); break;
                    case 6: Cmp(GetA(), v, M8); break;
                    case 7: Sbc(v); break;
                }
                return;
            }
            int t;
            switch (op)
            {
                // shifts and increments: memory and accumulator forms
                case 0x0A: case 0x2A: case 0x4A: case 0x6A: SetA(Shift(op >> 5, GetA(), M8)); break;
                case 0x06: case 0x26: case 0x46: case 0x66: RMW(AM.Dp, op >> 5); break;
                case 0x0E: case 0x2E: case 0x4E: case 0x6E: RMW(AM.Abs, op >> 5); break;
                case 0x16: case 0x36: case 0x56: case 0x76: RMW(AM.DpX, op >> 5); break;
                case 0x1E: case 0x3E: case 0x5E: case 0x7E: RMW(AM.AbsX, op >> 5); break;
                case 0x1A: SetA(GetA() + 1); break;
                case 0x3A: SetA(GetA() - 1); break;
                case 0xE6: RMW(AM.Dp, 4); break;
                case 0xEE: RMW(AM.Abs, 4); break;
                case 0xF6: RMW(AM.DpX, 4); break;
                case 0xFE: RMW(AM.AbsX, 4); break;
                case 0xC6: RMW(AM.Dp, 5); break;
                case 0xCE: RMW(AM.Abs, 5); break;
                case 0xD6: RMW(AM.DpX, 5); break;
                case 0xDE: RMW(AM.AbsX, 5); break;
                case 0x04: RMW(AM.Dp, 6); break;           // TSB
                case 0x0C: RMW(AM.Abs, 6); break;
                case 0x14: RMW(AM.Dp, 7); break;           // TRB
                case 0x1C: RMW(AM.Abs, 7); break;
                // BIT
                case 0x89: Flag(Z, (GetA() & (M8 ? Fetch8() : Fetch16())) == 0); break;
                case 0x24: Bit(Ea(AM.Dp)); break;
                case 0x2C: Bit(Ea(AM.Abs)); break;
                case 0x34: Bit(Ea(AM.DpX)); break;
                case 0x3C: Bit(Ea(AM.AbsX)); break;
                // index registers
                case 0xA2: X = ReadX(AM.Imm); SetNZ(X, X8); break;
                case 0xA6: X = ReadX(AM.Dp); SetNZ(X, X8); break;
                case 0xAE: X = ReadX(AM.Abs); SetNZ(X, X8); break;
                case 0xB6: X = ReadX(AM.DpY); SetNZ(X, X8); break;
                case 0xBE: X = ReadX(AM.AbsY); SetNZ(X, X8); break;
                case 0xA0: Y = ReadX(AM.Imm); SetNZ(Y, X8); break;
                case 0xA4: Y = ReadX(AM.Dp); SetNZ(Y, X8); break;
                case 0xAC: Y = ReadX(AM.Abs); SetNZ(Y, X8); break;
                case 0xB4: Y = ReadX(AM.DpX); SetNZ(Y, X8); break;
                case 0xBC: Y = ReadX(AM.AbsX); SetNZ(Y, X8); break;
                case 0x86: WriteW(Ea(AM.Dp), X, X8); break;
                case 0x8E: WriteW(Ea(AM.Abs), X, X8); break;
                case 0x96: WriteW(Ea(AM.DpY), X, X8); break;
                case 0x84: WriteW(Ea(AM.Dp), Y, X8); break;
                case 0x8C: WriteW(Ea(AM.Abs), Y, X8); break;
                case 0x94: WriteW(Ea(AM.DpX), Y, X8); break;
                case 0x64: WriteW(Ea(AM.Dp), 0, M8); break;
                case 0x74: WriteW(Ea(AM.DpX), 0, M8); break;
                case 0x9C: WriteW(Ea(AM.Abs), 0, M8); break;
                case 0x9E: WriteW(Ea(AM.AbsX), 0, M8); break;
                case 0xE0: Cmp(Ix(X), ReadX(AM.Imm), X8); break;
                case 0xE4: Cmp(Ix(X), ReadX(AM.Dp), X8); break;
                case 0xEC: Cmp(Ix(X), ReadX(AM.Abs), X8); break;
                case 0xC0: Cmp(Ix(Y), ReadX(AM.Imm), X8); break;
                case 0xC4: Cmp(Ix(Y), ReadX(AM.Dp), X8); break;
                case 0xCC: Cmp(Ix(Y), ReadX(AM.Abs), X8); break;
                case 0xE8: X = Ix(X + 1); SetNZ(X, X8); break;
                case 0xC8: Y = Ix(Y + 1); SetNZ(Y, X8); break;
                case 0xCA: X = Ix(X - 1); SetNZ(X, X8); break;
                case 0x88: Y = Ix(Y - 1); SetNZ(Y, X8); break;
                // branches and jumps
                case 0x10: Branch(!Has(N)); break;
                case 0x30: Branch(Has(N)); break;
                case 0x50: Branch(!Has(V)); break;
                case 0x70: Branch(Has(V)); break;
                case 0x90: Branch(!Has(C)); break;
                case 0xB0: Branch(Has(C)); break;
                case 0xD0: Branch(!Has(Z)); break;
                case 0xF0: Branch(Has(Z)); break;
                case 0x80: Branch(true); break;
                case 0x82: t = Fetch16(); PC = (PC + (short)t) & 0xFFFF; break;
                case 0x4C: PC = Fetch16(); break;
                case 0x5C: t = Fetch24(); PB = t >> 16; PC = t & 0xFFFF; break;
                case 0x6C: PC = R16(Fetch16()); break;
                case 0x7C: PC = R16(PB << 16 | ((Fetch16() + X) & 0xFFFF)); break;
                case 0xDC: t = R24(Fetch16()); PB = t >> 16; PC = t & 0xFFFF; break;
                case 0x20: t = Fetch16(); Push16((PC - 1) & 0xFFFF); PC = t; break;
                case 0xFC: t = Fetch16(); Push16((PC - 1) & 0xFFFF); PC = R16(PB << 16 | ((t + X) & 0xFFFF)); break;
                case 0x22: t = Fetch24(); Push8(PB); Push16((PC - 1) & 0xFFFF); PB = t >> 16; PC = t & 0xFFFF; break;
                case 0x60: PC = (Pull16() + 1) & 0xFFFF; break;
                case 0x6B: PC = (Pull16() + 1) & 0xFFFF; PB = Pull8(); break;
                case 0x40: SetP(Pull8()); PC = Pull16(); if (!E) PB = Pull8(); break;
                // stack
                case 0x48: if (M8) Push8(A); else Push16(A); break;
                case 0x68: SetA(M8 ? Pull8() : Pull16()); break;
                case 0xDA: if (X8) Push8(X); else Push16(X); break;
                case 0xFA: X = X8 ? Pull8() : Pull16(); SetNZ(X, X8); break;
                case 0x5A: if (X8) Push8(Y); else Push16(Y); break;
                case 0x7A: Y = X8 ? Pull8() : Pull16(); SetNZ(Y, X8); break;
                case 0x08: Push8(P); break;
                case 0x28: SetP(Pull8()); break;
                case 0x8B: Push8(DB); break;
                case 0xAB: DB = Pull8(); SetNZ(DB, true); break;
                case 0x0B: Push16(DP); break;
                case 0x2B: DP = Pull16(); SetNZ(DP, false); break;
                case 0x4B: Push8(PB); break;
                case 0xF4: Push16(Fetch16()); break;
                case 0xD4: Push16(R16(Dp(Fetch8()))); break;
                case 0x62: t = Fetch16(); Push16((PC + (short)t) & 0xFFFF); break;
                // transfers
                case 0xAA: X = Ix(A); SetNZ(X, X8); break;
                case 0xA8: Y = Ix(A); SetNZ(Y, X8); break;
                case 0x8A: SetA(X); break;
                case 0x98: SetA(Y); break;
                case 0x9B: Y = Ix(X); SetNZ(Y, X8); break;
                case 0xBB: X = Ix(Y); SetNZ(X, X8); break;
                case 0xBA: X = Ix(S); SetNZ(X, X8); break;
                case 0x9A: S = E ? 0x100 | (X & 0xFF) : X; break;
                case 0x5B: DP = A & 0xFFFF; SetNZ(DP, false); break;
                case 0x7B: A = DP; SetNZ(A, false); break;
                case 0x1B: S = E ? 0x100 | (A & 0xFF) : A & 0xFFFF; break;
                case 0x3B: A = S; SetNZ(A, false); break;
                case 0xEB: A = ((A >> 8) | (A << 8)) & 0xFFFF; SetNZ(A & 0xFF, true); break;
                // flags
                case 0x18: P &= ~C; break;
                case 0x38: P |= C; break;
                case 0x58: P &= ~I; break;
                case 0x78: P |= I; break;
                case 0xB8: P &= ~V; break;
                case 0xD8: P &= ~D; break;
                case 0xF8: P |= D; break;
                case 0xC2: SetP(P & ~Fetch8()); break;
                case 0xE2: SetP(P | Fetch8()); break;
                case 0xFB:
                {
                    bool carry = Has(C);
                    Flag(C, E);
                    E = carry;
                    if (E) { SetP(P | MF | XF); S = 0x100 | (S & 0xFF); }
                    break;
                }
                // block moves: one byte per step, as the SNES repeats the instruction
                case 0x54: case 0x44:
                {
                    int dst = Fetch8(), src = Fetch8();
                    DB = dst;
                    W8(dst << 16 | Ix(Y), R8(src << 16 | Ix(X)));
                    int d = op == 0x54 ? 1 : -1;
                    X = Ix(X + d); Y = Ix(Y + d);
                    A = (A - 1) & 0xFFFF;
                    if (A != 0xFFFF) PC = (PC - 3) & 0xFFFF;
                    break;
                }
                case 0xEA: break;
                case 0x42: Fetch8(); break;
                default:
                    throw new InvalidOperationException($"opcode {op:X2} at {PB:X2}/{(PC - 1) & 0xFFFF:X4} (BRK, COP, STP and WAI don't run here)");
            }
        }

        void Bit(int a)
        {
            int v = ReadW(a, M8);
            int top = M8 ? 0x80 : 0x8000;
            Flag(N, (v & top) != 0);
            Flag(V, (v & (top >> 1)) != 0);
            Flag(Z, (GetA() & v) == 0);
        }

        // read-modify-write: 0-3 shifts (ASL ROL LSR ROR), 4 INC, 5 DEC, 6 TSB, 7 TRB
        void RMW(int mode, int kind)
        {
            int a = Ea(mode), v = ReadW(a, M8), r;
            int mask = M8 ? 0xFF : 0xFFFF;
            switch (kind)
            {
                case 4: r = (v + 1) & mask; SetNZ(r, M8); break;
                case 5: r = (v - 1) & mask; SetNZ(r, M8); break;
                case 6: Flag(Z, (v & GetA()) == 0); r = v | GetA(); break;
                case 7: Flag(Z, (v & GetA()) == 0); r = v & ~GetA() & mask; break;
                default: r = Shift(kind, v, M8); break;
            }
            WriteW(a, r, M8);
        }
    }
}
