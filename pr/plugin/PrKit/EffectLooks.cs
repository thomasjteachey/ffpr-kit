#if FF4_BUILD || FF5_BUILD || FF6_BUILD
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text.Json;
using HarmonyLib;
using Last.Data;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // A battle effect (a battle_effect_asset row) with another look: its particle layers recoloured, resized, redrawn
    // from a PNG or hidden, and layers of another of the game's effects played along with them. The effect stays the
    // game's: its timing, place, sound and animators are untouched, and its prefab isn't changed (other rows that use
    // it keep their look): each load of the row gets a copy.
    //
    //   EffectLooks.Install(harmony, looks, pngFolder);      looks: battle_effect_asset id -> its look
    //   EffectLooks.Use(harmony, looks, pngFolder);          again each time they change (a seed's)
    //
    // A look as data (EffectLook reads from JSON with the names in any case):
    //   { "layers": { "star": { "color": "#FFE040" }, "ring": { "hide": true }, "*": { "size": 0.5 } },
    //     "add": [ { "effect": 3, "layers": { "*": { "hide": true }, "ball_01": { "image": "ball.png" } } } ] }
    // A layer is named by its particle object; "Pillar_*" is every one whose name starts so, "*" every other one, and {}
    // leaves a layer as it is. The harness command `effectlooks` lists the layers of the last effect built.
    // "ramp" gives a layer other colors and keeps its light and dark (ColorRamp, EffectRamps): for an attack that is one
    // of the game's in another palette. tools/port_attack_looks.py makes these from an SNES ROM. "grade" does the same by a
    // ColorGrade: for colors that change by their hue and not by how light they are.
    public sealed class EffectLook
    {
        public Dictionary<string, LayerLook> Layers { get; set; }
        public List<AddedEffect> Add { get; set; }

        public sealed class LayerLook
        {
            public bool Hide { get; set; }
            public string[] Ramp { get; set; }                      // black to light: the layer's colors by how light they are
            public string Grade { get; set; }                       // a ColorGrade's text: the layer's colors changed by it
            public string Color { get; set; }                       // the particles' start colour (#RRGGBB, the game's opacity kept, or #RRGGBBAA)
            public float Size { get; set; } = 1;                    // times the game's
            public string Image { get; set; }                       // a PNG in the looks' folder, drawn unfiltered
            public Dictionary<string, string> Material { get; set; }   // the material's own colours (shader property: colour)
        }

        public sealed class AddedEffect
        {
            public int Effect { get; set; }                         // battle_effect_asset id
            public Dictionary<string, LayerLook> Layers { get; set; }
        }

        // the look a layer's name has: its own, else the longest "start*" it starts with
        public static T Named<T>(IReadOnlyDictionary<string, T> layers, string name) where T : class
        {
            if (layers.TryGetValue(name, out var own)) return own;
            T best = null;
            int length = -1;
            foreach (var row in layers)
            {
                int n = row.Key.Length - 1;
                if (n <= length || !row.Key.EndsWith('*') || !name.StartsWith(row.Key.Substring(0, n), StringComparison.Ordinal)) continue;
                best = row.Value;
                length = n;
            }
            return best;
        }
    }

    public static class EffectLooks
    {
        // an effect's loader (the game makes one per use) and what its look still waits for
        sealed class Load
        {
            public int Id;
            public EffectLook Look;
            public readonly List<(EffectLook.AddedEffect Part, EffectAssetLoader Loader)> Added = new List<(EffectLook.AddedEffect, EffectAssetLoader)>();
            public int Asked;      // IsCompleted calls answered "not yet" for the added effects
        }

        public static string Last = "";
        public static int Built;
        const int MaxWait = 600;   // IsCompleted calls (one or more a frame): then the effect plays without the added layers

        static IReadOnlyDictionary<int, EffectLook> looks;
        static string folder;
        static readonly Dictionary<IntPtr, Load> loads = new Dictionary<IntPtr, Load>();
        // effect id -> the game's prefab it was made from and the copy (rebuilt when the game has unloaded the prefab)
        static readonly Dictionary<int, (GameObject From, GameObject Copy, List<Object> Parts)> made =
            new Dictionary<int, (GameObject, GameObject, List<Object>)>();
        static readonly Dictionary<string, Texture2D> images = new Dictionary<string, Texture2D>(StringComparer.OrdinalIgnoreCase);
        static readonly Dictionary<string, ColorGrade> grades = new Dictionary<string, ColorGrade>();
        static GameObject shelf;
        static bool own;           // our own loader calls (an added effect comes with the game's look)

        public static void Install(Harmony h, IReadOnlyDictionary<int, EffectLook> effectLooks, string pngFolder)
        {
            if (looks == null) Use(h, effectLooks, pngFolder);
        }

        public static void Use(Harmony h, IReadOnlyDictionary<int, EffectLook> effectLooks, string pngFolder)
        {
            bool first = looks == null;
            if (first && (effectLooks == null || effectLooks.Count == 0)) return;
            looks = effectLooks ?? new Dictionary<int, EffectLook>();
            folder = pngFolder;
            foreach (int id in new List<int>(made.Keys)) Drop(id);
            images.Clear();
            if (!first) return;
            Hooks.Patch(h, typeof(EffectAssetLoader), nameof(EffectAssetLoader.Load), typeof(EffectLooks),
                postfix: nameof(Loading), args: new[] { typeof(int) });
            Hooks.Patch(h, typeof(EffectAssetLoader), nameof(EffectAssetLoader.IsCompleted), typeof(EffectLooks), postfix: nameof(Completed));
            Hooks.Patch(h, typeof(EffectAssetLoader), nameof(EffectAssetLoader.GetEffect), typeof(EffectLooks), postfix: nameof(Effect));
            Harness.Register("effectlooks", _ => $"effect looks: {looks.Count} rows; {Built} built; last: {Last}; recent: {string.Join(", ", recent)}",
                "effectlooks: the battle effects shown with a mod's look, and the last effects the game loaded (L) and showed (S)");
        }

        // the looks of a mod's data file: { "looks": { "<battle_effect_asset id>": a look } }; none without the file
        public static Dictionary<int, EffectLook> Read(string file)
        {
            if (file == null || !File.Exists(file)) return new Dictionary<int, EffectLook>();
            using var all = JsonDocument.Parse(File.ReadAllText(file));
            return all.RootElement.GetProperty("looks").Deserialize<Dictionary<int, EffectLook>>(
                new JsonSerializerOptions { PropertyNameCaseInsensitive = true });
        }

        // test runs: the last effects the game loaded (L id) and showed (S asset, * with a look)
        static readonly Queue<string> recent = new Queue<string>();
        static void Trace(string what)
        {
            if (!TestRun.Running) return;
            recent.Enqueue(what);
            if (recent.Count > 24) recent.Dequeue();
        }

        public static void Loading(EffectAssetLoader __instance, int __0)
        {
            if (own) return;
            Trace($"L {__0}");
            try
            {
                loads.Remove(__instance.Pointer);
                if (!looks.TryGetValue(__0, out var look)) return;
                var load = new Load { Id = __0, Look = look };
                foreach (var part in look.Add ?? new List<EffectLook.AddedEffect>())
                {
                    var loader = new EffectAssetLoader();
                    own = true;
                    try { loader.Load(part.Effect); } finally { own = false; }
                    load.Added.Add((part, loader));
                }
                loads[__instance.Pointer] = load;
            }
            catch (Exception e) { Hooks.WarnOnce("effectlooks.load", e); }
        }

        public static void Completed(EffectAssetLoader __instance, ref bool __result)
        {
            if (own || !__result || !loads.TryGetValue(__instance.Pointer, out var load) || load.Added.Count == 0) return;
            try { if (!AddedReady(load) && ++load.Asked <= MaxWait) __result = false; }
            catch (Exception e) { Hooks.WarnOnce("effectlooks.wait", e); }
        }

        static bool AddedReady(Load load)
        {
            bool ready = true;
            own = true;
            try
            {
                foreach (var (_, loader) in load.Added)
                {
                    loader.UpdateLoad();
                    ready &= loader.IsCompleted();
                }
            }
            finally { own = false; }
            return ready;
        }

        public static void Effect(EffectAssetLoader __instance, ref GameObject __result)
        {
            if (own) return;
            bool mine = loads.TryGetValue(__instance.Pointer, out var load);
            Trace($"S {(__result == null ? "nothing" : __result.name)}{(mine ? "*" : "")}");
            if (!mine || __result == null) return;
            try
            {
                if (made.TryGetValue(load.Id, out var m))
                {
                    if (m.Copy != null && m.From != null && m.From.Pointer == __result.Pointer) { __result = m.Copy; return; }
                    Drop(load.Id);
                }
                // the copies of effects the game has let go: a mod may dress every effect of the game
                foreach (int id in new List<int>(made.Keys)) if (made[id].From == null) Drop(id);
                var parts = new List<Object>();      // the materials and pictures made for it
                var copy = Build(__result, load, parts);
                made[load.Id] = (__result, copy, parts);
                __result = copy;
            }
            catch (Exception e) { Hooks.WarnOnce("effectlooks.build", e); }   // the game's own look
        }

        static void Drop(int id)
        {
            var m = made[id];
            if (m.Copy != null) Object.Destroy(m.Copy);
            foreach (var part in m.Parts) if (part != null) Object.Destroy(part);
            made.Remove(id);
        }

        static GameObject Build(GameObject prefab, Load load, List<Object> parts)
        {
            if (shelf == null)
            {
                shelf = new GameObject("PrKitEffectLooks") { hideFlags = HideFlags.HideAndDontSave };
                shelf.SetActive(false);   // nothing under it plays; the game instantiates the copy elsewhere
                Object.DontDestroyOnLoad(shelf);
            }
            var copy = Object.Instantiate(prefab, shelf.transform);
            copy.name = prefab.name;
            int changed = Dress(copy, load.Look.Layers, parts);
            int added = 0;
            foreach (var (part, loader) in load.Added)
            {
                GameObject other;
                own = true;
                try { other = loader.GetEffect(); } finally { own = false; }
                var from = other?.GetComponentInChildren<Last.Battle.EffectPositionInfo>(true);
                var to = copy.GetComponentInChildren<Last.Battle.EffectPositionInfo>(true);
                if (from == null || to == null) { Kit.Warn($"[effect looks] effect {load.Id}: effect {part.Effect}'s layers aren't there, left out"); continue; }
                var layer = Object.Instantiate(from.gameObject, to.transform);
                Object.DestroyImmediate(layer.GetComponent<Last.Battle.EffectPositionInfo>());   // it plays as part of this effect
                added += Dress(layer, part.Layers, parts);
            }
            Built++;
            var names = new List<string>();
            foreach (var ps in copy.GetComponentsInChildren<ParticleSystem>(true)) names.Add(ps.gameObject.name);
            Last = $"effect {load.Id}: {changed} layers changed, {added} of other effects; layers {string.Join(" ", names)}";
            Hooks.NoteOnce($"effectlooks-{load.Id}", () => $"[effect looks] {Last}");
            if (TestRun.Running) Harness.Note($"[effect looks] {Last}");
            return copy;
        }

        static int Dress(GameObject root, Dictionary<string, EffectLook.LayerLook> layers, List<Object> parts)
        {
            if (layers == null || layers.Count == 0) return 0;
            int n = 0;
            foreach (var ps in root.GetComponentsInChildren<ParticleSystem>(true))
            {
                var look = ps == null ? null : EffectLook.Named(layers, ps.gameObject.name);
                if (look == null) continue;
                var renderer = ps.GetComponent<ParticleSystemRenderer>();
                var main = ps.main;
                n++;
                if (look.Hide)
                {
                    main.maxParticles = 0;
                    if (renderer != null) renderer.enabled = false;
                    continue;
                }
                bool redraws = renderer != null && (look.Image != null || look.Material != null || look.Ramp != null || look.Grade != null);
                var material = redraws && renderer.sharedMaterial != null ? new Material(renderer.sharedMaterial) : null;   // this copy's own: the game's stays as it is
                if (material != null) parts.Add(material);
                if (look.Ramp != null) EffectRamps.Paint(ps, material, ColorRamp.Parse(look.Ramp).Map, parts);
                if (look.Grade != null) EffectRamps.Paint(ps, material, EffectRamps.Of(Grade(look.Grade)), parts);
                if (look.Color != null)
                {
                    var colour = Colour(look.Color);
                    if (look.Color.TrimStart('#').Length == 6) colour.a = main.startColor.color.a;
                    main.startColor = new ParticleSystem.MinMaxGradient(colour);
                }
                if (look.Size != 1) main.startSizeMultiplier *= look.Size;
                if (material == null) continue;
                if (look.Image != null) material.mainTexture = Image(look.Image);
                foreach (var c in look.Material ?? new Dictionary<string, string>()) material.SetColor(c.Key, Colour(c.Value));
                renderer.material = material;
            }
            return n;
        }

        static ColorGrade Grade(string text)
        {
            if (!grades.TryGetValue(text, out var g)) grades[text] = g = ColorGrade.Parse(text);
            return g;
        }

        static Texture2D Image(string name)
        {
            if (images.TryGetValue(name, out var t) && t != null) return t;
            t = new Texture2D(2, 2, TextureFormat.RGBA32, false) { name = name, filterMode = FilterMode.Point, wrapMode = TextureWrapMode.Clamp, hideFlags = HideFlags.HideAndDontSave };
            if (!ImageConversion.LoadImage(t, File.ReadAllBytes(Path.Combine(folder, name)))) throw new InvalidDataException($"{name} isn't a PNG");
            return images[name] = t;
        }

        // "#RRGGBB" or "#RRGGBBAA"
        public static Color Colour(string text)
        {
            var hex = text.TrimStart('#');
            if (hex.Length != 6 && hex.Length != 8) throw new FormatException($"'{text}' isn't #RRGGBB or #RRGGBBAA");
            float Part(int i) => byte.Parse(hex.Substring(i, 2), NumberStyles.HexNumber, CultureInfo.InvariantCulture) / 255f;
            return new Color(Part(0), Part(2), Part(4), hex.Length == 8 ? Part(6) : 1);
        }
    }
}
#endif
