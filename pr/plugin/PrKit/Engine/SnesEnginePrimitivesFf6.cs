using System;

namespace PrKit.Engine
{
    // FF VI's battle subroutines a mod's own code calls, answered in C# (their code never ships). Each op leaves A, X, Y,
    // P and work RAM as the SNES routine does, except the stack below the caller's (scratch nobody reads back). The
    // dialect (data/snes_engine_dialect_ff6.json) maps each routine's address to its op and arguments. Battle RAM is in
    // the data bank (7E) and the direct page (0), as in FF VI's battle code.
    public static class SnesEnginePrimitivesFf6
    {
        const int C = Cpu65816.C, MF = Cpu65816.MF;

        public static void Register(Action<string, Func<SnesEnginePrimitiveCall, bool>> add)
        {
            add("ff6.rand", c => { Rand(c); return true; });
            add("ff6.rand_below", c => { RandBelow(c); return true; });
            add("ff6.rand_carry", RandCarry);
            add("ff6.div", Div);
            add("ff6.mul_frac", c => { c.Cpu.A = MulFrac(c, c.Cpu.A & 0xFFFF); return true; });
            add("ff6.mul_dmg_frac", MulDamageFrac);
            add("ff6.shift_ratio", ShiftRatio);
            add("ff6.status_test", StatusTest);
            add("ff6.or_unit", OrUnit);
            add("ff6.popcount", c => { Popcount(c); return true; });
            add("ff6.random_bit", RandomBit);
            add("ff6.bit_number", c => { BitNumber(c); return true; });
            add("ff6.times_const", TimesConst);
            add("ff6.clear_dp", ClearDp);
            add("ff6.message", Message);
            add("ff6.mblock", MBlock);
            add("ff6.block_anim", BlockAnim);
            add("ff6.hp_mp_ptr", HpMpPointer);
            add("ff6.dmg_multiplier", DamageMultiplier);
            add("ff6.dmg_fraction", DamageFraction);
            add("ff6.atma", Atma);
            add("ff6.first_target", FirstTarget);
            add("ff6.bit_mask", BitMask);
        }

        static int Index(SnesEnginePrimitiveCall c) => c.Arg("index", 0xBE);

        // Random Number (0..255): PHX; INC idx; LDX idx; LDA table,X; PLX
        static void Rand(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            bool m8 = cpu.M8, x8 = cpu.X8;
            int x0 = cpu.X, ia = c.Dp(Index(c));
            if (m8) c.W8(ia, c.R8(ia) + 1); else c.W16(ia, c.R16(ia) + 1);
            int xi = x8 ? c.R8(ia) : c.R16(ia);
            if (m8) cpu.A = (cpu.A & 0xFF00) | c.Random(xi);
            else cpu.A = c.Random(xi) | c.Random(xi + 1) << 8;
            cpu.X = x0;
            cpu.SetNZ(x0, x8);
        }

        // Random Number (0..A-1): A low = random * A low / 256; B kept; P kept, then N/Z from X (PLX). The routine's
        // SEP #$30 drops Y's high byte.
        static void RandBelow(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int n = cpu.A & 0xFF, b = cpu.A & 0xFF00;
            int ia = c.Dp(Index(c));
            c.W8(ia, c.R8(ia) + 1);
            int product = c.Multiply(c.Random(c.R8(ia)), n);
            cpu.A = b | product >> 8;
            if (!cpu.X8) cpu.Y &= 0xFF;
            cpu.SetNZ(cpu.X, cpu.X8);
        }

        // Random Number (carry): PHA; random; LSR; PLA
        static bool RandCarry(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int a0 = cpu.A;
            Rand(c);
            bool carry = (cpu.A & 1) != 0;
            cpu.A = cpu.M8 ? (cpu.A & 0xFF00) | (a0 & 0xFF) : a0;
            cpu.Flag(C, carry);
            cpu.SetNZ(a0, cpu.M8);
            return true;
        }

        // Divide +A / X: A (16 bits) = A / X low byte, X = the remainder's low byte; Y and P kept, N/Z from Y (PLY)
        static bool Div(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            var (q, rem) = c.Divide(cpu.A & 0xFFFF, cpu.X & 0xFF);
            cpu.X = rem & 0xFF;
            cpu.A = q & 0xFFFF;
            cpu.SetNZ(cpu.Y, cpu.X8);
            return true;
        }

