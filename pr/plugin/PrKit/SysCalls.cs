using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Interpreter;

namespace PrKit
{
    // The kit's own event-script commands: SysCall "KIT:<name> <args...>" lines that the shared event translator
    // (tools/event_translate.py) writes for engine behaviour every port needs (e.g. KIT:tiles, Ff6/FieldTiles.cs).
    // A plugin opts in to each command (Register), so a plugin that only sits beside a mod (it compiles its own copy
    // of the kit) answers none. One copy of the kit answers a name: the first to register it claims it process-wide;
    // a later registration from another plugin logs and stands down. Every other SysCall is the game's.
    //
    //   SysCalls.Register(harmony, "KIT:tiles", (args, mc) => { ...; return 0; }, () => myModActive);
    //
    // The handler gets the line's words after the name and the script's interpreter, and returns the call's result
    // (the script engine repeats a call that returns 1, as the game's own long-running calls do).
    public static class SysCalls
    {
        public delegate int Handler(string[] args, MainCore mc);

        static readonly Dictionary<string, (Handler Run, Func<bool> Active)> commands =
            new Dictionary<string, (Handler, Func<bool>)>(StringComparer.Ordinal);
        static bool patched;

        public static bool Register(Harmony h, string name, Handler run, Func<bool> active = null)
        {
            var key = "PrKit.SysCall." + name;
            var owner = AppDomain.CurrentDomain.GetData(key) as string;
            var me = typeof(SysCalls).Assembly.GetName().Name;
            if (owner != null && owner != me)
            {
                Kit.Info($"[kit] SysCall {name}: answered by {owner}, not {me}");
                return false;
            }
            AppDomain.CurrentDomain.SetData(key, me);
            commands[name] = (run, active);
            if (!patched)
            {
                var m = AccessTools.Method(typeof(Last.Interpreter.Instructions.External.Misc), "SystemCall");
                if (m == null) { Kit.Warn("[kit] no External.Misc.SystemCall: the kit's SysCalls are off"); return false; }
                patched = Hooks.Patch(h, m, typeof(SysCalls), prefix: nameof(SystemCall_Prefix));
            }
            return patched;
        }

        public static bool Has(string name) => commands.ContainsKey(name);

        public static bool SystemCall_Prefix(MainCore __0, ref int __result)
        {
            var mc = __0;
            string line;
            try
            {
                var sv = mc?.currentInstruction?.operands?.sValues;
                line = sv != null && sv.Length > 0 ? sv[0] : null;
            }
            catch { return true; }
            if (line == null || !line.StartsWith("KIT:", StringComparison.Ordinal)) return true;
            var parts = line.Split(' ', StringSplitOptions.RemoveEmptyEntries);
            if (!commands.TryGetValue(parts[0], out var c)) return true;
            try
            {
                if (c.Active != null && !c.Active()) return true;
                __result = c.Run(parts[1..], mc);
            }
            catch (Exception e)
            {
                Hooks.WarnOnce("kit-syscall-" + parts[0], e);
                __result = 0;
            }
            return false;
        }
    }
}
