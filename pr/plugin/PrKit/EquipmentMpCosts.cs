using System;
using HarmonyLib;
using Last.Data.User;
using Last.Management;

namespace PrKit
{
    public readonly record struct EquipmentMpCostRules(int WearFunction, int HalfCostAbility, int OneCostAbility);

    // Bind the game's MP cost provider. Its menu, affordability check and charge all use this result.
    // Per-game adapters supply the wear function and ability IDs used in their master data.
    public static class EquipmentMpCosts
    {
        static EquipmentMpCostRules rules;
        static bool patched;
        static Func<bool> active;

        // on: while it answers false the game's own costs stand (a host mod that offers these rules per game)
        public static bool Apply(Harmony harmony, Type provider, EquipmentMpCostRules equipmentRules, Func<bool> on = null)
        {
            rules = equipmentRules;
            active = on;
            if (!patched)
                patched = Hooks.Patch(harmony, provider, nameof(PassiveContentProvider.GetMPDiameter),
                    typeof(EquipmentMpCosts), prefix: nameof(GetMPDiameter_Prefix),
                    args: new[] { typeof(OwnedCharacterData), typeof(int) });
            return patched;
        }

        public static bool GetMPDiameter_Prefix(OwnedCharacterData __0, int __1, ref int __result)
        {
            if (__1 <= 0 || __0 == null || (active != null && !active())) return true;

            bool halve = false;
            foreach (var (function, ability, _, _) in EquipmentEffects.WornFunctions(__0))
            {
                if (function != rules.WearFunction) continue;
                if (ability == rules.OneCostAbility)
                {
                    __result = 1;
                    return false;
                }
                if (ability == rules.HalfCostAbility) halve = true;
            }

            __result = halve ? __1 / 2 + __1 % 2 : __1;
            return false;
        }
    }
}