        // +A *= $E8 / 256 (the 24-bit product in $E8-$EA; $EC = the high partial product); P kept
        static int MulFrac(SnesEnginePrimitiveCall c, int a)
        {
            int dp = c.Arg("dp", 0xE8);
            int lo = a & 0xFF, hi = a >> 8 & 0xFF;
            c.W8(c.Dp(dp + 2), 0);
            c.W8(c.Dp(dp + 1), lo);
            int m = c.R8(c.Dp(dp));
            int high = c.Multiply(m, hi);
            c.W16(c.Dp(dp + 4), high);
            int low = c.Multiply(m, lo);
            c.W16(c.Dp(dp), low);
            int result = (high + (low >> 8)) & 0xFFFF;
            c.W16(c.Dp(dp + 1), result);
            return result;
        }

        // Multiply Damage by Fraction: $F0 = $F0 * $E8 / 256 + 1; A = that; P kept
        static bool MulDamageFrac(SnesEnginePrimitiveCall c)
        {
            int at = c.Dp(c.Arg("damage", 0xF0));
            int v = (MulFrac(c, c.R16(at)) + 1) & 0xFFFF;
            c.W16(at, v);
            c.Cpu.A = v;
            return true;
        }

        // LSR (A) times: X = A; A = [$E8]; repeat X+1 times: LSR $EA, ROR A; X kept (N/Z from X), carry from the last ROR
        static bool ShiftRatio(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            bool m8 = cpu.M8, x8 = cpu.X8;
            int x0 = cpu.X, n = cpu.Ix(cpu.A);
            int dp = c.Arg("dp", 0xE8), top = m8 ? 0x80 : 0x8000, mask = m8 ? 0xFF : 0xFFFF;
            int a = c.R(c.Dp(dp), m8);
            bool carry;
            while (true)
            {
                int ea = c.Dp(dp + 2), v = c.R(ea, m8);
                carry = (v & 1) != 0;
                c.W(ea, v >> 1, m8);
                bool next = (a & 1) != 0;
                a = (a >> 1 | (carry ? top : 0)) & mask;
                carry = next;
                n = cpu.Ix(n - 1);
                if ((n & (x8 ? 0x80 : 0x8000)) != 0) break;
            }
            cpu.A = m8 ? (cpu.A & 0xFF00) | a : a;
            cpu.Flag(C, carry);
            cpu.X = x0;
            cpu.SetNZ(x0, x8);
            return true;
        }

        // Check if Status Set: the caller pushed two words (statuses 1-2, then 3-4) before the JSR. Carry set when none
        // of them is set on unit Y; the routine drops the two words and returns. A = the status 3-4 mask, M 8-bit.
        static bool StatusTest(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int s = cpu.S;
            int ret = c.R16(s + 1), m34 = c.R16(s + 3), m12 = c.R16(s + 5);
            bool any = (c.R16(c.Abs(0x3EE4) + cpu.Y) & m12) != 0 || (c.R16(c.Abs(0x3EF8) + cpu.Y) & m34) != 0;
            c.W16(s + 5, ret);
            cpu.S = (s + 6) & 0xFFFF;
            cpu.A = m34;
            cpu.SetP((cpu.P & ~C) | MF | (any ? 0 : C));
            cpu.SetNZ(m34, false);
            cpu.PC = (ret + 1) & 0xFFFF;
            c.Returned = true;
            return true;
        }

        // ORA unit,Y; STA unit,Y (at: the per-unit array, e.g. Set Character Update Flag(s))
        static bool OrUnit(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int a = c.Abs(c.Arg("at")) + cpu.Y;
            int v = (cpu.GetA() | c.R(a, cpu.M8)) & (cpu.M8 ? 0xFF : 0xFFFF);
            cpu.SetA(v);
            c.W(a, v, cpu.M8);
            return true;
        }

        // X = number of bits set in A (A shifted to 0)
        static void Popcount(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int a = cpu.GetA(), n = 0;
            while (a != 0) { if ((a & 1) != 0) n++; a >>= 1; }
            cpu.X = cpu.Ix(n);
            cpu.SetA(0);
            cpu.Flag(C, false);
        }

