using System;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Effect;

namespace PrKit.Ff6
{
    // A status that is there when a battle opens, before anyone has acted. When a status's effect starts, FF VI asks
    // whether the last act's effect was cut short (SerialBattleUtility.IsForcedExitEffect: one attack whose every target
    // was missed), and reads that act from the battle's effect controller. Before the first act the controller has none:
    // the game throws, each frame anew, before it gets to anybody's turn, and the battle stands still for good. It shows
    // with a status whose effect colors or shakes its bearer, given at the battle's start by a mod's equipment.
    //
    //   EarlyStatusEffects.Apply(harmony);
    //
    // With no act yet there is nothing to cut short, so the question isn't asked.
    public static class EarlyStatusEffects
    {
        static bool applied;
        public static int Skipped { get; private set; }     // effects that would have stopped a battle

        public static bool Apply(Harmony harmony)
        {
            if (applied) return true;
            if (!Game.Require(PrGame.FF6)) return false;
            return applied = Hooks.Patch(harmony, typeof(EffectReactionInspector), "CheckIsForcedExitEffect",
                typeof(EarlyStatusEffects), prefix: nameof(Asked));
        }

        static bool Asked()
        {
            try
            {
                var acts = BattlePlugManager.Instance()?.EffectEntityController;
                if (acts != null && acts.effectAssetLoader != null && acts.ICalcResult != null) return true;
                Skipped++;
                Hooks.NoteOnce("early-status-effects", () => "[status effects] one began before the battle's first act: shown, the battle goes on");
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("early-status-effects", e); return true; }
        }
    }
}
