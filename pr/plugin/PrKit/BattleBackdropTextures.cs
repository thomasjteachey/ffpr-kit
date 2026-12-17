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
    public static class BattleBackdropTextures
    {
        public static string Status = "off";
        public static int Applied;          // textures showing the pack's pixels now

        static string folder;
        static bool installed;
        // the game's texture -> its own pixels (a GPU copy), for the textures overwritten
        static readonly Dictionary<IntPtr, (Texture2D Game, Texture2D Kept)> kept = new Dictionary<IntPtr, (Texture2D, Texture2D)>();
        static readonly HashSet<string> warned = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        public static void Install(Harmony h)
        {
            if (installed) return;
            installed = Hooks.Patch(h, typeof(BattleBackgroundController), nameof(BattleBackgroundController.StartAnimation),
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

        public static void Started()
        {
            if (folder == null) return;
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
            int done = 0, missing = 0;
            var seen = new HashSet<IntPtr>();
            foreach (var r in root.GetComponentsInChildren<SpriteRenderer>(true))
            {
                var tex = r?.sprite?.texture;
                if (tex == null || !seen.Add(tex.Pointer)) continue;
                if (kept.ContainsKey(tex.Pointer)) { done++; continue; }
                var file = Path.Combine(folder, tex.name + ".png");
                if (!File.Exists(file)) { missing++; continue; }
                if (Overwrite(tex, file)) done++;
            }
            Applied = kept.Count;
            Status = $"{Path.GetFileName(folder)}: {done} textures of {main.sprite?.name} from the pack, {missing} the game's ({when})";
            Kit.Info($"[backdrop textures] {Status}");
        }

        static bool Overwrite(Texture2D game, string file)
        {
            Texture2D load = null, made = null, copy = null;
            try
            {
                load = new Texture2D(2, 2, TextureFormat.RGBA32, false);
                if (!ImageConversion.LoadImage(load, File.ReadAllBytes(file))) throw new InvalidDataException("bad PNG");
                if (load.width != game.width || load.height != game.height)
                {
                    if (warned.Add(file)) Kit.Warn($"[backdrop textures] {Path.GetFileName(file)} is {load.width}x{load.height}, the game's {game.width}x{game.height}: skipped");
                    return false;
                }
                // the same format as the game's (CopyTexture copies raw texels) and one level, as the game's are
                made = new Texture2D(game.width, game.height, game.format, false) { name = game.name };
                made.SetPixels32(load.GetPixels32());
                made.Apply(false, false);
                copy = new Texture2D(game.width, game.height, game.format, false) { name = game.name + " (game)", hideFlags = HideFlags.HideAndDontSave };
                Graphics.CopyTexture(game, 0, 0, copy, 0, 0);
                Graphics.CopyTexture(made, 0, 0, game, 0, 0);
                kept[game.Pointer] = (game, copy);
                copy = null;
                return true;
            }
            catch (Exception e)
            {
                if (warned.Add(file)) Kit.Warn($"[backdrop textures] {Path.GetFileName(file)}: {e.Message}");
                return false;
            }
            finally
            {
                if (load != null) Object.Destroy(load);
                if (made != null) Object.Destroy(made);
                if (copy != null) Object.Destroy(copy);
            }
        }

        // the game's pixels back on every texture still loaded
        static void Restore()
        {
            foreach (var (game, copy) in kept.Values)
            {
                try { if (game != null && copy != null) Graphics.CopyTexture(copy, 0, 0, game, 0, 0); }
                catch (Exception e) { Hooks.WarnOnce("backdroptextures.restore", e); }
                if (copy != null) Object.Destroy(copy);
            }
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
