using System;

namespace PrKit.Engine
{
    // FF IV's battle subroutines a mod's own code calls, answered in C# (their code never ships). Same contract as
    // SnesEnginePrimitivesFf6: each op leaves A, X, Y, P and work RAM as the SNES routine does. The dialect
    // (data/snes_engine_dialect_ff4.json) maps each routine's address to its op. FF IV's battle code keeps its
    // scratch in the data bank (7E) and the direct page (0); its random table is work RAM ($1900, filled per battle).
    public static class SnesEnginePrimitivesFf4
    {
        const int C = Cpu65816.C, V = Cpu65816.V, MF = Cpu65816.MF, XF = Cpu65816.XF;

        public static void Register(Action<string, Func<SnesEnginePrimitiveCall, bool>> add)
        {
            add("ff4.rand_xa", c => { RandXA(c); return true; });
            add("ff4.rand_fixed", RandFixed);
            add("ff4.mult8", c => { Mult8(c); return true; });
            add("ff4.mult16", c => { Mult16(c); return true; });
            add("ff4.div16", c => { Div16(c); return true; });
            add("ff4.next_obj", NextObj);
            add("ff4.add16", Add16);
            add("ff4.count_bits", CountBits);
            add("ff4.select_obj", SelectObj);
            add("ff4.add_msg", AddMsg);
            add("ff4.anti_elem", AntiElem);
            add("ff4.dmg_mult", DamageMultiplier);
            add("ff4.dmg_ptr", DamagePointer);
        }

        // ADC on 16 bits with the carry in; sets C and V as the CPU does (no N/Z: callers set those)
        static int Adc16(Cpu65816 cpu, int a, int b)
        {
            int r = a + b + (cpu.Has(C) ? 1 : 0);
            cpu.Flag(V, (~(a ^ b) & (a ^ r) & 0x8000) != 0);
            cpu.Flag(C, r > 0xFFFF);
            return r & 0xFFFF;
        }

        static int Sbc16(Cpu65816 cpu, int a, int b)
        {
            int r = a - b - (cpu.Has(C) ? 0 : 1);
            cpu.Flag(V, ((a ^ b) & (a ^ r) & 0x8000) != 0);
            cpu.Flag(C, r >= 0);
            return r & 0xFFFF;
        }

        static void Ror16(SnesEnginePrimitiveCall c, int a)
        {
            int v = c.R16(a);
            bool cin = c.Cpu.Has(C);
            c.Cpu.Flag(C, (v & 1) != 0);
            c.W16(a, v >> 1 | (cin ? 0x8000 : 0));
        }

        static void Rol16(SnesEnginePrimitiveCall c, int a)
        {
            int v = c.R16(a);
            bool cin = c.Cpu.Has(C);
            c.Cpu.Flag(C, (v & 0x8000) != 0);
            c.W16(a, (v << 1 | (cin ? 1 : 0)) & 0xFFFF);
        }

        // shorta0: TDC (A = D, N/Z from it), then SEP #$20
        static void ShortA0(Cpu65816 cpu)
        {
            cpu.A = cpu.DP & 0xFFFF;
            cpu.SetNZ(cpu.A, false);
            cpu.P |= MF;
        }

        // Mult8 (+$e3 = $df * $e1, high word at $394d): the SNES's shift-and-add loop, run as written
        static void Mult8(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            c.W(c.Dp(0xE0), 0, cpu.M8);
            c.W(c.Dp(0xE2), 0, cpu.M8);
            c.W16(c.Dp(0xE3), 0);
            c.W16(c.Abs(0x394D), 0);
            for (int i = 0; i < 16; i++)
            {
                Ror16(c, c.Dp(0xE1));
                if (cpu.Has(C))
                {
                    cpu.Flag(C, false);
                    cpu.A = Adc16(cpu, c.R16(c.Dp(0xDF)), c.R16(c.Abs(0x394D)));
                    c.W16(c.Abs(0x394D), cpu.A);
                }
                Ror16(c, c.Abs(0x394D));
                Ror16(c, c.Dp(0xE3));
            }
            cpu.X = 0;
            ShortA0(cpu);
        }

        // Mult16 (+++$3941 = +$393d * +$393f)
        static void Mult16(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            c.W16(c.Abs(0x3941), 0);
            c.W16(c.Abs(0x3943), 0);
            for (int i = 0; i < 16; i++)
            {
                Ror16(c, c.Abs(0x393F));
                if (cpu.Has(C))
                {
                    cpu.Flag(C, false);
                    cpu.A = Adc16(cpu, c.R16(c.Abs(0x393D)), c.R16(c.Abs(0x3943)));
                    c.W16(c.Abs(0x3943), cpu.A);
                }
                Ror16(c, c.Abs(0x3943));
                Ror16(c, c.Abs(0x3941));
            }
            cpu.X = 0;
            ShortA0(cpu);
        }

