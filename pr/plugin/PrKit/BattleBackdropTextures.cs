using System;
using System.Collections.Generic;
using System.IO;
using HarmonyLib;
using Last.Battle;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // A battle background pack drawn on the game's own layout: PNGs named after the game's textures (BG_FF5_05.png,
    // BG_FF5_05_Animtex.png, BG_FF5_18_A.png), the same size. A prefab holds its sprites directly and its animators
    // cycle sprites cut from the game's textures, so neither a Magicite file nor a new sprite reaches all of them.
    // Instead each texture the running background draws is overwritten in place on the GPU (Graphics.CopyTexture):
    // every sprite, animation frame and placement of the game's stays as it is, only the pixels change. The game's
    // pixels are kept and put back when the pack is switched off.
    //
    //   BattleBackdropTextures.Install(harmony);     once, in the plugin's Load
    //   BattleBackdropTextures.Use(folder);          the pack's folder (null: the game's own pictures again)
    //
    // Applied when a battle's background starts (its first and any swapped in mid-battle) and at once on Use.
    // A PNG whose size isn't the game texture's is skipped and noted in Status.
    //
    // Paint(name, grade) repaints what the next background draws (the pack's pixels, else the game's own, read back
    // from the GPU) by a ColorGrade: a mod's background row that is one of the game's in other colors (BackdropLooks).
    public static class BattleBackdropTextures
    {
        public static string Status = "off";
        public static int Applied;          // textures showing the pack's pixels now

        static string folder;
        static bool installed;
        static string gradeName;
        static ColorGrade grade;
        static readonly PaintedTextures painted = new PaintedTextures();
        static readonly HashSet<string> warned = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        public static bool Install(Harmony h)
        {
            if (installed) return true;
            return installed = Hooks.Patch(h, typeof(BattleBackgroundController), nameof(BattleBackgroundController.StartAnimation),
                typeof(BattleBackdropTextures), postfix: nameof(Started));
        }

        public static void Use(string packFolder)
        {
            if (packFolder != null && !Directory.Exists(packFolder)) packFolder = null;
            if (string.Equals(folder, packFolder, StringComparison.OrdinalIgnoreCase)) return;
            Restore();
            folder = packFolder;
            Status = folder == null ? "off" : $"{Path.GetFileName(folder)}: no battle yet";
            if (folder != null) Apply("switched on");
        }

        // The colors the next background is drawn in (null: the pictures' own). Taken up when it starts.
        public static void Paint(string name, ColorGrade colors)
        {
            gradeName = colors == null ? null : name;
            grade = colors;
        }

        public static void Started()
        {
            if (folder == null && grade == null && painted.Count == 0) return;
            try { Apply("background started"); }
            catch (Exception e) { Hooks.WarnOnce("backdroptextures.start", e); }
        }

        static void Apply(string when)
        {
            painted.Prune();
            var bg = Object.FindObjectOfType<BattleBackgroundController>();
            var main = bg?.GetSpriteObj()?.GetComponentInChildren<SpriteRenderer>(true);
            if (main == null) return;
            // the prefab's root (BgPrefab): the picture's renderer and its Animation renderers are under it
            var root = main.transform;
            while (root.parent != null && !root.name.StartsWith("BgPrefab", StringComparison.Ordinal)) root = root.parent;
            if (!root.name.StartsWith("BgPrefab", StringComparison.Ordinal)) root = main.transform.parent ?? main.transform;
            int done = 0, own = 0;
            var seen = new HashSet<IntPtr>();
            foreach (var r in root.GetComponentsInChildren<SpriteRenderer>(true))
            {
                var tex = r?.sprite?.texture;
                if (tex == null || !seen.Add(tex.Pointer)) continue;
                if (!tex.name.StartsWith("BG_", StringComparison.OrdinalIgnoreCase)) continue;   // another plugin's picture on the renderer: its own business
                var file = folder == null ? null : Path.Combine(folder, tex.name + ".png");
                if (file != null && !File.Exists(file)) file = null;
                if (file == null && grade == null) { painted.PutBack(tex.Pointer); own++; continue; }
                if (Overwrite(tex, file)) done++;
            }
            Applied = painted.Count;
            Status = $"{(folder == null ? "no pack" : Path.GetFileName(folder))}{(grade == null ? "" : $", colors of background {gradeName}")}: " +
                     $"{done} textures of {main.sprite?.name} overwritten, {own} the game's ({when})";
            Kit.Info($"[backdrop textures] {Status}");
        }

        // the pack's PNG (null: the game's own pixels) in the grade's colors onto the game's texture
        static bool Overwrite(Texture2D game, string file)
        {
            string shows = file + "|" + gradeName;
            string what = file == null ? game.name : Path.GetFileName(file);
            try
            {
                painted.Paint(game, shows, own =>
                {
                    var px = file == null ? own() : Load(file, game);
                    if (grade != null) PaintedTextures.Repaint(px, grade);
                    return px;
                });
                return true;
            }
            catch (Exception e)
            {
                if (warned.Add(shows)) Kit.Warn($"[backdrop textures] {what}: {e.Message}");
                return false;
            }
        }

        static Color32[] Load(string file, Texture2D game)
        {
            var load = new Texture2D(2, 2, TextureFormat.RGBA32, false);
            try
            {
                if (!ImageConversion.LoadImage(load, File.ReadAllBytes(file))) throw new InvalidDataException("bad PNG");
                if (load.width != game.width || load.height != game.height)
                    throw new InvalidDataException($"{load.width}x{load.height}, the game's is {game.width}x{game.height}: skipped");
                return load.GetPixels32();
            }
            finally { Object.Destroy(load); }
        }

        static void Restore()
        {
            painted.Restore();
            Applied = 0;
        }

        public static string Describe() => $"backdrop textures: {Status}; {Applied} overwritten";
    }
}
