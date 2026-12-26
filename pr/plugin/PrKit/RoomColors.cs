using System;
using System.Collections.Generic;
using System.IO;
using HarmonyLib;
using UnityEngine;

namespace PrKit
{
    // Rooms in other colors than the game's: a mod's map that is one of the game's in another palette (a night, a snowfield,
    // a cave of another stone) keeps the remaster's tiles, repainted by the room's ColorGrade while the party is in it. No
    // picture ships, rooms of one map group can differ, and the game's own rooms keep the game's colors.
    //
    //   RoomColors.Install(harmony, file);     once, in the plugin's Load
    //   RoomColors.Tick();                     every frame
    //   file: {"grades": {"<name>": "<ColorGrade>"}, "rooms": {"<map id>": {"map": "Map_20230_2", "grade": "<name>"}}}
    //
    // A map's layers all draw from its group's tile atlases (MapTileGroupData.TileTexture), which the game loads once for
    // every room of the group: they are painted in place (PaintedTextures) when a layer is set up or the map changes, and
    // put back in a room without colors of its own. Doors, chests and moving tiles are in the atlases too.
    // Such a room's tiles are the mod's (ArtClaims.OfRoom, for a mod whose art is its own).
    public static class RoomColors
    {
        sealed class Room { public string Map, Text; public ColorGrade Grade; }

        static readonly Dictionary<int, Room> rooms = new Dictionary<int, Room>();
        static readonly Dictionary<IntPtr, Texture2D> atlases = new Dictionary<IntPtr, Texture2D>();   // set up since
        static readonly PaintedTextures painted = new PaintedTextures();
        static bool installed;
        static int shownIn = -1;
        public static string Status = "none";

        public static string Install(Harmony h, string file)
        {
            rooms.Clear();
            if (!File.Exists(file)) return Status = "no file";
            try
            {
                foreach (var (id, map, grade) in RoomGrades.Read(File.ReadAllText(file))) rooms[id] = new Room { Map = map, Text = grade };
            }
            catch (Exception e)
            {
                rooms.Clear();
                Kit.Warn($"[room colors] {Path.GetFileName(file)}: {e.Message}");
                return Status = "bad file";
            }
            var claims = new List<string>();
            foreach (var id in rooms.Keys) claims.Add(ArtClaims.OfRoom(id));
            ArtClaims.Serve(claims, "rooms");
            if (!installed && rooms.Count > 0)
                installed = Hooks.Patch(h, typeof(MapLayerMesh), nameof(MapLayerMesh.SetupMesh), typeof(RoomColors), postfix: nameof(SetUp));
            return Status = $"{rooms.Count} rooms in the mod's colors{(installed ? "" : " (not hooked)")}";
        }

        static void SetUp(MapTileGroupData __0)
        {
            try
            {
                var atlas = __0?.TileTexture?.TryCast<Texture2D>();
                if (atlas == null) return;
                if (atlases.TryGetValue(atlas.Pointer, out var known) && known != null && shownIn == MapScripts.MapId) return;
                atlases[atlas.Pointer] = atlas;
                Show(MapScripts.MapId);
            }
            catch (Exception e) { Hooks.WarnOnce("roomcolors.setup", e); }
        }

        // The layers of the next room can be set up before the game says which map it is in.
        public static void Tick()
        {
            if (!installed || shownIn == MapScripts.MapId) return;
            try { Show(MapScripts.MapId); }
            catch (Exception e) { Hooks.WarnOnce("roomcolors.tick", e); }
        }

        static void Show(int map)
        {
            shownIn = map;
            painted.Prune();
            foreach (var p in new List<IntPtr>(atlases.Keys))
                if (atlases[p] == null) atlases.Remove(p);
            if (!rooms.TryGetValue(map, out var room))
            {
                if (painted.Count > 0) { painted.Restore(); Status = $"map {map}: the game's colors"; }
                return;
            }
            var grade = room.Grade ??= ColorGrade.Parse(room.Text);
            foreach (var atlas in atlases.Values)
                painted.Paint(atlas, room.Map, own =>
                {
                    var px = own();
                    PaintedTextures.Repaint(px, grade);
                    return px;
                });
            Status = $"map {map} {room.Map}: {painted.Count} atlases in the mod's colors";
        }

        public static string Describe() => $"room colors: {rooms.Count} rooms; {Status}";
    }
}
