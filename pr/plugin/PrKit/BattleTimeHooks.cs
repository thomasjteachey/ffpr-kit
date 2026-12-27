using System;
using HarmonyLib;
using Last.Battle;
using UnityEngine;

namespace PrKit
{
    public enum BattleTimePart { Gauge, Chant, Conditions, Escape }

    // Installs the engine gates. The caller decides which frames to hold.
    public static class BattleTimeHooks
    {
        public const string HeldFrameKey = "pr.battle.timeHeldFrame";
        public static bool IsHeldFrame(int frame) => AppDomain.CurrentDomain.GetData(HeldFrameKey) is int held && held == frame;

        // The installing plugin's hold test, shared in the AppDomain so another plugin's own battle clock (a turn-start
        // delay, a status clock) can ask whether time is held now. Every plugin compiles its own copy of this class.
        public const string HoldKey = "pr.battle.timeHold";

        // A battle mode can allow the clock to run through every installed hold. The delegate
        // crosses plugin assembly boundaries in the same way as the hold test.
        const string RunKey = "pr.battle.timeRun";

        public static void RunWhile(Func<bool> test) => AppDomain.CurrentDomain.SetData(RunKey, test);

        internal static bool RunRequested()
        {
            if (AppDomain.CurrentDomain.GetData(RunKey) is not Func<bool> test) return false;
            try { return test(); }
            catch (Exception e) { Hooks.WarnOnce("battle-time.run", e); return false; }
        }

        // Time is held this frame: the hold test when a plugin installed one, else whether the last frame or this one was
        // held (a plugin built before HoldKey existed writes only HeldFrameKey).
        public static bool TimeHeld()
        {
            if (RunRequested()) return false;
            var d = AppDomain.CurrentDomain;
            if (d.GetData(HoldKey) is Func<bool> test)
            {
                try { return test(); }
                catch (Exception e) { Hooks.WarnOnce("battle-time.hold", e); return false; }
            }
            int f = Time.frameCount;
            return IsHeldFrame(f) || IsHeldFrame(f - 1);
        }

        static Func<bool> hold;
        static Action<BattleTimePart> onHeld;

        public static (int Gauges, bool Chants, bool Conditions, bool Escape) Apply(
            Harmony h, Func<bool> shouldHold, Action<BattleTimePart> count,
            bool sharedProgress = false, bool holdEscape = false, int chantPriority = Priority.First)
        {
            hold = shouldHold ?? throw new ArgumentNullException(nameof(shouldHold));
            onHeld = count;
            AppDomain.CurrentDomain.SetData(HoldKey, shouldHold);
            var ff6 = Hooks.TypeByName("Last.Battle.BattleProgressATBFF6");
            int gauges = PatchGauge(h, ff6);
            if (sharedProgress)
            {
                // BattleProgressATB.ATBCalc is abstract (no code in any game): FF0's and FF6's overrides do the counting
                gauges += PatchGauge(h, Hooks.TypeByName("Last.Battle.BattleProgressATBFF0"));
            }
            bool chants = Hooks.Patch(h, AccessTools.Method(typeof(BattleProgressATB), "UpdateChantTime"), typeof(BattleTimeHooks),
                                      prefix: nameof(ChantPrefix), priority: chantPriority);
            bool conditions = Hooks.Patch(h, AccessTools.Method(typeof(BattleConditionController), "Update"), typeof(BattleTimeHooks),
                                          prefix: nameof(ConditionsPrefix), priority: Priority.First);
            bool escape = holdEscape && Hooks.Patch(h, AccessTools.Method(typeof(BattleProgressATB), "UpdateEscape"), typeof(BattleTimeHooks),
                                                  prefix: nameof(EscapePrefix), priority: Priority.First);
            return (gauges, chants, conditions, escape);
        }

        static int PatchGauge(Harmony h, Type progress)
        {
            var method = progress == null ? null : AccessTools.DeclaredMethod(progress, "ATBCalc");
            return method != null && Hooks.Patch(h, method, typeof(BattleTimeHooks), postfix: nameof(GaugePostfix),
                                                priority: Priority.Last) ? 1 : 0;
        }

        static bool ShouldSkip(BattleTimePart part)
        {
            try
            {
                if (hold?.Invoke() != true || RunRequested()) return false;
                if (part == BattleTimePart.Conditions)
                    AppDomain.CurrentDomain.SetData(HeldFrameKey, Time.frameCount);
                onHeld?.Invoke(part);
                return true;
            }
            catch (Exception e) { Hooks.WarnOnce($"battle-time.{part}", e); return false; }
        }

        public static void GaugePostfix(BattleUnitData __0, ref float __result)
        {
            if (__result > 0f && __0 != null && ShouldSkip(BattleTimePart.Gauge)) __result = 0f;
        }
        public static bool ChantPrefix() => !ShouldSkip(BattleTimePart.Chant);
        public static bool ConditionsPrefix() => !ShouldSkip(BattleTimePart.Conditions);
        public static bool EscapePrefix() => !ShouldSkip(BattleTimePart.Escape);
    }
}
