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
    // Called every frame by SnesEventHost.Update. Harness: `backdrop` (state).
    public static class RoomBackdrops
    {
        public static string State { get; private set; } = "none registered";

        static readonly Dictionary<int, string> files = new Dictionary<int, string>();
        static readonly Dictionary<string, Texture2D> textures = new Dictionary<string, Texture2D>();
        static readonly List<Renderer> hidden = new List<Renderer>();
        static GameObject shown;
        static int seenRevision = -1, tries;

        public static void Add(int snesMap, string png)
        {
            files[snesMap] = png;
            State = $"{files.Count} registered";
            Harness.Register("backdrop", _ => "backdrop: " + State, "backdrop: the room backdrop drawn now (RoomBackdrops), or why not");
        }

        public static void Update()
        {
            if (files.Count == 0) return;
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

            Renderer bottom = null;
            foreach (var m in layers)
            {
                var r = m == null ? null : m.GetComponent<Renderer>();
                if (r == null || !r.enabled) continue;
                if (bottom == null || r.sortingLayerID < bottom.sortingLayerID ||
                    r.sortingLayerID == bottom.sortingLayerID && r.sortingOrder < bottom.sortingOrder) bottom = r;
                r.enabled = false;
                hidden.Add(r);
            }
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
            // on the bottom layer's Unity layer: the field draws each layer with its own camera, and an object on the
            // default layer is drawn by a later one, over the characters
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
                    $"over {hidden.Count} hidden layers, cell {cell:0.###}";
            Kit.Info("[snesev] backdrop: " + State);
            return true;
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
