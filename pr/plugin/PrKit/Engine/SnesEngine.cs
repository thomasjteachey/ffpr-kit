using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

namespace PrKit.Engine
{
    // A mod's own battle-engine routines, run as-is on the kit's 65816 core (pr/docs/one-button-porting.md,
    // "Battle engine code"). Game-free: everything game-specific is data, or a game's primitive set.
    //  - The dialect (per game, data/snes_engine_dialect_<game>.json): the mapper, battle RAM defaults, the battle RAM
    //    mirror (where each named per-unit or global value sits), the vanilla subroutines a mod's code calls that run
    //    natively here (primitives, by op name: SnesEnginePrimitives), and the calculation points: per point its SNES
    //    entry state, where each named input goes in RAM, and where each named output is read.
    //  - The package (per port, engine_vm.json, made by tools/engine_package.py): the mod's own code for the routines
    //    it changed, by SNES address, and each routine's entry (a calculation point's name, or the routine's own
    //    address with its register widths). Never a vanilla routine: a call into one that isn't a primitive stops the
    //    run (MissingRomException) and the caller keeps the PR's own result.
    public sealed class SnesEngineDialect
    {
        public string Game = "", Mapper = "hirom";
        public int UnitStride = 2;
        // the game's random table in ROM (a mod's code may read it directly): reads there are the host's random bytes
        public int RandomTableAt = -1, RandomTableLength;
        public readonly List<(int At, byte Value, int Length)> RamDefaults = new List<(int, byte, int)>();
        public readonly Dictionary<int, SnesEnginePrimitiveSpec> Primitives = new Dictionary<int, SnesEnginePrimitiveSpec>();
        public readonly Dictionary<string, SnesEngineRoutine> Routines = new Dictionary<string, SnesEngineRoutine>();
        // the battle RAM mirror: name -> where it sits; per-unit fields are indexed by the unit's index (times 1:
        // the game's own unit indexes are already byte offsets, e.g. FF6's 0, 2, .. 18)
        public readonly Dictionary<string, SnesEngineField> Fields = new Dictionary<string, SnesEngineField>();

        public static int Addr(string s) => Convert.ToInt32(s.Replace("/", "").Replace("$", ""), 16);

        public static SnesEngineDialect Load(string path)
        {
            using var doc = JsonDocument.Parse(File.ReadAllBytes(path));
            return Parse(doc.RootElement);
        }

        public static SnesEngineDialect Parse(JsonElement e)
        {
            var d = new SnesEngineDialect
            {
                Game = Str(e, "game"),
                Mapper = Str(e, "mapper", "hirom"),
            };
            if (e.TryGetProperty("unit_stride", out var us)) d.UnitStride = us.GetInt32();
            if (e.TryGetProperty("random_table", out var rt))
            {
                d.RandomTableAt = Addr(Str(rt, "at"));
                d.RandomTableLength = rt.GetProperty("length").GetInt32();
            }
            if (e.TryGetProperty("ram_defaults", out var rd))
                foreach (var x in rd.EnumerateArray())
                    d.RamDefaults.Add((Addr(Str(x, "at")), (byte)Addr(Str(x, "fill")), x.GetProperty("length").GetInt32()));
            if (e.TryGetProperty("primitives", out var pr))
                foreach (var p in pr.EnumerateObject())
                    d.Primitives[Addr(p.Name)] = SnesEnginePrimitiveSpec.Parse(p.Value);
            if (e.TryGetProperty("fields", out var fs))
                foreach (var f in fs.EnumerateObject())
                    d.Fields[f.Name] = new SnesEngineField
                    {
                        Name = f.Name,
                        At = Addr(Str(f.Value, "at")),
                        Width = f.Value.TryGetProperty("width", out var w) ? w.GetInt32() : 1,
                        PerUnit = f.Value.TryGetProperty("unit", out var u) && u.GetBoolean(),
                    };
            if (e.TryGetProperty("routines", out var rs))
                foreach (var r in rs.EnumerateObject())
                    d.Routines[r.Name] = SnesEngineRoutine.Parse(r.Name, r.Value);
            return d;
        }

        internal static string Str(JsonElement e, string key, string fallback = "") =>
            e.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() ?? fallback : fallback;
    }

    public sealed class SnesEngineField
    {
        public string Name = "";
        public int At, Width = 1;
        public bool PerUnit;
    }

