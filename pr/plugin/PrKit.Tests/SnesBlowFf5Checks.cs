using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using PrKit.Ff5;

// FF V's battle arithmetic (PrKit/Ff5/SnesBlowFf5.cs) with no game: tools/romjudge/blow_ff5.py's strikes, each with what the
// ROM's own code made of it, and a few blows worked out by hand.
static class SnesBlowFf5Checks
{
    // the judge's rolls: every number as far along as the die, every roll of a hundred the same
    sealed class Fixed : SnesBlowFf5.IDice
    {
        public int Die, Say;
        public int Range(int low, int high) => low + ((high - low) * Die + 127) / 255;
        public int Percent() => Say;
    }

    static int I(JsonElement c, string name) => c.GetProperty(name).GetInt32();

    static string Wrong(JsonElement c)
    {
        byte[] by = Convert.FromHexString(c.GetProperty("a").GetString()), on = I(c, "by") == I(c, "on") ? by : Convert.FromHexString(c.GetProperty("t").GetString());
        byte[] info = Convert.FromHexString(c.GetProperty("info").GetString());
        var p = c.GetProperty("p");
        var b = new SnesBlowFf5
        {
            By = by, On = on, First = I(c, "by") == 0 ? by : I(c, "on") == 0 ? on : Convert.FromHexString(c.GetProperty("first").GetString()), ByPlace = I(c, "by"), OnPlace = I(c, "on"), Type = I(c, "type"), P1 = p[0].GetInt32(), P2 = p[1].GetInt32(), P3 = p[2].GetInt32(),
            Targetting = info[0], Category = info[1], Power = info[7], Targets = I(c, "targets"), Escapes = I(c, "escapes"), Gil = I(c, "gil"), CurrentHp = I(c, "hp"),
            ThrownPower = I(c, "thrown"), Void = I(c, "void") != 0, OnIsHere = I(c, "here") != 0, OnComesBack = I(c, "back") != 0, Walled = I(c, "wall") != 0,
        };
        if (!SnesBlowFf5.Knows(b.Type)) return null;
        b.Strike(new Fixed { Die = I(c, "die"), Say = I(c, "say") });
        var wrong = new List<string>();
        void Same(string what, int rom, int ours) { if (rom != ours) wrong.Add($"{what} {ours}, the ROM {rom}"); }
        int[] ours = { b.Base, b.OwnLoss, b.Damage, b.OwnHeal, b.Heal, b.OwnMpHeal, b.MpHeal, b.OwnMpLoss, b.MpDamage };
        string[] names = { "base", "own loss", "damage", "own heal", "heal", "own mp heal", "mp heal", "own mp loss", "mp damage" };
        int k = 0;
        foreach (var w in c.GetProperty("words").EnumerateArray()) { int v = w.GetInt32(); Same(names[k], v == 0xFFFF ? -1 : v, ours[k]); k++; }
        Same("missed", I(c, "missed"), b.Missed);
        Same("stopped by", I(c, "stopped"), b.StoppedBy);
        Same("critical", I(c, "crit"), b.Crit ? 1 : 0);
        Same("died", I(c, "died"), b.OnDied ? 1 : 0);
        if (b.HitChance >= 0 && b.Type is not (0x0B or 0x35)) { Same("hit%", c.GetProperty("chance")[0].GetInt32(), b.HitChance); Same("evade%", c.GetProperty("chance")[1].GetInt32(), b.EvadeChance); }
        byte[] by2 = Convert.FromHexString(c.GetProperty("a2").GetString()), on2 = Convert.FromHexString(c.GetProperty("t2").GetString());
        if (b.PartyHeal > 0)
            foreach (var f in new[] { b.ByPlace < 4 ? by : null, b.OnPlace < 4 && on != by ? on : null })
                if (f != null) BitConverter.TryWriteBytes(f.AsSpan(6), (ushort)Math.Min(BitConverter.ToUInt16(f, 6) + b.PartyHeal, BitConverter.ToUInt16(f, 8)));
        for (int i = 0; i < 128; i++)
        {
            Same($"its {i:X2}", by2[i], by[i]);
            if (by != on) Same($"target's {i:X2}", on2[i], on[i]);
        }
        return wrong.Count == 0 ? null : string.Join("; ", wrong.Take(8));
    }

    public static int Judge(string path)
    {
        using var doc = JsonDocument.Parse(File.ReadAllBytes(path));
        int n = 0;
        var bad = new SortedDictionary<int, List<string>>();
        foreach (var c in doc.RootElement.EnumerateArray())
        {
            n++;
            string wrong;
            try { wrong = Wrong(c); } catch (Exception e) { wrong = e.ToString(); }
            if (wrong == null) continue;
            int type = I(c, "type") & 0x7F;
            if (!bad.TryGetValue(type, out var l)) bad[type] = l = new List<string>();
            l.Add($"#{n - 1} {I(c, "by")}->{I(c, "on")} die {I(c, "die")} say {I(c, "say")}: {wrong}");
        }
        foreach (var (type, l) in bad) { Console.WriteLine($"type {type:X2}: {l.Count} wrong"); foreach (var s in l.Take(3)) Console.WriteLine("   " + s); }
        int all = bad.Values.Sum(l => l.Count);
        Console.WriteLine($"{n - all} of {n} strikes as the ROM's own code makes them");
        return all == 0 ? 0 : 1;
    }
}
