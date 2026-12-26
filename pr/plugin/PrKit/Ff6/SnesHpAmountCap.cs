using System;
using HarmonyLib;
using Last.Battle.Function;
using Last.Data;

namespace PrKit.Ff6
{
    // An attack or heal worth a unit's HP (Pearl Wind, Exploder: the caster's current HP; Life: a share of the
    // target's max HP) changes at most 9999 HP, as every SNES hit does (C2/0C90: CMP #10000, LDA #9999). The PR caps
    // its other formulas but not these, so a monster with more HP than that goes past it: one with 50002 HP
    // casting Pearl Wind on itself moved all 50002 at once, where the SNES moves 9999.
    public static class SnesHpAmountCap
    {
        public static int Max => BattleCalcRules.MaxValue;   // 9999, or the mod's own limit (HitLimit)
        public static int Applied;
        public static string Last = "";
        static Func<bool> enabled;
        static Action<string> log;

        public static bool Apply(Harmony h, Func<bool> on, Action<string> info = null)
        {
            enabled = on;
            log = info;
            return Hooks.Patch(h, typeof(BaseValueFixedHPFunction), "Calc", typeof(SnesHpAmountCap), postfix: nameof(Amount_Postfix),
                args: new[] { typeof(CharacterParameterBase), typeof(CharacterParameterBase) });
        }

        public static void Amount_Postfix(ref int __result)
        {
            try
            {
                if (enabled?.Invoke() != true) return;
                int capped = Math.Clamp(__result, -Max, Max);
                if (capped == __result) return;
                Last = $"HP-based amount: the PR's {__result} -> {capped} (the SNES's cap)";
                __result = capped;
                if (Applied++ < 3) log?.Invoke(Last);
            }
            catch (Exception e) { Hooks.WarnOnce("SnesHpAmountCap", e); }
        }
    }
}
