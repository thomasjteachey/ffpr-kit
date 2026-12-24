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
        // the game's texture -> its own pixels (a GPU copy) and what it shows now, for the textures overwritten
        static readonly Dictionary<IntPtr, (Texture2D Game, Texture2D Kept, string Shows)> kept =
            new Dictionary<IntPtr, (Texture2D, Texture2D, string)>();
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
            if (folder == null && grade == null && kept.Count == 0) return;
            try { Apply("background started"); }
            catch (Exception e) { Hooks.WarnOnce("backdroptextures.start", e); }
        }

        static void Apply(string when)
        {
            Prune();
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
                if (file == null && grade == null) { PutBack(tex.Pointer); own++; continue; }
                if (Overwrite(tex, file)) done++;
            }
            Applied = kept.Count;
            Status = $"{(folder == null ? "no pack" : Path.GetFileName(folder))}{(grade == null ? "" : $", colors of background {gradeName}")}: " +
                     $"{done} textures of {main.sprite?.name} overwritten, {own} the game's ({when})";
            Kit.Info($"[backdrop textures] {Status}");
        }

        // the pack's PNG (null: the game's own pixels) in the grade's colors onto the game's texture
        static bool Overwrite(Texture2D game, string file)
        {
            string shows = file + "|" + gradeName;
            bool had = kept.TryGetValue(game.Pointer, out var was);
            if (had && was.Shows == shows) return true;
            Texture2D load = null, made = null, copy = null;
            string what = file == null ? game.name : Path.GetFileName(file);
            try
            {
                Color32[] px;
                if (file != null)
                {
                    load = new Texture2D(2, 2, TextureFormat.RGBA32, false);
                    if (!ImageConversion.LoadImage(load, File.ReadAllBytes(file))) throw new InvalidDataException("bad PNG");
                    if (load.width != game.width || load.height != game.height)
                    {
                        if (warned.Add(file)) Kit.Warn($"[backdrop textures] {what} is {load.width}x{load.height}, the game's {game.width}x{game.height}: skipped");
                        return false;
                    }
                    px = load.GetPixels32();
                }
                else px = Pixels(had ? was.Kept : game);
                if (grade != null) Repaint(px, grade);
                // the same format as the game's (CopyTexture copies raw texels) and one level, as the game's are
                made = new Texture2D(game.width, game.height, game.format, false) { name = game.name };
                made.SetPixels32(px);
                made.Apply(false, false);
                if (!had)
                {
                    copy = new Texture2D(game.width, game.height, game.format, false) { name = game.name + " (game)", hideFlags = HideFlags.HideAndDontSave };
                    Graphics.CopyTexture(game, 0, 0, copy, 0, 0);
                }
                Graphics.CopyTexture(made, 0, 0, game, 0, 0);
                kept[game.Pointer] = (game, had ? was.Kept : copy, shows);
                copy = null;
                return true;
            }
            catch (Exception e)
            {
                if (warned.Add(shows)) Kit.Warn($"[backdrop textures] {what}: {e.Message}");
                return false;
            }
            finally
            {
                if (load != null) Object.Destroy(load);
                if (made != null) Object.Destroy(made);
                if (copy != null) Object.Destroy(copy);
            }
        }

        // a texture's pixels, whether the game left them readable or not (drawn to a target and read back)
        internal static Color32[] Pixels(Texture2D t)
        {
            var rt = RenderTexture.GetTemporary(t.width, t.height, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
            var was = RenderTexture.active;
            var read = new Texture2D(t.width, t.height, TextureFormat.RGBA32, false);
            try
            {
                Graphics.Blit(t, rt);
                RenderTexture.active = rt;
                read.ReadPixels(new Rect(0, 0, t.width, t.height), 0, 0);
                return read.GetPixels32();
            }
            finally
            {
                RenderTexture.active = was;
                RenderTexture.ReleaseTemporary(rt);
                Object.Destroy(read);
            }
        }

        static void Repaint(Color32[] px, ColorGrade colors)
        {
            Color32 from = default, to = default;
            bool any = false;
            for (int i = 0; i < px.Length; i++)
            {
                var p = px[i];
                if (p.a == 0) continue;
                if (!any || p.r != from.r || p.g != from.g || p.b != from.b)
                {
                    var c = colors.Map(p.r, p.g, p.b);
                    from = p;
                    to = new Color32(c.R, c.G, c.B, 255);
                    any = true;
                }
                px[i] = new Color32(to.r, to.g, to.b, p.a);
            }
        }

        // one texture as the game has it again
        static void PutBack(IntPtr texture)
        {
            if (!kept.TryGetValue(texture, out var k)) return;
            if (k.Game != null && k.Kept != null) Graphics.CopyTexture(k.Kept, 0, 0, k.Game, 0, 0);
            if (k.Kept != null) Object.Destroy(k.Kept);
            kept.Remove(texture);
        }

        // the game's pixels back on every texture still loaded
        static void Restore()
        {
            foreach (var texture in new List<IntPtr>(kept.Keys))
                try { PutBack(texture); }
                catch (Exception e) { Hooks.WarnOnce("backdroptextures.restore", e); }
            kept.Clear();
            Applied = 0;
        }

        // textures the game has unloaded since (their bundle let go after a battle): it loads its own pixels again
        static void Prune()
        {
            List<IntPtr> gone = null;
            foreach (var pair in kept)
                if (pair.Value.Game == null) (gone ??= new List<IntPtr>()).Add(pair.Key);
            if (gone == null) return;
            foreach (var key in gone)
            {
                if (kept[key].Kept != null) Object.Destroy(kept[key].Kept);
                kept.Remove(key);
            }
        }

        public static string Describe() => $"backdrop textures: {Status}; {Applied} overwritten";
    }
}
