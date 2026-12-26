#if FF4_BUILD || FF5_BUILD || FF6_BUILD
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using Il2CppInterop.Runtime;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // One particle layer of a battle effect in the colors of a ramp, or of a grade (EffectLooks). A layer's color is its
    // picture's times its particles' (at the start, and over their life). Whichever of the two has the color takes the
    // ramp, and the other only keeps how bright it is:
    //   - a material that maps its picture between two colors (the game's effect shader), or a picture with colors of
    //     its own: these are moved, and the particles' colors become grays;
    //   - a gray picture, or one mapped between near grays with colored particles: the particles' colors are moved.
    static class EffectRamps
    {
        const string Mapped = "GRDIENT_ON", Edged = "ALPHA_EDGE_ON";     // the effect shader's keywords, as it spells them
        static readonly string[] MapColors = { "_GradientBlackColor", "_GradientWhiteColor" };
        const string EdgeColor = "_AlphaEdgeColor";
        const float Tinted = 0.06f, NearGray = 0.15f;     // how far apart the parts of a color are that isn't a gray
        static readonly Dictionary<IntPtr, bool> colored = new Dictionary<IntPtr, bool>();

        // a color to a color, parts 0 to 1: a ColorRamp's Map, or Of a ColorGrade
        public delegate (double R, double G, double B) Change(double r, double g, double b);

        public static Change Of(ColorGrade grade) => (r, g, b) =>
        {
            double over = Math.Max(1, Math.Max(r, Math.Max(g, b)));      // a glow's color can be over full: its brightness stays
            byte Part(double v) => (byte)Math.Round(255 * Math.Clamp(v / over, 0, 1));
            var c = grade.Map(Part(r), Part(g), Part(b));
            return (over * c.R / 255, over * c.G / 255, over * c.B / 255);
        };

        // `material` is the layer's own copy; what is made for it goes in `made`
        public static void Paint(ParticleSystem ps, Material material, Change ramp, List<Object> made)
        {
            var main = ps.main;
            var start = main.startColor;
            var life = LifeColors.Read(ps);
            bool plain = IsGray(start) && (life == null || IsGray(life));
            bool painted = material != null && PaintPicture(material, plain, ramp, made);
            if (painted)
            {
                main.startColor = Each(start, Gray);
                if (life != null) LifeColors.Write(ps, Each(life, Gray));
            }
            else if (life == null || IsGray(life) && !IsGray(start))
                main.startColor = Each(start, c => Moved(c, ramp));
            else if (start.m_Mode == ParticleSystemGradientMode.Color)       // one color for all: the life's take it in
            {
                var one = start.m_ColorMax;
                LifeColors.Write(ps, Each(life, c => Moved(new Color(c.r * one.r, c.g * one.g, c.b * one.b, c.a), ramp)));
                main.startColor = new ParticleSystem.MinMaxGradient(new Color(1, 1, 1, one.a));
            }
            else
            {
                main.startColor = Each(start, c => Moved(c, ramp));
                LifeColors.Write(ps, Each(life, Gray));
            }
        }

        // moves the picture's own colors, false when it has none (`plain`: the particles' are gray too)
        static bool PaintPicture(Material material, bool plain, Change ramp, List<Object> made)
        {
            if (material.IsKeywordEnabled(Edged)) material.SetColor(EdgeColor, Moved(material.GetColor(EdgeColor), ramp));
            if (material.IsKeywordEnabled(Mapped))
            {
                if (!plain && Array.TrueForAll(MapColors, name => Spread(material.GetColor(name)) < NearGray)) return false;
                foreach (var name in MapColors) material.SetColor(name, Moved(material.GetColor(name), ramp));
                return true;
            }
            if (!(material.mainTexture?.TryCast<Texture2D>() is Texture2D picture) || !Colored(picture)) return false;
            var copy = Repainted(picture, ramp);
            made.Add(copy);
            material.mainTexture = copy;
            return true;
        }

        static Color Moved(Color c, Change ramp)
        {
            var (r, g, b) = ramp(c.r, c.g, c.b);
            return new Color((float)r, (float)g, (float)b, c.a);
        }

        static Color Gray(Color c)
        {
            float v = Mathf.Max(c.r, Mathf.Max(c.g, c.b));
            return new Color(v, v, v, c.a);
        }

        static float Spread(Color c) => Mathf.Max(c.r, Mathf.Max(c.g, c.b)) - Mathf.Min(c.r, Mathf.Min(c.g, c.b));
        static bool IsGray(Color c) => Spread(c) < Tinted;

        static bool IsGray(ParticleSystem.MinMaxGradient g) => g.m_Mode switch
        {
            ParticleSystemGradientMode.Color => IsGray(g.m_ColorMax),
            ParticleSystemGradientMode.TwoColors => IsGray(g.m_ColorMax) && IsGray(g.m_ColorMin),
            ParticleSystemGradientMode.TwoGradients => IsGray(g.m_GradientMax) && IsGray(g.m_GradientMin),
            _ => IsGray(g.m_GradientMax)
        };

        static bool IsGray(Gradient g)
        {
            const int Steps = 32;
            for (int i = 0; g != null && i <= Steps; i++) if (!IsGray(g.Evaluate(i / (float)Steps))) return false;
            return true;
        }

        // every color of a particle color setting changed: one color, two, or gradients over a life. `g` is the caller's
        // (the engine answers with a copy), and its gradients are the answer's.
        static ParticleSystem.MinMaxGradient Each(ParticleSystem.MinMaxGradient g, Func<Color, Color> change)
        {
            var to = new ParticleSystem.MinMaxGradient(change(g.m_ColorMax));
            to.m_Mode = g.m_Mode;
            to.m_ColorMin = change(g.m_ColorMin);
            if (g.m_GradientMax != null) to.m_GradientMax = Each(g.m_GradientMax, change);
            if (g.m_GradientMin != null) to.m_GradientMin = Each(g.m_GradientMin, change);
            return to;
        }

        // A gradient's colors, changed where the engine keeps them. Never Gradient.colorKeys, alphaKeys or SetKeys: the
        // game was built without the types of their keys, and the engine crashes making an array of them. The engine's
        // own gradient (2019.4.20, the same file in all six games) starts with eight colors, whose alphas belong to the
        // alpha keys; how many of the colors are keys is a byte at 0xA0. The first key is compared with what the engine
        // answers for the gradient's start: if they differ, the gradient stays as it is.
        static unsafe Gradient Each(Gradient g, Func<Color, Color> change)
        {
            const int MostKeys = 8, KeyCount = 0xA0;
            var colors = (Color*)g.m_Ptr;
            if (colors == null) return g;
            int count = ((byte*)colors)[KeyCount];
            var start = g.Evaluate(0);
            if (count < 1 || count > MostKeys || !Same(start, colors[0]))
            {
                if (!warned) Kit.Warn($"[effect looks] a gradient's keys aren't where they should be ({count} keys, starts {start}): left alone");
                warned = true;
                return g;
            }
            for (int i = 0; i < count; i++)
            {
                var to = change(colors[i]);
                to.a = colors[i].a;
                colors[i] = to;
            }
            return g;
        }

        static bool warned;
        static bool Same(Color a, Color b) => Mathf.Abs(a.r - b.r) + Mathf.Abs(a.g - b.g) + Mathf.Abs(a.b - b.b) < 0.02f;

        [SelfTest("kit.effects.gradient", Doc = "a particle's color gradient changed in place, and as the engine then plays it")]
        static IEnumerable<TestStep> GradientChanged(TestContext t)
        {
            bool Is(Color c, float r, float g, float b, float a) =>
                Math.Abs(c.r - r) + Math.Abs(c.g - g) + Math.Abs(c.b - b) + Math.Abs(c.a - a) < 0.02f;
            int key = 0;
            var two = Each(new Gradient(), _ => key++ == 0 ? Color.red : Color.blue);      // a new one: two white keys
            t.Check(Is(two.Evaluate(0), 1, 0, 0, 1) && Is(two.Evaluate(1), 0, 0, 1, 1) && Is(two.Evaluate(0.5f), 0.5f, 0, 0.5f, 1),
                $"white to red and blue: {two.Evaluate(0)}, {two.Evaluate(0.5f)}, {two.Evaluate(1)}");
            t.Check(!IsGray(two) && IsGray(new Gradient()), "which of the two is gray");
            var made = new GameObject("gradient test");
            try
            {
                var main = made.AddComponent<ParticleSystem>().main;
                main.startColor = new ParticleSystem.MinMaxGradient(Color.white) { m_Mode = ParticleSystemGradientMode.Gradient, m_GradientMax = two };
                var back = main.startColor;
                t.Check(back.m_Mode == ParticleSystemGradientMode.Gradient && Is(back.m_GradientMax.Evaluate(1), 0, 0, 1, 1), $"in a particle system: {back.m_Mode}");
                Each(back, _ => Color.green);
                t.Check(Is(main.startColor.m_GradientMax.Evaluate(1), 0, 0, 1, 1), "the engine's answer is a copy");
                main.startColor = back;
                t.Check(Is(main.startColor.m_GradientMax.Evaluate(1), 0, 1, 0, 1), "changed and given back");
            }
            finally { Object.Destroy(made); }
            yield break;
        }

        static bool Colored(Texture2D t)
        {
            if (colored.TryGetValue(t.Pointer, out bool known)) return known;
            double sum = 0;
            int n = 0;
            foreach (var p in PaintedTextures.Pixels(t))
            {
                if (p.a < 26) continue;
                sum += Math.Max(p.r, Math.Max(p.g, p.b)) - Math.Min(p.r, Math.Min(p.g, p.b));
                n++;
            }
            if (colored.Count > 512) colored.Clear();     // textures long unloaded
            return colored[t.Pointer] = n > 0 && sum / n / 255 >= Tinted;
        }

        static Texture2D Repainted(Texture2D t, Change ramp)
        {
            var px = PaintedTextures.Pixels(t);
            var moved = new Dictionary<int, Color32>();
            for (int i = 0; i < px.Length; i++)
            {
                var p = px[i];
                if (p.a == 0) continue;
                int key = p.r | p.g << 8 | p.b << 16;
                if (!moved.TryGetValue(key, out var to))
                {
                    var (r, g, b) = ramp(p.r / 255.0, p.g / 255.0, p.b / 255.0);
                    moved[key] = to = new Color32((byte)Math.Round(255 * r), (byte)Math.Round(255 * g), (byte)Math.Round(255 * b), 255);
                }
                px[i] = new Color32(to.r, to.g, to.b, p.a);
            }
            var copy = new Texture2D(t.width, t.height, TextureFormat.RGBA32, false)
            { name = t.name, filterMode = t.filterMode, wrapMode = t.wrapMode, hideFlags = HideFlags.HideAndDontSave };
            copy.SetPixels32(px);
            copy.Apply(false, true);
            return copy;
        }

        // A particle's color over its life. The game's own code never asks for it, so its assemblies left the property
        // out; the engine still has it, and is asked by name.
        static class LifeColors
        {
            const string Module = "UnityEngine.ParticleSystem/ColorOverLifetimeModule::";
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate byte Asked(ref IntPtr module);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void Passed(ref IntPtr module, IntPtr value);
            static readonly Asked enabled = Engine<Asked>("get_enabled_Injected");
            static readonly Passed get = Engine<Passed>("get_color_Injected"), set = Engine<Passed>("set_color_Injected");

            static T Engine<T>(string name) where T : Delegate
            {
                var at = IL2CPP.il2cpp_resolve_icall(Module + name);
                if (at != IntPtr.Zero) return Marshal.GetDelegateForFunctionPointer<T>(at);
                Kit.Warn($"[effect looks] the engine has no {Module}{name}: colors over a particle's life stay the game's");
                return null;
            }

            // null: the layer's particles keep their first color (or the engine doesn't tell)
            public static ParticleSystem.MinMaxGradient Read(ParticleSystem ps)
            {
                if (enabled == null || get == null || set == null) return null;
                var module = ps.Pointer;           // the module is a struct of one field, its particle system
                if (enabled(ref module) == 0) return null;
                var colors = new ParticleSystem.MinMaxGradient(Color.white);
                get(ref module, IL2CPP.il2cpp_object_unbox(colors.Pointer));
                return colors;
            }

            public static void Write(ParticleSystem ps, ParticleSystem.MinMaxGradient colors)
            {
                var module = ps.Pointer;
                set(ref module, IL2CPP.il2cpp_object_unbox(colors.Pointer));
            }
        }
    }
}
#endif
