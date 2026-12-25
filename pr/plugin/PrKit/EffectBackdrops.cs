using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;

namespace PrKit
{
    // The battle background an effect puts in place (a dance's scene), as a mod has it. The effect names the scene itself
    // (EffectProperty.changeBgId, a battle_background_asset id), and the game swaps it in through one call.
    //
    //   EffectBackdrops.Use(harmony, scenes);      the effect's own scene -> the mod's; again when they change (a seed's)
    public static class EffectBackdrops
    {
        static IReadOnlyDictionary<int, int> scenes;
        static bool hooked;
        public static string Last = "none yet";

        public static void Use(Harmony h, IReadOnlyDictionary<int, int> changed)
        {
            scenes = changed;
            if (!hooked && scenes != null && scenes.Count > 0)
                hooked = Hooks.Patch(h, typeof(EffectReactionAction), nameof(EffectReactionAction.ChangeBackGround),
                    typeof(EffectBackdrops), prefix: nameof(Changing));
        }

        // asked every frame until the scene is loaded, each time with the effect's own
        static void Changing(ref int __1)
        {
            if (scenes == null || !scenes.TryGetValue(__1, out int scene) || scene == __1) return;
            string what = $"scene {__1} -> {scene}";
            if (Last != what)
            {
                Last = what;
                if (TestRun.Running) Harness.Note($"[effect backdrops] {what}");
            }
            __1 = scene;
        }

        public static string Describe() => $"effect backdrops: {scenes?.Count ?? 0} scenes changed; last {Last}";
    }
}
