using System;
using System.Collections.Generic;
using System.IO;
using HarmonyLib;
using Last.Map;
using Last.Map.Custom;
using Last.Map.Renderer;
using UnityEngine;

namespace PrKit
{
    // Rooms and world maps in other colors than the game's: the remaster's tiles, repainted by a ColorGrade while a map
    // that wants it is up. No picture ships, only the changes, by room or by tile sheet:
    //  - rooms: a mod's map that is one of the game's in another palette (a night, a snowfield, a cave of another stone).
    //    Rooms of one map group can differ, and the game's own rooms keep the game's colors.
    //    A room can also have tiles of its group's other sheets: the game draws a whole room from one, so they are copied
    //    to squares its own sheet leaves empty (`sheet`, `tiles`: one_sheet.py).
    //  - sheets: every map that draws with a tile sheet, with its animated colors, the far and near pictures behind and
    //    before it and the color of its water. A room's own entry comes before its sheet's.
    //
    //   RoomColors.Install(harmony, file);     in the plugin's Load, or a seed's file each time it changes (null: the game's)
    //   RoomColors.Tick();                     every frame, for `rooms`
    //   file: {"grades": {"<name>": "<ColorGrade>"}, "rooms": {"<map id>": {"map": "Map_20230_2", "grade": "<name>"}
    //              or {"map": .., "sheet": "map278", "tiles": {"map277": [square, tile, ...]}} or both},
    //          "sheets": {"<texture>": "<name>"}}           (one of the two will do; ff6_palettes.py writes sheets)
    //
    // A map's layers all draw from its group's tile atlases (MapTileGroupData.TileTexture), which the game loads once for
    // every room of the group: they are painted in place (PaintedTextures) when a layer is set up or the map changes, and
    // put back in a room without colors of its own. Doors, chests and moving tiles are in the atlases too. The rest of what
    // a sheet's map draws comes to its renderer in one call (BaseMapRenderer.Setup). A texture of it is looked up in
    // `sheets` by its own name, then without its ending (sheet_2, sheet_pal_anim: as sheet), then by the map's sheet. The
    // name "" keeps the game's own colors. People and other objects are sprites of their own and keep theirs.
    // What is painted is the mod's (ArtClaims.OfRoom and OfAtlas, for a mod whose art is its own).
    public static class RoomColors
    {
        // what a layer's shader is told of its water (WaterLayer, WorldmapFarBgOcean)
        static readonly string[] WaterColors = { "_WaterColor", "_OceanBaseColor", "_OceanAddColor" };

        static readonly Dictionary<int, (string Map, ColorGrade Grade, RoomTiles Tiles)> rooms =
            new Dictionary<int, (string, ColorGrade, RoomTiles)>();                             // Grade, Tiles: null without
        static readonly Dictionary<string, (string Name, ColorGrade Grade)> sheets =
            new Dictionary<string, (string, ColorGrade)>(StringComparer.OrdinalIgnoreCase);       // Grade null: the game's
        static readonly PaintedTextures painted = new PaintedTextures("room colors");
        // the textures maps were set up with since, and the sheet of the map (an atlas: its own name)
        static readonly Dictionary<IntPtr, (Texture2D Texture, string Sheet)> seen = new Dictionary<IntPtr, (Texture2D, string)>();
        static bool roomHook, sheetHook;
        static int shownIn = -1;
        static int revision;                        // a texture painted for the file before isn't this one's
        public static string Status = "none", Last = "no sheet's map yet";

        // the map being set up (its MapCustomProperties), for its water
        static readonly List<Material> layers = new List<Material>();       // whose sheet isn't known yet
        static readonly Dictionary<(IntPtr, string), Color> water = new Dictionary<(IntPtr, string), Color>();     // a material's color, once changed
        static IntPtr map;
        static string sheet;

        public static string Install(Harmony h, string file)
        {
            rooms.Clear();
            sheets.Clear();
            revision++;
            bool bad = false;
            if (file != null && File.Exists(file))
                try { Read(File.ReadAllText(file)); }
                catch (Exception e)
                {
                    rooms.Clear();
                    sheets.Clear();
                    bad = true;
                    Kit.Warn($"[room colors] {Path.GetFileName(file)}: {e.Message}");
                }
            var claims = new List<string>();
            foreach (var id in rooms.Keys) claims.Add(ArtClaims.OfRoom(id));
            foreach (var s in sheets) if (s.Value.Grade != null) claims.Add(ArtClaims.OfAtlas(s.Key));
            ArtClaims.Serve(claims, "rooms");
            if (!roomHook && rooms.Count > 0)
                roomHook = Hooks.Patch(h, typeof(MapLayerMesh), nameof(MapLayerMesh.SetupMesh), typeof(RoomColors), postfix: nameof(SetUp));
            if (!sheetHook && sheets.Count > 0)
            {
                sheetHook = Hooks.Patch(h, typeof(BaseMapRenderer), nameof(BaseMapRenderer.Setup), typeof(RoomColors), postfix: nameof(Ready));
                Hooks.Patch(h, typeof(MapCustomProperties), nameof(MapCustomProperties.SetupTileLayerCustomShaderEnvironments), typeof(RoomColors), postfix: nameof(Layer));
                Hooks.Patch(h, typeof(MapCustomProperties), nameof(MapCustomProperties.SetupFarBgLayerCustomShaderEnvironments), typeof(RoomColors), postfix: nameof(Layer));
            }
            ShowAll();                              // the map on screen
            if (bad) return Status = "bad file";
            if (rooms.Count + sheets.Count == 0) return Status = "none";
            var of = new List<string>();
            if (rooms.Count > 0) of.Add($"{rooms.Count} rooms{(roomHook ? "" : " (not hooked)")}");
            if (sheets.Count > 0) of.Add($"{sheets.Count} tile sheets{(sheetHook ? "" : " (not hooked)")}");
            return Status = $"{string.Join(" and ", of)} in the mod's colors";
        }

