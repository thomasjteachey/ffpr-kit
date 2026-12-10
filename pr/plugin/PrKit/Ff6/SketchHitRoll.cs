using System;
using HarmonyLib;
using Last.Battle;
using Last.Data.Master;

namespace PrKit.Ff6
{
    public static class SketchHitRoll
    {
        static Func<BattleUnitData, Monster, double?> chance;
        static Action<BattleUnitData> onHit;
        static readonly Random random = new Random();
        [ThreadStatic] static BattleUnitData actor;
        [ThreadStatic] static double probability;

        public static void Apply(Harmony harmony, Func<BattleUnitData, Monster, double?> chooseChance,
            Action<BattleUnitData> hit = null)
        {
            chance = chooseChance;
            onHit = hit;
            Hooks.Patch(harmony, typeof(Serial.FF6.Calc.UniqueUpdateParameterProvider), "IsResistanceSketch",
                typeof(SketchHitRoll), postfix: nameof(Resistance_Postfix));
            Hooks.Patch(harmony, typeof(global::CommonUtility), "GetRandPlus", typeof(SketchHitRoll),
                postfix: nameof(Random_Postfix), args: new[] { typeof(int) });
        }

        public static void Resistance_Postfix(BattleUnitData unitData, Monster monster, bool __result)
        {
            actor = null;
            if (__result || unitData == null || monster == null) return;
            try
            {
                // Resistance receives the target. The running action carries the Sketch user.
                var execution = BattlePlugManager.Instance()?.BattleActExection;
                var action = execution?.GetActFunction()?.BattleActData ?? execution?.InStagingBattleActData;
                var caster = action?.AttackUnitData;
                if (caster == null) return;
                var chosen = chance(caster, monster);
                if (!chosen.HasValue) return;
                probability = Math.Clamp(chosen.Value, 0, 1);
                actor = caster;
            }
            catch (Exception error) { Hooks.WarnOnce("SketchHitRoll.Resistance", error); }
        }

        // The native hit calculation compares this roll with its threshold after checking resistance.
        public static void Random_Postfix(int max, ref int __result)
        {
            if (actor == null || max != 100) return;
            var caster = actor;
            actor = null;
            bool hit = random.NextDouble() < probability;
            __result = hit ? int.MinValue : int.MaxValue;
            if (!hit || onHit == null) return;
            try { onHit(caster); }
            catch (Exception error) { Hooks.WarnOnce("SketchHitRoll.Hit", error); }
        }
    }
}
