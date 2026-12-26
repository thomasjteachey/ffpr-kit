using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.Json;
using Last.Map;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit.Events
{
    // A picture drawn over a PR room's tiles: a layer the mod's SNES room has and the PR has nowhere to show. The PR
    // has no BG3: vanilla's BG3 water and mist were painted into each map group's own tiles, so a BG3 layer a mod adds
    // (one floods the Cave to the Ancient Castle's ladder room) has no art in the room's atlas. The port
    // takes the SNES's own picture of it (tools/snes_bg3_overlay.py: room_overlays.json and room_overlays/*.png in the
    // port's Magicite folder), and any kit plugin with an installed port draws it here: the room's tiles stay, the
    // picture goes over them at 16 px a cell, its cell (0, 0) on the PR cell (x, y). Over: "sprites" when the SNES
    // draws the layer over its sprites too (BG3's priority bit: a flooded room's pool, so a character in it is under the water),
    // drawn over the characters and every layer; "tiles" when the sprites go over it, drawn over the ground layer only
    // (the BG1 tiles the SNES draws in front of BG3 are clear in the picture). Its alpha is the SNES's blend (half: 128).
    // A layer the SNES animates (a pool that ripples) has frames and a timeline: one cycle of [frame, SNES frames held],
    // played at the SNES's 60.1 frames a second.
    //   {"overlays": [{"pr_map": 511, "png": "room_overlays/snes_402.png", "x": 13, "y": 44, "blend": "half", "over": "sprites",
    //                  "frames": ["room_overlays/snes_402.png", "room_overlays/snes_402_1.png"], "timeline": [[0, 8], [1, 8]]}]}
    // FeatureHost calls Start at load (and on a port reload) and Update every frame; a plugin without a FeatureHost
    // (one with no port package) makes the two calls itself. Each plugin compiles its own copy of the kit: the first copy
    // that finds overlays draws them (AppDomain data), the others stand aside. Harness: `overlay` (state), `overlay off|on`.
    public static class RoomOverlays
    {
        public const string PackageFile = "room_overlays.json";
        const string ClaimKey = "prkit.overlays.host";
        // what this copy can draw: 2, animated frames and the follow in the field's scroll. The newest copy draws.
        const string VersionKey = "prkit.overlays.version";
        const int Version = 2;

        public static string State { get; private set; } = "no overlays";
        public static bool Hosting { get; private set; }

        sealed class Entry
        {
            public int PrMap, X, Y;
            public string Png, Blend, Over;
            public List<string> Frames;       // null: one picture
            public List<(int Frame, int Held)> Timeline;
        }

        // a shown picture's frames, cycling
        sealed class Anim
        {
            public SpriteRenderer Renderer;
            public Sprite[] Frames;
            public (int Frame, int Held)[] Timeline;
            public int Period, Showing = -1;
        }

        const double SnesHz = 60.0988;    // NTSC SNES frames a second
        static readonly Dictionary<int, List<Entry>> byMap = new Dictionary<int, List<Entry>>();
        static readonly Dictionary<string, Texture2D> textures = new Dictionary<string, Texture2D>();
        static readonly List<GameObject> shown = new List<GameObject>();
        // each shown picture's top-left corner in the map's own frame (FieldController.ConvertCellPositionToWorldPosition)
        static readonly List<Vector3> corners = new List<Vector3>();
        static readonly List<Anim> anims = new List<Anim>();
        static Last.Map.Renderer.BaseMapRenderer mapRenderer;
        static int seenRevision = -1, tries, centreX = int.MinValue, centreY, updatedFrame = -1, scrollMoves, lateMoves;
        static bool off, registered, scrollHook, hookTried;

        // the overlays of every installed port (Magicite folders holding room_overlays.json); again on a reload
        public static void Start()
        {
            byMap.Clear();
            Clear();
            seenRevision = -1;
            int n = 0;
            var files = new List<string>();
            try
            {
                var dir = MagiciteDir.ImportDir;
                if (Directory.Exists(dir))
                    foreach (var f in Directory.GetDirectories(dir).OrderBy(x => x))
                        if (File.Exists(Path.Combine(f, PackageFile))) files.Add(Path.Combine(f, PackageFile));
            }
            catch (Exception e) { Kit.Warn($"[overlay] {e.Message}"); }
            foreach (var file in files)
            {
                try
                {
                    string folder = Path.GetDirectoryName(file);
                    using var doc = JsonDocument.Parse(File.ReadAllBytes(file));
                    if (!doc.RootElement.TryGetProperty("overlays", out var list)) continue;
                    foreach (var o in list.EnumerateArray())
                    {
                        var e = new Entry
                        {
                            PrMap = o.GetProperty("pr_map").GetInt32(),
                            Png = Path.Combine(folder, o.GetProperty("png").GetString() ?? ""),
                            X = o.TryGetProperty("x", out var x) ? x.GetInt32() : 0,
                            Y = o.TryGetProperty("y", out var y) ? y.GetInt32() : 0,
                            Blend = o.TryGetProperty("blend", out var b) ? b.GetString() : "half",
                            Over = o.TryGetProperty("over", out var ov) ? ov.GetString() : "tiles",
                        };
                        if (o.TryGetProperty("frames", out var fr) && o.TryGetProperty("timeline", out var tl))
                        {
                            e.Frames = fr.EnumerateArray().Select(p => Path.Combine(folder, p.GetString() ?? "")).ToList();
                            e.Timeline = tl.EnumerateArray().Select(s => (s[0].GetInt32(), s[1].GetInt32())).ToList();
                            if (e.Frames.Count < 2 || e.Timeline.Count == 0 ||
                                e.Timeline.Any(s => s.Item1 < 0 || s.Item1 >= e.Frames.Count || s.Item2 <= 0))
                            {
                                Kit.Warn($"[overlay] {file}: PR map {e.PrMap}: frames/timeline don't agree: one picture");
                                e.Frames = null;
                                e.Timeline = null;
                            }
                        }
                        if (!byMap.TryGetValue(e.PrMap, out var l)) byMap[e.PrMap] = l = new List<Entry>();
                        l.Add(e);
                        n++;
                    }
                }
                catch (Exception e) { Kit.Warn($"[overlay] {file}: {e.Message}"); }
            }
            State = n == 0 ? "no overlays" : $"{n} overlays on {byMap.Count} PR maps, none drawn";
            if (n > 0)
            {
                var d = AppDomain.CurrentDomain;
                lock (d)
                {
                    var by = d.GetData(ClaimKey) as string;
                    int theirs = d.GetData(VersionKey) is int v ? v : 1;   // a kit from before versions: 1
                    if (!Hosting && by != null)
                    {
                        if (theirs >= Version)
                        {
                            byMap.Clear();
                            State = $"drawn by {by}'s kit";
                            return;
                        }
                        // an older kit copy claimed them first (an add-on starts its overlays at load, a mod on its
                        // first frame): it can't animate them or follow the scroll in time, so this copy takes over
                        Kit.Info($"[overlay] taking over from {by}'s older kit (overlays v{theirs}): {StopOthers()} other copies off");
                    }
                    d.SetData(ClaimKey, Kit.ModName);
                    d.SetData(VersionKey, Version);
                    Hosting = true;
                }
                Kit.Info($"[overlay] {State} ({string.Join(", ", files.Select(f => Path.GetFileName(Path.GetDirectoryName(f))))})");
                if (!hookTried)
                {
                    // the field moves its tile window (and the mesh the pictures hang on) when the camera crosses a
                    // cell, in its own update: Follow then, not in the next Update, or the pictures stand a cell off
                    // for a frame at each crossing (the Deck's flashing pool, 2026-12-23)
                    hookTried = true;
                    scrollHook = Hooks.Patch(new HarmonyLib.Harmony("prkit.roomoverlays." + Kit.ModName), typeof(Last.Map.Renderer.BaseMapRenderer),
                        nameof(Last.Map.Renderer.BaseMapRenderer.UpdateMapScrollIfNeed), typeof(RoomOverlays), postfix: nameof(ScrollMoved));
                }
            }
            if (!registered)
            {
                registered = true;
                Harness.Register("overlay", a =>
                {
                    if (a.Length > 0 && a[0] == "off") { off = true; Clear(); return "overlay: off"; }
                    if (a.Length > 0 && a[0] == "on") { off = false; seenRevision = -1; return "overlay: on"; }
                    if (a.Length > 0 && a[0] == "renderers") return "overlay: " + Renderers();
                    if (a.Length > 0 && a[0] == "where") return "overlay: " + Where();
                    return "overlay: " + State;
                }, "overlay [off|on|renderers|where]: the room overlays (RoomOverlays: a mod's SNES BG3 over a PR room) drawn now; " +
                   "off/on hides or draws them; renderers lists the room's layers and cameras; where, the pictures' and characters' places");
            }
        }

        public static void Update()
        {
            if (byMap.Count == 0 || off) return;
            var f = FieldMaps.Active;
            int rev = f?.Revision ?? -1;
            updatedFrame = Time.frameCount;
            if (rev == seenRevision) { Follow(); Animate(); return; }
            if (shown.Count > 0) Clear();
            if (f == null || !byMap.TryGetValue(f.Value.MapId, out var list)) { seenRevision = rev; return; }
            // the room's layers come a few frames after the field: try again for a while
            if (Show(f.Value.MapId, list) || ++tries > 300) { seenRevision = rev; tries = 0; }
            Animate();
        }

        // every other kit copy's RoomOverlays (another plugin's assembly) switched off and its pictures taken down:
        // their private `off` and `Clear()`, which every version has
        static int StopOthers()
        {
            int n = 0;
            var mine = typeof(RoomOverlays);
            const BindingFlags any = BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Static;
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                if (asm == mine.Assembly || asm.IsDynamic) continue;
                Type t;
                try { t = asm.GetType(mine.FullName, false); }
                catch (Exception) { continue; }
                if (t == null) continue;
                try
                {
                    t.GetField("off", any)?.SetValue(null, true);
                    t.GetMethod("Clear", any, null, Type.EmptyTypes, null)?.Invoke(null, null);
                    n++;
                }
                catch (Exception e) { Kit.Warn($"[overlay] {asm.GetName().Name}'s overlays not stopped: {e.Message}"); }
            }
            return n;
        }

        // BaseMapRenderer.UpdateMapScrollIfNeed's postfix: the field's scroll has just moved, maybe to a new centre cell
        static void ScrollMoved(Last.Map.Renderer.BaseMapRenderer __instance)
        {
            try
            {
                if (shown.Count == 0 || mapRenderer == null || __instance == null || __instance.Pointer != mapRenderer.Pointer) return;
                int cx = mapRenderer.centerCellX, cy = mapRenderer.centerCellY;
                if (cx == centreX && cy == centreY) return;
                scrollMoves++;
                if (updatedFrame == Time.frameCount) lateMoves++;   // Update ran first this frame: it would have followed a frame late
                Follow();
            }
            catch (Exception) { }
        }

        // each animated picture's frame for the SNES frame now
        static void Animate()
        {
            if (anims.Count == 0) return;
            long tick = (long)(Time.time * SnesHz);
            foreach (var a in anims)
            {
                if (a?.Renderer == null) continue;
                long t = tick % a.Period;
                int frame = a.Timeline[0].Frame;
                foreach (var (f, held) in a.Timeline)
                {
                    if (t < held) { frame = f; break; }
                    t -= held;
                }
                if (frame == a.Showing) continue;
                a.Showing = frame;
                try { a.Renderer.sprite = a.Frames[frame]; } catch (Exception) { a.Renderer = null; }
            }
        }

        // The layer meshes are a window of cells around the cell the camera centres on (BaseMapRenderer.centerCellX/Y):
        // that cell's centre is the mesh's local (0, 0), and the field refills the window as the camera moves on by a
        // cell, moving the mesh's transform only within a cell. A picture, the mesh's child, keeps its place over the
        // tiles by moving the other way each time the centre cell changes.
        static void Follow()
        {
            if (shown.Count == 0) return;
            var fc = FieldMaps.Controller;
            int cx = 0, cy = 0;
            try
            {
                if (mapRenderer != null) { cx = mapRenderer.centerCellX; cy = mapRenderer.centerCellY; }
            }
            catch (Exception) { mapRenderer = null; }
            if (fc == null || (cx == centreX && cy == centreY)) return;
            centreX = cx;
            centreY = cy;
            Vector3 c = mapRenderer != null ? fc.ConvertCellPositionToWorldPosition(new Vector3(cx, cy, 0)) : Vector3.zero;
            for (int i = 0; i < shown.Count; i++)
                if (shown[i] != null)
                    shown[i].transform.localPosition = new Vector3(corners[i].x - c.x, corners[i].y - c.y, corners[i].z);
        }

        static void Clear()
        {
            foreach (var g in shown)
                try { if (g != null) Object.Destroy(g); } catch (Exception) { }
            shown.Clear();
            corners.Clear();
            anims.Clear();
            mapRenderer = null;
            centreX = int.MinValue;
            State = $"{byMap.Values.Sum(l => l.Count)} overlays on {byMap.Count} PR maps, none drawn";
        }

        static bool Show(int prMap, List<Entry> list)
        {
            var fc = FieldMaps.Controller;
            if (fc == null) return false;
            var layers = Object.FindObjectsOfType<MapLayerMesh>();
            if (layers == null || layers.Length == 0) return false;
            // the field draws its layers through cameras that each take a slice of depth; the picture goes with the
            // ground layer (the slice the characters are drawn in), just in front of it: over the room's floor and
            // walls, under the characters
            var renderers = new List<Renderer>();
            foreach (var m in layers)
            {
                var r = m == null ? null : m.GetComponent<Renderer>();
                if (r != null && r.enabled && !Minimap(r)) renderers.Add(r);
            }
            if (renderers.Count == 0) return false;
            Renderer ground = renderers.Find(r => r.gameObject.name.IndexOf("Ground", StringComparison.OrdinalIgnoreCase) >= 0);
            Camera cam = null;
            foreach (var c in Resources.FindObjectsOfTypeAll<Camera>())
                if (c != null && c.gameObject.scene.IsValid() && c.gameObject.activeInHierarchy && !MinimapCam(c) &&
                    (ground != null ? (c.cullingMask & (1 << ground.gameObject.layer)) != 0 : c.name.Contains("TileMap")))
                { cam = c; break; }
            if (ground == null)
            {
                // no layer named so: the one nearest the camera among those it draws
                float camZ = cam != null ? cam.transform.position.z : 0;
                foreach (var r in renderers)
                    if (cam == null || (cam.cullingMask & (1 << r.gameObject.layer)) != 0)
                        if (ground == null || Mathf.Abs(r.transform.position.z - camZ) < Mathf.Abs(ground.transform.position.z - camZ)) ground = r;
            }
            if (ground == null) return false;
            var (ox, oy) = SnesEventRunner.Origin(fc);
            // in front of the layer's nearest tile: its rows step in depth (z 12 to -16 about the mesh, top to bottom,
            // in the Ancient Castle cave) so the characters can go behind and in front of them, and the tiles write
            // depth: a picture at the mesh's own z goes under its lower half. The layers drawn over it (UpperLayer,
            // 100 nearer) still cover it, and the characters still go over it.
            float toward = cam != null ? Mathf.Sign(cam.transform.position.z - ground.transform.position.z) : -1f;
            var local = ground.GetComponent<MeshFilter>()?.sharedMesh?.bounds;
            float tilesZ = local == null ? toward * 0.01f : toward < 0 ? local.Value.min.z - 0.5f : local.Value.max.z + 0.5f;
            // a layer the SNES draws over the sprites too (BG3 with its priority bit: a pool, FF VI's mist) goes
            // just past the camera's near plane, drawn after everything else that camera draws, characters included
            float spritesZ = tilesZ;
            if (cam != null)
                spritesZ = ground.transform.InverseTransformPoint(
                    new Vector3(0, 0, cam.transform.position.z - toward * (cam.nearClipPlane + 1f))).z;
            mapRenderer = RendererOf(ground.GetComponent<MapLayerMesh>());
            if (mapRenderer == null) Kit.Warn($"[overlay] PR map {prMap}: no map renderer holds {ground.gameObject.name}: the pictures won't follow the scroll");
            var drawn = new List<string>();
            foreach (var e in list)
            {
                var tex = Load(e.Png);
                if (tex == null) { Kit.Warn($"[overlay] PR map {prMap}: no picture at {e.Png}"); continue; }
                Vector3 a = fc.ConvertCellPositionToWorldPosition(new Vector3(e.X - ox, e.Y - oy, 0));
                Vector3 b = fc.ConvertCellPositionToWorldPosition(new Vector3(e.X - ox + 1, e.Y - oy + 1, 0));
                float cell = Mathf.Abs(b.x - a.x);
                if (cell <= 0) cell = 1;
                Sprite Make(Texture2D t) => Sprite.Create(t, new Rect(0, 0, t.width, t.height), new Vector2(0, 1), 16f / cell, 0, SpriteMeshType.FullRect);
                var sprite = Make(tex);
                var go = new GameObject($"PrKit room overlay {prMap} {Path.GetFileNameWithoutExtension(e.Png)}") { layer = ground.gameObject.layer };
                var sr = go.AddComponent<SpriteRenderer>();
                sr.sprite = sprite;
                Anim anim = null;
                if (e.Frames != null)
                {
                    var frames = new Sprite[e.Frames.Count];
                    for (int i = 0; i < frames.Length && frames != null; i++)
                    {
                        var ft = Load(e.Frames[i]);
                        if (ft == null || ft.width != tex.width || ft.height != tex.height)
                        {
                            Kit.Warn($"[overlay] PR map {prMap}: frame {e.Frames[i]} missing or not {tex.width}x{tex.height}: one picture");
                            frames = null;
                        }
                        else frames[i] = Make(ft);
                    }
                    if (frames != null)
                        anim = new Anim { Renderer = sr, Frames = frames, Timeline = e.Timeline.ToArray(), Period = e.Timeline.Sum(s => s.Held) };
                }
                anims.Add(anim);
                sr.sortingLayerID = ground.sortingLayerID;
                bool overSprites = e.Over == "sprites" && cam != null;
                sr.sortingOrder = overSprites ? short.MaxValue : ground.sortingOrder + 1;
                if (overSprites) sr.material.renderQueue = 4000;
                // top-left corner on cell (x, y)'s (a cell's position is its centre), a hair in front of the ground
                // layer, as its child: Follow places it in the mesh's window
                float sx = Mathf.Sign(b.x - a.x), sy = Mathf.Sign(b.y - a.y);
                go.transform.SetParent(ground.transform, false);
                shown.Add(go);
                corners.Add(new Vector3(a.x - sx * cell / 2, a.y - sy * cell / 2, overSprites ? spritesZ : tilesZ));
                drawn.Add($"{Path.GetFileName(e.Png)} ({tex.width}x{tex.height}, {e.Blend}, over {(overSprites ? "sprites" : "tiles")}" +
                          (anim != null ? $", {anim.Frames.Length} frames a {anim.Period}-frame cycle" : "") + $") at cell {e.X},{e.Y}");
            }
            State = $"PR map {prMap}: {string.Join("; ", drawn)} on {ground.gameObject.name} (layer {ground.gameObject.layer}, " +
                    $"sort {ground.sortingOrder}+1, z {ground.transform.position.z:0.##}, {cam?.name})";
            Kit.Info("[overlay] " + State);
            Follow();
            return true;
        }

        static Last.Map.Renderer.BaseMapRenderer RendererOf(MapLayerMesh mesh)
        {
            if (mesh == null) return null;
            foreach (var r in Object.FindObjectsOfType<Last.Map.Renderer.BaseMapRenderer>())
            {
                var list = r?.mainBGLayerMeshList;
                if (list == null) continue;
                for (int i = 0; i < list.Count; i++)
                    if (list[i] != null && list[i].Pointer == mesh.Pointer) return r;
            }
            return null;
        }

        // each picture's corners in the world and on the field camera's view, and where the characters stand (cells)
        static string Where()
        {
            var fc = FieldMaps.Controller;
            Camera cam = null;
            foreach (var c in Resources.FindObjectsOfTypeAll<Camera>())
                if (c != null && c.gameObject.scene.IsValid() && c.name == "CameraTileMap") cam = c;
            string View(Vector3 w) => cam == null ? "?" : $"{cam.WorldToViewportPoint(w).x:0.###},{cam.WorldToViewportPoint(w).y:0.###}";
            var rows = new List<string>();
            if (fc != null)
            {
                var (ox, oy) = SnesEventRunner.Origin(fc);
                rows.Add($"origin {ox},{oy}; cell 0,0 -> {fc.ConvertCellPositionToWorldPosition(new Vector3(0, 0, 0))}; cell 1,1 -> {fc.ConvertCellPositionToWorldPosition(new Vector3(1, 1, 0))}");
            }
            foreach (var g in shown)
            {
                var r = g == null ? null : g.GetComponent<Renderer>();
                if (r != null) rows.Add($"{g.name} at {g.transform.position} bounds {r.bounds.min}..{r.bounds.max} view {View(r.bounds.min)}..{View(r.bounds.max)}");
            }
            foreach (var m in Object.FindObjectsOfType<MapLayerMesh>())
            {
                var r = m == null ? null : m.GetComponent<Renderer>();
                if (r != null && r.gameObject.layer == (shown.Count > 0 && shown[0] != null ? shown[0].layer : 8))
                    rows.Add($"{r.gameObject.name} transform {r.transform.position} bounds {r.bounds.min}..{r.bounds.max}");
            }
            if (mapRenderer != null) rows.Add($"centre cell {centreX},{centreY}");
            rows.Add($"scroll moves {scrollMoves}, {lateMoves} after this frame's Update (followed in the scroll, not a frame late)" +
                     (scrollHook ? "" : "; no scroll hook"));
            foreach (var a in anims)
                if (a != null) rows.Add($"frame {a.Showing} of {a.Frames.Length}");
            if (fc?.entityList != null)
                foreach (var e in fc.entityList)
                    if (e?.Property != null && e.gameObject.activeInHierarchy)
                    {
                        var c = fc.ConvertWorldPositionToCellPosition(e.transform.position);
                        rows.Add($"entity {e.Property.EntityId} cell {c.x:0},{c.y:0} world {e.transform.position} view {View(e.transform.position)}");
                    }
            return string.Join(" | ", rows.Take(24));
        }

        // the room's layer meshes and the field's cameras: where a picture can go among them
        static string Renderers()
        {
            var rows = new List<string>();
            foreach (var m in Object.FindObjectsOfType<MapLayerMesh>())
            {
                var r = m == null ? null : m.GetComponent<Renderer>();
                if (r == null) continue;
                int q = r.sharedMaterial != null ? r.sharedMaterial.renderQueue : -1;
                rows.Add($"{r.gameObject.name}{(r.enabled ? "" : " (off)")} unity {r.gameObject.layer} sort {SortingLayer.IDToName(r.sortingLayerID)}/{r.sortingOrder} " +
                         $"queue {q} z {r.transform.position.z:0.##} shader {r.sharedMaterial?.shader?.name}");
            }
            foreach (var g in shown)
            {
                var r = g == null ? null : g.GetComponent<Renderer>();
                if (r != null) rows.Add($"{g.name} unity {g.layer} sort {r.sortingOrder} queue {r.sharedMaterial?.renderQueue} z {g.transform.position.z:0.##} shader {r.sharedMaterial?.shader?.name}");
            }
            foreach (var c in Resources.FindObjectsOfTypeAll<Camera>())
                if (c != null && c.gameObject.scene.IsValid() && c.gameObject.activeInHierarchy)
                    rows.Add($"camera {c.name} ({(c.enabled ? "on" : "off")}) depth {c.depth} mask {c.cullingMask:X8} into " +
                             $"{(c.targetTexture != null ? c.targetTexture.name : "screen")} z {c.transform.position.z:0.#} clear {c.clearFlags}");
            return string.Join(" | ", rows);
        }

        static bool Minimap(Renderer r)
        {
            for (var t = r.transform; t != null; t = t.parent)
                if (t.name.IndexOf("Minimap", StringComparison.OrdinalIgnoreCase) >= 0) return true;
            return false;
        }

        static bool MinimapCam(Camera c) =>
            c.name.IndexOf("Minimap", StringComparison.OrdinalIgnoreCase) >= 0 ||
            c.targetTexture != null && c.targetTexture.name.IndexOf("Minimap", StringComparison.OrdinalIgnoreCase) >= 0;

        static Texture2D Load(string png)
        {
            if (textures.TryGetValue(png, out var t) && t != null) return t;
            if (!File.Exists(png)) return null;
            t = new Texture2D(2, 2, TextureFormat.RGBA32, false) { filterMode = FilterMode.Point, wrapMode = TextureWrapMode.Clamp };
            if (!ImageConversion.LoadImage(t, File.ReadAllBytes(png))) return null;
            t.filterMode = FilterMode.Point;
            t.wrapMode = TextureWrapMode.Clamp;
            Object.DontDestroyOnLoad(t);
            textures[png] = t;
            return t;
        }
    }
}
