using System;
using System.IO;
using HarmonyLib;
using Last.UI.KeyInput;
using UnityEngine;

namespace PrKit
{
    // A mod's own logo on the title screen, in place of the game's.
    //
    //   TitlePicture.Install(harmony, png);
    //
    // png: a PNG file's bytes. The game's picture is 1728x530 with its logo in the middle (986 wide, from 372,99); one of
    // another size is drawn into the same place, stretched. The game picks its picture by language and can pick again, so
    // the title's own update looks at what it shows. The gallery keeps the game's logo.
    public static class TitlePicture
    {
        static byte[] png;
        static Sprite mine;

        public static string Status { get; private set; } = "off";

        public static void Install(Harmony h, byte[] picture)
        {
            if (png != null || picture == null) return;
            if (Hooks.Patch(h, typeof(TitleWindowController), "Update", typeof(TitlePicture), postfix: nameof(Updated)))
            {
                png = picture;
                Status = "on, not shown yet";
            }
        }

        public static void Updated(TitleWindowController __instance)
        {
            try
            {
                var logo = __instance.view?.LogoImage;
                if (logo == null || logo.sprite == null || (mine != null && logo.sprite.Pointer == mine.Pointer)) return;
                var game = logo.sprite;
                if (mine == null)
                {
                    var t = Read(png, "title_logo");
                    mine = Sprite.Create(t, new Rect(0, 0, t.width, t.height), new Vector2(.5f, .5f), game.pixelsPerUnit);
                    mine.hideFlags = HideFlags.HideAndDontSave;
                }
                logo.sprite = mine;
                Status = $"{mine.texture.width}x{mine.texture.height} for {game.name}";
                Kit.Info($"[title picture] {Status}");
            }
            catch (Exception e) { Hooks.WarnOnce("titlepicture", e); }
        }

        // a PNG as a texture that lives as long as the game: no scene change unloads it
        internal static Texture2D Read(byte[] png, string name)
        {
            var t = new Texture2D(2, 2, TextureFormat.RGBA32, false)
            {
                name = name, wrapMode = TextureWrapMode.Clamp, filterMode = FilterMode.Bilinear, hideFlags = HideFlags.HideAndDontSave,
            };
            if (!ImageConversion.LoadImage(t, png)) throw new InvalidDataException($"{name} is no PNG");
            return t;
        }
    }
}
