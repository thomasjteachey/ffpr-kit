using System;
using System.Collections.Generic;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // Textures of the game's with other pixels, overwritten in place on the GPU (Graphics.CopyTexture): whatever draws
    // them (sprites, animation frames, map meshes) keeps its place and only the pixels change. The game's own pixels are
    // kept, and put back when they are wanted again. One of these holds one user's textures.
    public sealed class TexturePaint
    {
        readonly Action<string> problem;
        // the game's texture -> its own pixels (a GPU copy) and what it shows now
        readonly Dictionary<IntPtr, (Texture2D Game, Texture2D Kept, string Shows)> kept =
            new Dictionary<IntPtr, (Texture2D, Texture2D, string)>();
        readonly HashSet<string> warned = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        public TexturePaint(Action<string> problem) { this.problem = problem; }

        public int Count => kept.Count;

        // The texture shows what `make` makes of its own pixels (null: nothing to show, it stays as it is). `shows` names
        // that, so a texture that shows it already is left alone. False when it isn't shown.
        public bool Put(Texture2D game, string shows, Func<Texture2D, Color32[]> make)
        {
            bool had = kept.TryGetValue(game.Pointer, out var was);
            if (had && was.Shows == shows) return true;
            Texture2D made = null, copy = null;
            try
            {
                var px = make(had ? was.Kept : game);
                if (px == null) return false;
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
                Warn(shows, $"{game.name}: {e.Message}");
                return false;
            }
            finally
            {
                if (made != null) Object.Destroy(made);
                if (copy != null) Object.Destroy(copy);
            }
        }

        // The texture's own pixels in a grade's colors. `marks`: see Repaint.
        public bool Put(Texture2D game, string shows, ColorGrade grade, bool marks = false) => Put(game, shows, own =>
        {
            var px = Pixels(own);
            Repaint(px, grade, marks);
            return px;
        });

        // said once for each `about`
        public void Warn(string about, string what)
        {
            if (warned.Add(about)) problem(what);
        }

        // one texture as the game has it again
        public void PutBack(IntPtr texture)
        {
            if (!kept.TryGetValue(texture, out var k)) return;
            if (k.Game != null && k.Kept != null) Graphics.CopyTexture(k.Kept, 0, 0, k.Game, 0, 0);
            if (k.Kept != null) Object.Destroy(k.Kept);
            kept.Remove(texture);
        }

        // the game's pixels back on every texture still loaded
        public void Restore()
        {
            foreach (var texture in new List<IntPtr>(kept.Keys))
                try { PutBack(texture); }
                catch (Exception e) { Hooks.WarnOnce("texturepaint.restore", e); }
            kept.Clear();
        }

        // Textures the game has unloaded since (their bundle let go): it loads its own pixels again.
        public void Prune()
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

        // a texture's pixels, whether the game left them readable or not (drawn to a target and read back)
        public static Color32[] Pixels(Texture2D t)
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

        // Pixels in a grade's colors. A map's tiles hold marks too, colors whose parts are all none or full: the shader puts
        // the animated color of that number there, so with `marks` they stay.
        public static void Repaint(Color32[] px, ColorGrade colors, bool marks = false)
        {
            Color32 from = default, to = default;
            bool any = false;
            for (int i = 0; i < px.Length; i++)
            {
                var p = px[i];
                if (p.a == 0 || (marks && p.r is 0 or 255 && p.g is 0 or 255 && p.b is 0 or 255)) continue;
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
    }
}
