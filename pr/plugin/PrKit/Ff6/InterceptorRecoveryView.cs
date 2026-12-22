using System;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Systems;

namespace PrKit.Ff6
{
    public static class InterceptorRecoveryView
    {
        public static bool Apply(Harmony harmony) =>
            Hooks.Patch(harmony, typeof(BattleBasicFunction), "CreateDamageView", typeof(InterceptorRecoveryView),
                        prefix: nameof(CreateDamageView_Prefix),
                        args: new[] { typeof(BattleUnitData), typeof(int), typeof(HitType), typeof(bool) });

        // The PR turns a recovery popup into a miss if the target still carries a dog block from
        // a prior act. Its popup code already clears the flag on nonphysical acts, but still
        // displays the miss. Clear it before selecting the popup instead.
        public static void CreateDamageView_Prefix(BattleBasicFunction __instance, BattleUnitData __0, HitType __2, bool __3)
        {
            // The native view treats both recovery hit types as healing even when its recovery argument is false.
            if (!__3 && __2 != HitType.Recovery && __2 != HitType.MPRecovery) return;
            try
            {
                var conditions = __0?.BattleUnitDataInfo?.BattleConditionFunction;
                if (conditions == null) return;
                foreach (var condition in conditions)
                {
                    var interceptor = condition?.TryCast<WildFangConditionFunction>();
                    if (interceptor == null || !interceptor.IsDefendInvoked()) continue;

                    var abilities = __instance.battleActData?.abilityList;
                    var ability = abilities != null && abilities.Count > 0 ? abilities[0] : null;
                    if (AbilityUtility.GetForAiType(ability) == 1) return;

                    interceptor.ResetDefendInvoked();
                    Hooks.NoteOnce("interceptor-recovery-view",
                        () => "[interceptor] cleared a stale block before displaying recovery");
                    return;
                }
            }
            catch (Exception e) { Hooks.WarnOnce(nameof(InterceptorRecoveryView), e); }
        }
    }
}