    // One vanilla subroutine answered natively: the op (SnesEnginePrimitives), how it returns, its arguments.
    public sealed class SnesEnginePrimitiveSpec
    {
        public string Op = "";
        public bool Long;
        public readonly Dictionary<string, int> Args = new Dictionary<string, int>();

        public static SnesEnginePrimitiveSpec Parse(JsonElement e)
        {
            var p = new SnesEnginePrimitiveSpec { Op = SnesEngineDialect.Str(e, "op"), Long = SnesEngineDialect.Str(e, "ret", "rts") == "rtl" };
            if (e.TryGetProperty("args", out var a))
                foreach (var x in a.EnumerateObject())
                    p.Args[x.Name] = x.Value.ValueKind == JsonValueKind.Number ? x.Value.GetInt32() : SnesEngineDialect.Addr(x.Value.GetString() ?? "0");
            return p;
        }
    }

    public sealed class SnesEngineRoutine
    {
        public string Name = "", Hook = "";
        public int Vanilla, Entry, DataBank = 0x7E, DirectPage;
        public bool M8 = true, X8 = true;
        public string RegX = "", RegY = "", RegA = "";
        public readonly List<string> Stack = new List<string>();     // bytes from $03,S up (above the return address)
        public readonly List<(string Name, int At, string Index, int Width)> Inputs = new List<(string, int, string, int)>();
        public readonly List<(string Name, int At, string Index, int Width)> Outputs = new List<(string, int, string, int)>();

        public static SnesEngineRoutine Parse(string name, JsonElement e)
        {
            var r = new SnesEngineRoutine { Name = name, Hook = SnesEngineDialect.Str(e, "pr_hook") };
            r.Vanilla = SnesEngineDialect.Addr(SnesEngineDialect.Str(e, "vanilla", "0"));
            r.Entry = r.Vanilla;
            string flags = SnesEngineDialect.Str(e, "flags", "m8x8");
            r.M8 = flags.Contains("m8");
            r.X8 = flags.Contains("x8");
            r.DataBank = SnesEngineDialect.Addr(SnesEngineDialect.Str(e, "db", "7E"));
            r.DirectPage = SnesEngineDialect.Addr(SnesEngineDialect.Str(e, "dp", "0"));
            if (e.TryGetProperty("regs", out var regs))
            {
                r.RegA = SnesEngineDialect.Str(regs, "A");
                r.RegX = SnesEngineDialect.Str(regs, "X");
                r.RegY = SnesEngineDialect.Str(regs, "Y");
            }
            if (e.TryGetProperty("stack", out var st))
                foreach (var b in st.EnumerateArray()) r.Stack.Add(b.GetString() ?? "0");
            Fields(e, "inputs", r.Inputs);
            Fields(e, "outputs", r.Outputs);
            return r;
        }

        static void Fields(JsonElement e, string key, List<(string, int, string, int)> into)
        {
            if (!e.TryGetProperty(key, out var list)) return;
            foreach (var x in list.EnumerateArray())
                into.Add((SnesEngineDialect.Str(x, "name"), SnesEngineDialect.Addr(SnesEngineDialect.Str(x, "at")),
                          SnesEngineDialect.Str(x, "index"), x.TryGetProperty("width", out var w) ? w.GetInt32() : 1));
        }
    }

    // The mod's code: SNES address -> byte, from engine_vm.json ("code": [{"at": "C2399E", "hex": "A305..."}]).
    public sealed class SnesEnginePackage
    {
        public string Dialect = "";
        public readonly Dictionary<int, byte> Rom = new Dictionary<int, byte>();
        public readonly Dictionary<string, int> Entries = new Dictionary<string, int>();   // routine -> the mod's entry
        // routines that are no calculation point of the dialect: their own entry widths ("m8x16" ...) and class
        public readonly Dictionary<string, (bool M8, bool X8, string Class, string Point)> Own =
            new Dictionary<string, (bool, bool, string, string)>();