        // Pick a Random Bit Set in A (16 bits): A = that bit's mask; X = -1 (none set: 0); $EE = the bits; Y and P kept,
        // N/Z from Y (PLY)
        static bool RandomBit(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int p0 = cpu.P, y0 = cpu.Y;
            cpu.SetP(p0 & ~MF);
            int bits = cpu.A & 0xFFFF;
            c.W16(c.Dp(0xEE), bits);
            Popcount(c);
            int count = cpu.X;
            cpu.A = count & 0xFFFF;
            if (count != 0)
            {
                RandBelow(c);
                cpu.X = cpu.Ix(cpu.A);
                int a = cpu.DP & 0xFFFF;
                bool carry = true;
                int x = cpu.X;
                while (true)
                {
                    bool top = (a & 0x8000) != 0;
                    a = (a << 1 | (carry ? 1 : 0)) & 0xFFFF;
                    carry = top;
                    if ((a & bits) == 0) continue;
                    x = cpu.Ix(x - 1);
                    if ((x & (cpu.X8 ? 0x80 : 0x8000)) != 0) break;
                }
                cpu.A = a;
                cpu.X = x;
            }
            cpu.SetP(p0);
            cpu.Y = y0;
            cpu.SetNZ(y0, cpu.X8);
            return true;
        }

        // Get bit number: X = the highest set bit's number (A = 0: X = 0); A shifted to 0
        static void BitNumber(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            bool m8 = cpu.M8;
            int a = cpu.GetA(), x = 0;
            bool carry;
            while (true)
            {
                carry = (a & 1) != 0;
                a >>= 1;
                if (a == 0) break;
                x++;
            }
            cpu.X = cpu.Ix(x);
            cpu.SetA(0);
            cpu.Flag(C, carry);
        }

        // XBA; LDA #k; JSR multiply [; TAX]: A = A low * k (16 bits); with "tax", X = A and N/Z from X
        static bool TimesConst(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int product = c.Multiply(c.Arg("k"), cpu.A & 0xFF);
            cpu.A = product;
            cpu.Flag(Cpu65816.N, false);
            cpu.Flag(Cpu65816.Z, false);
            if (c.Arg("tax") != 0)
            {
                cpu.X = cpu.Ix(product);
                cpu.SetNZ(cpu.X, cpu.X8);
            }
            return true;
        }

        // Clear a direct-page block (Clear Battle Script Data Buffer: $A0-$AF); X and P kept, N/Z from X (PLX)
        static bool ClearDp(SnesEnginePrimitiveCall c)
        {
            int at = c.Arg("at", 0xA0), n = c.Arg("length", 16);
            for (int i = 0; i < n; i++) c.W8(c.Dp(at + i), 0);
            c.Cpu.SetNZ(c.Cpu.X, c.Cpu.X8);
            return true;
        }

        // Display Battle Message A (FF = none): the battle script's message command; the screen part is the PR's
        static bool Message(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int m = cpu.A & 0xFF;
            if (m == 0xFF) return true;
            c.W8(c.Abs(0x2D6F), m);
            c.W8(c.Abs(0x2D6E), 0x02);
            c.W8(c.Abs(0x2D72), 0xFF);
            cpu.A = (cpu.A & 0xFF00) | 0x04;
            c.Note("message " + m);
            return true;
        }

        // The magic evade roll (C2/239C): carry clear = evaded
        static bool MBlock(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int y = cpu.Y;
            int mblock = c.R8(c.Abs(0x3B55) + y);
            int product = c.Multiply(c.R8(c.Abs(0x11A8)), mblock);
            int ee = product >> 8;
            c.W8(c.Dp(0xEE), ee);
            cpu.A = (product & 0xFF) << 8 | 100;
            RandBelow(c);
            int r = cpu.A & 0xFF;
            Compare(cpu, r, ee);
            if (r >= ee) return true;
            Rand(c);
            int r2 = cpu.A & 0x7F;
            c.W8(c.Dp(0xEE), r2);
            int stamina = c.R8(c.Abs(0x3B40) + y);
            cpu.A = (cpu.A & 0xFF00) | stamina;
            Compare(cpu, stamina, r2);
            return true;
        }

        static void Compare(Cpu65816 cpu, int a, int v)
        {
            cpu.Flag(C, a >= v);
            cpu.SetNZ(a - v, true);
        }

