using System;
using System.Collections.Generic;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // The colours of the game's own pictures changed by a function while they are on screen: a mod that recolours a
    // scene needs no picture files, and the pictures' placement, frames and light stay the game's. Each texture is
    // overwritten in place on the GPU (as BattleBackdropTextures does with a pack's PNGs), so everything that draws
    // it changes at once; its own pixels are kept and put back by Restore.
    //
    //   var colors = new SceneColors("[my mod]");
    //   colors.Texture(texture, change);          one texture (a second call leaves it as it is)
    //   colors.Pictures(renderer, change);        what a renderer draws: its sprite's texture, or its materials' main ones
    //   colors.Color(material, property, change); a colour a material multiplies its picture with
    //   colors.Restore();                         everything as the game had it
    //
    // A texture in a format that takes no single pixels (compressed) is left alone and noted once.
    public sealed class SceneColors
    {
        readonly string tag;
        readonly Dictionary<IntPtr, (Texture2D Game, Texture2D Kept)> textures = new Dictionary<IntPtr, (Texture2D, Texture2D)>();
        readonly Dictionary<(IntPtr, string), (Material Of, Color Was)> colors = new Dictionary<(IntPtr, string), (Material, Color)>();
        readonly HashSet<string> refused = new HashSet<string>(StringComparer.Ordinal);

        public SceneColors(string tag) { this.tag = tag; }

        public int Textures => textures.Count;
        public int Colors => colors.Count;

        public bool Pictures(Renderer of, Func<Color32, Color32> change)
        {
            if (of == null) return false;
            var sprite = of.TryCast<SpriteRenderer>();
            if (sprite != null) return Texture(sprite.sprite?.texture, change);
            bool any = false;
            foreach (var m in of.sharedMaterials)
                if (m != null && m.HasProperty("_MainTex")) any |= Texture(m.mainTexture?.TryCast<Texture2D>(), change);
            return any;
        }

        public bool Texture(Texture2D game, Func<Color32, Color32> change)
        {
            if (game == null || refused.Contains(game.name)) return false;
            if (textures.ContainsKey(game.Pointer)) return true;
            Texture2D read = null, made = null, copy = null;
            var was = RenderTexture.active;
            RenderTexture rt = null;
            try
            {
                // the game's textures can't be read directly: through a render texture
                rt = RenderTexture.GetTemporary(game.width, game.height, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
                Graphics.Blit(game, rt);
                RenderTexture.active = rt;
                read = new Texture2D(game.width, game.height, TextureFormat.RGBA32, false);
                read.ReadPixels(new Rect(0, 0, game.width, game.height), 0, 0);
                RenderTexture.active = was;
                var px = read.GetPixels32();
                Change(px, change);
                // the same format as the game's: CopyTexture copies raw texels
                made = new Texture2D(game.width, game.height, game.format, false);
                made.SetPixels32(px);
                made.Apply(false, false);
                copy = new Texture2D(game.width, game.height, game.format, false) { name = game.name + " (game)", hideFlags = HideFlags.HideAndDontSave };
                Graphics.CopyTexture(game, 0, 0, copy, 0, 0);
                Graphics.CopyTexture(made, 0, 0, game, 0, 0);
                textures[game.Pointer] = (game, copy);
                copy = null;
                return true;
            }
            catch (Exception e)
            {
                if (refused.Add(game.name)) Kit.Warn($"{tag} colours of {game.name} ({game.format}): {e.Message}");
                return false;
            }
            finally
            {
                RenderTexture.active = was;
                if (rt != null) RenderTexture.ReleaseTemporary(rt);
                if (read != null) Object.Destroy(read);
                if (made != null) Object.Destroy(made);
                if (copy != null) Object.Destroy(copy);
            }
        }

        // a picture has few colours next to its pixels: each is worked out once
        static void Change(Color32[] px, Func<Color32, Color32> change)
        {
            var done = new Dictionary<int, Color32>();
            for (int i = 0; i < px.Length; i++)
            {
                var p = px[i];
                if (p.a == 0) continue;
                int key = p.r << 16 | p.g << 8 | p.b;
                if (!done.TryGetValue(key, out var to)) done[key] = to = change(new Color32(p.r, p.g, p.b, 255));
                px[i] = new Color32(to.r, to.g, to.b, p.a);
            }
        }

        public bool Color(Material of, string property, Func<Color32, Color32> change)
        {
            if (of == null || !of.HasProperty(property)) return false;
            var key = (of.Pointer, property);
            if (colors.ContainsKey(key)) return true;
            var was = of.GetColor(property);
            colors[key] = (of, was);
            Color to = change((Color32)was);
            to.a = was.a;
            of.SetColor(property, to);
            return true;
        }

        public void Restore()
        {
            foreach (var (game, copy) in textures.Values)
            {
                try { if (game != null && copy != null) Graphics.CopyTexture(copy, 0, 0, game, 0, 0); }
                catch (Exception e) { Hooks.WarnOnce("scenecolors.restore", e); }
                if (copy != null) Object.Destroy(copy);
            }
            textures.Clear();
            foreach (var pair in colors)
                if (pair.Value.Of != null) pair.Value.Of.SetColor(pair.Key.Item2, pair.Value.Was);
            colors.Clear();
        }

        // pictures the game has unloaded since: it loads its own pixels again, so they aren't changed any more
        public void Prune()
        {
            List<IntPtr> gone = null;
            foreach (var pair in textures)
                if (pair.Value.Game == null) (gone ??= new List<IntPtr>()).Add(pair.Key);
            if (gone != null)
                foreach (var key in gone)
                {
                    if (textures[key].Kept != null) Object.Destroy(textures[key].Kept);
                    textures.Remove(key);
                }
            List<(IntPtr, string)> left = null;
            foreach (var pair in colors)
                if (pair.Value.Of == null) (left ??= new List<(IntPtr, string)>()).Add(pair.Key);
            if (left != null) foreach (var key in left) colors.Remove(key);
        }
    }
}
