using System;
using HarmonyLib;
using Last.Battle;

namespace PrKit
{
    // The next turn starts while a regen, poison or sap tick is still shown.
    // The remaster starts an act only in a frame where no status of any fighter is being shown (BattlePlayController.
    // SetActExectionDatas asks BattleUtility.IsStagingEnd, which asks every status's IsEnd). It ticks every 6 s and more, so nobody
    // notices. At the SNES's rate, with Haste and several fighters regenerating or poisoned, some tick is shown nearly all the time,
    // and every full gauge waits: a boss fight stood for minutes under a fast test clock and lost seconds a turn at the normal one
    // (2026-12-31). The SNES starts acts whatever ticks. Everything else that asks (the end of the battle, a tick that kills) waits as before.
    public static class TicksHoldNoTurn
    {
        static Func<bool> on = () => false;
        static bool patched, starting;
        public static int Freed;    // tests: turns' checks that found a tick shown

        public static void Patch(Harmony h, Func<bool> when)
        {
            var before = on;
            on = () => before() || when();
            if (patched) return;
            patched = true;
            new HookGroup(h, typeof(TicksHoldNoTurn), "ticks hold no turn")
                .Add(typeof(BattlePlayController), "SetActExectionDatas", prefix: nameof(Begin), finalizer: nameof(End))
                .Add(typeof(RegenerationConditionFunction), "IsEnd", postfix: nameof(Shown))
                .Add(typeof(PoisonConditionFunction), "IsEnd", postfix: nameof(Shown))
                .Add(typeof(SlipConditionFunction), "IsEnd", postfix: nameof(Shown), optional: true)
                .Apply();
        }

        // who holds the next turn back now: every status that says it is still shown, and who is moving
        public static string Blockers()
        {
            var parts = new System.Collections.Generic.List<string>();
            int n = 0;
            foreach (var u in BattlePlugManager.Instance()?.GetUnits() ?? new BattleUnitData[0])
            {
                var info = u?.BattleUnitDataInfo;
                if (info?.BattleConditionFunction == null) continue;
                string who = $"unit {n++}";
                foreach (var c in info.BattleConditionFunction)
                    if (c != null && (!c.IsEnd() || c.isVisibleDescription))
                        parts.Add($"{who} {c.ConditionType}{(c.IsEnd() ? "" : " shown")}{(c.isVisibleDescription ? $" described {c.descriptionVisibleTime:0.0}" : "")}");
#if FF6_BUILD
                if (u.GetAnimStateController()?.isAnywhereEscaping == true) parts.Add($"{who} moving away");
#endif
            }
            return parts.Count == 0 ? "nobody" : string.Join(", ", parts);
        }

        public static void Begin()
        {
            try { starting = on(); }
            catch (Exception e) { Hooks.WarnOnce("ticks-turn.on", e); }
        }

        public static void End() => starting = false;

        public static void Shown(BattleConditionFunction __instance, ref bool __result)
        {
            if (!starting || __result) return;
            try
            {
                if ((__instance?.BattleUnitData?.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0) <= 0) return;
                __result = true;
                Freed++;
            }
            catch (Exception e) { Hooks.WarnOnce("ticks-turn.shown", e); }
        }
    }
}
