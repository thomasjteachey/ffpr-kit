using System;
using System.Collections.Generic;
using UnityEngine;

namespace PrKit
{
    // The colours of a scene that is on screen moved to another palette: a mod needs no picture files for it, and the
    // pictures' placement, frames and light stay the game's. TexturePaint paints the textures and keeps the game's
    // pixels; this finds what a renderer draws, and does the colours materials multiply their pictures with.
    //
    //   var colors = new SceneColors("[my mod]");
    //   colors.Texture(texture, grade);          one texture (a second call leaves it as it is)
    //   colors.Pictures(renderer, grade);        what a renderer draws: its sprite's texture, or its materials' main ones
    //   colors.Color(material, property, grade); a colour of a material
    //   colors.Restore();                        everything as the game had it (also before another grade)
    //
    // A texture in a format that takes no single pixels (compressed) is left alone and noted.
    public sealed class SceneColors
    {
        readonly TexturePaint paint;
        readonly Dictionary<(IntPtr, string), (Material Of, Color Was)> colors = new Dictionary<(IntPtr, string), (Material, Color)>();
        readonly HashSet<string> refused = new HashSet<string>(StringComparer.Ordinal);

        public SceneColors(string tag) { paint = new TexturePaint(what => Kit.Warn($"{tag} colours: {what}")); }

        public int Textures => paint.Count;
        public int Colors => colors.Count;

        public bool Pictures(Renderer of, ColorGrade grade)
        {
            if (of == null) return false;
            var sprite = of.TryCast<SpriteRenderer>();
            if (sprite != null) return Texture(sprite.sprite?.texture, grade);
            bool any = false;
            foreach (var m in of.sharedMaterials)
                if (m != null && m.HasProperty("_MainTex")) any |= Texture(m.mainTexture?.TryCast<Texture2D>(), grade);
            return any;
        }

        public bool Texture(Texture2D game, ColorGrade grade)
        {
            if (game == null || refused.Contains(game.name)) return false;
            if (paint.Put(game, "scene", grade)) return true;
            refused.Add(game.name);
            return false;
        }

        public bool Color(Material of, string property, ColorGrade grade)
        {
            if (of == null || !of.HasProperty(property)) return false;
            var key = (of.Pointer, property);
            if (colors.ContainsKey(key)) return true;
            var was = of.GetColor(property);
            colors[key] = (of, was);
            Color32 from = was;
            var to = grade.Map(from.r, from.g, from.b);
            of.SetColor(property, new Color(to.R / 255f, to.G / 255f, to.B / 255f, was.a));
            return true;
        }

        public void Restore()
        {
            paint.Restore();
            foreach (var pair in colors)
                if (pair.Value.Of != null) pair.Value.Of.SetColor(pair.Key.Item2, pair.Value.Was);
            colors.Clear();
        }

        // pictures and materials the game has unloaded since: it loads its own again, so they aren't changed any more
        public void Prune()
        {
            paint.Prune();
            List<(IntPtr, string)> left = null;
            foreach (var pair in colors)
                if (pair.Value.Of == null) (left ??= new List<(IntPtr, string)>()).Add(pair.Key);
            if (left != null) foreach (var key in left) colors.Remove(key);
        }
    }
}
