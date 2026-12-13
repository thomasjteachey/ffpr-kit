#if FF4_BUILD || FF5_BUILD || FF6_BUILD   // test-only harness parts: the SNES-era games' builds
using System;
using System.Collections.Generic;
using System.Linq;

namespace PrKit
{
    // The script interpreter's running cores (Last.Interpreter, every PR): where a scene waits, and ending them all.
    // Test harness commands use it to say why a scene hangs and to get the game back without losing the run.
    public static class InterpreterCores
    {
        // each core with its instruction: "core N main at PC: Mnemonic [ints] strings"; brief: the main and puppet cores only
        public static string Describe(bool brief)
        {
            var parts = new List<string>();
            try
            {
                var integ = Last.Interpreter.Integrator.Instance;
                if (integ?.cores == null) return "no interpreter";
                foreach (var c in integ.cores)
                {
                    var ins = c?.currentInstruction;
                    if (c == null || ins == null || (brief && c.type != 1 && c.type != 2)) continue;   // main, puppets
                    var sv = string.Join(",", ins.operands?.sValues ?? new string[0]).Trim(',');
                    var iv = ins.operands?.iValues == null ? "" : string.Join(",", ins.operands.iValues.Take(4));
                    parts.Add($"core {c.coreID}{(c.type == 1 ? " main" : c.type == 2 ? " puppet" : $" type {c.type}")} at " +
                              $"{c.programCounter?.currentAddress}: {ins.mnemonic} [{iv}]{(sv.Length > 0 ? " " + sv : "")}");
                }
            }
            catch (Exception e) { parts.Add("cores: " + e.Message); }
            return parts.Count == 0 ? "no core runs" : string.Join(" | ", parts);
        }

        // end every running script (Integrator.ExitAll), not during a battle (its script waits for the battle):
        // what was ended and where it waited, or why nothing was
        public static string EndAll()
        {
            var integ = Last.Interpreter.Integrator.Instance;
            if (integ == null || !MapScripts.MainCoreAlive(integ)) return "no script running";
            var bm = Last.Battle.BattlePlugManager.Instance();
            if (bm != null && bm.IsBattle()) return "in a battle: not ended (its script waits for the battle; killall ends that)";
            string where = Describe(true), name = integ.scriptName;
            integ.ExitAll();
            return $"ended {name} (it waited at: {where})";
        }
    }
}
#endif
