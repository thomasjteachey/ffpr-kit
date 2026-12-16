using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;

namespace PrKit.Ff6
{
    // ActEffectData.Load selects the chanting row by ability type. Replace the effect at its
    // dedicated loader, so ability types used by spell menus and AI keep their game values.
    public static class BattleChantEffects
    {
        static IReadOnlyDictionary<int, int> effects;

        public static void Install(Harmony harmony, IReadOnlyDictionary<int, int> overrides)
        {
            if (overrides == null || overrides.Count == 0) return;
            effects = overrides;
            Hooks.Patch(harmony, typeof(ActEffectData), "SetupEffectAssetLoader", typeof(BattleChantEffects),
                prefix: nameof(SelectEffect), args: new[] { typeof(int) });
        }

        public static void SelectEffect(ActEffectData __instance, ref int __0)
        {
            try
            {
                var abilities = __instance.BattleActData?.abilityList;
                var ability = abilities != null && abilities.Count > 0 ? abilities[0] : null;
                if (ability == null || !effects.TryGetValue(ability.Id, out int effect)) return;
                __0 = effect;
                if (TestRun.Running) Harness.Note($"[chant] ability {ability.Id}, effect {effect}");
            }
            catch (Exception e) { Hooks.WarnOnce("BattleChantEffects.SelectEffect", e); }
        }
    }
}
