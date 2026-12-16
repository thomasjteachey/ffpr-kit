using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Battle.Function;
using Last.Defaine.Master;
using Last.Systems;

namespace PrKit.Ff6
{
    public sealed class SpellHitCountRule
    {
        readonly int baseHits;
        readonly int[] extraHitThresholds;
        public int RollSides { get; }

        public SpellHitCountRule(int baseHits, int rollSides, int[] extraHitThresholds)
        {
            this.baseHits = baseHits;
            RollSides = rollSides;
            this.extraHitThresholds = extraHitThresholds;
        }

        public int Hits(int roll)
        {
            int hits = baseHits;
            foreach (int threshold in extraHitThresholds)
                if (roll < threshold) hits++;
            return hits;
        }
    }

    // Function 3 uses the native magic damage calculation. During HitCalc the native loop
    // calculates every target entry and sums repeat hits on each unit before applying damage.
    // Expand targets only for that loop and keep the original target count for magic scaling.
    public static class SpellHitCounts
    {
        static IReadOnlyDictionary<int, SpellHitCountRule> rules;
        static Func<bool> enabled;
        [ThreadStatic] static Cast active;

        public sealed class Cast
        {
            internal Cast Previous;
            internal BattleActData Act;
            internal Il2CppReferenceArray<BattleUnitData> Targets;
            internal IntPtr Function;
            internal int AbilityId, Hits, Calculations;
        }

        public static void Apply(Harmony harmony, IReadOnlyDictionary<int, SpellHitCountRule> hitRules, Func<bool> on)
        {
            if (hitRules.Count == 0) return;
            if (!Hooks.Patch(harmony, typeof(BattleBasicFunction), "GetCalcInfo", typeof(SpellHitCounts), postfix: nameof(CalcInfo_Postfix)))
                return;
            if (!Hooks.Patch(harmony, typeof(BattleBasicFunction), "HitCalc", typeof(SpellHitCounts),
                prefix: nameof(HitCalc_Prefix), postfix: nameof(HitCalc_Postfix), finalizer: nameof(HitCalc_Finalizer)))
                return;
            rules = hitRules;
            enabled = on;
        }

        public static void HitCalc_Prefix(BattleBasicFunction __instance, out Cast __state)
        {
            __state = null;
            if (enabled?.Invoke() != true || !Hooks.IsA<BattleBasicFunction>(__instance) ||
                __instance.typeId != FunctionType.Magic) return;
            var act = __instance.battleActData;
            if (act == null || act.isMagicSealSword) return;
            var abilities = act.abilityList;
            if (abilities == null || abilities.Count == 0 || abilities[0] == null ||
                !rules.TryGetValue(abilities[0].Id, out var rule)) return;
            var targets = act.TargetUnitDatas;
            if (targets == null || targets.Length == 0) return;

            int hits = rule.Hits(UnityEngine.Random.Range(0, rule.RollSides));
            if (hits < 2) return;
            var repeated = new Il2CppReferenceArray<BattleUnitData>(targets.Length * hits);
            for (int hit = 0; hit < hits; hit++)
                for (int target = 0; target < targets.Length; target++)
                    repeated[hit * targets.Length + target] = targets[target];
            __state = new Cast
            {
                Previous = active, Act = act, Targets = targets, Function = __instance.Pointer,
                AbilityId = abilities[0].Id, Hits = hits
            };
            active = __state;
            act.ChangeTargetUnits(repeated);
        }

        public static void CalcInfo_Postfix(BattleBasicFunction __instance, ref CalcInfo __result)
        {
            if (active == null || active.Function != __instance.Pointer) return;
            var reflected = active.Act.ReflectUnitDatas;
            __result.targetSum = reflected != null && reflected.Length > 0 ? reflected.Length : active.Targets.Length;
            active.Calculations++;
        }

        public static void HitCalc_Postfix(BattleBasicFunction __instance, Cast __state)
        {
            if (__state == null) return;
            Restore(__state);
            if (!Harness.Active) return;
            var target = __state.Targets[0];
            var results = __instance.ICalcResultDic;
            if (target != null && results != null && results.TryGetValue(target, out var result))
                Harness.Note($"[spell hits] ability {__state.AbilityId}: {__state.Hits} strikes, {__state.Calculations} calculations, " +
                             $"targets {__state.Targets.Length}, {Harness.Who(target)} {result.GetHitType()} {result.GetValue(false)}");
        }

        public static void HitCalc_Finalizer(Cast __state)
        {
            if (__state != null) Restore(__state);
        }

        static void Restore(Cast cast)
        {
            if (active != cast) return;
            active = cast.Previous;
            cast.Act.ChangeTargetUnits(cast.Targets);
        }
    }
}
