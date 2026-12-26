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
    // Its script places the letters' quads anew each frame. They hang under a parent that turns its places into this
    // sheet's, so the rise stays the game's and nothing runs per frame. Don't hook Update for it: it throws while the
    // title window loads, which the game drops in silence and a managed hook logs, frame after frame.
    public static class TitleDemoLogo
    {
        // the game's letters' quad: 1440 wide around x 0, from its foot at y 10 up to 360 high
        const float Width = 1440, Height = 360, Foot = 10;

        static byte[] lettersPng, emblemPng;
        static Texture2D letters, emblem;

        public static string Status { get; private set; } = "off";

        public static void Install(Harmony h, byte[] lettersSheet, byte[] emblemSheet)
        {
            if (lettersPng != null || lettersSheet == null || emblemSheet == null) return;
            if (!Hooks.Patch(h, typeof(Advertisement), "Start", typeof(TitleDemoLogo), postfix: nameof(Started))) return;
            lettersPng = lettersSheet;
            emblemPng = emblemSheet;
            Status = "on, no demo yet";
        }

        public static void Started(Advertisement __instance)
        {
            try { Show(__instance); }
            catch (Exception e) { Hooks.WarnOnce("titledemologo", e); }
        }

        static void Show(Advertisement demo)
        {
            MeshRenderer mask = demo.logo_mask, glow = demo.logo_mask_effect, sign = demo.logo_simbol;
            if (mask == null || glow == null || sign == null) { Status = "error: the demo has no logo"; return; }
            // TitleDemoColors leaves pictures named logo_* alone
            if (letters == null) letters = TitlePicture.Read(lettersPng, "logo_letters");
            if (emblem == null) emblem = TitlePicture.Read(emblemPng, "logo_emblem");
            Put(letters, demo.mat_logo_mask);
            Put(emblem, demo.mat_logo_simbol);
            var place = Place(sign.transform);
            mask.transform.SetParent(place, false);
            glow.transform.SetParent(place, false);
            if (demo.logo_underline_mask != null) demo.logo_underline_mask.enabled = false;
            if (demo.logo_underline_mask_effect != null) demo.logo_underline_mask_effect.enabled = false;
            Status = $"letters on {mask.sharedMaterial?.mainTexture?.name}, emblem on {sign.sharedMaterial?.mainTexture?.name}";
            Kit.Info($"[title demo logo] {Status}");
        }

        static void Put(Texture2D picture, Material on)          // the demo's own copy of the material: its Start made it
        {
            on.mainTexture = picture;
            on.mainTextureScale = Vector2.one;
            on.mainTextureOffset = Vector2.zero;
        }

        // the parent under which the game's place for its letters is the emblem's
        static Transform Place(Transform sign)
        {
            var place = new GameObject("logo_letters_place").transform;
            place.SetParent(sign.parent, false);
            Vector3 at = sign.localPosition, size = sign.localScale;
            float wide = size.x / Width, high = size.y / Height;
            place.localScale = new Vector3(wide, high, 1);
            place.localPosition = new Vector3(at.x, at.y - size.y / 2 - Foot * high, 0);      // the depths stay the game's
            return place;
        }
    }
}
