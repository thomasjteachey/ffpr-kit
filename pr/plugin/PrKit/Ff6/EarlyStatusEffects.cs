using System;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Effect;
using Serial.FF6.Management;

namespace PrKit.Ff6
{
    // A status given before the battle's first act (an SOS relic on a wearer who walks in Near Fatal, a rule that
    // starts a unit with Reflect or Stop). Each frame its effect asks SerialBattleUtility.IsForcedExitEffect whether
    // the running act is the one that throws the whole party out, and that function reads the act's ability and
    // results from EffectEntityController without checking that any act has played yet (decompile
    // tools/decomp/dance_bg). Before the first act there is none, so it throws a NullReferenceException every frame,
    // which ends BattleController.UpdateBattle early: no gauge moves and nobody acts. With no act there is nothing
    // to leave for, so the answer is no.
    public static class EarlyStatusEffects
    {
        static bool applied;
        static string tag = "[kit]";
        static bool said;

        public static bool Apply(Harmony h, string logTag = "[kit]")
        {
            if (applied) return true;
            applied = true;
            tag = logTag;
            return Hooks.Patch(h, typeof(SerialBattleUtility), nameof(SerialBattleUtility.IsForcedExitEffect),
                typeof(EarlyStatusEffects), prefix: nameof(IsForcedExitEffect_Prefix), args: new[] { typeof(EffectReactionInspector) });
        }

        public static bool IsForcedExitEffect_Prefix(ref bool __result)
        {
            try
            {
                var act = BattlePlugManager.Instance()?.EffectEntityController;
                if (act != null && act.effectAssetLoader != null && act.ICalcResult != null) return true;
                __result = false;
                if (!said) { said = true; Kit.Info($"{tag} a status effect plays before the battle's first act"); }
                return false;
            }
            catch (Exception ex) { Hooks.WarnOnce("early status effects", ex); return true; }
        }
    }
}
