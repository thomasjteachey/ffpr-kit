using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using HarmonyLib;
using Last.Map;
using Last.Map.Custom;
using Last.Map.Renderer;
using UnityEngine;

namespace PrKit
{
    // Rooms and world maps in other colors: the tiles, their animated colors, the far and near pictures behind and before
    // them and the color of the water, each changed by a ColorGrade as the map comes up. The mod ships no picture, only
    // which change each tile sheet takes, so every map that draws with a sheet has the same colors.
    //
    //   MapColors.Load(harmony, file);      a mod's file, or a seed's each time it changes (null: the game's own colors)
    //   file: {"sheets": {"<texture>": "<name>"}, "grades": {"<name>": "<ColorGrade>"}}
    //
    // A texture is looked up by its own name, then without its ending (sheet_2, sheet_pal_anim: as sheet); a far or near
    // picture that isn't listed takes the change of the map's sheet. The name "" keeps the game's own colors.
    //
    // The map's renderer gets everything it draws in one call (BaseMapRenderer.Setup). Those textures are overwritten in
    // place (TexturePaint), so tile animations, layers and an event's tile changes follow. Objects of the room (chests,
    // people) are sprites of their own and keep their colors.
    public static class MapColors
    {
        // what a layer's shader is told of its water (WaterLayer, WorldmapFarBgOcean)
        static readonly string[] WaterColors = { "_WaterColor", "_OceanBaseColor", "_OceanAddColor" };

        static readonly Dictionary<string, (string Name, ColorGrade Grade)> sheets = new Dictionary<string, (string, ColorGrade)>(StringComparer.OrdinalIgnoreCase);
        static readonly TexturePaint paint = new TexturePaint(m => Kit.Warn($"[map colors] {m}"));
        static readonly Dictionary<IntPtr, (Texture2D Texture, string Sheet)> shown = new Dictionary<IntPtr, (Texture2D, string)>();   // what each was last set up with
        static readonly List<Material> layers = new List<Material>();       // of the map being set up, whose sheet isn't known yet
        static readonly Dictionary<(IntPtr, string), Color> water = new Dictionary<(IntPtr, string), Color>();     // of the map: a material's color, once changed
        static IntPtr map;                          // the map set up last (its MapCustomProperties)
        static string sheet;                        // its tile sheet
        static bool hooked;
        static int revision;                        // a texture painted for the file before isn't this one's
        public static string Status = "none", Last = "no map yet";

        public static string Load(Harmony h, string file)
        {
            sheets.Clear();
            revision++;
            if (file != null && File.Exists(file))
                try { Read(File.ReadAllText(file)); }
                catch (Exception e)
                {
                    sheets.Clear();
                    Kit.Warn($"[map colors] {Path.GetFileName(file)}: {e.Message}");
                }
            if (sheets.Count > 0 && !hooked)
            {
                hooked = Hooks.Patch(h, typeof(BaseMapRenderer), nameof(BaseMapRenderer.Setup), typeof(MapColors), postfix: nameof(Ready));
                Hooks.Patch(h, typeof(MapCustomProperties), nameof(MapCustomProperties.SetupTileLayerCustomShaderEnvironments), typeof(MapColors), postfix: nameof(Layer));
                Hooks.Patch(h, typeof(MapCustomProperties), nameof(MapCustomProperties.SetupFarBgLayerCustomShaderEnvironments), typeof(MapColors), postfix: nameof(Layer));
            }
            foreach (var (texture, of) in new List<(Texture2D, string)>(shown.Values)) Show(texture, of);      // the map on screen
            return Status = sheets.Count == 0 ? "none" : $"{sheets.Count} tile sheets in the mod's colors{(hooked ? "" : " (not hooked)")}";
        }

        static void Read(string json)
        {
            using var doc = JsonDocument.Parse(json);
            if (!doc.RootElement.TryGetProperty("sheets", out var rows)) return;
            var grades = new Dictionary<string, ColorGrade> { [""] = null };
            foreach (var g in doc.RootElement.GetProperty("grades").EnumerateObject()) grades[g.Name] = ColorGrade.Parse(g.Value.GetString());
            foreach (var s in rows.EnumerateObject()) sheets[s.Name] = (s.Value.GetString(), grades[s.Value.GetString()]);
        }