        public static SnesEnginePackage Load(string path)
        {
            using var doc = JsonDocument.Parse(File.ReadAllBytes(path));
            var e = doc.RootElement;
            var p = new SnesEnginePackage { Dialect = SnesEngineDialect.Str(e, "dialect") };
            if (e.TryGetProperty("code", out var code))
                foreach (var c in code.EnumerateArray())
                {
                    int at = SnesEngineDialect.Addr(SnesEngineDialect.Str(c, "at"));
                    string hex = SnesEngineDialect.Str(c, "hex");
                    for (int i = 0; i + 1 < hex.Length; i += 2)
                        p.Rom[at + i / 2] = Convert.ToByte(hex.Substring(i, 2), 16);
                }
            if (e.TryGetProperty("routines", out var rs))
                foreach (var r in rs.EnumerateObject())
                {
                    p.Entries[r.Name] = SnesEngineDialect.Addr(SnesEngineDialect.Str(r.Value, "entry"));
                    string flags = SnesEngineDialect.Str(r.Value, "flags");
                    if (flags.Length > 0)
                        p.Own[r.Name] = (flags.Contains("m8"), flags.Contains("x8"), SnesEngineDialect.Str(r.Value, "class"),
                                         SnesEngineDialect.Str(r.Value, "point"));
                }
            return p;
        }
    }

    // Work RAM, the multiply/divide registers, and the package's ROM bytes. Optionally notes the work RAM a run read
    // before anything wrote it and that the caller didn't fill (Filled): RAM the mirror is missing.
    public sealed class SnesEngineBus : ISnesBus
    {
        public readonly byte[] Wram;
        readonly Dictionary<int, byte> rom;
        readonly bool hirom;
        int mulA, dividend;
        int product, quotient;
        public bool[] Filled;                 // null: no read tracking
        bool[] written;
        public readonly SortedSet<int> Unfilled = new SortedSet<int>();
        public int RandomTableAt = -1, RandomTableLength;
        public Func<int, int> RandomTable;    // index -> byte, for reads of the game's random table

        public SnesEngineBus(Dictionary<int, byte> rom, string mapper, byte[] wram = null)
        {
            this.rom = rom;
            hirom = mapper != "lorom";
            Wram = wram ?? new byte[0x20000];
        }

        public void Track(bool[] filled)
        {
            Filled = filled;
            written = new bool[0x20000];
        }

        public int Canonical(int a)
        {
            int bank = a >> 16, off = a & 0xFFFF;
            if (hirom)
            {
                if (off >= 0x8000 && (bank < 0x40 || (bank >= 0x80 && bank < 0xC0))) bank = (bank & 0x3F) | 0xC0;
            }
            else if (off >= 0x8000 && bank >= 0x80 && bank < 0xFE) bank &= 0x7F;
            return bank << 16 | off;
        }

        static bool LowWram(int bank, int off) => off < 0x2000 && (bank < 0x40 || (bank >= 0x80 && bank < 0xC0));

        // the work RAM index of an address, -1 if it isn't work RAM
        public static int WramIndex(int a)
        {
            int bank = a >> 16, off = a & 0xFFFF;
            if (bank == 0x7E || bank == 0x7F) return (bank - 0x7E) << 16 | off;
            if (LowWram(bank, off)) return off;
            return -1;
        }

        public byte Read(int a)
        {
            int w = WramIndex(a);
            if (w >= 0)
            {
                if (Filled != null && !Filled[w] && !written[w]) Unfilled.Add(w);
                return Wram[w];
            }
            int bank = a >> 16, off = a & 0xFFFF;
            if ((bank < 0x40 || (bank >= 0x80 && bank < 0xC0)) && off >= 0x2000 && off < 0x8000)
            {
                switch (off)
                {
                    case 0x4214: return (byte)quotient;
                    case 0x4215: return (byte)(quotient >> 8);
                    case 0x4216: return (byte)product;
                    case 0x4217: return (byte)(product >> 8);
                }
                return 0;
            }
            int c = Canonical(a);
            if (RandomTable != null && c >= RandomTableAt && c < RandomTableAt + RandomTableLength)
                return (byte)RandomTable(c - RandomTableAt);
            if (rom.TryGetValue(c, out var v)) return v;
            throw new MissingRomException(a, "ROM byte");
        }

        public void Write(int a, byte v)
        {
            int w = WramIndex(a);
            if (w >= 0)
            {
                Wram[w] = v;
                if (written != null) written[w] = true;
                return;
            }
            switch (a & 0xFFFF)
            {
                case 0x4202: mulA = v; return;
                case 0x4203: product = mulA * v; return;
                case 0x4204: dividend = (dividend & 0xFF00) | v; return;
                case 0x4205: dividend = (dividend & 0x00FF) | v << 8; return;
                case 0x4206:
                    if (v == 0) { quotient = 0xFFFF; product = dividend; }
                    else { quotient = dividend / v; product = dividend % v; }
                    return;
            }
        }
    }

