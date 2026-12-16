using System;
using HarmonyLib;
using Last.Battle;

namespace PrKit
{
    // The common executor starts actions here after targeting and the preparatory wait.
    // Observe the act at execution, including AI and interrupts, without touching its queue.
    public static class BattleActionEvents
    {
        const string ServiceKey = "pr.battle.action-events.v1";
        static event Action<BattleActData> Started;
        static event Action<BattleActData, int> MpSpent;

        public static bool Observe(Harmony harmony, Action<BattleActData> observer, Action<BattleActData, int> mpObserver)
        {
            if (observer == null) throw new ArgumentNullException(nameof(observer));
            var domain = AppDomain.CurrentDomain;
            lock (domain)
            {
                if (domain.GetData(ServiceKey) is not Action<Action<BattleActData>, Action<BattleActData, int>> subscribe)
                {
                    if (!Hooks.Patch(harmony, typeof(BattleActExection), "InitActionState", typeof(BattleActionEvents),
                        prefix: nameof(ActionStarting))) return false;
                    var useMp = AccessTools.DeclaredMethod(typeof(BattleActExection), "UseMp");
                    if (useMp != null)
                        Hooks.Patch(harmony, useMp, typeof(BattleActionEvents),
                            prefix: nameof(BeforeUseMp), postfix: nameof(AfterUseMp));
                    subscribe = (handler, mpHandler) => { Started += handler; MpSpent += mpHandler; };
                    domain.SetData(ServiceKey, subscribe);
                }
                subscribe(observer, mpObserver);
                return true;
            }
        }

        public static void ActionStarting(BattleActExection __instance)
        {
            try
            {
                var action = CurrentAct(__instance);
                if (action == null || Started == null) return;
                foreach (Action<BattleActData> observer in Started.GetInvocationList())
                {
                    try { observer(action); }
                    catch (Exception e) { Hooks.WarnOnce("battle action observer", e); }
                }
            }
            catch (Exception e) { Hooks.WarnOnce("battle action start", e); }
        }

        static BattleActData CurrentAct(BattleActExection executor) =>
#if FF4_BUILD || FF5_BUILD || FF6_BUILD
            executor.GetActFunction()?.BattleActData ??
#endif
            executor.InStagingBattleActData;

        public static void BeforeUseMp(BattleActExection __instance, out (BattleActData Act, int? Mp) __state)
        {
            __state = default;
            try
            {
                var act = __instance.InStagingBattleActData;
                __state = (act, act?.AttackUnitData?.BattleUnitDataInfo?.Parameter?.CurrentMP);
            }
            catch (Exception e) { Hooks.WarnOnce("battle MP before", e); }
        }

        public static void AfterUseMp((BattleActData Act, int? Mp) __state)
        {
            try
            {
                var (act, before) = __state;
                int? after = act?.AttackUnitData?.BattleUnitDataInfo?.Parameter?.CurrentMP;
                if (before - after is int spent && spent > 0) MpSpent?.Invoke(act, spent);
            }
            catch (Exception e) { Hooks.WarnOnce("battle MP spent", e); }
        }

        // A generated popup can precede the action's animation or come from a different
        // function (e.g. a weapon proc). Use its actual source rather than the last active act.
        public static BattleActData SourceOf(DamagePopup popup) => popup.SourceFunction?.battleActData;
    }
}
