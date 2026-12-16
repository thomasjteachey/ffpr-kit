using System;
using System.Collections.Generic;
using System.IO;
using HarmonyLib;
using Last.Entity.Field;
using Last.Management;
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
    // An NPC of the SNES map that the port added (package "added": its PR look is only a stand-in) can get a picture
    // too, by its SNES NPC slot: a strip of square frames shown in turn, drawn where the NPC stands while it is shown,
    // its stand-in look hidden.
    //   RoomBackdrops.AddActor(harmony, 510, 3, Path.Combine(dataDir, "backdrops", "snes_510_star.png"), 0.2f);
    // Called every frame by SnesEventHost.Update. Harness: `backdrop` (state), `backdrop off` / `backdrop on`.
    public static class RoomBackdrops
    {
        public static string State { get; private set; } = "none registered";

        static readonly Dictionary<int, string> files = new Dictionary<int, string>();
        static readonly Dictionary<string, Texture2D> textures = new Dictionary<string, Texture2D>();
        static readonly List<Renderer> hidden = new List<Renderer>();
        static GameObject shown;
        static readonly List<GameObject> minimap = new List<GameObject>();   // the minimap panel, hidden while shown
        static int seenRevision = -1, tries;
        static readonly Dictionary<int, List<(int npc, string png, float seconds)>> actorFiles = new Dictionary<int, List<(int, string, float)>>();
        static readonly List<(int entity, SpriteRenderer sr, Sprite[] frames, float seconds)> actors = new List<(int, SpriteRenderer, Sprite[], float)>();
        // The game's visual controller can re-enable a sprite while updating its animation. Suppress rendering
        // separately and remember only the renderers we changed, so we can restore them when the backdrop goes away.
        static readonly HashSet<Renderer> actorLooks = new HashSet<Renderer>();
        static Camera.CameraCallback beforeRender;
        static bool actorHook;
        static int earlyMasks;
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
                if (a.Length > 0 && a[0] == "actors") return "backdrop: " + Actors();
                return "backdrop: " + State;
            }, "backdrop [off|on]: the room backdrop drawn now (RoomBackdrops), or why not; off/on hides it or draws it again");
        }

        // a picture (a strip of square frames, shown in turn every `seconds`) on SNES map snesMap's NPC in slot `npc` (one
        // the port added) while the map's backdrop is drawn
        public static void AddActor(int snesMap, int npc, string png, float seconds) =>
            AddActor(null, snesMap, npc, png, seconds);

        public static void AddActor(Harmony harmony, int snesMap, int npc, string png, float seconds)
        {
            if (!actorFiles.TryGetValue(snesMap, out var list)) actorFiles[snesMap] = list = new List<(int, string, float)>();
            list.Add((npc, png, seconds));
            if (!actorHook)
            {
                actorHook = true;
                var init = AccessTools.Method(typeof(FieldCharaEntity), "InitInstance");
                if (init != null) Hooks.Patch(harmony ?? new Harmony("prkit.roombackdrops"), init,
                    typeof(RoomBackdrops), postfix: nameof(InitActor));
            }
            if (beforeRender == null)
            {
                beforeRender = new Action<Camera>(BeforeFieldRender);
                var callbacks = Camera.onPreCull;
                Camera.onPreCull = callbacks == null ? beforeRender : callbacks + beforeRender;
            }
        }

        public static void InitActor(FieldCharaEntity __instance)
        {
            if (!off && __instance?.Property is { } property && StandIns() is { } added &&
                added.Exists(a => a.Entity == property.EntityId && ReplacedActor(a)))
                MaskActor(__instance);
        }

        static List<SnesEventPackage.AddedNpc> StandIns()
        {
            if (SnesEventRunner.Package is not { } package) return null;
            int current = UserDataManager.Instance()?.CurrentMapId ?? 0;
            if (package.Added.TryGetValue(current, out var added) && added.Exists(ReplacedActor)) return added;
            int loading = FieldMaps.Controller?.GetLoadMapData()?.MapId ?? 0;
            return package.Added.TryGetValue(loading, out added) ? added : null;
        }

        static bool ReplacedActor(SnesEventPackage.AddedNpc actor) =>
            actorFiles.TryGetValue(actor.SnesMap, out var list) && list.Exists(a => a.npc == actor.Npc);

        static void MaskActor(FieldEntity entity)
        {
            foreach (var look in entity.GetComponentsInChildren<SpriteRenderer>(true))
                if (HideLook(look) && shown == null) earlyMasks++;
        }

        // The field camera can draw while the map controller is still loading. Its destination identifies the
        // stand-ins before the backdrop's ready-state update can build the replacement sprites.
        static void BeforeFieldRender(Camera camera)
        {
            if (off || !camera.name.StartsWith("CameraTileMap", StringComparison.Ordinal)) return;
            var entities = FieldMaps.Controller?.entityList;
            var added = StandIns();
            if (entities == null || added == null) return;
            foreach (var npc in added)
            {
                if (!ReplacedActor(npc)) continue;
                foreach (var entity in entities)
                {
                    if (entity?.Property == null || entity.Property.EntityId != npc.Entity) continue;
                    MaskActor(entity);
                    break;
                }
            }
        }

        static bool HideLook(SpriteRenderer look)
        {
            if (look == null || look.forceRenderingOff) return false;
            look.forceRenderingOff = true;
            actorLooks.Add(look);
            return true;
        }

        public static void Update()
        {
            if (files.Count == 0 || off) return;
            if (shown != null)
            {
                if (actors.Count > 0) MoveActors();
                // the map's UI (its minimap) comes after the room, and the game may show it again: look twice a second
                if (Time.frameCount % 30 == 0) HideMinimap();
            }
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
            foreach (var g in minimap)
                try { if (g != null) g.SetActive(true); } catch (Exception) { }
            minimap.Clear();
            foreach (var x in actors)
                try { if (x.sr != null) Object.Destroy(x.sr.gameObject); } catch (Exception) { }
            actors.Clear();
            foreach (var look in actorLooks)
                try { if (look != null) look.forceRenderingOff = false; } catch (Exception) { }
            actorLooks.Clear();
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
            HideMinimap();
            State += minimap.Count > 0 ? $"; minimap hidden ({minimap.Count}: {string.Join(", ", minimap.ConvertAll(g => g.name))})" : "; no minimap";
            if (actorFiles.TryGetValue(snesMap, out var list))
            {
                // drawn like the field's characters: their layer and sorting, at the object's own depth
                SpriteRenderer chara = null;
                foreach (var e in fc.entityList)
                {
                    if (e == null || chara != null) continue;
                    foreach (var r in e.GetComponentsInChildren<SpriteRenderer>())
                        if (r != null && r.enabled && r.sprite != null && r.gameObject.activeInHierarchy) { chara = r; break; }
                }
                var added = new List<SnesEventPackage.AddedNpc>();
                if (SnesEventRunner.Package != null &&
                    SnesEventRunner.Package.Added.TryGetValue(FieldMaps.Active?.MapId ?? -1, out var l)) added = l;
                foreach (var (npc, apng, seconds) in list)
                {
                    var an = added.Find(x => x.SnesMap == snesMap && x.Npc == npc);
                    if (an == null) continue;   // not one the port added in this room
                    int entity = an.Entity;
                    var at = Load(apng);
                    if (at == null || at.height <= 0) { Kit.Warn($"[snesev] backdrop: no picture at {apng}"); continue; }
                    int n = Math.Max(1, at.width / at.height);
                    var frames = new Sprite[n];
                    for (int i = 0; i < n; i++)
                        frames[i] = Sprite.Create(at, new Rect(i * at.height, 0, at.height, at.height), new Vector2(0.5f, 0.5f), 16f / cell, 0, SpriteMeshType.FullRect);
                    var like = (Renderer)chara ?? bottom;
                    var go = new GameObject($"PrKit room actor {snesMap}/{entity}") { layer = like.gameObject.layer };
                    var asr = go.AddComponent<SpriteRenderer>();
                    asr.sprite = frames[0];
                    asr.sortingLayerID = like.sortingLayerID;
                    asr.sortingOrder = chara != null ? like.sortingOrder : like.sortingOrder + 1;
                    go.transform.position = new Vector3(0, 0, bottom.transform.position.z);
                    go.SetActive(false);
                    actors.Add((entity, asr, frames, seconds));
                }
                MoveActors();
                State += $"; {actors.Count} actors like {(chara != null ? chara.gameObject.name : "the backdrop")} ({string.Join(", ", actors.ConvertAll(x => x.entity + (x.sr.gameObject.activeSelf ? "" : " hidden")))})";
            }
            Kit.Info("[snesev] backdrop: " + State);
            return true;
        }

        // the room's minimap shows the host room, not the SNES map: the field's minimap (Last.UI.UiMiniMap) is hidden
        // while the picture shows (and again if the game shows it)
        static void HideMinimap()
        {
            var gos = new List<GameObject>();
            foreach (var mm in Object.FindObjectsOfType<Last.UI.UiMiniMap>()) if (mm != null) gos.Add(mm.gameObject);
            foreach (var mm in Object.FindObjectsOfType<Last.UI.GpsOverlayController>()) if (mm != null) gos.Add(mm.gameObject);
            foreach (var g in gos)
            {
                if (!g.activeSelf) continue;
                g.SetActive(false);
                if (!minimap.Contains(g)) minimap.Add(g);
            }
        }

        // each actor's picture where its object stands, shown while the object is
        static void MoveActors()
        {
            var fc = FieldMaps.Controller;
            if (fc == null) return;
            foreach (var x in actors)
            {
                if (x.sr == null) continue;
                Vector3? found = null;
                float z = 0;
                bool on = false;
                foreach (var e in fc.entityList)
                    if (e?.Property != null && e.Property.EntityId == x.entity)
                    {
                        // Read the live visual position. The field can move its sprite separately from the entity
                        // when the camera scrolls or the sprite is animated.
                        found = e.transform.position;
                        z = e.transform.position.z;
                        SpriteRenderer anchor = null;
                        foreach (var look in e.GetComponentsInChildren<SpriteRenderer>(true))
                        {
                            if (look == null) continue;
                            if (look.enabled && look.sprite != null && look.gameObject.activeInHierarchy &&
                                (anchor == null || look.gameObject.name == "VisualInstanceBody")) anchor = look;
                            HideLook(look);
                        }
                        if (anchor != null) found = anchor.bounds.center;
                        on = e.gameObject != null && e.gameObject.activeInHierarchy;
                        break;
                    }
                if (x.sr.gameObject.activeSelf != on) x.sr.gameObject.SetActive(on);
                if (!on || found == null) continue;
                // centred where the object's picture is (an SNES object's picture centre: 3 cells over the party's for
                // 3 cells between them), at the object's own depth (its picture's is past the room's bottom layer)
                var p = found.Value;
                x.sr.transform.position = new Vector3(p.x, p.y, Mathf.Min(p.z, z));
                int f = x.seconds > 0 ? (int)(Time.unscaledTime / x.seconds) % x.frames.Length : 0;
                if (x.sr.sprite != x.frames[f]) x.sr.sprite = x.frames[f];
            }
        }

        // where each actor and each character is drawn on the screen (field camera), for placement checks
        static string Actors()
        {
            var fc = FieldMaps.Controller;
            Camera cam = null;
            foreach (var c in SceneCameras()) if (!Minimap(c) && c.name.Contains("TileMap")) cam = c;
            string Screen(Vector3 w) => cam == null ? "?" : $"{cam.WorldToViewportPoint(w).x:0.###},{cam.WorldToViewportPoint(w).y:0.###}";
            var rows = new List<string>();
            foreach (var x in actors)
                if (x.sr != null) rows.Add($"actor {x.entity} {(x.sr.gameObject.activeSelf ? "on" : "off")} world {x.sr.transform.position} view {Screen(x.sr.transform.position)} bounds {x.sr.bounds.center}");
            if (fc != null)
                foreach (var e in fc.entityList)
                {
                    if (e?.Property == null) continue;
                    var c = fc.ConvertWorldPositionToCellPosition(e.transform.position);
                    string drawn = "";
                    foreach (var r in e.GetComponentsInChildren<SpriteRenderer>())
                        if (r != null && r.enabled && r.sprite != null) { drawn = $" sprite {r.gameObject.name} at {r.bounds.center} view {Screen(r.bounds.center)}"; break; }
                    rows.Add($"entity {e.Property.EntityId}@{c.x:0},{c.y:0} world {e.transform.position} view {Screen(e.transform.position)}{drawn}");
                }
            var mm = new List<string>();
            foreach (var m in Object.FindObjectsOfType<Last.UI.UiMiniMap>()) if (m != null) mm.Add("UiMiniMap " + m.gameObject.name + (m.gameObject.activeInHierarchy ? " shown" : ""));
            foreach (var m in Object.FindObjectsOfType<Last.UI.GpsOverlayController>()) if (m != null) mm.Add("GpsOverlay " + m.gameObject.name + (m.gameObject.activeInHierarchy ? " shown" : ""));
            foreach (var g in minimap) if (g != null) mm.Add("hidden " + g.name);
            return $"minimap: {(mm.Count == 0 ? "none" : string.Join(", ", mm))}; camera {cam?.name} ortho {cam?.orthographic} rot {cam?.transform.eulerAngles}; stand-in renderers suppressed before backdrop: {earlyMasks}; " + string.Join(" | ", rows);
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
