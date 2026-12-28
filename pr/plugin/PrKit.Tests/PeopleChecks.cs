using System;
using System.Linq;
using System.Text.Json;
using PrKit.Events;

// The people a port puts into its rooms (package "added", "people"; SnesPeople in the game).
static class PeopleChecks
{
    static void Is(bool ok, string what) { if (!ok) throw new Exception(what); }

    const string Package = @"{""version"": 1, ""name"": ""t"", ""game"": ""ff4"", ""code"": """",
        ""people"": {""members"": [16, 17, 18], ""grounds"": [[2, 3, [7, 5]]]},
        ""added"": {""1"": [
            {""snes_map"": 3, ""npc"": 0, ""show_bit"": 257, ""entity"": 9000, ""x"": 2, ""y"": 3, ""ground"": 0, ""speed"": 2},
            {""snes_map"": 3, ""npc"": 1, ""show_bit"": 258, ""entity"": 9001, ""x"": 5, ""y"": 3, ""rank"": 1, ""member"": 2, ""pose"": ""Down""},
            {""snes_map"": 3, ""npc"": 1, ""show_bit"": 258, ""entity"": 9002, ""x"": 5, ""y"": 3, ""rank"": 1, ""member"": -1, ""body"": ""spot""},
            {""snes_map"": 3, ""npc"": 2, ""show_bit"": 259, ""entity"": 9003, ""x"": 8, ""y"": 9, ""body"": ""tiles"", ""follows"": 9002}]}}";

    public static void Reads()
    {
        using var doc = JsonDocument.Parse(Package);
        var p = SnesEventPackage.Parse(doc.RootElement);
        var rows = p.Added[1];
        Is(rows.Count == 4 && p.IsAdded(1, 9002) && !p.IsAdded(2, 9002), "the rows");
        Is(rows[0].Ground == 0 && rows[0].Speed == 2 && rows[0].Rank < 0 && rows[0].Follows <= 0, "a wanderer of one look");
        Is(rows[1].Rank == 1 && rows[1].Member == 2 && rows[1].Pose == "Down", "a look for one of the party, lying");
        Is(rows[3].Tiles && rows[3].Follows == 9002 && (rows[3].X, rows[3].Y) == (8, 9), "tiles that follow an object");
        var g = p.Grounds[0];
        Is(string.Concat(from y in Enumerable.Range(2, 4) from x in Enumerable.Range(1, 5) select g.Has(x, y) ? '#' : '.') ==
           "....." + ".###." + ".#.#." + ".....", "a ground's cells");
    }

    public static void WhoIsAway()
    {
        using var doc = JsonDocument.Parse(Package);
        var p = SnesEventPackage.Parse(doc.RootElement);
        var s = new SnesEventState(64, 1);
        Is(p.BodyOf(0, s) == -1, "nobody is away");
        s.SetBit(16, true); s.SetBit(18, true);
        Is(p.BodyOf(0, s) == 0 && p.BodyOf(1, s) == 2 && p.BodyOf(2, s) == -1, "the first and the third are");
    }
}
