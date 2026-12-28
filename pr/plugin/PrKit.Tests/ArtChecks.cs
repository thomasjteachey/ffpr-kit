using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.IO.Compression;
using PrKit;

// The kit's art rules that need no game: whose art shows where two plugins serve the same thing (ArtClaims), and a
// picture repainted by a color table (ColorGrade).
static class ArtChecks
{
    const string Battle = "Assets/GameAssets/Serial/Res/Chara/Battle/BC_FF6_P001/", Face = "Assets/GameAssets/Serial/Res/Chara/Face/FA_FF6_P001/",
        Monster = "Assets/GameAssets/Serial/Res/Battle/Monster/MO_0001/MO_0001";

    static void Is(bool ok, string what) { if (!ok) throw new Exception(what); }

    public static void Claims()
    {
        ArtClaims.Reset(table: true);
        Is(ArtClaims.Of(Battle + "Idle_00") == ArtClaims.Of(Battle + "Dead_00"), "a character's battle frames are one claim");
        Is(ArtClaims.Of(Battle + "Idle_00") != ArtClaims.Of(Face + "Face"), "the portrait is another");
        Is(ArtClaims.Of(Monster) == Monster, "any other address stands alone");

        // the add-on loads first: nothing is claimed, its art shows
        Is(!ArtClaims.Owner && ArtClaims.By(ArtClaims.Of(Battle + "Idle_00")) == null, "nothing claimed yet");
        int before = ArtClaims.Version;
        ArtClaims.Serve(new[] { ArtClaims.Of(Battle + "Idle_00") });
        Is(ArtClaims.Version == before, "an add-on claims nothing");

        // the mod's copy: its own art claims a character and a field atlas from the frames it has
        ArtClaims.Reset("the mod");
        ArtClaims.Serve(new[] { ArtClaims.Of(Battle + "Idle_00"), ArtClaims.OfAtlas("MO_FF6_P001") });
        Is(ArtClaims.By(ArtClaims.Of(Battle + "Idle_00")) == null, "a mod never leaves out its own art");
        int claimed = ArtClaims.Version;
        Is(claimed != before, "add-ons see the change");
        ArtClaims.Serve(new[] { ArtClaims.OfAtlas("MO_FF6_P001"), ArtClaims.Of(Battle + "Idle_00") });
        Is(ArtClaims.Version == claimed, "the same art again is no change");

        // the add-on's side: the whole character is the mod's, whatever frames it has; the rest stays the add-on's
        ArtClaims.Reset();
        Is(ArtClaims.By(ArtClaims.Of(Battle + "Attack_00")) == "the mod", "a frame the mod didn't draw is still its character");
        Is(ArtClaims.By(ArtClaims.OfAtlas("mo_ff6_p001")) == "the mod", "the field atlas, in any case");
        Is(ArtClaims.By(ArtClaims.OfAtlas("MO_FF6_P002")) == null && ArtClaims.By(ArtClaims.Of(Face + "Face")) == null
            && ArtClaims.By(Monster) == null, "what the mod didn't change is the add-on's");

        // the mod's layer goes off: its claim goes back
        ArtClaims.Reset("the mod");
        ArtClaims.Serve(new[] { ArtClaims.OfAtlas("MO_FF6_P001") });
        ArtClaims.Reset();
        Is(ArtClaims.Version != claimed && ArtClaims.By(ArtClaims.Of(Battle + "Idle_00")) == null, "given back");
        Is(ArtClaims.By(ArtClaims.OfAtlas("MO_FF6_P001")) == "the mod", "the rest still claimed");

        // its rooms' colors are another part of its art: neither takes back the other's claims
        ArtClaims.Reset("the mod");
        ArtClaims.Serve(new[] { ArtClaims.OfAtlas("MO_FF6_P001") });
        ArtClaims.Serve(new[] { ArtClaims.OfRoom(471) }, "rooms");
        ArtClaims.Serve(new[] { ArtClaims.OfAtlas("MO_FF6_P003") });
        ArtClaims.Reset();
        Is(ArtClaims.By(ArtClaims.OfRoom(471)) == "the mod" && ArtClaims.By(ArtClaims.OfRoom(472)) == null, "the mod's room, and the game's");
        Is(ArtClaims.By(ArtClaims.OfAtlas("MO_FF6_P003")) == "the mod" && ArtClaims.By(ArtClaims.OfAtlas("MO_FF6_P001")) == null,
            "a part's new claims take the place of its old ones");
        ArtClaims.Reset(table: true);
    }

