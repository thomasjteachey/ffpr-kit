using System;
using System.Collections.Generic;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // The game's own textures with other pixels, in place on the GPU (Graphics.CopyTexture), so that everything cut from
    // them (sprites, animation frames, map tiles) shows the new ones where it is. The game's pixels are kept and go back
    // on. One of these for each thing that paints: battle backgrounds (BattleBackdropTextures), a map's tiles
    // (RoomColors), a scene on screen (SceneColors), a scene's sprite sheets (SheetArt).
    public sealed class PaintedTextures
    {
        readonly string tag;
        // the game's texture -> its own pixels (a GPU copy) and what it shows now
        readonly Dictionary<IntPtr, (Texture2D Game, Texture2D Kept, string Shows)> kept =
            new Dictionary<IntPtr, (Texture2D, Texture2D, string)>();
        readonly HashSet<string> warned = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        // `tag`: what the log calls the user
        public PaintedTextures(string tag) { this.tag = tag; }

        public int Count => kept.Count;

        // What `game` shows from now on, by a name for it (asked for `pixels` only when it shows something else): they get
        // the game's own pixels, bottom row first, to change or replace, and may answer null: it stays as it is. False when
        // it isn't shown: no pixels, or a texture that can't be painted (compressed), which is said once.
        public bool Paint(Texture2D game, string shows, Func<Func<Color32[]>, Color32[]> pixels)
        {
            bool had = kept.TryGetValue(game.Pointer, out var was);
            if (had && was.Shows == shows) return true;
            Texture2D made = null, copy = null;
            try
            {
                var px = pixels(() => Pixels(had ? was.Kept : game));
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

        // the game's own pixels in a grade's colors. `marks`: see Repaint
        public bool Paint(Texture2D game, string shows, ColorGrade colors, bool marks = false) => Paint(game, shows, own =>
        {
            var px = own();
            Repaint(px, colors, marks);
            return px;
        });

        // said once for each `about`
        public void Warn(string about, string what)
        {
            if (warned.Add(about)) Kit.Warn($"[{tag}] {what}");
        }

        // one texture as the game has it again (false: it was)
        public bool PutBack(IntPtr texture)
        {
            if (!kept.TryGetValue(texture, out var k)) return false;
            if (k.Game != null && k.Kept != null) Graphics.CopyTexture(k.Kept, 0, 0, k.Game, 0, 0);
            if (k.Kept != null) Object.Destroy(k.Kept);
            kept.Remove(texture);
            return true;
        }

        // the game's pixels back on every texture still loaded
        public void Restore()
        {
            foreach (var texture in new List<IntPtr>(kept.Keys))
                try { PutBack(texture); }
                catch (Exception e) { Hooks.WarnOnce("paintedtextures.restore", e); }
            kept.Clear();
        }

        // textures the game has unloaded since (their bundle let go): it loads its own pixels again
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

        // `px` in a grade's colors, in place. A map's tiles hold marks too, colors whose parts are all none or full: the
        // shader puts the animated color of that number there, so with `marks` they stay.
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