        static void Read(string json)
        {
            var grades = new Dictionary<string, ColorGrade>();
            ColorGrade Of(string text) => text == null ? null : grades.TryGetValue(text, out var g) ? g : grades[text] = ColorGrade.Parse(text);
            var tiles = RoomGrades.Tiles(json);
            foreach (var (id, name, grade) in RoomGrades.Read(json)) rooms[id] = (name, Of(grade), tiles.GetValueOrDefault(id));
            foreach (var (texture, name, grade) in RoomGrades.Sheets(json)) sheets[texture] = (name, Of(grade));
        }

        // --- the atlases, by room or sheet

        static void SetUp(MapTileGroupData __0)
        {
            try
            {
                var atlas = __0?.TileTexture?.TryCast<Texture2D>();
                if (atlas == null) return;
                if (seen.TryGetValue(atlas.Pointer, out var known) && known.Texture != null && shownIn == MapScripts.MapId) return;
                seen[atlas.Pointer] = (atlas, atlas.name);
                Entered(MapScripts.MapId);
            }
            catch (Exception e) { Hooks.WarnOnce("roomcolors.setup", e); }
        }

        // The layers of the next room can be set up before the game says which map it is in.
        public static void Tick()
        {
            if (!roomHook || shownIn == MapScripts.MapId) return;
            try { Entered(MapScripts.MapId); }
            catch (Exception e) { Hooks.WarnOnce("roomcolors.tick", e); }
        }

        static void Entered(int id)
        {
            shownIn = id;
            int before = painted.Count;
            ShowAll();
            if (rooms.TryGetValue(id, out var room)) Status = $"map {id} {room.Map}: {painted.Count} atlases in the mod's colors";
            else if (before > 0 && painted.Count == 0) Status = $"map {id}: the game's colors";
        }

        static void ShowAll()
        {
            Prune();
            foreach (var (texture, of) in new List<(Texture2D, string)>(seen.Values)) Show(texture, of);
        }

        static void Show(Texture2D texture, string of)
        {
            if (texture == null) return;
            if (rooms.TryGetValue(shownIn, out var room) && texture.name == of && (room.Grade != null || room.Tiles?.Sheet == of))
                painted.Paint(texture, $"{revision}|room {room.Map}", own => Room(texture, own, room.Grade, room.Tiles?.Sheet == of ? room.Tiles : null));
            else if ((Find(texture.name, out var change) || Find(of, out change)) && change.Grade != null)
                painted.Paint(texture, $"{revision}|{change.Name}", change.Grade, marks: true);
            else painted.PutBack(texture.Pointer);
        }

        // the room's sheet with its borrowed tiles, in the room's colors
        static Color32[] Room(Texture2D texture, Func<Color32[]> own, ColorGrade grade, RoomTiles tiles)
        {
            var px = own();
            if (tiles != null)
                foreach (var from in tiles.From)
                {
                    var other = Beside(texture, from.Key);
                    if (other == null) painted.Warn($"{texture.name}+{from.Key}", $"map {shownIn}: no sheet {from.Key} beside {texture.name}; its tiles are left out");
                    else RoomTiles.Copy(px, texture.width, painted.Own(other), other.width, from.Value);
                }
            if (grade != null) PaintedTextures.Repaint(px, grade);
            return px;
        }

        // another sheet of the map group a sheet is of: the game loads them together
        static Texture2D Beside(Texture2D texture, string name)
        {
            var groups = MapLoadProcessor.GetMapManager()?.tilesetList;
            if (groups == null) return null;
            foreach (var group in groups)
            {
                Texture found = null;
                bool here = false;
                foreach (var sheet in group.Value)
                {
                    if (sheet.Value == null) continue;
                    here |= sheet.Value.Pointer == texture.Pointer;
                    if (sheet.Value.name == name) found = sheet.Value;
                }
                if (here && found != null) return found.TryCast<Texture2D>();
            }
            return null;
        }

