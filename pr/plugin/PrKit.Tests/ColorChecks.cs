using System;
using System.Collections.Generic;
using System.Text.Json;
using PrKit;

// The kit's color changes that need no game: a randomizer's palette rule (PaletteSwap), changes one after another
// (ColorGrade) and where a mod's data names one (WeaponPictures, EffectLook).
static class ColorChecks
{
    static void Is(bool ok, string what) { if (!ok) throw new Exception(what); }

    static byte Eight(int c) => (byte)(c * 255 / 31);

    // a color of the console's 5 bit parts lands where its ROM would have it
    static void Lands(string text, (int R, int G, int B) from, (int R, int G, int B) to)
    {
        var c = ColorGrade.Parse(text).Map(Eight(from.R), Eight(from.G), Eight(from.B));
        Is(Math.Abs(c.R - Eight(to.R)) <= 5 && Math.Abs(c.G - Eight(to.G)) <= 5 && Math.Abs(c.B - Eight(to.B)) <= 5,
            $"{text}: {from} -> {c}, want {to} of 31");
    }

    public static void Swaps()
    {
        Lands("swap:0:0+0", (3, 17, 29), (3, 17, 29));
        Lands("swap:0:1+0", (3, 17, 29), (17, 3, 29));                // red and green
        Lands("swap:0:2+0", (3, 17, 29), (29, 17, 3));                // red and blue
        Lands("swap:0:4+0", (3, 17, 29), (3, 29, 17));                // green and blue
        Lands("swap:0:7+0", (3, 17, 29), (29, 17, 3));                // all three, in that order
        Lands("swap:0:3+0", (3, 17, 29), (17, 29, 3));
        Lands("swap:0:0-45", (3, 17, 29), (3, 10, 29));               // the middle one halfway to the lowest
        Lands("swap:0:0+45", (3, 17, 29), (3, 23, 29));
        Lands("swap:0:0+75", (10, 10, 30), (27, 10, 30));             // two alike: the first of them moves

        // by brightness: 0-46 one rule, the rest another
        string light = "swap:" + new string('0', 47) + new string('1', 47) + ":0+0,2+0";
        Lands(light, (3, 10, 20), (3, 10, 20));
        Lands(light, (3, 20, 30), (30, 20, 3));

        // by hue: a plain red (its parts all apart, green over blue) trades, everything else stays
        var places = new string('0', 64).ToCharArray();
        places[7] = '1';                                              // all three clearly apart
        Lands("swap:" + new string(places) + ":0+0,2+0", (30, 14, 3), (3, 14, 30));
        Lands("swap:" + new string(places) + ":0+0,2+0", (20, 20, 20), (20, 20, 20));

        foreach (var bad in new[] { "swap:0", "swap:00:0+0", "swap:1:0+0", "swap:0:9+0" })
        {
            bool caught = false;
            try { PaletteSwap.Parse(bad); } catch (FormatException) { caught = true; }
            Is(caught, $"{bad} was accepted");
        }
    }

    public static void Chains()
    {
        Lands("swap:0:1+0>swap:0:2+0", (3, 17, 29), (29, 3, 17));     // red and green, then red and blue
        var black = ColorGrade.Parse("swap:0:0+75").Map(0, 0, 0);
        Is(black == (0, 0, 0), "black stays black");

        var all = WeaponPictures.Parse(@"{ ""weapons"": { ""7"": { ""asset"": ""wp"", ""colors"": { ""102030"": ""FF0000"" }, ""grade"": ""swap:0:2+0"" } }, ""drawings"": {} }");
        var look = all.Looks[7];
        Is(all.Changes(look, "Default_00"), "a grade changes every sprite");
        var made = all.Make(look, "Default_00", new byte[] { 0x10, 0x20, 0x30, 255, 200, 100, 0, 128, 9, 9, 9, 0 }, 3, 1).Rgba;
        Is(made[0] == 255 && made[1] == 0 && made[2] == 0, "a color the mod names is its own");
        Is(made[4] == 0 && made[5] == 100 && made[6] == 200 && made[7] == 128, "the others take the grade, as see-through as before");
        Is(made[11] == 0, "a clear pixel stays clear");
    }
}
