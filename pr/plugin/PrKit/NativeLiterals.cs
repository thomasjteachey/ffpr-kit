using System;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.InteropServices;

namespace PrKit
{
    // Changes a number the compiler wrote straight into a game method's machine code (`cmp ebx, 9999`), which neither the
    // master data nor a Harmony hook can reach: a postfix only sees the result after the limit was applied.
    //
    // The method's extent comes from the module's own unwind table (RtlLookupFunctionEntry, chained parts included), so
    // nothing outside the method is read or written. The caller says how often the number stands there; any other count
    // (another game version, another reading of the number) leaves the code alone. A second Set moves the same places on
    // to a new number. Harmony's detour only takes the method's first bytes, so a hooked method works too.
    // Set numbers while the code is not running: at load, not in a hook of the method itself.
    public static unsafe class NativeLiterals
    {
        const uint ExecuteReadWrite = 0x40;
        const int ChainInfo = 4, MaxSize = 1 << 20, HookBytes = 16;

        [StructLayout(LayoutKind.Sequential)]
        struct RuntimeFunction { public uint Begin, End, Unwind; }

        [DllImport("kernel32.dll")]
        static extern RuntimeFunction* RtlLookupFunctionEntry(ulong pc, out ulong imageBase, IntPtr history);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool VirtualProtect(IntPtr at, nuint size, uint protect, out uint old);
        [DllImport("kernel32.dll")]
        static extern bool FlushInstructionCache(IntPtr process, IntPtr at, nuint size);
        [DllImport("kernel32.dll")]
        static extern IntPtr GetCurrentProcess();

        static readonly Dictionary<(MethodBase, int), List<IntPtr>> found = new();

        // The places `original` stands at in the method, or null with the reason. Changes nothing.
        public static IReadOnlyList<IntPtr> Find(MethodBase method, int original, int count, out string why)
        {
            why = null;
            if (method == null) { why = "no such method"; return null; }
            string name = $"{method.DeclaringType?.Name}.{method.Name}";
            if (found.TryGetValue((method, original), out var known)) return known;
            try
            {
                var code = (byte*)Hooks.NativeCode(method);
                if (code == null) { why = $"{name}: no machine code"; return null; }
                int shared = Hooks.SharedBy(method);
                if (shared > 1) { why = $"{name}: {shared} methods share its machine code"; return null; }
                int size = Size(code);
                if (size <= HookBytes) { why = $"{name}: its extent is unknown"; return null; }
                var at = new List<IntPtr>();
                for (int i = HookBytes; i + 4 <= size; i++)
                    if (*(int*)(code + i) == original) { at.Add((IntPtr)(code + i)); i += 3; }
                if (at.Count != count) { why = $"{name}: {original} stands there {at.Count}x, not {count}x"; return null; }
                return found[(method, original)] = at;
            }
            catch (Exception e) { why = $"{name}: {e.Message}"; return null; }
        }

        // Writes `value` wherever `original` stood. Null when done, else the reason.
        public static string Set(MethodBase method, int original, int value, int count)
        {
            var at = Find(method, original, count, out var why);
            if (at == null) return why;
            foreach (var p in at)
            {
                if (*(int*)p == value) continue;
                if (!VirtualProtect(p, 4, ExecuteReadWrite, out uint old))
                    return $"{method.DeclaringType?.Name}.{method.Name}: the code can't be written (error {Marshal.GetLastWin32Error()})";
                *(int*)p = value;
                VirtualProtect(p, 4, old, out _);
                FlushInstructionCache(GetCurrentProcess(), p, 4);
            }
            return null;
        }

        // A method's size: its unwind entry and the ones after it that are chained back to it.
        static int Size(byte* code)
        {
            byte* pc = code;
            while (pc - code < MaxSize)
            {
                var entry = RtlLookupFunctionEntry((ulong)pc, out ulong image, IntPtr.Zero);
                if (entry == null || (byte*)image + First(entry, image)->Begin != code) break;
                pc = (byte*)image + entry->End;
            }
            return (int)(pc - code);
        }

        static RuntimeFunction* First(RuntimeFunction* entry, ulong image)
        {
            for (int i = 0; i < 32; i++)
            {
                byte* unwind = (byte*)image + entry->Unwind;
                if (((unwind[0] >> 3) & ChainInfo) == 0) break;
                entry = (RuntimeFunction*)(unwind + 4 + 2 * ((unwind[2] + 1) & ~1));
            }
            return entry;
        }
    }
}
