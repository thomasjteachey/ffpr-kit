using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using UnityEngine;

namespace PrKit
{
    // A scene's own sprite sheets with a mod's pixels. A timeline writes its sprites natively, frame by frame, so nothing
    // asks ArtSwap for them; but all of a sheet's sprites draw from one texture, and that is overwritten here (TexturePaint).
    //   art.json: {"sheets": {texture name: {"png": file}}}       the PNG in the texture's own size
    // Load(folder) with a seed's or a mod's art (null: the game's again), then Show() whenever a scene's assets have loaded
    // (a game's own hook knows when: Ff6/OperaArt).
    public static class SheetArt
    {
        static readonly Dictionary<string, string> files = new Dictionary<string, string>(StringComparer.Ordinal);
        static readonly TexturePaint paint = new TexturePaint(s => Kit.Warn($"[sheets] {s}"));
        static readonly HashSet<IntPtr> whole = new HashSet<IntPtr>();     // sprites that draw their whole frame
        static string shown = "nothing yet";

        public static int Count => files.Count;
        public static string Describe() => $"sheets: {files.Count} of the mod's, {paint.Count} drawn; {shown}";

        public static void Load(string folder)
        {
            paint.Restore();
            whole.Clear();
            files.Clear();
            var path = folder == null ? null : Path.Combine(folder, "art.json");
            if (path == null || !File.Exists(path)) return;
            using var doc = JsonDocument.Parse(File.ReadAllText(path));
            if (doc.RootElement.TryGetProperty("sheets", out var sheets))
                foreach (var s in sheets.EnumerateObject())
                    files[s.Name] = Path.Combine(folder, s.Value.GetProperty("png").GetString());
        }

        // Every loaded sheet of ours, drawn anew. Costs one look at the loaded sprites, so not every frame.
        public static int Show()
        {
            if (files.Count == 0) return 0;
            paint.Prune();
            var sheets = new HashSet<string>();
            int sprites = 0;
            foreach (var sprite in Resources.FindObjectsOfTypeAll<Sprite>())
            {
                var texture = sprite == null ? null : sprite.texture;
                if (texture == null || !files.TryGetValue(texture.name, out var file)) continue;
                if (!paint.Put(texture, file, own => Read(file, own))) continue;
                sheets.Add(texture.name);
                sprites++;
                // the game's sprites are cut along their own outline: another figure needs all of its frame
                if (!whole.Add(sprite.Pointer)) continue;
                float w = sprite.rect.width, h = sprite.rect.height;
                sprite.OverrideGeometry(new[] { new Vector2(0, 0), new Vector2(0, h), new Vector2(w, h), new Vector2(w, 0) },
                    new ushort[] { 0, 1, 2, 0, 2, 3 });
            }
            shown = $"last {sprites} sprites of {string.Join(", ", sheets)}";
            return sheets.Count;
        }

        static Color32[] Read(string file, Texture2D own)
        {
            var t = new Texture2D(2, 2, TextureFormat.RGBA32, false);
            try
            {
                if (!ImageConversion.LoadImage(t, File.ReadAllBytes(file))) throw new InvalidDataException($"{file} is no PNG");
                if (t.width != own.width || t.height != own.height)
                    throw new InvalidDataException($"{Path.GetFileName(file)} is {t.width}x{t.height}, the game's {own.width}x{own.height}");
                return t.GetPixels32();
            }
            finally { UnityEngine.Object.Destroy(t); }
        }
    }
}
