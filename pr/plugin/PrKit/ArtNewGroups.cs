using System;
using System.Collections.Generic;
using System.Text.Json;

namespace PrKit
{
    // ArtSwap's "new_groups" (2026-11-21, a mod's own NPC sprites): a field NPC group the game never shipped,
    // made from one it has. The game draws an NPC from its group's SpriteAtlas and can't be handed a new atlas
    // (Unity has no public way to pack one at run time), so the new group borrows one:
    //   - its AssetBundlePathMatch keys are `like`'s (anim_info: the same frame names; each frame's address);
    //   - its atlas key (the group's name in capitals, as the game's own groups have it) points at an address of
    //     its own, "<like's atlas address with like's name replaced by the group's>";
    //   - `like`'s atlas key is added to the group too, so loading the group loads `like`'s atlas;
    //   - when the game asks for the new address, ArtSwap answers a copy of `like`'s loaded atlas renamed to the
    //     group's atlas name, so its `atlases` entry under that name (the mod's frames) answers GetSprite for the
    //     copy only: the vanilla NPC that shares the frame names keeps its own atlas.
    // A frame the mod doesn't give is `like`'s own, in the colors of "grade" when there is one (ColorGrade's text): a mod
    // that recolors one of the game's figures ships that table, never the picture. A frame under "pieces" is put together from
    // parts of `like`'s frame of the same name (a tower taller than the game's from its own floors): again no picture ships.
    // art.json: {"new_groups": {group: {"like": an existing NPC group, "atlas": name (default: group in capitals),
    //                                   "grade": text, "pieces": {frame: {"size": [w, h],
    //                                   "parts": [[x, y, w, h, to x, to y], ...]}}}},        (pixels from the top left)
    //            "atlases": {that atlas name: {frame: {png, rect, pivot}}}, ...} and the mod's mapobject rows point
    //            at the group. Game-free here (PrKit.Tests); ArtSwap does the game side.
    public static class ArtNewGroups
    {
        public sealed class Group
        {
            public string Name, Like, Atlas;
            public ColorGrade Grade;
            public Dictionary<string, Pieces> Frames = new Dictionary<string, Pieces>(StringComparer.Ordinal);
        }

        public sealed class Pieces
        {
            public int Width, Height;
            public int[][] Parts;       // x, y, width, height in the game's frame, x, y in this one, from the top left

            // the frame made of parts of the game's (RGBA rows from the bottom, both); a later part covers an earlier one
            public byte[] Assemble(byte[] game, int width, int height)
            {
                var made = new byte[4 * Width * Height];
                foreach (var p in Parts)
                    for (int y = 0; y < p[3]; y++)
                        for (int x = 0; x < p[2]; x++)
                        {
                            int fx = p[0] + x, fy = p[1] + y, tx = p[4] + x, ty = p[5] + y;
                            if (fx < 0 || fy < 0 || fx >= width || fy >= height || tx < 0 || ty < 0 || tx >= Width || ty >= Height) continue;
                            Array.Copy(game, 4 * ((height - 1 - fy) * width + fx), made, 4 * ((Height - 1 - ty) * Width + tx), 4);
                        }
                return made;
            }
        }

        static int[] Ints(JsonElement row)
        {
            var out_ = new int[row.GetArrayLength()];
            for (int i = 0; i < out_.Length; i++) out_[i] = row[i].GetInt32();
            return out_;
        }

        // the "new_groups" object of an art.json root (none: empty)
        public static List<Group> Parse(JsonElement root)
        {
            var out_ = new List<Group>();
            if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("new_groups", out var ng) ||
                ng.ValueKind != JsonValueKind.Object) return out_;
            foreach (var p in ng.EnumerateObject())
            {
                if (!p.Value.TryGetProperty("like", out var like) || like.ValueKind != JsonValueKind.String) continue;
                var atlas = p.Value.TryGetProperty("atlas", out var a) && a.ValueKind == JsonValueKind.String
                    ? a.GetString() : p.Name.ToUpperInvariant();
                var grade = p.Value.TryGetProperty("grade", out var c) && c.ValueKind == JsonValueKind.String
                    ? ColorGrade.Parse(c.GetString()) : null;
                var g = new Group { Name = p.Name, Like = like.GetString(), Atlas = atlas, Grade = grade };
                if (p.Value.TryGetProperty("pieces", out var frames) && frames.ValueKind == JsonValueKind.Object)
                    foreach (var f in frames.EnumerateObject())
                    {
                        var size = Ints(f.Value.GetProperty("size"));
                        var parts = new List<int[]>();
                        foreach (var row in f.Value.GetProperty("parts").EnumerateArray()) parts.Add(Ints(row));
                        g.Frames[f.Name] = new Pieces { Width = size[0], Height = size[1], Parts = parts.ToArray() };
                    }
                out_.Add(g);
            }
            return out_;
        }

        public sealed class Plan
        {
            public Dictionary<string, string> Keys = new Dictionary<string, string>(StringComparer.Ordinal);
            public string NewAtlasAddress, LikeAtlasAddress;
        }

        // the new group's keys from `like`'s ({key: address} as AssetBundlePathMatch holds them); null when `like`
        // has no atlas key (its name in capitals)
        public static Plan Keys(Group g, IDictionary<string, string> likeKeys)
        {
            var likeAtlasKey = g.Like.ToUpperInvariant();
            if (likeKeys == null || !likeKeys.TryGetValue(likeAtlasKey, out var likeAtlas) || string.IsNullOrEmpty(likeAtlas))
                return null;
            var plan = new Plan { LikeAtlasAddress = likeAtlas };
            int at = likeAtlas.LastIndexOf(likeAtlasKey, StringComparison.OrdinalIgnoreCase);
            var folder = likeAtlas.Substring(0, Math.Max(0, likeAtlas.LastIndexOf('/') + 1));
            var parent = folder.TrimEnd('/');
            parent = parent.Substring(0, Math.Max(0, parent.LastIndexOf('/') + 1));
            // ".../Chara/Map/MO_FF6_N001_C00/MO_FF6_N001_C00" -> ".../Chara/Map/<ATLAS>/<ATLAS>"
            plan.NewAtlasAddress = at >= 0 && parent.Length > 0 ? parent + g.Atlas + "/" + g.Atlas : likeAtlas + "#" + g.Atlas;
            foreach (var kv in likeKeys)
                if (!string.Equals(kv.Key, likeAtlasKey, StringComparison.OrdinalIgnoreCase)) plan.Keys[kv.Key] = kv.Value;
            plan.Keys[g.Atlas] = plan.NewAtlasAddress;
            plan.Keys[likeAtlasKey] = likeAtlas;      // loading the group loads like's atlas: the copy is made from it
            return plan;
        }
    }
}