    public sealed class SnesEngineRun
    {
        public readonly Dictionary<string, int> Outputs = new Dictionary<string, int>();
        public readonly List<string> Trace = new List<string>();
        public long Steps;
        public string Error;
        public int MissingAt = -1;            // the ROM address a stopped run needed (a vanilla routine or table)
        public bool Exited;                   // the run reached a primitive that ends the calculation (op "exit")
        public SnesEngineBus Bus;
        public Cpu65816 Cpu;
        public bool Ok => Error == null;
    }

    // Where a run starts: the routine's entry, register widths and values, data bank, direct page, the stack pointer,
    // and the bytes the caller left above the return address.
    public sealed class SnesEngineEntry
    {
        public int Entry, A, X, Y, S = 0x1FF0, DataBank = 0x7E, DirectPage;
        public bool M8 = true, X8 = true, Long;
        public readonly List<int> Stack = new List<int>();
    }

    public sealed class SnesEngine
    {
        public const int MaxSteps = 200000;
        public readonly SnesEngineDialect Dialect;
        public readonly SnesEnginePackage Package;

        // The random byte a primitive hands out (0-255), given the game's random index after the primitive advanced it.
        // The PR host gives the game's own random source; a check against the SNES gives the SNES's own table.
        public Func<int, int> RandomByte = _ => Shared.Next(256);
        static readonly Random Shared = new Random();

        public SnesEngine(SnesEngineDialect dialect, SnesEnginePackage package)
        {
            Dialect = dialect;
            Package = package;
        }

        // Is this routine the mod's own (the port carries its code)?
        public bool Has(string routine) => Package.Entries.ContainsKey(routine) &&
            (Dialect.Routines.ContainsKey(routine) || Package.Own.ContainsKey(routine));

        // A fresh battle RAM: the dialect's defaults, the given named values written where the dialect's mirror puts
        // them ("level@8" = field "level" of unit 8; a global field by its name), the rest zero.
        public byte[] Mirror(IReadOnlyDictionary<string, int> values, bool[] filled = null)
        {
            var wram = new byte[0x20000];
            foreach (var (at, value, length) in Dialect.RamDefaults)
                for (int i = 0; i < length; i++) Put(wram, filled, at + i, value);
            if (values != null)
                foreach (var kv in values)
                {
                    string name = kv.Key;
                    int unit = 0, atSign = name.IndexOf('@');
                    if (atSign > 0) { int.TryParse(name.Substring(atSign + 1), out unit); name = name.Substring(0, atSign); }
                    if (!Dialect.Fields.TryGetValue(name, out var f)) continue;
                    int a = f.At + (f.PerUnit ? unit : 0);
                    for (int i = 0; i < f.Width; i++) Put(wram, filled, a + i, (byte)(kv.Value >> 8 * i));
                }
            return wram;
        }

        static void Put(byte[] wram, bool[] filled, int a, byte v)
        {
            int w = SnesEngineBus.WramIndex(a);
            if (w < 0) return;
            wram[w] = v;
            if (filled != null) filled[w] = true;
        }

        // Run a calculation point (or a routine the package carries with its own entry) with named inputs (a value or
        // an index such as "attacker"). Outputs come back by name. `wram`: the battle RAM to start from (Mirror), or a
        // fresh one with the dialect's defaults.
        public SnesEngineRun Run(string routine, IReadOnlyDictionary<string, int> values, byte[] wram = null, bool[] filled = null)
        {
            if (!Package.Entries.TryGetValue(routine, out int entry)) return Fail("the port carries no " + routine);
            int V(string name) => string.IsNullOrEmpty(name) ? 0 : int.TryParse(name, out int n) ? n : values.TryGetValue(name, out int v) ? v : 0;
            var e = new SnesEngineEntry { Entry = entry };
            wram ??= Mirror(null, filled);
            if (Dialect.Routines.TryGetValue(routine, out var r))
            {
                foreach (var (name, at, index, width) in r.Inputs)
                {
                    int a = at + V(index), v = V(name);
                    for (int i = 0; i < width; i++) Put(wram, filled, a + i, (byte)(v >> 8 * i));
                }
                e.M8 = r.M8; e.X8 = r.X8; e.DataBank = r.DataBank; e.DirectPage = r.DirectPage;
                e.A = V(r.RegA); e.X = V(r.RegX); e.Y = V(r.RegY);
                foreach (var b in r.Stack) e.Stack.Add(V(b));
            }
            else if (Package.Own.TryGetValue(routine, out var own))
            {
                e.M8 = own.M8; e.X8 = own.X8;
                e.A = V("A"); e.X = V("X"); e.Y = V("Y");
            }
            else return Fail("no routine " + routine + " in the dialect or the package");
            var run = RunAt(e, wram, filled);
            if (r != null)
                foreach (var (name, at, index, width) in r.Outputs)
                {
                    int a = SnesEngineBus.WramIndex(at + V(index));
                    if (a < 0) continue;
                    run.Outputs[name] = run.Bus.Wram[a] | (width > 1 ? run.Bus.Wram[(a + 1) & 0x1FFFF] << 8 : 0);
                }
            return run;
        }

