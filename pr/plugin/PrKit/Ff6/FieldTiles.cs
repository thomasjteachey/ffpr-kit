using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using HarmonyLib;
using Il2CppInterop.Common;
using Il2CppInterop.Runtime.Injection;
using Il2CppInterop.Runtime.Startup;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit.Ff6
{
    // Runtime tile changes on field maps: the SNES's event commands 73/74 (doors, bridges, switches) where the PR map
    // has no pre-made tile region for them. The shared event translator (tools/event_translate.py, Translator.
    // tiles_command / tiles_call) writes them as SysCall "KIT:tiles px,py=SRC[:attr] ..." (one item per changed PR
    // cell, x/y in the room's tilemap.json; the map's range maps them to the layers' cells, Grid below):
    //   SRC "sx,sy": that PR cell's look on all four tile layers as the map loaded (sx,sy == px,py: put it back);
    //       "#b/g/u/c": the tilemap's gids per layer, Bottom/Ground/Upper/Ceil (a cell's TileId is its gid; 0 none);
    //       "-": no look (attr only).
    //   ":attr": the collision value the cell should get (passability cells only; 0 walk, else blocked).
    // A plugin opts in once: FieldTiles.Enable(harmony, () => modActive, cellsPath). cellsPath (optional) is the mod's
    // walkability table {pr map id: [[x, y, attr], ...]}: the cells its tile changes may open or block, with their
    // load-time collision (a mod's own cells file, written by its event tools).
    //
    // What the PR does (decompiled tools/decomp/ted_tiles): each field layer is a MapLayerMesh; its
    // MapTileGroupLayerData.MapTileUvDatas holds one MapTileUVData per cell (tileId: an index into the map group's
    // TexUVTable); MapLayerMesh.ReflectUvDatas rewrites the UVs of the visible cells whose MapTileUVData is animated,
    // every frame when the layer has chip animations (IsExistChipAnim). So a cell changes look by getting a one-frame
    // animated MapTileUVData (or the source cell's own animation) on a layer marked IsExistChipAnim.
    public static class FieldTiles
    {
        public const string Command = "KIT:tiles";

        public static string Last = "";
        public static int Calls, Cells, AttrCells, Missing;
        static readonly Dictionary<IntPtr, MapTileUVData[]> snapshot = new Dictionary<IntPtr, MapTileUVData[]>();
        static Func<bool> active = () => true;
        static bool enabled;

        // Answer KIT:tiles (and the harness's `tiles` command) while active() holds; cellsPath: the walkability table.
        public static void Enable(Harmony h, Func<bool> isActive, string cellsPath = null)
        {
            if (enabled) return;
            enabled = true;
            active = isActive ?? (() => true);
            LoadCells(cellsPath);
            PatchWalk(h);
            SysCalls.Register(h, Command, (args, mc) =>
            {
                var line = Apply(args);
                Hooks.NoteOnce($"kit-tiles-{Calls % 20}", () => $"[kit tiles] {args.Length} cells: {line}");
                return 0;
            }, active);
            PrKit.Harness.Register("tiles", Probe, "tiles [#LAYER CELL [TILEID]] | tiles apply ITEMS | tiles where | tiles map | tiles at X Y: field map layers / " +
                "a cell's tile / write a tile at runtime (timed) / run a KIT:tiles line / the party's cell and the walk table / " +
                "the map's name and grid / each layer's tile at a tilemap cell");
        }

        static List<MapLayerMesh> Layers()
        {
            var list = new List<MapLayerMesh>();
            foreach (var m in Object.FindObjectsOfType<MapLayerMesh>()) if (m != null && m.LayerData != null) list.Add(m);
            return list;
        }

        // The cells a layer holds: the map's MapAssetData.mapRange, a rectangle of its tilemap (Map_20451_1: 64x64 in
        // tiled, range 0,18 27x37). MapTileUvDatas[i] is tilemap cell (range.x + i % range.width, range.y + i /
        // range.width), and its TileId is the tilemap's gid (flip bits dropped; 0 empty). The game's world <-> cell
        // conversions (FieldController) count from the range's corner too. Checked against every cell of two maps'
        // ground layers (batch ted-kit-tiles-player).
        struct Grid
        {
            public int X, Y, W, H;
            public bool Ok => W > 0 && H > 0;
            public int Index(int px, int py) =>
                px < X || py < Y || px >= X + W || py >= Y + H ? -1 : (py - Y) * W + (px - X);
            public override string ToString() => $"{X},{Y} {W}x{H}";
        }

        static Grid MapGrid(int cells)
        {
            var g = new Grid();
            try
            {
                var model = Object.FindObjectOfType<global::FieldMap>()?.fieldController?.mapManager?.CurrentMapModel;
                if (model?.AssetData != null)
                {
                    var r = model.AssetData.mapRange;
                    g = new Grid { X = r.x, Y = r.y, W = r.width, H = r.height };
                    if (!g.Ok || g.W * g.H != cells)
                    {
                        var tm = model.AssetData.TileInfo.TileMap;   // no range: the whole tilemap
                        if (tm != null && tm.width * tm.height == cells) g = new Grid { W = tm.width, H = tm.height };
                    }
                }
            }
            catch (Exception e) { Hooks.WarnOnce("kit-tiles-grid", e); }
            return g.Ok && g.W * g.H == cells ? g : new Grid();
        }

        static MapTileUVData[] Original(MapLayerMesh m)
        {
            var key = m.LayerData.Pointer;
            if (!snapshot.TryGetValue(key, out var orig))
            {
                var uvs = m.LayerData.MapTileUvDatas;
                orig = new MapTileUVData[uvs?.Length ?? 0];
                for (int i = 0; i < orig.Length; i++) orig[i] = uvs[i];
                snapshot[key] = orig;
            }
            return orig;
        }

        static MapTileUVData Frame(int id)
        {
            var frames = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppReferenceArray<TileMapTileAnimData>(1);
            frames[0] = new TileMapTileAnimData { tileid = id, duration = 1000000 };
            return new MapTileUVData(id, frames);
        }

        // the cell's new entry: a copy of an original cell (its own animation kept) or a tile id
        static MapTileUVData Copy(MapTileUVData src)
        {
            if (src == null) return null;
            var anim = src.TileAnimDatas;
            return anim != null && anim.Length > 0 ? new MapTileUVData(src.TileId, anim) : Frame(src.TileId);
        }

        static readonly string[] Order = { "bottom", "ground", "upper", "ceil" };

        static int LayerSlot(MapLayerMesh m)
        {
            var n = (m.LayerData.LayerName ?? "").ToLowerInvariant();
            for (int i = 0; i < Order.Length; i++) if (n.Contains(Order[i])) return i;
            return -1;
        }

        // one KIT:tiles line's items: returns a line for the log
        public static string Apply(string[] items)
        {
            var clock = Stopwatch.StartNew();
            Calls++;
            var layers = Layers();
            if (layers.Count == 0) return Last = "no field layers";
            // another map since the last call: its layers are new objects, the old snapshot goes
            var live = new HashSet<IntPtr>();
            foreach (var l in layers) live.Add(l.LayerData.Pointer);
            foreach (var k in new List<IntPtr>(snapshot.Keys)) if (!live.Contains(k)) snapshot.Remove(k);
            var grid = MapGrid(layers[0].LayerData.MapTileUvDatas?.Length ?? 0);
            if (!grid.Ok) return Last = $"no map grid ({layers[0].LayerData.MapTileUvDatas?.Length ?? 0} cells)";
            var touched = new HashSet<MapLayerMesh>();
            int cells = 0, attrs = 0, missing = 0;
            foreach (var item in items)
            {
                if (string.IsNullOrWhiteSpace(item)) continue;
                int eq = item.IndexOf('=');
                if (eq < 0) { missing++; continue; }
                var dst = item.Substring(0, eq).Split(',');
                var rest = item.Substring(eq + 1);
                int colon = rest.IndexOf(':');
                string attrText = colon >= 0 ? rest.Substring(colon + 1) : null;
                if (colon >= 0) { attrs++; rest = rest.Substring(0, colon); }
                if (dst.Length != 2 || !int.TryParse(dst[0], out int px) || !int.TryParse(dst[1], out int py)) { missing++; continue; }
                if (attrText != null && int.TryParse(attrText, out int attr)) SetWalk(px, py, attr);
                if (rest == "-") continue;
                int dcell = grid.Index(px, py);
                if (rest.StartsWith("#"))
                {
                    var gids = rest.Substring(1).Split('/');
                    foreach (var m in layers)
                    {
                        int slot = LayerSlot(m);
                        if (slot < 0 || slot >= gids.Length || !long.TryParse(gids[slot], out long gid)) continue;
                        var uvs = m.LayerData.MapTileUvDatas;
                        if (uvs == null || dcell < 0 || dcell >= uvs.Length) { missing++; continue; }
                        Original(m);
                        uvs[dcell] = Frame((int)(gid & 0x0FFFFFFF));   // flip bits dropped
                        touched.Add(m);
                    }
                    cells++;
                    continue;
                }
                var src = rest.Split(',');
                if (src.Length != 2 || !int.TryParse(src[0], out int sx) || !int.TryParse(src[1], out int sy)) { missing++; continue; }
                int scell = grid.Index(sx, sy);
                foreach (var m in layers)
                {
                    var uvs = m.LayerData.MapTileUvDatas;
                    if (uvs == null || dcell < 0 || dcell >= uvs.Length || scell < 0 || scell >= uvs.Length) { missing++; continue; }
                    var orig = Original(m);
                    uvs[dcell] = Copy(orig[scell]);
                    touched.Add(m);
                }
                cells++;
            }
            foreach (var m in touched)
            {
                m.LayerData.IsExistChipAnim = true;
                try { m.ReflectUvDatas(); } catch (Exception e) { Hooks.WarnOnce("kit-tiles-reflect", e); }
            }
            Cells += cells; AttrCells += attrs; Missing += missing;
            Last = $"{cells} cells on {touched.Count} layers ({attrs} passability; {missing} skipped) in {clock.Elapsed.TotalMilliseconds:0.0} ms";
            return Last;
        }


        // --- walkability (the map's physics colliders and the PR's per-step gate) ------------------------------------
        // A map's table starts from the mod's cells file on entry; ":attr" items change it; nothing persists (the SNES's
        // entrance events re-apply their changes). A step into a cell the table blocks is refused (FieldController.
        // IsCanMoveToDestPosition, detoured: the PR's per-step gate); a step a map collider would stop into a cell the
        // table opens is let through (FieldColliderEntity.CanEnter postfix).
        // Cells: FieldController.ConvertWorldPositionToCellPosition (x, y as the tilemap's).
        static Dictionary<string, List<int[]>> fileCells;   // by PR map name ("Map_20451_2") or id ("297")
        static readonly Dictionary<long, int> walk = new Dictionary<long, int>();
        static int walkMap = -1;
        static global::Last.Map.FieldController controller;
        public static int Refused, Opened;

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        [return: MarshalAs(UnmanagedType.I1)]
        delegate bool CheckMove(IntPtr instance, IntPtr entity, IntPtr destination, IntPtr methodInfo);

        static IDetour moveHook;
        static CheckMove checkMove;

        public static void LoadCells(string path)
        {
            fileCells = new Dictionary<string, List<int[]>>();
            if (string.IsNullOrEmpty(path) || !System.IO.File.Exists(path)) return;
            try
            {
                using var doc = System.Text.Json.JsonDocument.Parse(System.IO.File.ReadAllText(path));
                foreach (var m in doc.RootElement.EnumerateObject())
                {
                    var list = new List<int[]>();
                    foreach (var c in m.Value.EnumerateArray())
                    {
                        var a = new List<int>();
                        foreach (var v in c.EnumerateArray()) a.Add(v.GetInt32());
                        if (a.Count >= 3) list.Add(a.ToArray());
                    }
                    fileCells[m.Name] = list;
                }
                Kit.Info($"[kit tiles] passability cells for {fileCells.Count} rooms ({System.IO.Path.GetFileName(path)})");
            }
            catch (Exception e) { Kit.Warn($"[kit tiles] {path}: {e.Message}"); }
        }

        static long Key(int x, int y) => ((long)x << 32) | (uint)y;

        static void SyncMap()
        {
            int id = MapScripts.MapId;
            if (id == walkMap) return;
            walkMap = id;
            walk.Clear();
            walkGrid = new Grid();
            if (fileCells == null || fileCells.Count == 0) return;
            MapInfo(out var name, out _, out _);
            if ((name != null && fileCells.TryGetValue(name, out var list)) || fileCells.TryGetValue(id.ToString(), out list))
                foreach (var c in list) walk[Key(c[0], c[1])] = c[2];
        }

        static Grid walkGrid;

        // the walk table's cell (tilemap x, y) for a world position: the game's cell counts from the map range's corner
        static bool TableCell(Vector3 world, out int cx, out int cy)
        {
            var cell = controller.ConvertWorldPositionToCellPosition(world);
            if (!walkGrid.Ok)
            {
                var layers = Layers();
                if (layers.Count > 0) walkGrid = MapGrid(layers[0].LayerData.MapTileUvDatas?.Length ?? 0);
            }
            cx = Mathf.FloorToInt(cell.x + 0.5f) + walkGrid.X; cy = Mathf.FloorToInt(cell.y + 0.5f) + walkGrid.Y;
            return walkGrid.Ok;
        }

        static void SetWalk(int x, int y, int attr)
        {
            SyncMap();
            walk[Key(x, y)] = attr;
        }

        static bool Lookup(Vector3 world, out int attr, out int cx, out int cy)
        {
            attr = 0; cx = cy = 0;
            if (controller == null) return false;
            SyncMap();
            if (walk.Count == 0) return false;
            return TableCell(world, out cx, out cy) && walk.TryGetValue(Key(cx, cy), out attr);
        }

        static void PatchWalk(Harmony h)
        {
            try
            {
                // Keep the native reference to the destination. The Harmony bridge in the game's loader
                // can clear ref structs while marshalling, which sends a walking player to the map origin.
                var method = AccessTools.Method(typeof(global::Last.Map.FieldController), nameof(global::Last.Map.FieldController.IsCanMoveToDestPosition));
                var field = Il2CppInteropUtils.GetIl2CppMethodInfoPointerFieldForGeneratedMethod(method);
                if (field?.GetValue(null) is not IntPtr info || info == IntPtr.Zero)
                    throw new InvalidOperationException("The field movement method has no IL2CPP method info.");
                var address = Marshal.ReadIntPtr(info);
                if (address == IntPtr.Zero)
                    throw new InvalidOperationException("The field movement method has no IL2CPP entry point.");
                moveHook = Il2CppInteropRuntime.Instance.DetourProvider.Create(address, (CheckMove)AllowMove);
                checkMove = moveHook.GenerateTrampoline<CheckMove>();
                moveHook.Apply();
            }
            catch (Exception e)
            {
                moveHook?.Dispose();
                moveHook = null;
                Hooks.WarnOnce("kit-tiles-move-hook", e);
            }
            Hooks.Patch(h, typeof(global::Last.Entity.Field.FieldColliderEntity), "CanEnter", typeof(FieldTiles), postfix: nameof(Enter_Postfix));
        }

        static unsafe bool AllowMove(IntPtr instance, IntPtr entity, IntPtr destination, IntPtr methodInfo)
        {
            bool allowed = checkMove(instance, entity, destination, methodInfo);
            try
            {
                if (controller?.Pointer != instance)
                    controller = new global::Last.Map.FieldController(instance);
                if (allowed && active() && Lookup(*(Vector3*)destination, out int attr, out int cx, out int cy) && attr != 0)
                {
                    Refused++;
                    Hooks.NoteOnce("kit-tiles-refused", () => $"[kit tiles] a step into blocked cell {cx},{cy} (map {walkMap}) refused");
                    return false;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("kit-tiles-move", e); }
            return allowed;
        }

        public static void Enter_Postfix(global::Last.Entity.Field.FieldEntity enterEntity, Vector2 moveVector, ref bool __result)
        {
            try
            {
                if (__result || !active() || enterEntity == null) return;
                var dest = enterEntity.transform.position + new Vector3(moveVector.x, moveVector.y, 0f);
                if (Lookup(dest, out int attr, out int cx, out int cy) && attr == 0)
                {
                    __result = true;
                    Opened++;
                    Hooks.NoteOnce("kit-tiles-opened", () => $"[kit tiles] a step into opened cell {cx},{cy} (map {walkMap}) let through a map collider");
                }
            }
            catch (Exception e) { Hooks.WarnOnce("kit-tiles-enter", e); }
        }

        // the party's cell (for the probe: x, y as the table's)
        static string Where()
        {
            if (controller == null) return "no field controller seen yet (take a step)";
            var p = Object.FindObjectOfType<global::Last.Entity.Field.FieldPlayer>();
            if (p == null) return "no player";
            var c = controller.ConvertWorldPositionToCellPosition(p.transform.position);
            SyncMap();
            TableCell(p.transform.position, out int tx, out int ty);
            return $"map {walkMap}: player world {p.transform.position} -> cell {c}, tilemap {tx},{ty} (range {walkGrid}); " +
                   $"table {walk.Count} cells; refused {Refused}, opened {Opened}";
        }

        // the map on screen: its name (the walk table's key) and its tilemap's size in cells
        static bool MapInfo(out string name, out int width, out int height)
        {
            name = null; width = height = 0;
            try
            {
                var model = Object.FindObjectOfType<global::FieldMap>()?.fieldController?.mapManager?.CurrentMapModel;
                if (model == null) return false;
                name = model.GetMapName();
                var tm = model.AssetData?.TileInfo.TileMap;
                if (tm != null) { width = tm.width; height = tm.height; }
                return true;
            }
            catch (Exception e) { Hooks.WarnOnce("kit-tiles-mapinfo", e); return false; }
        }

        // probe: the map's name, its grid, its layers
        static string MapLine(List<MapLayerMesh> layers)
        {
            MapInfo(out var name, out int w, out int h);
            var names = new List<string>();
            var seen = new HashSet<IntPtr>();
            foreach (var m in layers) if (seen.Add(m.LayerData.Pointer)) names.Add(m.LayerData.LayerName);
            return $"map '{name}' id {MapScripts.MapId} tilemap {w}x{h} grid {MapGrid(layers[0].LayerData.MapTileUvDatas?.Length ?? 0)} " +
                   $"layers {string.Join("/", names)} ({layers.Count} meshes)";
        }

        // probe: each layer's tile at tilemap cell x, y ("Ground 34 Upper 0 ...")
        static string At(List<MapLayerMesh> layers, int x, int y)
        {
            int i = MapGrid(layers[0].LayerData.MapTileUvDatas?.Length ?? 0).Index(x, y);
            if (i < 0) return $"error: {x},{y} outside the map's grid";
            var parts = new List<string>();
            var seen = new HashSet<IntPtr>();
            foreach (var m in layers)
            {
                if (!seen.Add(m.LayerData.Pointer)) continue;
                var uvs = m.LayerData.MapTileUvDatas;
                parts.Add($"{m.LayerData.LayerName.Replace("Layer", "")} {(uvs != null && i < uvs.Length && uvs[i] != null ? uvs[i].TileId : -1)}");
            }
            parts.Sort(StringComparer.Ordinal);
            return $"tiles at {x},{y}: {string.Join(" ", parts)}";
        }

        // a new map: its layers are new objects (the snapshot is per layer data)
        public static void Forget() => snapshot.Clear();

        // harness: tiles: list the layers; tiles LAYER CELL: that cell's tile; tiles LAYER CELL ID: write it (timed);
        // tiles apply ITEMS: a KIT:tiles line's items; tiles where: the party's cell; tiles map: name and grid;
        // tiles at X Y: each layer's tile at tilemap cell X, Y
        public static string Probe(string[] a)
        {
            var layers = Layers();
            if (layers.Count == 0) return "error: no field layers (not on a map?)";
            if (a.Length > 0 && a[0] == "apply") return Apply(a[1..]);
            if (a.Length > 0 && a[0] == "where") return Where();
            if (a.Length > 0 && a[0] == "map") return MapLine(layers);
            if (a.Length == 3 && a[0] == "at" && int.TryParse(a[1], out int ax) && int.TryParse(a[2], out int ay)) return At(layers, ax, ay);
            if (a.Length == 0)
            {
                var parts = new List<string>();
                for (int i = 0; i < layers.Count; i++)
                {
                    var d = layers[i].LayerData;
                    parts.Add($"#{i} {d.LayerName} (layer {d.Layer}, z {d.ZOrder}, {d.MapTileUvDatas?.Length ?? 0} cells, grid {MapGrid(d.MapTileUvDatas?.Length ?? 0)}, anim {d.IsExistChipAnim})");
                }
                return string.Join("; ", parts);
            }
            if (!int.TryParse(a[0].TrimStart('#'), out int li) || li < 0 || li >= layers.Count) return "error: tiles #LAYER CELL [TILEID] | tiles apply ITEMS | tiles where";
            var m = layers[li];
            var data = m.LayerData;
            var uvs = data.MapTileUvDatas;
            if (a.Length < 2 || !int.TryParse(a[1], out int cell) || uvs == null || cell < 0 || cell >= uvs.Length)
                return $"error: cell 0..{(uvs?.Length ?? 0) - 1}";
            int before = uvs[cell]?.TileId ?? -1;
            if (a.Length < 3 || !int.TryParse(a[2], out int id)) return $"layer #{li} {data.LayerName} cell {cell}: tile {before}";
            var clock = Stopwatch.StartNew();
            Original(m);
            uvs[cell] = Frame(id);
            data.IsExistChipAnim = true;
            m.ReflectUvDatas();
            Last = $"layer #{li} {data.LayerName} cell {cell}: tile {before} -> {id} ({clock.Elapsed.TotalMilliseconds:0.000} ms)";
            Kit.Info($"[kit tiles] {Last}");
            return Last;
        }
    }
}
