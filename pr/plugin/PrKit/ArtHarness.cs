using System;
using System.Collections.Generic;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Management;
using UnityEngine;
using UnityEngine.U2D;

namespace PrKit
{
    // ArtSwap's harness command, for any mod serving art with it (tools/game_harness.py):
    //   art                              the served folder, how many sprites/atlas calls it answered
    //   art load GROUP KEY               load a sprite as the game does: whose it is (the mod's or the game's)
    //   art atlas GROUP ATLAS FRAME      a field atlas's frame, the same
    //   battlebackdrop                   the background row the last battle loaded, in whose colors (BackdropLooks)
    //   roomcolors                       the room or tile sheet drawn in the mod's colors (RoomColors)
    //   roomcolors save FOLDER           the tile sheets as the game has them now, one PNG each
    //   weaponlooks                      the weapon sprites drawn in the mod's colors, the last one made (WeaponLooks)
    //   tileregions                      the room's tiles that change by script (doors, bridges): how each is drawn now
    //   worldmap [menu|size]             the worlds' pictures in the mod's land, the places it made known; the map menu, the minimap's size
    // A mod registers it under its own name, naming its art in the answers: ArtHarness.Register("bcart", "the seed's").
    public static class ArtHarness
    {
        public static void Register(string name = "art", string whose = "the mod's")
        {
            mine = whose;
            Harness.Register("battlebackdrop", (a, tick) => $"{BackdropLooks.Describe()}; {BattleBackdropTextures.Describe()}",
                "battlebackdrop: the background row the last battle loaded and what the mod's colors repainted");
#if FF4_BUILD || FF5_BUILD || FF6_BUILD      // (RoomColors: the games with room palettes)
            Harness.Register("roomcolors", (a, tick) => a.Length > 1 && a[0] == "save" ? RoomColors.Save(a[1])
                                 : a.Length > 0 && a[0] == "sheets" ? RoomColors.Sheets() : RoomColors.Describe(),
                             "roomcolors [sheets | save FOLDER]: the room or tile sheet drawn in the mod's colors; its sheets and the tiles it has from others; save: the sheets as they are now, as PNGs");
#endif
            Harness.Register("weaponlooks", (a, tick) => WeaponLooks.Describe(), "weaponlooks: the weapon sprites drawn in the mod's colors");
            Harness.Register("tileregions", (a, tick) => Regions(), "tileregions: the room's tiles that change by script (doors, bridges): each region's cell, its tiles and the one drawn now");
            Harness.Register("worldmap", World, "worldmap [menu|size]: the worlds' pictures drawn as the mod's, the map menu's places the party has been to; menu: opens the map menu; size: the minimap's next size");
            Harness.Register(name, Run, $"{name} [load GROUP KEY | atlas GROUP ATLAS FRAME | atlasframes GROUP ATLAS | keys TEXT | text KEY PART | ui TEXT]: the art ArtSwap serves; inspect loaded resources and live UI images (text: whether the loaded text files whose address has KEY contain PART)");
        }

        static string Regions()
        {
            var fc = FieldMaps.Controller;
            if (fc?.entityList == null) return "error: not on the field";
            var said = new List<string>();
            foreach (var e in fc.entityList)
            {
                if (e?.TryCast<Last.Entity.Field.FieldTileAnimRegionEntity>() is not { } r) continue;
                var at = e.transform.localPosition;
                var tiles = new List<string>();
                foreach (var t in r.animationUVDatas ?? new Il2CppReferenceArray<MapTileUVData>(0))
                    tiles.Add($"{t.TileId}->{t.GetCurrentTileId()} ({(t.IsExistAnimation ? "" : "none ")}{(t.canAnimation ? "" : "held ")}{t.elapsedMilliSecond:0.#}/{t.AnimPlaybackTotalMilliSecond} loops {t.loopCount})");
                said.Add($"region {e.Property?.EntityId ?? 0} at {at.x:0.#},{at.y:0.#}{(r.IsPlaying ? " playing" : "")}{(e.gameObject.activeInHierarchy ? "" : " off")}: {(tiles.Count == 0 ? "no tile" : string.Join(" ", tiles))}");
            }
            foreach (var m in UnityEngine.Object.FindObjectsOfType<MapLayerMesh>())
                if (m?.LayerData is { } d) said.Add($"layer {d.LayerName}: {d.MapTileUvDatasExistAnim?.Length ?? 0} tiles that move{(d.IsExistChipAnim ? "" : ", none drawn anew")}");
            return "tileregions: " + string.Join("; ", said);
        }

        static string World(string[] a, int tick)
        {
            if (a.Length > 0 && a[0] == "menu")
            {
                var map = UnityEngine.Object.FindObjectOfType<FieldMap>();
                if (map == null) return "error: not on the field";
                map.RequestShowGpsMenu(false);
            }
            if (a.Length > 0 && a[0] == "size") Last.Map.MapUIManager.Instance?.SwitchWorldGpsSize();
            return $"worldmap: {WorldPictures.Status}; places: {KnownPlaces.Status}";
        }

