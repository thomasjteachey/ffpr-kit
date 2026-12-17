using System;
using System.Collections.Generic;
using UnityEngine;

namespace PrKit
{
    // The parts a battle background draws besides its picture. A background prefab (BgPrefab...) shows its picture with
    // one SpriteRenderer, and some add more renderers on top: animated parts (torches, water, lights) whose Animators
    // cycle sprites cut from a texture of their own (BG_FF5_12_Animtex), or a second layer. A mod that gives the main
    // renderer a whole picture of its own (one that already has those parts drawn in) hides them, or the remaster's
    // art keeps drawing over the mod's picture.
    //
    //   static readonly BackdropLayers layers = new BackdropLayers();
    //   layers.Hide(mainRenderer);   each frame while the mod's picture shows (cheap: an animation can turn a renderer
    //                                back on, so it is turned off again)
    //   layers.Show();               the game's own picture back (also done by Hide for a different picture)
    //
    // Hide turns off the other renderers under the picture's prefab and the Animators/Animations that drive them;
    // Show puts back each one's own setting.
    public sealed class BackdropLayers
    {
        readonly List<(Renderer Renderer, bool Was)> renderers = new List<(Renderer, bool)>();
        readonly List<(Behaviour Driver, bool Was)> drivers = new List<(Behaviour, bool)>();
        SpriteRenderer picture;

        public int Count => renderers.Count;    // renderers hidden now
        public int Rehidden { get; private set; } // times one came back on while hidden (an animation turned it on)
        public string Names { get; private set; } = "";

        // The background prefab's root above a renderer of its picture: the nearest BgPrefab..., else the renderer's parent.
        public static Transform Root(Component picture)
        {
            var t = picture.transform;
            var root = t;
            while (root.parent != null && !root.name.StartsWith("BgPrefab", StringComparison.Ordinal)) root = root.parent;
            if (!root.name.StartsWith("BgPrefab", StringComparison.Ordinal)) root = t.parent ?? t;
            return root;
        }

        // Returns the number of renderers hidden.
        public int Hide(SpriteRenderer main)
        {
            if (main == null) { Show(); return 0; }
            if (main != picture)
            {
                Show();
                picture = main;
                Rehidden = 0;
                var root = Root(main);
                var names = new List<string>();
                var all = Query<Renderer>(root);
                if (failed.Contains(nameof(Renderer)))   // the picture's own kind always resolves
                    foreach (var s in Query<SpriteRenderer>(root)) all.Add(s);
                foreach (var r in all)
                {
                    if (r == null || r == main) continue;
                    renderers.Add((r, r.enabled));
                    names.Add(r.name);
                }
                // each kind on its own: a game whose build never used a kind (FF V: no generic instance for one of
                // these) throws for it, and the others still go
                foreach (var a in Query<Animator>(root))
                    if (a != null) drivers.Add((a, a.enabled));
                foreach (var a in Query<Animation>(root))
                    if (a != null) drivers.Add((a, a.enabled));
                foreach (var (d, _) in drivers) d.enabled = false;
                foreach (var (r, _) in renderers) r.enabled = false;
                Names = string.Join(", ", names);
                return renderers.Count;
            }
            foreach (var (r, _) in renderers)
                if (r != null && r.enabled) { r.enabled = false; Rehidden++; }
            return renderers.Count;
        }

        static readonly HashSet<string> failed = new HashSet<string>();

        static List<T> Query<T>(Transform root) where T : Component
        {
            var found = new List<T>();
            try { foreach (var c in root.GetComponentsInChildren<T>(true)) found.Add(c); }
            catch (Exception)
            {
                // this game's build has no lookup for the kind (FF V: Animation): skipped
                if (failed.Add(typeof(T).Name))
                    Kit.Info($"[backdrop layers] {typeof(T).Name}: no lookup in this game, skipped");
            }
            return found;
        }

        public void Show()
        {
            foreach (var (d, was) in drivers)
                try { if (d != null) d.enabled = was; } catch (Exception) { }   // gone with its background
            foreach (var (r, was) in renderers)
                try { if (r != null) r.enabled = was; } catch (Exception) { }
            drivers.Clear();
            renderers.Clear();
            picture = null;
            Names = "";
        }

        public string Describe() => renderers.Count == 0 ? "no other background layers hidden"
            : $"{renderers.Count} other background layers hidden ({Names}), {drivers.Count} animations stopped, {Rehidden} turned back on";
    }
}
