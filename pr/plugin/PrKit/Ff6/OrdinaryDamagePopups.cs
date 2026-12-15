using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Defaine.Master;
using Serial.FF6.Management;

namespace PrKit.Ff6
{
    // Some FF6 ability slots keep hard-coded display rules even when data gives them a damage function.
    // An opted-in ability uses its own physical or magic result for the standard damage popup.
    public static class OrdinaryDamagePopups
    {
        static IReadOnlySet<int> abilities;
        static Func<bool> enabled;
        static bool installed;

        public static void Apply(Harmony harmony, IReadOnlySet<int> abilityIds, Func<bool> active = null)
        {
            if (abilityIds == null || abilityIds.Count == 0 || !Game.Require(PrGame.FF6)) return;
            abilities = abilityIds;
            enabled = active;
            if (installed) return;

            var report = new HookGroup(harmony, typeof(OrdinaryDamagePopups), "ordinary FF6 damage popups")
                .Add(typeof(SerialBattleUtility), nameof(SerialBattleUtility.CheckSkipViewEntityInActFunction),
                    postfix: nameof(AllowView), args: new[] { typeof(BattleActData) })
                .Add(typeof(SerialBattleUtility), nameof(SerialBattleUtility.GetViewEntityFunction),
                    prefix: nameof(SelectDamage), args: new[] { typeof(BattleActData), typeof(Il2CppSystem.Collections.Generic.List<BattleBaseFunction>) })
                .Apply();
            installed = report.RequiredFailed == 0;
        }

        static bool UsesOrdinaryDamage(BattleActData act) =>
            installed && (enabled == null || enabled()) && act?.abilityList is { Count: 1 } list &&
            list[0] is { } ability && abilities.Contains(ability.Id);

        public static void AllowView(BattleActData __0, ref bool __result)
        {
            if (UsesOrdinaryDamage(__0)) __result = false;
        }

        public static bool SelectDamage(BattleActData __0, Il2CppSystem.Collections.Generic.List<BattleBaseFunction> __1,
            ref BattleBaseFunction __result)
        {
            if (!UsesOrdinaryDamage(__0) || __1 == null) return true;

            foreach (var function in __1)
            {
                if (function == null || function.typeId is not (FunctionType.Physical or FunctionType.Magic)) continue;
                if (function.TryCast<BattleBasicFunction>() == null) continue;
                __result = function;
                return false;
            }
            return true;
        }
    }
}
