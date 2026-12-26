using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;
using UnityEngine;

namespace PrKit
{
    // Battle backgrounds that scroll up or down for ever (a waterfall, clouds one falls through), at another speed: for
    // players whom the motion makes ill. The game moves them in the picture's material (its sprite shader's _UVScrollY,
    // screens a second), so the speed is changed there as the background starts. Sideways scrolling stays the game's.
    //
    //   BackdropScroll.Use(harmony, factors);      the picture's texture name -> times the game's speed (null: the game's)
    public static class BackdropScroll
    {
        const string Vertical = "_UVScrollY";

        static IReadOnlyDictionary<string, float> factors;
        static bool hooked;
        static readonly Dictionary<IntPtr, (Material Material, float Own)> changed = new Dictionary<IntPtr, (Material, float)>();
        public static string Last = "none yet";

        public static void Use(Harmony h, IReadOnlyDictionary<string, float> speeds)
        {
            factors = speeds;
            if (!hooked && factors != null && factors.Count > 0)
                hooked = Hooks.Patch(h, typeof(BattleBackgroundController), nameof(BattleBackgroundController.StartAnimation),
                    typeof(BackdropScroll), postfix: nameof(Started));
        }

        static void Started(BattleBackgroundController __instance)
        {
            if ((factors == null || factors.Count == 0) && changed.Count == 0) return;
            try
            {
                // the materials are the loaded prefab's: the last battle's may still be there
                foreach (var (material, own) in changed.Values)
                    if (material != null) material.SetFloat(Vertical, own);
                changed.Clear();
                if (factors == null) return;
                var root = __instance.GetSpriteObj();
                if (root == null) return;
                foreach (var r in root.GetComponentsInChildren<SpriteRenderer>(true))
                {
                    var material = r?.sharedMaterial;
                    string name = r?.sprite?.texture?.name;
                    if (material == null || name == null || !factors.TryGetValue(name, out float factor) || !material.HasProperty(Vertical)) continue;
                    float own = material.GetFloat(Vertical);
                    if (own == 0 || changed.ContainsKey(material.Pointer)) continue;
                    changed[material.Pointer] = (material, own);
                    material.SetFloat(Vertical, own * factor);
                    Last = $"{name}: {own:0.###} -> {own * factor:0.###}";
                    Hooks.NoteOnce("backdropscroll-" + name, () => $"[backdrop scroll] {Last}");
                }
            }
            catch (Exception e) { Hooks.WarnOnce("backdropscroll", e); }
        }

        public static string Describe() => $"backdrop scroll: {factors?.Count ?? 0} pictures at another speed; last {Last}";
    }
}