        static string group, key, frame, mine = "the mod's";
        static bool atlas;

        static string Run(string[] a, int tick)
        {
            if (a.Length == 0) return $"{ArtSwap.Last}; served {ArtSwap.Served} sprites, {ArtSwap.AtlasServed} atlas calls";
            var rm = ResourceManager.Instance;
            if (rm == null) return "error: no ResourceManager";
            if (a[0] == "keys" && a.Length > 1)
            {
                var hits = new List<string>();
                var dic = rm.completeAssetDic;
                if (dic != null)
                    foreach (var k in dic.Keys)
                        if (k != null && k.IndexOf(a[1], StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            hits.Add(k);
                            if (hits.Count == 12) break;
                        }
                return $"loaded addresses matching {a[1]}: {(hits.Count == 0 ? "none" : string.Join(" | ", hits))}";
            }
            if (a[0] == "text" && a.Length > 2)
            {
                var hits = new List<string>();
                var dic = rm.completeAssetDic;
                if (dic != null)
                    foreach (var k in dic.Keys)
                    {
                        if (k == null || k.IndexOf(a[1], StringComparison.OrdinalIgnoreCase) < 0) continue;
                        var text = dic[k]?.TryCast<UnityEngine.TextAsset>()?.text;
                        if (text == null) continue;
                        hits.Add($"{k}: {(text.Contains(a[2]) ? "has" : "has no")} {a[2]} ({text.Length} characters)");
                        if (hits.Count == 12) break;
                    }
                return $"loaded texts at {a[1]}: {(hits.Count == 0 ? "none" : string.Join(" | ", hits))}";
            }
            if (a[0] == "ui" && a.Length > 1)
            {
                var hits = new List<string>();
                foreach (var image in UnityEngine.Object.FindObjectsOfType<UnityEngine.UI.Image>())
                {
                    var sprite = image?.sprite;
                    if (sprite == null || sprite.name == null || sprite.name.IndexOf(a[1], StringComparison.OrdinalIgnoreCase) < 0) continue;
                    hits.Add($"{image.name}: {Describe(sprite)}");
                    if (hits.Count == 12) break;
                }
                return $"UI images matching {a[1]}: {(hits.Count == 0 ? "none" : string.Join(" | ", hits))}";
            }
            if (tick == 0)
            {
                atlas = a[0] == "atlas" || a[0] == "atlasframes";
                if ((a[0] == "load" && a.Length >= 3) || (atlas && a.Length >= (a[0] == "atlas" ? 4 : 3)))
                {
                    group = a[1]; key = a[2]; frame = a[0] == "atlas" ? a[3] : null;
                    if (atlas) rm.RequestLoadAssetBundle<SpriteAtlas>(group, key, false);
                    else rm.RequestLoadAssetBundle<Sprite>(group, key, false);
                    return null;
                }
                return "error: [load GROUP KEY | atlas GROUP ATLAS FRAME | atlasframes GROUP ATLAS]";
            }
            bool done = rm.CheckLoadAssetCompleted(group, key);
            if (!done && tick < 600) return null;
            if (!done) return $"{group}/{key} not loaded";
            try
            {
                if (atlas)
                {
                    var at = rm.GetAssetData<SpriteAtlas>(group, key);
                    if (at == null) return $"{group}/{key} loaded, no atlas";
                    if (frame == null)
                    {
                        int count = at.spriteCount;
                        var all = new Il2CppReferenceArray<Sprite>(count);
                        int got = at.GetSprites(all);
                        int ours = 0;
                        for (int i = 0; i < got && i < all.Length; i++)
                            if (all[i]?.texture?.name?.EndsWith(".png", StringComparison.OrdinalIgnoreCase) == true) ours++;
                        return $"{group}/{key} atlas {at.name}: spriteCount {count}, GetSprites {got}, {ours} {mine} frames";
                    }
                    var sp = at.GetSprite(frame);
                    if (sp == null) return $"{group}/{key}: atlas {at.name} ({at.spriteCount} sprites) has no {frame}";
                    return $"{group}/{key} atlas {at.name} ({at.spriteCount} sprites): {Describe(sp)}";
                }
                var s = rm.GetAssetData<Sprite>(group, key);
                return s == null ? $"{group}/{key} loaded, no sprite" : $"{group}/{key}: {Describe(s)}";
            }
            catch (Exception e) { return $"error: {e.GetType().Name}: {e.Message}"; }
        }

        // ArtSwap names its textures after their PNG files; the game's are named after the asset
        static string Describe(Sprite sp)
        {
            var tex = sp.texture;
            var ours = tex != null && tex.name != null && tex.name.EndsWith(".png", StringComparison.OrdinalIgnoreCase);
            return $"sprite {sp.name} {sp.rect.width}x{sp.rect.height} pivot {sp.pivot.x / Math.Max(1, sp.rect.width):0.##},{sp.pivot.y / Math.Max(1, sp.rect.height):0.##} " +
                   $"texture {tex?.name} {tex?.width}x{tex?.height} ({(ours ? mine : "the game's")})";
        }
    }
}