        // what a texture takes: its own entry, or the one of the name before an ending
        static bool Find(string texture, out (string Name, ColorGrade Grade) change)
        {
            for (string name = texture; !string.IsNullOrEmpty(name); name = name.LastIndexOf('_') is var cut && cut > 0 ? name.Substring(0, cut) : null)
                if (sheets.TryGetValue(name, out change)) return true;
            change = default;
            return false;
        }

        static void Prune()
        {
            painted.Prune();
            foreach (var key in new List<IntPtr>(seen.Keys))
                if (seen[key].Texture == null) seen.Remove(key);
        }

        // --- a sheet's map: its atlas and what else it draws

        static void Ready(BaseMapRenderer __instance, FactoryMapBackground __1, MapCustomProperties __2)
        {
            if (sheets.Count == 0 && painted.Count == 0) return;
            try
            {
                var tiles = __instance.mapTileGroupData?.TileTexture;
                if (tiles == null) return;
                var clock = System.Diagnostics.Stopwatch.StartNew();
                Prune();
                Open(__2);
                sheet = tiles.name;
                int n = Take(tiles);
#if FF5_BUILD || FF6_BUILD      // FF I to IV's rooms have no texture for their palette's animation
                n += Take(__2?.paletteAnimTex);
#endif
                if (__1?.scenerySpriteList != null)
                    foreach (var sprite in __1.scenerySpriteList) n += Take(sprite.Value?.texture);
                foreach (var m in layers) Water(m);
                layers.Clear();
                bool changed = Find(sheet, out var c) && c.Grade != null;
                Last = $"{sheet}: {n} textures {(changed ? $"in {c.Name}" : "as the game has them")}, {clock.ElapsedMilliseconds} ms";
                if (changed) Hooks.NoteOnce($"roomcolors-{revision}-{sheet}", () => $"[room colors] {Last}");
            }
            catch (Exception e) { Hooks.WarnOnce("roomcolors.sheet", e); }
        }

        static int Take(Texture texture)
        {
            var t = texture == null ? null : texture.TryCast<Texture2D>();
            if (t == null) return 0;
            seen[t.Pointer] = (t, sheet);
            Show(t, sheet);
            return 1;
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
            catch (Exception e) { Hooks.WarnOnce("roomcolors.water", e); }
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

        // for the harness: the sheets the room's layers draw from as they are now, and of each borrowed tile how many
        // harness: the sheets as they are now, a PNG each in `folder`
        internal static string Save(string folder)
        {
            System.IO.Directory.CreateDirectory(folder);
            var names = new List<string>();
            foreach (var (texture, of) in seen.Values)
            {
                if (texture == null) continue;
                var copy = new Texture2D(texture.width, texture.height, TextureFormat.RGBA32, false);
                copy.SetPixels32(PaintedTextures.Pixels(texture));
                System.IO.File.WriteAllBytes(System.IO.Path.Combine(folder, $"{names.Count}-{texture.name}.png"), ImageConversion.EncodeToPNG(copy));
                UnityEngine.Object.Destroy(copy);
                names.Add($"{texture.name} ({of}) {texture.width}x{texture.height}");
            }
            return $"room colors: saved {names.Count} sheets: {string.Join(", ", names)}";
        }

        // pixels its square shows and how many the tile has
        public static string Sheets()
        {
            var lines = new List<string> { Describe() };
            rooms.TryGetValue(shownIn, out var room);
            foreach (var (texture, of) in seen.Values)
            {
                if (texture == null) continue;
                lines.Add($"{texture.name} ({of}): {texture.width}x{texture.height} {texture.format}{(room.Tiles?.Sheet == of ? ", the room's own" : "")}");
                if (room.Tiles?.Sheet != of) continue;
                var now = PaintedTextures.Pixels(texture);
                foreach (var from in room.Tiles.From)
                {
                    var other = Beside(texture, from.Key);
                    if (other == null) { lines.Add($"  {from.Key}: not there"); continue; }
                    var px = painted.Own(other);
                    var squares = new List<string>();
                    for (int i = 0; i + 1 < from.Value.Length; i += 2)
                        squares.Add($"{from.Value[i]}: {Drawn(now, texture, from.Value[i])} of {Drawn(px, other, from.Value[i + 1])}");
                    lines.Add($"  {from.Key} {other.width}x{other.height} {other.format}: {string.Join(", ", squares)}");
                }
            }
            return string.Join("\n", lines);
        }

        static int Drawn(Color32[] px, Texture2D of, int tile)
        {
            var square = new Color32[RoomTiles.Side * RoomTiles.Side];
            RoomTiles.Copy(square, RoomTiles.Side, px, of.width, new[] { 0, tile });
            return Array.FindAll(square, p => p.a > 0).Length;
        }

        public static string Describe() =>
            $"room colors: {rooms.Count} rooms; {Status}; {sheets.Count} tile sheets; {Last}; {painted.Count} textures repainted";
    }
}
