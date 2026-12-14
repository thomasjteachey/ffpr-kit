using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit.Events
{
    // A picture drawn in place of a room's tiles while the room stands in for an SNES map with no PR room of its own.
    // A port hosts such a map in another PR room (the package's room hosts: same shape, so its walls and the map's
    // objects line up), and that room can look nothing like the SNES map (a starfield standing in a ship's hold). A mod
    // registers a picture of the SNES map for it: 16 px a cell, its top-left at the map's cell (0, 0), repeated as the
    // SNES's tilemaps wrap. While the field shows that SNES map, the room's tile layers are hidden and the picture is
    // drawn on the room's bottom layer, under the characters; any other room puts the layers back.
    //   RoomBackdrops.Add(510, Path.Combine(dataDir, "backdrops", "snes_510.png"));
    // Called every frame by SnesEventHost.Update. Harness: `backdrop` (state), `backdrop off` / `backdrop on`.
    public static class RoomBackdrops
    {
        public static string State { get; private set; } = "none registered";

        static readonly Dictionary<int, string> files = new Dictionary<int, string>();
        static readonly Dictionary<string, Texture2D> textures = new Dictionary<string, Texture2D>();
        static readonly List<Renderer> hidden = new List<Renderer>();
        static GameObject shown;
        static int seenRevision = -1, tries;
        static bool off;

        public static void Add(int snesMap, string png)
        {
            files[snesMap] = png;
            State = $"{files.Count} registered";
            Harness.Register("backdrop", a =>
            {
                // off / on: the room as the game draws it, for a comparison shot
                if (a.Length > 0 && a[0] == "off") { off = true; Clear(); return "backdrop: off"; }
                if (a.Length > 0 && a[0] == "on") { off = false; seenRevision = -1; return "backdrop: on"; }
                if (a.Length > 0 && a[0] == "renderers") return "backdrop: " + Renderers();
                return "backdrop: " + State;
            }, "backdrop [off|on]: the room backdrop drawn now (RoomBackdrops), or why not; off/on hides it or draws it again");
        }

        public static void Update()
        {
            if (files.Count == 0 || off) return;
            var f = FieldMaps.Active;
            int rev = f?.Revision ?? -1;
            if (rev == seenRevision) return;
            if (shown != null || hidden.Count > 0) Clear();
            if (f == null) { seenRevision = rev; return; }
            var here = SnesEventRouter.Current();
            if (here == null || !files.TryGetValue(here.Value.SnesMap, out var png)) { seenRevision = rev; return; }
            // the room's layers come a few frames after the field: try again for a while
            if (Show(here.Value.SnesMap, png, here.Value.Pr) || ++tries > 300) { seenRevision = rev; tries = 0; }
        }

        static void Clear()
        {
            foreach (var r in hidden)
                try { if (r != null) r.enabled = true; } catch (Exception) { }
            hidden.Clear();
            if (shown != null) try { Object.Destroy(shown); } catch (Exception) { }
            shown = null;
            State = $"{files.Count} registered, none drawn";
        }

        static bool Show(int snesMap, string png, SnesEventPackage.PrRoom pr)
        {
            var fc = FieldMaps.Controller;
            if (fc == null || pr == null) return false;
            var layers = Object.FindObjectsOfType<MapLayerMesh>();
            if (layers == null || layers.Length == 0) return false;
            var tex = Load(png);
            if (tex == null) { State = $"SNES map {snesMap}: no picture at {png}"; Kit.Warn("[snesev] backdrop: " + State); return true; }

            foreach (var m in layers)
            {
                var r = m == null ? null : m.GetComponent<Renderer>();
                if (r == null || !r.enabled) continue;
                r.enabled = false;
                hidden.Add(r);
            }
            // the field draws its layers (bottom, ground with the characters, upper) through cameras that each take a
            // slice of depth, and puts the slices together; the picture goes in the bottom layer's slice: the room layer
            // farthest from the field's camera (the minimap draws a copy of the room with a camera of its own)
            // (the camera that draws most of the room's layers: others draw one layer each into a texture of their own)
            Camera cam = null;
            int most = 0;
            foreach (var c in SceneCameras())
            {
                if (Minimap(c)) continue;
                int n = hidden.FindAll(r => r != null && (c.cullingMask & (1 << r.gameObject.layer)) != 0).Count;
                if (n > most) { most = n; cam = c; }
            }
            if (cam == null) return false;
            Renderer bottom = null;
            float camZ = cam.transform.position.z;
            foreach (var r in hidden)
                if (r != null && (cam.cullingMask & (1 << r.gameObject.layer)) != 0 &&
                    (bottom == null || Mathf.Abs(r.transform.position.z - camZ) > Mathf.Abs(bottom.transform.position.z - camZ))) bottom = r;
            if (bottom == null) return false;

            // the picture's cell (0, 0) on the room's tilemap cell (Dx, Dy) (the game's cells count from the map range)
            var (ox, oy) = SnesEventRunner.Origin(fc);
            Vector3 a = fc.ConvertCellPositionToWorldPosition(new Vector3(pr.Dx - ox, pr.Dy - oy, 0));
            Vector3 b = fc.ConvertCellPositionToWorldPosition(new Vector3(pr.Dx - ox + 1, pr.Dy - oy + 1, 0));
            float cell = Mathf.Abs(b.x - a.x);
            if (cell <= 0) cell = 1;
            int wCells = tex.width / 16, hCells = tex.height / 16;
            const int Span = 12;   // repeats each way: far past any room
            var sprite = Sprite.Create(tex, new Rect(0, 0, tex.width, tex.height), new Vector2(0, 1), 16f / cell, 0, SpriteMeshType.FullRect);
            shown = new GameObject("PrKit room backdrop " + snesMap);
            shown.layer = bottom.gameObject.layer;
            var sr = shown.AddComponent<SpriteRenderer>();
            sr.sprite = sprite;
            sr.drawMode = SpriteDrawMode.Tiled;
            sr.size = new Vector2(wCells * cell * (2 * Span + 1), hCells * cell * (2 * Span + 1));
            sr.sortingLayerID = bottom.sortingLayerID;
            sr.sortingOrder = bottom.sortingOrder;
            // top-left corner Span pictures up and left of cell (0, 0)'s (a cell's position is its centre)
            float sx = Mathf.Sign(b.x - a.x), sy = Mathf.Sign(b.y - a.y);
            var corner = new Vector3(a.x - sx * cell / 2, a.y - sy * cell / 2, bottom.transform.position.z);
            shown.transform.position = corner - new Vector3(sx * wCells * cell * Span, sy * hCells * cell * Span, 0);
            State = $"SNES map {snesMap} in PR map {FieldMaps.Active?.MapId}: {Path.GetFileName(png)} ({tex.width}x{tex.height}) " +
                    $"over {hidden.Count} hidden layers, cell {cell:0.###}, on {bottom.gameObject.name} (z {bottom.transform.position.z:0.#}, {cam.name})";
            Kit.Info("[snesev] backdrop: " + State);
            return true;
        }

        static List<Camera> SceneCameras()
        {
            var list = new List<Camera>();
            foreach (var c in Resources.FindObjectsOfTypeAll<Camera>())
                if (c != null && c.gameObject.scene.IsValid() && c.gameObject.activeInHierarchy) list.Add(c);
            return list;
        }

        static bool Minimap(Camera c) =>
            c.name.IndexOf("Minimap", StringComparison.OrdinalIgnoreCase) >= 0 ||
            c.targetTexture != null && c.targetTexture.name.IndexOf("Minimap", StringComparison.OrdinalIgnoreCase) >= 0;


        // what the field draws now, in sorting order: to place a picture among the game's own renderers
        static string Renderers()
        {
            var rows = new List<(int layer, int order, int queue, string line)>();
            foreach (var r in Object.FindObjectsOfType<Renderer>())
            {
                if (r == null || !r.enabled || !r.gameObject.activeInHierarchy) continue;
                int q = r.sharedMaterial != null ? r.sharedMaterial.renderQueue : -1;
                var p = r.transform.position;
                rows.Add((SortingLayer.GetLayerValueFromID(r.sortingLayerID), r.sortingOrder, q,
                    $"{r.gameObject.name} [{r.GetIl2CppType().Name}] unity {r.gameObject.layer} sort {SortingLayer.IDToName(r.sortingLayerID)}/{r.sortingOrder} queue {q} z {p.z:0.##} at {p.x:0.#},{p.y:0.#}"));
            }
            rows.Sort((x, y) => x.layer != y.layer ? x.layer.CompareTo(y.layer) : x.order != y.order ? x.order.CompareTo(y.order) : x.queue.CompareTo(y.queue));
            var cams = SceneCameras().ConvertAll(c => $"{c.name} ({(c.enabled ? "on" : "off")}, depth {c.depth}, mask {c.cullingMask:X8}, " +
                $"into {(c.targetTexture != null ? c.targetTexture.name + " " + c.targetTexture.width + "x" + c.targetTexture.height : "screen")}, " +
                $"z {c.transform.position.z:0.#} near {c.nearClipPlane:0.#} far {c.farClipPlane:0.#}, clear {c.clearFlags})");
            return cams.Count + " cameras: " + string.Join(" | ", cams) + " || " + rows.Count + " renderers: " + string.Join(" | ", rows.ConvertAll(x => x.line));
        }

        static Texture2D Load(string png)
        {
            if (textures.TryGetValue(png, out var t) && t != null) return t;
            if (!File.Exists(png)) return null;
            t = new Texture2D(2, 2, TextureFormat.RGBA32, false) { filterMode = FilterMode.Point, wrapMode = TextureWrapMode.Repeat };
            if (!ImageConversion.LoadImage(t, File.ReadAllBytes(png))) return null;
            t.filterMode = FilterMode.Point;
            t.wrapMode = TextureWrapMode.Repeat;
            Object.DontDestroyOnLoad(t);
            textures[png] = t;
            return t;
        }
    }
}
