using System;
using HarmonyLib;
using Last.FF6.Demo;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit.Ff6
{
    // The title's opening demo (the clouds, their lightning and the cliffs under them) in a mod's colours. The game
    // shows it when it starts and whenever the title is left alone; it is one component that flips between a dark and
    // a lit texture per cloud.
    //
    //   TitleDemoColors.Install(harmony);      once, in the plugin's Load
    //   TitleDemoColors.Use(grade);            null: the game's own colours; a demo on screen changes at once
    //
    // The logos keep theirs. So do the flames in the title's letters: their red comes from a particle system's
    // colour over its lifetime, and the calls that read or set that curve aren't in the game's assemblies.
    public static class TitleDemoColors
    {
        static readonly SceneColors colors = new SceneColors("title demo");
        static readonly string[] BoltColors = { "_GradientBlackColor", "_GradientWhiteColor", "_AlphaEdgeColor" };
        static ColorGrade change;
        static bool installed;

        public static string Status { get; private set; } = "off";

        public static void Install(Harmony h)
        {
            if (installed) return;
            installed = Hooks.Patch(h, typeof(Advertisement), "Start", typeof(TitleDemoColors), postfix: nameof(Started));
        }

        public static void Use(ColorGrade to)
        {
            colors.Prune();
            colors.Restore();
            change = to;
            Status = to == null ? "off" : "on, no demo yet";
            if (to == null) return;
            var demo = Object.FindObjectOfType<Advertisement>();
            if (demo != null) Apply(demo);
        }

        // tests: the demo at once, by the call the title makes after 15 seconds left alone (a test run's title never
        // counts as idle, so it never starts there on its own)
        public static string Play()
        {
            var demo = Object.FindObjectOfType<Advertisement>();
            if (demo == null) return "error: no title on screen";
            demo._Update_b__48_0();
            return $"title demo started; {Status}";
        }

        public static void Started(Advertisement __instance)
        {
            if (change == null) return;
            try { Apply(__instance); }
            catch (Exception e) { Hooks.WarnOnce("titledemo", e); }
        }

        static void Apply(Advertisement demo)
        {
            colors.Prune();
            foreach (var r in demo.GetComponentsInChildren<MeshRenderer>(true))
                foreach (var m in r.sharedMaterials)
                {
                    if (m == null) continue;
                    foreach (var slot in new[] { "_MainTex", "_SubTex" })
                        if (m.HasProperty(slot)) Picture(m.GetTexture(slot));
                }
            if (demo.cloud_anim_info != null)
                foreach (var cloud in demo.cloud_anim_info) Flip(cloud);
            if (demo.mount_obj != null)
                foreach (var part in demo.mount_obj) Flip(part);
            foreach (var bolt in demo.GetComponentsInChildren<ParticleSystemRenderer>(true))
                foreach (var m in bolt.sharedMaterials)
                    foreach (var name in BoltColors) colors.Color(m, name, change);
            Status = $"{colors.Textures} pictures, {colors.Colors} colours of the lightning";
            Kit.Info($"[title demo] {Status}");
        }

        static void Flip(Advertisement.MeshFlipAnim part)
        {
            if (part?.tex == null) return;
            foreach (var t in part.tex) Picture(t);
        }

        static void Picture(Texture of)
        {
            var t = of?.TryCast<Texture2D>();
            if (t == null || t.name.StartsWith("logo_", StringComparison.Ordinal) || t.name.StartsWith("SQEX", StringComparison.Ordinal)) return;
            colors.Texture(t, change);
        }
    }
}