        // The block animation for a dodged attack (C2/23BF): sets the golem/dog block flags ($3A83/$3A82) and the
        // block type in $AA + the target's slot
        static bool BlockAnim(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int y0 = cpu.Y;
            bool physical = (c.R8(c.Abs(0x11A2)) & 1) != 0;
            int y = physical ? y0 : cpu.Ix(y0 + 1);
            int bits = c.R8(c.Abs(0x3CE4) + y) | c.R8(c.Dp(0xFE));
            cpu.A = (cpu.DP & 0xFF00) | bits;
            if (bits != 0)
            {
                int ySaved = cpu.Y;
                cpu.Y = y;
                RandomBit(c);
                cpu.Y = y;
                int mask = cpu.A & 0xFF;
                if ((mask & 0x40) != 0) c.W(c.Abs(0x3A83), y, cpu.X8);
                if ((mask & 0x20) != 0) c.W(c.Abs(0x3A82), y, cpu.X8);
                BitNumber(c);
                int slot = cpu.Ix((y & 0xFF) >> 1 | (cpu.X8 ? 0 : y & 0xFF00) >> 1);
                if (cpu.M8) slot = (y & 0xFF) >> 1;
                int v = (cpu.X + 1) & (cpu.M8 ? 0xFF : 0xFFFF);
                c.W(c.Abs(0x00AA) + slot, v, cpu.M8);
                cpu.A = cpu.M8 ? (cpu.A & 0xFF00) | v : v;
                cpu.Y = ySaved;
            }
            cpu.Y = y0;
            cpu.SetNZ(y0, cpu.X8);
            return true;
        }

        // Adjust Pointers to Affect HP or MP: an MP attack moves X and Y to the MP fields (+$14)
        static bool HpMpPointer(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int flags = c.R8(c.Abs(0x11A3));
            cpu.SetNZ(flags, true);
            if ((flags & 0x80) == 0) return true;
            int b = cpu.A & 0xFF00;
            int a = (cpu.Y & 0xFF) + 0x14;
            cpu.Y = cpu.X8 ? a & 0xFF : (b | (a & 0xFF));
            a = (cpu.X & 0xFF) + 0x14;
            cpu.Flag(C, a > 0xFF);
            cpu.Flag(Cpu65816.V, ((~((cpu.X & 0xFF) ^ 0x14) & ((cpu.X & 0xFF) ^ a)) & 0x80) != 0);
            cpu.A = b | (a & 0xFF);
            cpu.X = cpu.X8 ? a & 0xFF : cpu.A;
            cpu.SetNZ(cpu.X, cpu.X8);
            return true;
        }

        static void Adc(Cpu65816 cpu, int v, bool eight)
        {
            int mask = eight ? 0xFF : 0xFFFF, top = eight ? 0x80 : 0x8000;
            int a = cpu.GetA(), r = a + (v & mask) + (cpu.Has(C) ? 1 : 0);
            cpu.Flag(Cpu65816.V, ((~(a ^ v) & (a ^ r)) & top) != 0);
            cpu.Flag(C, r > mask);
            cpu.SetA(r & mask);
        }

        // Apply Damage Multiplier: A (damage) += A / 2 for each of $BC's multipliers (65535 at most), unless the attack
        // ignores them ($B3 bit 4 with $11A2 bit 5); $BC cleared after. Y kept (N/Z from Y).
        static bool DamageMultiplier(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            bool m8 = cpu.M8, x8 = cpu.X8;
            int y0 = cpu.Y, n = x8 ? c.R8(c.Dp(0xBC)) : c.R16(c.Dp(0xBC));
            if (n != 0)
            {
                int flags = c.R(c.Dp(0xB2), m8), attack = c.R(c.Abs(0x11A1), m8);
                int mask = m8 ? 0xFF : 0xFFFF;
                int v = ((flags << 1) & mask) & attack;
                bool skip = (v & (m8 ? 0x20 : 0x2000)) != 0;
                cpu.Flag(C, skip);
                if (!skip)
                {
                    int dmg = cpu.GetA();
                    c.W(c.Dp(0xEE), dmg, m8);
                    int half = c.R(c.Dp(0xEE), m8) >> 1;
                    c.W(c.Dp(0xEE), half, m8);
                    do
                    {
                        cpu.Flag(C, false);
                        Adc(cpu, half, m8);
                        if (cpu.Has(C)) cpu.A = m8 ? (cpu.A & 0xFF00) | ((cpu.DP - 1) & 0xFF) : (cpu.DP - 1) & 0xFFFF;
                        n = cpu.Ix(n - 1);
                    } while (n != 0);
                    c.W(c.Dp(0xBC), 0, x8);
                }
            }
            cpu.Y = y0;
            cpu.SetNZ(y0, x8);
            return true;
        }