    public static void Rooms()
    {
        var rooms = RoomGrades.Read(@"{ ""grades"": { ""176"": ""AAA"" }, ""rooms"": {
            ""471"": { ""map"": ""Map_30670"", ""grade"": ""176"" }, ""473"": { ""map"": ""Map_30680"", ""grade"": ""176"" } } }");
        Is(rooms.Count == 2 && rooms[0] == (471, "Map_30670", "AAA") && rooms[1] == (473, "Map_30680", "AAA"), "rooms share a grade by name");
        const string bySheet = @"{ ""grades"": { ""cave"": ""BBB"" }, ""sheets"": { ""map024"": ""cave"", ""map024_pal_anim"": """" } }";
        var sheets = RoomGrades.Sheets(bySheet);
        Is(sheets.Count == 2 && sheets[0] == ("map024", "cave", "BBB") && sheets[1] == ("map024_pal_anim", "", null), "a sheet's grade, and one that keeps the game's");
        Is(RoomGrades.Read(bySheet).Count == 0 && RoomGrades.Sheets(@"{ ""rooms"": {} }").Count == 0, "a file of rooms or of sheets alone");

        // a room with another sheet's tiles, and no colors of its own
        const string borrowed = @"{ ""rooms"": { ""731"": { ""map"": ""Map_30791_9"", ""sheet"": ""map278"", ""tiles"": { ""map277"": [3, 1, 2, 0] } } } }";
        Is(RoomGrades.Read(borrowed)[0] == (731, "Map_30791_9", null) && RoomGrades.Tiles(bySheet).Count == 0, "a room of borrowed tiles has no grade");
        var tiles = RoomGrades.Tiles(borrowed)[731];
        Is(tiles.Sheet == "map278" && tiles.From["map277"].Length == 4, "its own sheet, and the other's squares");
        // two sheets of 2x2 tiles, each pixel its tile's number (from the top left), the top row's first
        const int S = RoomTiles.Side;
        int[] Sheet(int first)
        {
            var px = new int[4 * S * S];
            for (int y = 0; y < 2 * S; y++)
                for (int x = 0; x < 2 * S; x++) px[y * 2 * S + x] = first + y / S * 2 + x / S;
            return px;
        }
        int[] own = Sheet(10), other = Sheet(20);
        RoomTiles.Copy(own, 2 * S, other, 2 * S, tiles.From["map277"]);
        Is(own[0] == 10 && own[2 * S - 1] == 11 && own[S * 2 * S] == 20 && own[^1] == 21, "tile 1 to square 3 and 0 to 2; the others stay");
    }

    public static void Weapons()
    {
        var all = WeaponPictures.Parse(@"{ ""weapons"": {
            ""7"": { ""asset"": ""wp"", ""colors"": { ""102030"": ""FF0000"" } },
            ""9"": { ""asset"": ""wp"", ""sprite"": ""Default_01"", ""drawing"": ""1E"", ""palette"": [""000000"", ""0000FF"", ""00FF00""] } },
          ""drawings"": { ""1E"": { ""Default_01"": { ""x"": -1, ""y"": 1, ""rows"": ["".2."", ""10.""] } } },
          ""effects"": { ""9400"": { ""layers"": { ""*"": { ""color"": ""#FF1A00"" } } } }, ""trails"": { ""95"": 12 } }");
        // a 2x2 sprite, rows from the bottom: (0,0) and (1,0) in the color the look changes (one a shade off, as a card
        // may read it back), (0,1) see-through, (1,1) another color
        byte[] game = { 0x10, 0x20, 0x30, 255, 0x11, 0x1F, 0x32, 128, 0x10, 0x20, 0x30, 0, 0x80, 0x80, 0x80, 255 };
        Func<WeaponPictures.Picture, int, int, string> at = (p, x, y) => Convert.ToHexString(p.Rgba, 4 * (y * p.Width + x), 4);

        var plain = all.Make(all.Looks[7], "Default_00", game, 2, 2);
        Is(all.Changes(all.Looks[7], "Default_00") && plain.Width == 2 && plain.Height == 2 && plain.Left == 0 && plain.Bottom == 0, "no drawing, no more room");
        Is(at(plain, 0, 0) == "FF0000FF" && at(plain, 1, 0) == "FF000080", "the mod's color, the game's opacity");
        Is(at(plain, 0, 1) == "00000000" && at(plain, 1, 1) == "808080FF", "clear stays clear, a color the mod left alone stays");

        var drawn = all.Make(all.Looks[9], "Default_01", game, 2, 2);
        Is(drawn.Width == 3 && drawn.Height == 3 && drawn.Left == 1 && drawn.Bottom == 0, "room where the drawing leaves the sprite");
        Is(at(drawn, 0, 1) == "0000FFFF" && at(drawn, 1, 2) == "00FF00FF", "the drawing's pixels, its rows from the top");
        Is(at(drawn, 1, 1) == "00000000" && at(drawn, 1, 0) == "102030FF" && at(drawn, 2, 1) == "808080FF", "0 clears, . keeps");
        Is(!all.Changes(all.Looks[9], "Default_00"), "a sprite with no drawing of the mod's is the game's");
        Is(all.Effects[9400].Contains("#FF1A00") && all.Trails[95] == 12 && all.Looks[9].Sprite == "Default_01", "hit colors, trails, the blade shown");

        // a thrown weapon's sheet: a 2x1 and a 1x1 picture in cells of 2
        var sheet = WeaponPictures.SideBySide(new (byte[], int, int)[] { (new byte[] { 1, 1, 1, 255, 2, 2, 2, 255 }, 2, 1), (new byte[] { 3, 3, 3, 255 }, 1, 1) }, 2);
        Is(sheet.Length == 32 && sheet[0] == 1 && sheet[4] == 2 && sheet[8] == 3 && sheet[12] == 0 && sheet[16] == 0, "two pictures side by side");
    }

    // a world of 2 x 2 cells that grew to 4 x 2, and one where a cell changed: the picture, rows from the bottom
    public static void Worlds()
    {
        var maps = WorldPlan.Read("{\"maps\":{\"1\":\"a\",\"7\":\"a\",\"2\":\"b\",\"3\":\"none\"},\"pictures\":{\"a\":{\"was\":[2,2],\"is\":[2,2],\"runs\":[[0,0,1,1,1,0]]}," +
                                      "\"b\":{\"was\":[2,2],\"is\":[4,2],\"runs\":[[0,2,2,0,0,1],[1,2,2,1,0,0]]}}}");
        Is(maps.Count == 3 && ReferenceEquals(maps[1], maps[7]) && string.Join(",", maps[1].Source) == "3,1,2,3", "a cell of its own: " + string.Join(",", maps[1].Source));
        Is(string.Join(",", maps[2].Source) == "0,1,0,1,2,3,2,2", "runs that move and that stay: " + string.Join(",", maps[2].Source));
        // 4 x 4 pixels, 2 a cell, numbered from the top left
        int[] Top(int[] from) => from.Select(p => (3 - p / 4) * 4 + p % 4).ToArray();
        var one = Top(maps[1].Points(4, 4));
        Is(string.Join(",", one[12..16]) == "10,11,2,3" && string.Join(",", one[0..4]) == "12,13,14,15", $"the changed cell shows the other: {string.Join(",", one)}");
        var two = Top(maps[2].Points(4, 4));
        int[] At(int x, int y) => two[(((3 - y) * 4 + x) * 9)..(((3 - y) * 4 + x) * 9 + 9)];
        Is(two.Length == 144 && At(0, 0).All(p => p % 4 < 2 && p / 4 == 0) && At(3, 1).All(p => p % 4 >= 2 && p / 4 == 1) && At(3, 3).All(p => p % 4 < 2 && p / 4 == 3)
           && At(0, 0).Distinct().Count() == 2, "at half the width: " + string.Join(",", At(0, 0)) + " " + string.Join(",", At(3, 3)));
    }

    public static void Ramps()
    {
        var gold = ColorRamp.Parse(new[] { "#000000", "#804000", "#FFFF80" });
        Is(gold.Map(0, 0, 0) == (0, 0, 0), "black stays black");
        Is(gold.Map(1, 1, 1) == (1, 1, 0x80 / 255.0), "white takes the lightest color");
        var (r, g, b) = gold.Map(0, 0, 1);       // a full blue is a middle tone (0.557), a little over the ramp's second color
        Is(r > 0x80 / 255.0 && r < 0.6 && g > 0x40 / 255.0 && g < 0.4 && b < 0.1, $"blue in the middle: {r} {g} {b}");
        bool threw = false;
        try { ColorRamp.Parse(new[] { "#12345" , "#000000" }); } catch (FormatException) { threw = true; }
        Is(threw, "a short color is refused");

        var layers = new Dictionary<string, string> { ["*"] = "rest", ["sword_*"] = "swords", ["sword_big*"] = "big", ["ring"] = "ring" };
        Is(EffectLook.Named(layers, "ring") == "ring" && EffectLook.Named(layers, "ring2") == "rest", "a whole name");
        Is(EffectLook.Named(layers, "sword_01") == "swords" && EffectLook.Named(layers, "sword_big1") == "big", "the longest start");
        layers.Remove("*");
        Is(EffectLook.Named(layers, "smoke") == null, "no look for the others");

        var creature = new EffectLook.LayerLook { Frames = new Dictionary<string, string> { ["MN_1"] = "one.png", ["*"] = "two.png" } };
        Is(EffectLook.Frame(creature, "MN_1") == "one.png" && EffectLook.Frame(creature, "MN_2") == "two.png", "a creature's frames");
        Is(EffectLook.Frame(new EffectLook.LayerLook { Hide = true }, "MN_1") == "" && EffectLook.Frame(new EffectLook.LayerLook(), "MN_1") == null,
            "a hidden creature, the game's own");
    }

    static string Pack(int n, Func<int, int, int, (int, int, int)> color)
    {
        var raw = new MemoryStream();
        raw.WriteByte((byte)n);
        for (int b = 0; b < n; b++)
            for (int g = 0; g < n; g++)
                for (int r = 0; r < n; r++)
                {
                    var c = color(255 * r / (n - 1), 255 * g / (n - 1), 255 * b / (n - 1));
                    raw.WriteByte((byte)c.Item1); raw.WriteByte((byte)c.Item2); raw.WriteByte((byte)c.Item3);
                }
        var packed = new MemoryStream();
        using (var z = new ZLibStream(packed, CompressionLevel.Optimal, true)) z.Write(raw.ToArray());
        return Convert.ToBase64String(packed.ToArray());
    }

    public static string Swapped() => Pack(18, (r, g, b) => (b, g, r));

    public static void Grades()
    {
        var same = ColorGrade.Parse(Pack(18, (r, g, b) => (r, g, b)));
        foreach (var c in new[] { (1, 2, 3), (255, 255, 255), (16, 200, 77), (254, 0, 128) })
            Is(same.Map((byte)c.Item1, (byte)c.Item2, (byte)c.Item3) == ((byte)c.Item1, (byte)c.Item2, (byte)c.Item3), $"the same color back: {c}");
        var swapped = ColorGrade.Parse(Swapped());
        var px = new byte[] { 10, 20, 30, 255, 10, 20, 30, 0, 0, 0, 0, 255, 10, 20, 30, 128 };
        swapped.Apply(px);
        Is(string.Join(",", px) == "30,20,10,255,10,20,30,0,0,0,0,255,30,20,10,128", "red and blue swapped, see-through and black kept: " + string.Join(",", px));
        var lifted = ColorGrade.Parse(Pack(18, (r, g, b) => (255, 255, 255)));
        Is(lifted.Map(0, 0, 0) == (0, 0, 0), "black padding stays black");
        bool threw = false;
        try { ColorGrade.Parse(Convert.ToBase64String(new byte[] { 0x78, 0x9c, 3, 0, 0, 0, 0, 1 })); } catch (InvalidDataException) { threw = true; }
        Is(threw, "an empty table is refused");
    }
}
