using System;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Management;

namespace PrKit.Ff6
{
    public static class BarrageWeaponEffects
    {
        static Func<BattleUnitData, bool> enabledForAttacker;

        // FightActFunctionToAddAbility already checks for Barrage. Function 23 separately
        // dispatches effects such as the Assassin's Dagger. An empty key bypasses that
        // dispatch, as the same function does for a weapon effect when Defend intervenes.
        public static void SuppressInstantDeath(Harmony harmony, Func<BattleUnitData, bool> enabled)
        {
            enabledForAttacker = enabled;
            Hooks.Patch(harmony, typeof(BattleFunction23), "GetUniqueKey",
                typeof(BarrageWeaponEffects), postfix: nameof(UniqueKey_Postfix));
        }

        public static void UniqueKey_Postfix(BattleFunction23 __instance, ref string __result)
        {
            if (__result != "ASSASIN_WEAPON" || __instance == null) return;
            try
            {
                var act = __instance.battleActData;
                if (act == null || enabledForAttacker?.Invoke(act.AttackUnitData) != true) return;
                var utility = BattleProviderManager.Instance?.GetSerialBattleUtility();
                if (utility?.IsDisorderlyShootAttack(act) != true) return;
                __result = "";
                if (Harness.Active)
                    Hooks.NoteOnce("barrage-weapon-instant-death", () => "[barrage] weapon instant death suppressed");
            }
            catch (Exception e) { Hooks.WarnOnce("barrage-weapon-instant-death", e); }
        }
    }
}
