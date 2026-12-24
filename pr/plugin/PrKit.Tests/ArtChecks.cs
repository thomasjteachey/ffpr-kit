using System;
using System.Collections.Generic;
using System.IO;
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
        ArtClaims.Reset(table: true);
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

    public static void Grades()
    {
        var same = ColorGrade.Parse(Pack(18, (r, g, b) => (r, g, b)));
        foreach (var c in new[] { (1, 2, 3), (255, 255, 255), (16, 200, 77), (254, 0, 128) })
            Is(same.Map((byte)c.Item1, (byte)c.Item2, (byte)c.Item3) == ((byte)c.Item1, (byte)c.Item2, (byte)c.Item3), $"the same color back: {c}");
        var swapped = ColorGrade.Parse(Pack(18, (r, g, b) => (b, g, r)));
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
