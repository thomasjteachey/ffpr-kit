using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.FF6.Opera;

namespace PrKit.Ff6
{
    // The opera's timelines (the aria, the balcony, the dance) draw their people and the bouquet from sheets of their own, so
    // a mod's sprite on a singer's map object doesn't show there: SheetArt draws the mod's (pr/tools/ff6_opera_art.py) over
    // them as the opera's prefabs load. Install once; which sheets there are is SheetArt.Load's business.
    public static class OperaArt
    {
        static readonly HashSet<IntPtr> seen = new HashSet<IntPtr>();
        static readonly HashSet<IntPtr> now = new HashSet<IntPtr>();
        static bool installed;

        public static void Install(Harmony h)
        {
            if (installed || !Game.Require(PrGame.FF6)) return;
            installed = true;
            Hooks.Patch(h, typeof(OperaController), "Update", typeof(OperaArt), postfix: nameof(UpdatePost));
        }

        // the opera's scenes load one by one, ahead of their turn: a look at the sheets whenever there is a new one
        static void UpdatePost(OperaController __instance)
        {
            try
            {
                var scenes = __instance.operaObjectDictionary;
                if (SheetArt.Count == 0 || scenes == null) return;
                now.Clear();
                bool more = false;
                foreach (var scene in scenes)
                {
                    if (scene.Value == null) continue;
                    now.Add(scene.Value.Pointer);
                    if (!seen.Contains(scene.Value.Pointer)) more = true;
                }
                if (now.Count != seen.Count || more)
                {
                    seen.Clear();
                    seen.UnionWith(now);
                }
                if (more) SheetArt.Show();
            }
            catch (Exception e) { Hooks.WarnOnce("opera art", e); }
        }
    }
}