        static SnesEngineRun Fail(string why) => new SnesEngineRun { Error = why };

        // Run from an entry state on a battle RAM until the routine returns past its entry's stack, or reaches an exit
        // primitive. The RAM is changed in place (run.Bus.Wram).
        public SnesEngineRun RunAt(SnesEngineEntry e, byte[] wram, bool[] filled = null)
        {
            var run = new SnesEngineRun();
            var bus = new SnesEngineBus(Package.Rom, Dialect.Mapper, wram)
            {
                RandomTableAt = Dialect.RandomTableAt, RandomTableLength = Dialect.RandomTableLength,
                RandomTable = Dialect.RandomTableAt >= 0 ? RandomByte : null,
            };
            if (filled != null) bus.Track(filled);
            var cpu = new Cpu65816(bus) { DB = e.DataBank, DP = e.DirectPage, S = e.S };
            cpu.SetP((e.M8 ? Cpu65816.MF : 0) | (e.X8 ? Cpu65816.XF : 0) | Cpu65816.I);
            cpu.A = e.A & 0xFFFF;
            cpu.X = e.X8 ? e.X & 0xFF : e.X & 0xFFFF;
            cpu.Y = e.X8 ? e.Y & 0xFF : e.Y & 0xFFFF;
            for (int i = e.Stack.Count - 1; i >= 0; i--) cpu.Push8(e.Stack[i]);
            int frame = cpu.S;
            if (e.Long) cpu.Push8(0xFF);
            cpu.Push16(0xFFFF);                        // the return address: the run ends when the stack comes back
            cpu.PB = e.Entry >> 16;
            cpu.PC = e.Entry & 0xFFFF;
            var call = new SnesEnginePrimitiveCall(this, cpu, bus, run);
            cpu.Trap = pc => Primitive(call, pc);
            try
            {
                while (cpu.S < frame && !run.Exited)
                {
                    cpu.Step();
                    if (cpu.Steps > MaxSteps) throw new InvalidOperationException("no return after " + MaxSteps + " steps");
                }
            }
            catch (MissingRomException m) { run.Error = m.Message; run.MissingAt = bus.Canonical(m.Address); }
            catch (Exception ex) { run.Error = ex.Message; }
            run.Steps = cpu.Steps;
            run.Bus = bus;
            run.Cpu = cpu;
            run.Outputs["A"] = cpu.A;
            run.Outputs["X"] = cpu.X;
            run.Outputs["Y"] = cpu.Y;
            run.Outputs["P"] = cpu.P;
            return run;
        }

        bool Primitive(SnesEnginePrimitiveCall call, int pc)
        {
            int at = call.Bus.Canonical(pc);
            if (!Dialect.Primitives.TryGetValue(at, out var p)) return false;
            call.Spec = p;
            call.Address = at;
            call.Returned = false;
            if (!SnesEnginePrimitives.TryRun(call))
                throw new InvalidOperationException("primitive " + p.Op + " isn't in the kit");
            call.Run.Trace.Add($"{at >> 16:X2}/{at & 0xFFFF:X4} {p.Op}");
            if (call.Run.Exited || call.Returned) return true;
            var cpu = call.Cpu;
            if (p.Long) { cpu.PC = (cpu.Pull16() + 1) & 0xFFFF; cpu.PB = cpu.Pull8(); }
            else cpu.PC = (cpu.Pull16() + 1) & 0xFFFF;
            return true;
        }
    }
}