        // Div16: the quotient in $3949, the remainder in $394b (+$3945 / +$3947; nothing when either is 0)
        static void Div16(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int n = c.Abs(0x3945), d = c.Abs(0x3947), q = c.Abs(0x3949), r = c.Abs(0x394B);
            c.W16(q, 0);
            c.W16(r, 0);
            if (c.R16(n) != 0 && c.R16(d) != 0)
            {
                cpu.Flag(C, false);
                for (int i = 0; i < 16; i++)
                {
                    Rol16(c, n);
                    Rol16(c, r);
                    cpu.Flag(C, true);
                    cpu.A = Sbc16(cpu, c.R16(r), c.R16(d));
                    c.W16(r, cpu.A);
                    if (!cpu.Has(C))
                    {
                        cpu.A = Adc16(cpu, c.R16(r), c.R16(d));
                        c.W16(r, cpu.A);
                        cpu.Flag(C, false);
                    }
                    Rol16(c, q);
                }
                cpu.X = 0;
            }
            ShortA0(cpu);
        }

        // RandXA: a random number X..A (8 bits) from the work-RAM table at $1900, its index at $97. SEP #$10 on entry
        // drops X's and Y's high bytes; REP #$10 on the way out.
        static void RandXA(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            cpu.X &= 0xFF;
            cpu.Y &= 0xFF;
            int lo = cpu.X, a = cpu.A & 0xFF, b = cpu.A & 0xFF00;
            c.W8(c.Dp(0x96), lo);
            if (lo == 0xFF) { cpu.SetNZ(0, true); cpu.Flag(C, true); }
            else if (a == 0 || a == lo) { cpu.SetNZ(0, true); cpu.Flag(C, true); }
            else
            {
                int idx = c.R8(c.Dp(0x97));
                cpu.X = idx;
                int r = (a - lo) & 0xFF;                    // SEC; SBC $96 (V kept), then CMP #$FF
                cpu.Flag(V, ((a ^ lo) & (a ^ r) & 0x80) != 0);
                int span = r;
                cpu.Flag(C, span == 0xFF);
                if (span == 0xFF)
                {
                    int v = c.R8(c.Abs(0x1900 + idx));
                    cpu.A = b | v;
                    cpu.SetNZ(v, true);
                }
                else
                {
                    c.W8(c.Abs(0x3947), span + 1);
                    c.W8(c.Abs(0x3948), 0);
                    int v = c.R8(c.Abs(0x1900 + idx));
                    c.W8(c.Abs(0x3945), v);
                    cpu.X = v;
                    cpu.P &= ~XF;
                    Div16(c);                               // X = 0, A = 0, M set
                    int rest = c.R8(c.Abs(0x394B)), add = c.R8(c.Dp(0x96));
                    int sum = rest + add;
                    cpu.Flag(V, (~(rest ^ add) & (rest ^ sum) & 0x80) != 0);
                    cpu.Flag(C, sum > 0xFF);
                    cpu.A = (cpu.A & 0xFF00) | (sum & 0xFF);
                    int i = (idx + 1) & 0xFF;
                    c.W8(c.Dp(0x97), i);
                    cpu.SetNZ(i, true);
                }
            }
            cpu.P &= ~XF;
        }

        // Rand (0..A): TDC; TAX (or LDX #0); LDA #a; JSR RandXA. Args: "a" (the top value), "x" (the bottom).
        static bool RandFixed(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            cpu.A = cpu.DP & 0xFFFF;
            cpu.A = (cpu.A & 0xFF00) | c.Arg("a", 0xFF);
            cpu.X = c.Arg("x", 0);
            RandXA(c);
            return true;
        }

        // NextObj: X += $80 (LONGA; TXA; CLC; ADC #$0080; TAX; shorta0)
        static bool NextObj(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            cpu.Flag(C, false);
            int v = Adc16(cpu, cpu.X, 0x80);
            cpu.X = cpu.X8 ? v & 0xFF : v;
            ShortA0(cpu);
            return true;
        }

        // Add16: +++$395a = +$3956 + +$3958 (the carry in $395c), shorta0
        static bool Add16(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            cpu.Flag(C, false);
            c.W16(c.Abs(0x395A), Adc16(cpu, c.R16(c.Abs(0x3956)), c.R16(c.Abs(0x3958))));
            c.W16(c.Abs(0x395C), Adc16(cpu, 0, 0));
            ShortA0(cpu);
            return true;
        }

        // CountBits: X = the set bits of A, shifted out with ASL eight times; Y = 0
        static bool CountBits(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int mask = cpu.M8 ? 0xFF : 0xFFFF, top = cpu.M8 ? 0x80 : 0x8000, v = cpu.A & mask, n = 0;
            for (int i = 0; i < 8; i++)
            {
                bool bit = (v & top) != 0;
                cpu.Flag(C, bit);
                v = (v << 1) & mask;
                if (bit) n++;
            }
            cpu.A = (cpu.A & ~mask) | v;
            cpu.X = n;
            cpu.Y = 0;
            cpu.SetNZ(0, true);
            return true;
        }

