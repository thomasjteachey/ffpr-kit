using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // The room in fewer colors, the people in their own: the SNES takes a fixed color from its background layers (color
    // math on BG1 and BG2, not on the objects), as FF IV's event command F9 does. The PR's own ColorFade lays a color over
    // the whole picture, people too.
    //
    // The people are drawn between the tile layers: render queue 2450-2453 the ground, its water, shadows, doors and
    // torches, 2455 the people's bodies, 2456 the tiles that hide them. So three rectangles over the whole view, drawn at
    // 2454, take the color from all that lies under the people, clamped at 0, with the blend factors that the engine's own
    // color shader has: inverted, the color added, inverted back. (One queue draws the near ones first: that is their
    // order.) The layers above the people get a copy of their texture less the color, made the same way.
    //
    //   KIT:tint toggle <red> <green> <blue> <level 0-31> <frames a level>       a script command; it is done when the
    //       color is there. Colors: not 0 takes that color down. With a tint on, any toggle takes it off again.
    public static class FieldTint
    {
        public const string Command = "KIT:tint";
        const int Queue = 2454, PeopleQueue = 2455, Layer = 9;      // a layer the field's camera draws and the minimap's doesn't

        public sealed class Tint
        {
            public bool Red, Green, Blue;
            public int Level, FramesALevel = 1;      // how much is taken, of 31
        }

        public static Tint Now { get; private set; }         // what stays until it is taken off (a map change keeps it)
        public static string Status = "none";
        static float shown;                                  // the level on screen (its way there included)
        static float from, since;
        static bool toOff;

        static GameObject root;
        static readonly SpriteRenderer[] layers = new SpriteRenderer[3];
        static Camera camera;
        static int cameraSought;
        static bool noShader;

        sealed class Tiles { public Texture Was; public RenderTexture Less; public string Colors; }
        static readonly Dictionary<IntPtr, Tiles> textures = new Dictionary<IntPtr, Tiles>();                 // by the game's texture
        static readonly Dictionary<IntPtr, (Material Of, Texture Was)> materials = new Dictionary<IntPtr, (Material, Texture)>();
        static readonly HashSet<IntPtr> ours = new HashSet<IntPtr>();        // the copies
        static int sought = -1000;
        static (int, int) soughtOn;

        public static void Enable(HarmonyLib.Harmony h, Func<bool> active)
        {
            SysCalls.Register(h, Command, (args, mc) => Run(args, mc == null || mc.IsFirstClock()), active);
            Harness.Register("tint", args =>
            {
                if (args.Length > 0 && args[0] == "off") Clear();
                else if (args.Length > 0 && args[0] == "parts") return Parts();
                else if (args.Length == 6) Run(args, true);
                return $"tint: {Describe()}";
            }, "tint [off | toggle R G B LEVEL FRAMES | parts]: the color taken from the room's picture (FieldTint); parts: what the field's camera draws, and which of it gives the color away");
        }

        static string Describe() => $"{(Now == null ? "none" : $"{(Now.Red ? "red " : "")}{(Now.Green ? "green " : "")}{(Now.Blue ? "blue " : "")}-{Now.Level}/31")}, on screen {shown:0.#}; {Status}";

        // -> 1 while the color is on its way
        static int Run(string[] args, bool first)
        {
            if (args.Length != 6 || args[0] != "toggle") return 0;
            if (first)
            {
                if (Now != null) toOff = true;
                else
                {
                    var t = new Tint
                    {
                        Red = args[1] != "0", Green = args[2] != "0", Blue = args[3] != "0",
                        Level = Math.Clamp(int.Parse(args[4]), 0, 31), FramesALevel = Math.Max(1, int.Parse(args[5])),
                    };
                    if (t.Level == 0 || !(t.Red || t.Green || t.Blue)) return 0;        // nothing taken: no tint is on
                    Now = t;
                    toOff = false;
                }
                from = shown;
                since = Time.time;
            }
            return Step() ? 1 : 0;
        }

        // the color a step nearer to where it goes -> whether it is still on its way
        static bool Step()
        {
            if (Now == null) return false;
            float went = (Time.time - since) * 60f / Now.FramesALevel;
            float end = toOff ? 0 : Now.Level;
            shown = toOff ? Mathf.Max(end, from - Mathf.Floor(went)) : Mathf.Min(end, from + Mathf.Floor(went));
            Show();
            if (shown != end) return true;
            if (toOff) Clear();
            return false;
        }

        // the picture's own colors again (a new game, another save)
        public static void Clear()
        {
            Now = null;
            shown = 0;
            toOff = false;
            Show();
        }

        // every frame: on its way (its script may be gone by then), over the view of the field's camera, off anywhere else
        public static void Tick()
        {
            if (Now != null) Step();
            else if (root != null && root.activeSelf) Show();
        }

        static void Show()
        {
            try
            {
                bool on = Now != null && shown > 0 && FieldMaps.Controller != null;
                if (on && (camera == null || !camera.isActiveAndEnabled)) camera = Find();
                on &= camera != null && Build();
                if (root == null) return;
                float c = shown / 31f;
                var less = new Color(on && Now.Red ? c : 0, on && Now.Green ? c : 0, on && Now.Blue ? c : 0, 0);
                if (on) { Seek(); Paint(less); }
                else GiveBack();
                if (root.activeSelf != on) root.SetActive(on);
                if (!on) return;
                Status = $"under the people of {camera.name}, {materials.Count} layers above them";
                layers[1].material.SetColor("_Color", less);
                var at = camera.transform;
                float near = camera.nearClipPlane, deep = camera.farClipPlane - near;
                for (int i = 0; i < 3; i++) layers[i].transform.position = at.position + at.forward * (near + deep * Depths[i]);
            }
            catch (Exception e)
            {
                // (a room on its way out can be gone between two lines here: the next frame starts anew)
                Hooks.WarnOnce("fieldtint.show", e);
                Forget();
                if (++failures > 600) { Now = null; shown = 0; }
            }
        }

        static readonly float[] Depths = { 0.004f, 0.06f, 0.9f };      // (far enough apart to be told from each other)
        static int failures;

        // what the field's camera draws, by kind: how many, and how many of them give the color away
        static string Parts()
        {
            if (camera == null) { cameraSought = -1000; camera = Find(); }
            if (camera == null) return "tint parts: no field camera";
            var kinds = new SortedDictionary<string, (int All, int Tinted)>(StringComparer.Ordinal);
            bool on = root != null && root.activeSelf;
            foreach (var r in Object.FindObjectsOfType<Renderer>())
            {
                if (r == null || !r.enabled || !r.isVisible || !Drawn(r)) continue;
                var m = r.sharedMaterial;
                var sprite = r.TryCast<SpriteRenderer>();
                string name = r.name, tex = sprite != null ? "a sprite" : m != null && m.HasProperty("_MainTex") && m.mainTexture != null ? m.mainTexture.name : "-";
                string color = sprite != null ? sprite.color.ToString() : m != null && m.HasProperty("_Color") ? m.color.ToString() : "-";
                string kind = $"queue {m?.renderQueue ?? -1} order {r.sortingLayerID}/{r.sortingOrder} z {r.transform.position.z:0.#} {r.GetIl2CppType().Name} {new string(name.Where(c => !char.IsDigit(c)).ToArray())} | {m?.shader?.name} | {tex} | {color}";
                bool tinted = m != null && (materials.ContainsKey(m.Pointer) || on && m.renderQueue < Queue);
                kinds.TryGetValue(kind, out var n);
                kinds[kind] = (n.All + 1, n.Tinted + (tinted ? 1 : 0));
            }
            return "tint parts:\n" + string.Join("\n", kinds.Select(k => $"  {k.Key}: {k.Value.All}, tinted {k.Value.Tinted}"));
        }

        // the room's tile layers above the people, as they come
        static void Seek()
        {
            var map = (FieldMaps.Active?.MapId ?? -1, FieldMaps.Active?.Revision ?? -1);
            if (map == soughtOn && Time.frameCount - sought < 15) return;
            sought = Time.frameCount;
            if (map != soughtOn) GiveBack();            // (the last room's are gone)
            soughtOn = map;
            foreach (var t in textures.Values) t.Colors = null;             // (somebody may have painted the game's anew)
            foreach (var r in Object.FindObjectsOfType<MeshRenderer>())
            {
                var m = r != null && Drawn(r) && r.name.Contains("Layer_") ? r.sharedMaterial : null;
                if (m != null && m.renderQueue > PeopleQueue && !materials.ContainsKey(m.Pointer) && m.HasProperty("_MainTex") && m.mainTexture != null)
                    materials[m.Pointer] = (m, m.mainTexture);
            }
        }

        static bool Drawn(Renderer r) => (camera.cullingMask >> r.gameObject.layer & 1) != 0;      // (not the minimap's)

        static void Paint(Color less)
        {
            string colors = less.ToString();
            foreach (var (key, (m, _)) in new List<KeyValuePair<IntPtr, (Material Of, Texture Was)>>(materials))
            {
                var now = m == null ? null : m.mainTexture;
                if (now == null || ours.Contains(now.Pointer)) continue;
                if (!textures.TryGetValue(now.Pointer, out var t))
                {
                    var copy = new RenderTexture(now.width, now.height, 0, RenderTextureFormat.ARGB32) { filterMode = now.filterMode, wrapMode = now.wrapMode, hideFlags = HideFlags.HideAndDontSave };      // (the engine clears unused assets away with each room)
                    textures[now.Pointer] = t = new Tiles { Was = now, Less = copy };
                    ours.Add(copy.Pointer);
                }
                materials[key] = (m, now);
                m.mainTexture = t.Less;
            }
            var target = RenderTexture.active;                  // (Blit leaves its own there)
            foreach (var t in textures.Values)
            {
                if (t.Was == null || t.Less == null || t.Colors == colors && t.Less.IsCreated()) continue;
                t.Colors = colors;
                layers[1].material.SetColor("_Color", less);
                Graphics.Blit(t.Was, t.Less);
                for (int i = 0; i < 3; i++) Graphics.Blit(Texture2D.whiteTexture, t.Less, layers[i].material);
            }
            RenderTexture.active = target;
        }

        // the game's own textures and colors again
        static void GiveBack()
        {
            foreach (var (m, was) in materials.Values)
                if (m != null && m.mainTexture is { } now && ours.Contains(now.Pointer)) m.mainTexture = was;
            foreach (var t in textures.Values)
                if (t.Less != null) { t.Less.Release(); Object.Destroy(t.Less); }
            Forget();
        }

        static void Forget()
        {
            materials.Clear();
            textures.Clear();
            ours.Clear();
            soughtOn = (-1, -1);
        }

        static Camera Find()
        {
            if (Time.frameCount - cameraSought < 10) return null;
            cameraSought = Time.frameCount;
            foreach (var c in Object.FindObjectsOfType<Camera>())
                if (c != null && c.isActiveAndEnabled && c.name.StartsWith("CameraTileMap", StringComparison.Ordinal)) return c;
            return null;
        }

        static bool Build()
        {
            if (root != null) return true;
            if (noShader) return false;
            var shader = Shader.Find("Hidden/Internal-Colored");
            if (shader == null) { noShader = true; Status = "no color shader in this game"; Kit.Warn("[tint] " + Status); return false; }
            root = new GameObject("PrKit field tint") { layer = Layer };
            Object.DontDestroyOnLoad(root);
            var white = Texture2D.whiteTexture;
            for (int i = 0; i < 3; i++)
            {
                var go = new GameObject("PrKit field tint " + i) { layer = Layer };
                go.transform.SetParent(root.transform, false);
                go.transform.localScale = new Vector3(4000, 4000, 1);
                var sr = go.AddComponent<SpriteRenderer>();
                sr.sprite = Sprite.Create(white, new Rect(0, 0, white.width, white.height), new Vector2(0.5f, 0.5f), white.width);
                var m = new Material(shader) { renderQueue = Queue, hideFlags = HideFlags.HideAndDontSave };
                m.SetInt("_ZTest", 8);                          // always
                m.SetInt("_ZWrite", 0);
                m.SetInt("_Cull", 0);
                m.SetInt("_SrcBlend", i == 1 ? 1 : 4);          // the color added; the others: white by what the picture isn't
                m.SetInt("_DstBlend", i == 1 ? 1 : 0);
                m.SetColor("_Color", Color.white);
                sr.material = m;
                layers[i] = sr;
            }
            return true;
        }
    }
}