        // Calculate Damage (fraction of max hp/mp): $F0 = $11A6 / 16 of the target's max HP (or of its HP left after
        // damage already dealt), at least 1
        static bool DamageFraction(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int p0 = cpu.P, x0 = cpu.X, y0 = cpu.Y;
            cpu.SetP(p0 & ~MF);
            int taken = c.R16(c.Abs(0x33D0) + cpu.Y);
            int ee = taken == 0xFFFF ? 0 : taken;
            c.W16(c.Dp(0xEE), ee);
            cpu.SetP(cpu.P | MF);
            HpMpPointer(c);
            int power = c.R8(c.Abs(0x11A6));
            c.W8(c.Dp(0xE8), power);
            bool max = c.R8(c.Dp(0xB5)) == 1 || (c.R8(c.Abs(0x11A2)) & 0x04) != 0;
            cpu.SetP(cpu.P & ~MF);
            int a;
            if (max) a = c.R16(c.Abs(0x3C1C) + cpu.Y);
            else
            {
                int hp = c.R16(c.Abs(0x3BF4) + cpu.Y);
                a = hp >= ee ? hp - ee : 0;
            }
            cpu.A = MulFrac(c, a);
            cpu.A = 3;
            ShiftRatio(c);
            int f0 = cpu.A & 0xFFFF;
            if (f0 == 0) f0 = 1;
            c.W16(c.Dp(0xF0), f0);
            cpu.A = f0;
            cpu.SetP(p0);
            cpu.Y = y0;
            cpu.X = x0;
            cpu.SetNZ(x0, cpu.X8);
            return true;
        }

        // Calculate Atma Weapon Damage: $F0 = $F0 * ((HP / 256 + 1) * level / (max HP / 256 + 1)) / 64 + 1 for
        // attacker X; at 501 and 1001 the long and longer blade (the battle script's part is the PR's)
        static bool Atma(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int p0 = cpu.P, x0 = cpu.X, y0 = cpu.Y;
            bool x8 = cpu.X8;
            int u = x0;
            int hpHi = (c.R8(c.Abs(0x3BF5) + u) + 1) & 0xFF;
            int product = c.Multiply(c.R8(c.Abs(0x3B18) + u), hpHi);
            int maxHi = x8 ? (c.R8(c.Abs(0x3C1D) + u) + 1) & 0xFF : (c.R16(c.Abs(0x3C1D) + u) + 1) & 0xFFFF;
            var (q, _) = c.Divide(product, maxHi & 0xFF);
            if (cpu.M8) c.W8(c.Dp(0xE8), q); else c.W16(c.Dp(0xE8), q);
            cpu.SetP(cpu.P & ~MF);
            cpu.A = MulFrac(c, c.R16(c.Dp(0xF0)));
            cpu.A = 5;
            cpu.X = cpu.Ix(u);
            ShiftRatio(c);
            int f0 = (cpu.A + 1) & 0xFFFF;
            c.W16(c.Dp(0xF0), f0);
            if (f0 >= 501)
            {
                int len = f0 >= 1001 ? 0x5C : 0x5B;
                c.W(c.Dp(0xB7), len, x8);
                c.W16(c.Abs(0x3A28), c.R16(c.Dp(0xB4)));
                c.W16(c.Abs(0x3A2A), c.R16(c.Dp(0xB6)));
                c.Note("atma blade " + len);
            }
            cpu.SetP(p0);
            cpu.A = f0;
            cpu.X = x0;
            cpu.Y = y0;
            return true;
        }

        // Get the First Valid Target in +A: Y = the highest unit whose bit ($3018) is in A, else $FE; X and P kept
        static bool FirstTarget(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int a = cpu.A & 0xFFFF, x = 0x12;
            while (true)
            {
                if ((c.R16(c.Abs(0x3018) + x) & a) != 0) break;
                x = (x - 2) & 0xFF;
                if ((x & 0x80) != 0) break;
            }
            cpu.Y = x;
            cpu.SetNZ(cpu.X, cpu.X8);
            return true;
        }

        // Get Bit Mask and Byte Number: A = 1 << (A & 7), X = A / 8 (with the carry in); Y kept
        static bool BitMask(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int a = cpu.A & 0xFF, carry = cpu.Has(C) ? 0x80 : 0;
            int x = ((carry | a >> 1) >> 2) & 0xFF;
            cpu.X = cpu.X8 ? x : (cpu.A & 0xFF00) | x;
            cpu.A = (cpu.A & 0xFF00) | (1 << (a & 7));
            cpu.Flag(C, false);
            cpu.SetNZ(cpu.Y, cpu.X8);
            return true;
        }
    }
}