        // SelectObj: A = a character/monster id; its pointers to properties ($a6), timers ($3530), equipment ($3532),
        // commands ($3534) and spell list ($3536), each from Mult8/Mult16 as the game computes them
        static bool SelectObj(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int id = cpu.A & 0xFF;
            c.W8(c.Abs(0x352F), id);
            foreach (var (size, at) in new[] { (0x80, c.Dp(0xA6)), (0x15, c.Abs(0x3530)), (0x37, c.Abs(0x3532)), (0x1C, c.Abs(0x3534)) })
            {
                c.W8(c.Dp(0xDF), id);
                c.W8(c.Dp(0xE1), size);
                Mult8(c);
                c.W(at, c.R16(c.Dp(0xE3)), cpu.X8);
            }
            cpu.X = id;
            c.W(c.Abs(0x393D), id, cpu.X8);
            c.W(c.Abs(0x393F), 0x0120, cpu.X8);
            Mult16(c);
            int sp = cpu.X8 ? c.R8(c.Abs(0x3941)) : c.R16(c.Abs(0x3941));
            cpu.X = sp;
            c.W(c.Abs(0x3536), sp, cpu.X8);
            cpu.SetNZ(sp, cpu.X8);
            return true;
        }

        // AddMsg: a "display text, battle message" pair into the graphics script at "at"
        static bool AddMsg(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int at = c.Abs(c.Arg("at", 0x33C2));
            c.W8(at, 0xF8);
            c.W8(at + 1, 0x03);
            cpu.A = (cpu.A & 0xFF00) | 0x03;
            cpu.SetNZ(0x03, true);
            return true;
        }

        // GetAntiElem: holy/ice of A moved to darkness/fire ($aa), ORed with darkness/fire of $a9 moved to holy/ice
        static bool AntiElem(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int aa = (cpu.A & 0x12) >> 1;
            c.W8(c.Dp(0xAA), aa);
            int v = ((c.R8(c.Dp(0xA9)) & 0x09) << 1) | aa;
            cpu.Flag(C, false);
            cpu.A = (cpu.A & 0xFF00) | v;
            cpu.SetNZ(v, true);
            return true;
        }

        // ApplyDmgMult: +$a4 times A (0 clears it, 1 halves it; Z from the caller's load picks the first case)
        static bool DamageMultiplier(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            if (cpu.Has(Cpu65816.Z))
            {
                c.W8(c.Dp(0xA4), 0);
                c.W8(c.Dp(0xA5), 0);
                return true;
            }
            int a = cpu.A & 0xFF;
            cpu.Flag(C, (a & 1) != 0);
            a >>= 1;
            cpu.A = (cpu.A & 0xFF00) | a;
            if (a == 0)
            {
                int hi = c.R8(c.Dp(0xA5)), lo = c.R8(c.Dp(0xA4));
                c.W8(c.Dp(0xA5), hi >> 1);
                int r = lo >> 1 | (hi & 1) << 7;
                cpu.Flag(C, (lo & 1) != 0);
                c.W8(c.Dp(0xA4), r);
                cpu.SetNZ(r, true);
                return true;
            }
            cpu.X = cpu.X8 ? a : cpu.A & 0xFFFF;                   // TAX (16-bit X takes B too)
            c.W(c.Abs(0x393D), cpu.X, cpu.X8);
            int m = cpu.X8 ? c.R8(c.Dp(0xA4)) : c.R16(c.Dp(0xA4));
            c.W(c.Abs(0x393F), m, cpu.X8);
            Mult16(c);
            int r16 = cpu.X8 ? c.R8(c.Abs(0x3941)) : c.R16(c.Abs(0x3941));
            cpu.X = r16;
            c.W(c.Dp(0xA4), r16, cpu.X8);
            cpu.SetNZ(r16, cpu.X8);
            return true;
        }

        // GetDmgPtr: $a9 = A; X = the damage buffer slot (monsters $80+n are slot 5+n) * 2
        static bool DamagePointer(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int a = cpu.A & 0xFF;
            c.W8(c.Dp(0xA9), a);
            if ((a & 0x80) != 0)
            {
                a &= 0x7F;
                int s = a + 5;
                cpu.Flag(V, false);
                a = s & 0xFF;
            }
            cpu.Flag(C, (a & 0x80) != 0);
            a = (a << 1) & 0xFF;
            cpu.A = (cpu.A & 0xFF00) | a;
            cpu.X = cpu.X8 ? a : cpu.A & 0xFFFF;
            cpu.SetNZ(cpu.X, cpu.X8);
            return true;
        }
    }
}
