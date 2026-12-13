using System;
using System.Collections.Generic;

namespace PrKit.Engine
{
    // One call of a primitive: a vanilla subroutine a mod's code calls, answered in C# because its code never ships
    // (pr/docs/one-button-porting.md, "Battle engine code"). An op leaves the registers, flags and work RAM as the
    // routine would, then the engine returns to the caller (rts or rtl, from the dialect) unless the op returned itself.
    public sealed class SnesEnginePrimitiveCall
    {
        public readonly SnesEngine Engine;
        public readonly Cpu65816 Cpu;
        public readonly SnesEngineBus Bus;
        public readonly SnesEngineRun Run;
        public SnesEnginePrimitiveSpec Spec;
        public int Address;
        public bool Returned;                 // the op pulled its own return address (it also changed the stack)

        public SnesEnginePrimitiveCall(SnesEngine engine, Cpu65816 cpu, SnesEngineBus bus, SnesEngineRun run)
        {
            Engine = engine;
            Cpu = cpu;
            Bus = bus;
            Run = run;
        }

        public int Arg(string key, int fallback = 0) => Spec != null && Spec.Args.TryGetValue(key, out int v) ? v : fallback;

        // memory: an absolute address in the data bank, a direct-page offset (bank 0), 8 or 16 bits
        public int Abs(int a16) => Cpu.DB << 16 | (a16 & 0xFFFF);
        public int Dp(int off) => (Cpu.DP + off) & 0xFFFF;
        public int R8(int a) => Bus.Read(a & 0xFFFFFF);
        public int R16(int a) => R8(a) | R8(a + 1) << 8;
        public int R(int a, bool eight) => eight ? R8(a) : R16(a);
        public void W8(int a, int v) => Bus.Write(a & 0xFFFFFF, (byte)v);
        public void W16(int a, int v) { W8(a, v); W8(a + 1, v >> 8); }
        public void W(int a, int v, bool eight) { if (eight) W8(a, v); else W16(a, v); }

        // the SNES's multiply and divide registers, as the game's code uses them
        public int Multiply(int a, int b)
        {
            W8(0x004202, a);
            W8(0x004203, b);
            return R16(0x004216);
        }

        public (int Quotient, int Remainder) Divide(int dividend, int divisor)
        {
            W16(0x004204, dividend);
            W8(0x004206, divisor);
            return (R16(0x004214), R16(0x004216));
        }

        public int Random(int index) => Engine.RandomByte(index) & 0xFF;

        // The run ends here: the calculation is complete (what follows is battle flow the PR does itself).
        public void Exit() => Run.Exited = true;

        // A note for the binding (a message shown, an action queued): the run's trace carries it.
        public void Note(string what) => Run.Trace.Add(what);
    }

    // The primitive ops by name. Game-free ops here; each game's set (its subroutines' own behaviour) in its own file.
    public static class SnesEnginePrimitives
    {
        static readonly Dictionary<string, Func<SnesEnginePrimitiveCall, bool>> ops = new Dictionary<string, Func<SnesEnginePrimitiveCall, bool>>();

        static SnesEnginePrimitives()
        {
            Add("nop", c => true);                         // returns, changes nothing
            Add("screen", c => true);                      // screen or sound code: nothing a formula reads
            Add("exit", c => { c.Exit(); return true; });  // the calculation is complete
            Add("mul8", c =>                               // A (16 bits) = A low byte * A high byte; P kept
            {
                c.Cpu.A = c.Multiply(c.Cpu.A & 0xFF, (c.Cpu.A >> 8) & 0xFF);
                return true;
            });
            Add("asl", c => Shift(c, true));                // A shifted left "n" times at the current width
            Add("lsr", c => Shift(c, false));               // A shifted right "n" times at the current width
            Add("cap", Cap);                                // CMP #v; BCC +; LDA #v (A held at most v)
            Add("cap_carry", c =>                           // BCC +; LDA #v (the caller's carry says it overflowed)
            {
                if (!c.Cpu.Has(Cpu65816.C)) return true;
                int v = c.Arg("v", 0xFF), mask = c.Cpu.M8 ? 0xFF : 0xFFFF;
                c.Cpu.A = (c.Cpu.A & ~mask) | (v & mask);
                c.Cpu.SetNZ(v & mask, c.Cpu.M8);
                return true;
            });
            SnesEnginePrimitivesFf6.Register(Add);
            SnesEnginePrimitivesFf4.Register(Add);
        }

        public static void Add(string op, Func<SnesEnginePrimitiveCall, bool> run) => ops[op] = run;

        static bool Cap(SnesEnginePrimitiveCall c)
        {
            var cpu = c.Cpu;
            int mask = cpu.M8 ? 0xFF : 0xFFFF, v = c.Arg("v", 0) & mask, a = cpu.A & mask;
            cpu.Flag(Cpu65816.C, a >= v);
            if (a < v) { cpu.SetNZ((a - v) & mask, cpu.M8); return true; }
            cpu.A = (cpu.A & ~mask) | v;
            cpu.SetNZ(v, cpu.M8);
            return true;
        }

        static bool Shift(SnesEnginePrimitiveCall c, bool left)
        {
            var cpu = c.Cpu;
            int mask = cpu.M8 ? 0xFF : 0xFFFF, top = cpu.M8 ? 0x80 : 0x8000;
            int v = cpu.A & mask;
            for (int i = c.Arg("n", 1); i > 0; i--)
            {
                cpu.Flag(Cpu65816.C, left ? (v & top) != 0 : (v & 1) != 0);
                v = left ? (v << 1) & mask : v >> 1;
            }
            cpu.A = (cpu.A & ~mask) | v;
            cpu.SetNZ(v, cpu.M8);
            return true;
        }

        public static bool Known(string op) => ops.ContainsKey(op);

        public static bool TryRun(SnesEnginePrimitiveCall call) =>
            ops.TryGetValue(call.Spec.Op, out var run) && run(call);
    }
}
