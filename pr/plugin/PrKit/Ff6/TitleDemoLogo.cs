using System;
using HarmonyLib;
using Last.FF6.Demo;
using UnityEngine;

namespace PrKit.Ff6
{
    // A mod's own logo in the title's opening demo, in place of the game's: the letters that the flames burn in, and the
    // red emblem that comes up behind them. TitlePicture (shared) is the title screen's.
    //
    //   TitleDemoLogo.Install(harmony, letters, emblem);
    //
    // Both are PNG files' bytes on one sheet, 2048x1024, drawn 1440x720 on the demo's 1920x1080 screen around 30,276 (y up),
    // where the game has its emblem. The game's logo reaches there from -683 to 683 and from 424 down to -19.
    //   letters: opaque, with holes (alpha 0) for the letters. The mask draws no colour: it keeps the flames out where it
    //            is opaque, so a letter's edge is as hard as the game's own.
    //   emblem:  as it should look, on a clear ground.
    //
    // The demo (Advertisement.Update): the line under the letters draws itself from the left at 18.0-18.8 s, the letters
    // rise out of it at 18.75-20.75 s (their quad's height grows from its foot up), the emblem comes up at 24-28 s, and all
    // of it fades at 47-53 s. The game cuts its letters and its line from two sheets that meet between the two; one sheet
    // has room for letters of any height, so the line's own is off, and the letters rise from the sheet's foot.
    public static class TitleDemoLogo
    {
        const float Height = 360;            // of the game's own letters' quad when they have risen

        static byte[] lettersPng, emblemPng;
        static Texture2D letters, emblem;
        static bool shown;

        public static string Status { get; private set; } = "off";

        public static void Install(Harmony h, byte[] lettersSheet, byte[] emblemSheet)
        {
            if (lettersPng != null || lettersSheet == null || emblemSheet == null) return;
            // Update places the quads anew each frame: without its hook the letters would stand in the wrong place
            if (!Hooks.Patch(h, typeof(Advertisement), "Update", typeof(TitleDemoLogo), postfix: nameof(Updated))
                || !Hooks.Patch(h, typeof(Advertisement), "Start", typeof(TitleDemoLogo), postfix: nameof(Started))) return;
            lettersPng = lettersSheet;
            emblemPng = emblemSheet;
            Status = "on, no demo yet";
        }

        public static void Started(Advertisement __instance)
        {
            shown = false;
            try { shown = Show(__instance); }
            catch (Exception e) { Hooks.WarnOnce("titledemologo", e); }
        }

        public static void Updated(Advertisement __instance)
        {
            if (!shown) return;
            try
            {
                var sign = __instance.logo_simbol.transform;
                Rise(__instance.logo_mask.transform, sign);
                Rise(__instance.logo_mask_effect.transform, sign);
            }
            catch (Exception e) { shown = false; Hooks.WarnOnce("titledemologo-place", e); }
        }

        static bool Show(Advertisement demo)
        {
            MeshRenderer mask = demo.logo_mask, glow = demo.logo_mask_effect, sign = demo.logo_simbol;
            if (mask == null || glow == null || sign == null) { Status = "error: the demo has no logo"; return false; }
            // TitleDemoColors leaves pictures named logo_* alone
            if (letters == null) letters = TitlePicture.Read(lettersPng, "logo_letters");
            if (emblem == null) emblem = TitlePicture.Read(emblemPng, "logo_emblem");
            Put(letters, demo.mat_logo_mask);
            Put(emblem, demo.mat_logo_simbol);
            if (demo.logo_underline_mask != null) demo.logo_underline_mask.enabled = false;
            if (demo.logo_underline_mask_effect != null) demo.logo_underline_mask_effect.enabled = false;
            Status = $"letters on {mask.sharedMaterial?.mainTexture?.name}, emblem on {sign.sharedMaterial?.mainTexture?.name}";
            Kit.Info($"[title demo logo] {Status}");
            return true;
        }

        static void Put(Texture2D picture, Material on)          // the demo's own copy of the material: its Start made it
        {
            on.mainTexture = picture;
            on.mainTextureScale = Vector2.one;
            on.mainTextureOffset = Vector2.zero;
        }

        // the quad where the emblem's is, at its own depth, as far risen as the game has it
        static void Rise(Transform quad, Transform sign)
        {
            // the game puts it at x 0: anywhere else it is as this left it (Update does nothing while no demo runs)
            if (quad.localPosition.x != 0) return;
            float up = quad.localScale.y / Height;
            Vector3 at = sign.localPosition, size = sign.localScale;
            quad.localScale = new Vector3(size.x, size.y * up, 1);
            quad.localPosition = new Vector3(at.x, at.y + size.y * (up - 1) / 2, quad.localPosition.z);
        }
    }
}
