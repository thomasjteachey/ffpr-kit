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

        // --- skipmoves: a scene's walk that never ends in a headless run -------------------------------------
        // A puppet core's Move / MoveTo / PlayAnim (Last.Interpreter.Instructions.Puppet) starts a walk or a one-shot
        // animation and the core waits until it ends. In a test run some never do (Zozo's sc_e_0307_1: four NPCs
        // walking off at op 792, then Celes's blink at op 819, with graphics on or off), so the scene stalls at its
        // ExecPuppet. `skipmoves all` ends every one as it starts (the entity stays where it is, the animation isn't
        // played); `skipmoves hidden` only a hidden (or gone) entity's; `skipmoves off`.
        // Patched on first use, in a harness run only; each skip is logged (entity, shown or hidden, script, address).
        static int skipMode;            // 0 off, 1 hidden, 2 all
        static bool movesPatched;
        static int movesSkipped, movesSeen;
        static string lastSkip = "";

        public static string SkipMoves(string[] a)
        {
            if (a.Length == 0) return $"skipmoves: {(skipMode == 0 ? "off" : skipMode == 1 ? "hidden" : "all")}, {movesSeen} walks started, {movesSkipped} skipped{(lastSkip.Length > 0 ? "; last " + lastSkip : "")}";
            int mode = a[0] == "off" ? 0 : a[0] == "hidden" ? 1 : a[0] == "all" ? 2 : -1;
            if (mode < 0) return "error: skipmoves [hidden|all|off]";
            if (mode > 0 && !movesPatched)
            {
                if (!Harness.Active) return "error: skipmoves is for harness runs";
                var h = new HarmonyLib.Harmony("prkit.harness.skipmoves");
                foreach (var name in new[] { "Move", "MoveTo", "PlayAnim" })
                {
                    var m = HarmonyLib.AccessTools.Method(typeof(Last.Interpreter.Instructions.Puppet), name);
                    if (m == null) return $"error: no Puppet.{name}";
                    h.Patch(m, prefix: new HarmonyLib.HarmonyMethod(typeof(InterpreterCores), nameof(Move_Prefix)));
                }
                movesPatched = true;
            }
            skipMode = mode;
            return $"skipmoves: {a[0]} ({movesSkipped} skipped so far)";
        }

        public static bool Move_Prefix(Last.Interpreter.PuppetCore pc, ref int __result)
        {
            if (skipMode == 0 || !Harness.Active || pc == null) return true;
            movesSeen++;
            bool shown = false;
            try { var e = pc.entity; shown = e != null && e.gameObject != null && e.gameObject.activeInHierarchy; } catch { }
            if (skipMode == 1 && shown) return true;
            movesSkipped++;
            string script = "";
            try { script = Last.Interpreter.Integrator.Instance?.scriptName ?? ""; } catch { }
            string what = pc.currentInstruction?.mnemonic ?? "Move";
            lastSkip = $"{what} of entity {pc.entityID} ({(shown ? "shown" : "hidden")}) in {script} at {pc.programCounter?.currentAddress}";
            Kit.Info("[harness] skipmoves: ended a " + lastSkip);
            __result = Last.Interpreter.Core.Next;
            return false;
        }
    }
}
#endif