        // what a texture takes: its own entry, or the one of the name before an ending
        static bool Find(string texture, out (string Name, ColorGrade Grade) change)
        {
            for (string name = texture; !string.IsNullOrEmpty(name); name = name.LastIndexOf('_') is var cut && cut > 0 ? name.Substring(0, cut) : null)
                if (sheets.TryGetValue(name, out change)) return true;
            change = default;
            return false;
        }

        static void Ready(BaseMapRenderer __instance, FactoryMapBackground __1, MapCustomProperties __2)
        {
            if (sheets.Count == 0 && paint.Count == 0) return;
            try
            {
                var tiles = __instance.mapTileGroupData?.TileTexture;
                if (tiles == null) return;
                var clock = System.Diagnostics.Stopwatch.StartNew();
                paint.Prune();
                var gone = new List<IntPtr>();
                foreach (var s in shown) if (s.Value.Texture == null) gone.Add(s.Key);
                foreach (var key in gone) shown.Remove(key);
                Open(__2);
                sheet = tiles.name;
                int n = Take(tiles);
#if !FF4_BUILD      // FF IV's rooms have no texture for their palette's animation
                n += Take(__2?.paletteAnimTex);
#endif
                if (__1?.scenerySpriteList != null)
                    foreach (var sprite in __1.scenerySpriteList) n += Take(sprite.Value?.texture);
                foreach (var m in layers) Water(m);
                layers.Clear();
                bool changed = Find(sheet, out var c) && c.Grade != null;
                Last = $"{sheet}: {n} textures {(changed ? $"in {c.Name}" : "as the game has them")}, {clock.ElapsedMilliseconds} ms";
                if (changed) Hooks.NoteOnce($"mapcolors-{revision}-{sheet}", () => $"[map colors] {Last}");
            }
            catch (Exception e) { Hooks.WarnOnce("mapcolors", e); }
        }

        // one layer's material has its colors: before or after the map's renderer, which knows the sheet
        static void Layer(MapCustomProperties __0, Material __2)
        {
            if (sheets.Count == 0 || __2 == null) return;
            try
            {
                Open(__0);
                if (sheet == null) layers.Add(__2);
                else Water(__2);
            }
            catch (Exception e) { Hooks.WarnOnce("mapcolors.water", e); }
        }

        static void Open(MapCustomProperties of)
        {
            var now = of == null ? IntPtr.Zero : of.Pointer;
            if (now == map) return;
            map = now;
            sheet = null;
            layers.Clear();
            water.Clear();
        }

        static void Water(Material m)
        {
            if (m == null || !Find(sheet, out var change) || change.Grade == null) return;
            foreach (string name in WaterColors)
            {
                if (!m.HasProperty(name)) continue;
                var was = m.GetColor(name);
                if (water.TryGetValue((m.Pointer, name), out var set) && set == was) continue;      // ours already
                var c = (Color32)was;
                var to = change.Grade.Map(c.r, c.g, c.b);
                Color changed = new Color32(to.R, to.G, to.B, c.a);
                m.SetColor(name, changed);
                water[(m.Pointer, name)] = m.GetColor(name);
            }
        }

        static int Take(Texture texture)
        {
            var t = texture == null ? null : texture.TryCast<Texture2D>();
            if (t == null) return 0;
            shown[t.Pointer] = (t, sheet);
            Show(t, sheet);
            return 1;
        }

        static void Show(Texture2D texture, string of)
        {
            if (texture == null) return;
            if ((Find(texture.name, out var m) || Find(of, out m)) && m.Grade != null)
                paint.Put(texture, $"{revision}|{m.Name}", m.Grade, marks: true);
            else paint.PutBack(texture.Pointer);
        }

        public static string Describe() => $"map colors: {Status}; {Last}; {paint.Count} textures repainted";
    }
}
