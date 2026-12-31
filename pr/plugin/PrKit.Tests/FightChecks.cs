using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.CompilerServices;
using PrKit.Ff4;

// PrKit/Ff4/SnesFightRules.cs against the figures of the ROM's own routine. ff4-fight-vectors.txt holds blows the
// vanilla US Rev 1 routine struck, with the dice it rolled (tools/ff4_fight_vectors.py, which tells the columns); set
// PRKIT_FF4_VECTORS to the file made from another ROM to check that one instead.
static class FightChecks
{
    static string Vectors([CallerFilePath] string here = "") =>
        Environment.GetEnvironmentVariable("PRKIT_FF4_VECTORS") is { Length: > 0 } own ? own
            : Path.Combine(Path.GetDirectoryName(here), "ff4-fight-vectors.txt");

    static int[] Numbers(string part) => part.Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(int.Parse).ToArray();

    static SnesFighter Flags(SnesFighter f, int bits)
    {
        bool On(int n) => (bits & 1 << n) != 0;
        f.Blind = On(0); f.BackRow = On(1); f.FirstSlot = On(2); f.Berserk = On(3); f.Cursed = On(4); f.Small = On(5);
        f.IgnoresRows = On(6); f.Jumping = On(7); f.Focused = On(8); f.Defending = On(9);
        return f;
    }

    static void Eq<T>(T want, T got, string what)
    {
        if (!EqualityComparer<T>.Default.Equals(want, got)) throw new Exception($"{what}: {got}, expected {want}");
    }

    public static void ScriptedTurns()
    {
        var window = new SnesAutoWindow();
        Eq(true, window.Take(1, 1), "first fighter ready");
        Eq(false, window.Take(1, 1), "same frame twice");
        Eq(true, window.Take(2, 2), "next fighter ready immediately");
        for (int frame = 3; frame <= 12; frame++)
            Eq(false, window.Take(2, frame), "one choice while the window stays open");
        Eq(true, window.Take(1, 12), "other fighter in the same frame");
        Eq(false, window.Take(1, 17), "brief gap with the same fighter");
        Eq(true, window.Take(1, 23), "same fighter after the window closed");
        window = default;
        Eq(true, window.Take(1, 24), "new battle");
    }

    // what the ROM's own routine (03/99xx) gave a character of that level and strength with that gear
    public static void Arms()
    {
        Eq(137, SnesArmsRules.Fists(45, 57, 33), "bare fists");
        Eq(255, SnesArmsRules.Two(100, 105, 68, 88), "two swords, over the most");
        Eq(111, SnesArmsRules.Two(25, 30, 53, 62), "two blades: each quarter is cut down first");
        Eq(41, SnesArmsRules.Bow(60, 10, 47, SnesArmsRules.Handy(1, false)), "a right-handed archer with the bow in the right hand");
        Eq(51, SnesArmsRules.Bow(60, 10, 47, SnesArmsRules.Handy(1, true)), "in the left hand");
        Eq(41, SnesArmsRules.Bow(60, 10, 47, SnesArmsRules.Handy(3, true)), "who uses either hand");
        Eq(26, SnesArmsRules.One(1, 59, 44), "one weapon");
    }

    public static void Moved()
    {
        foreach (int by in new[] { 16, -7 })
        {
            Eq(20, PrKit.FighterStats.Restored(20 + by, 20, 20 + by), "as it was left");
            Eq(23, PrKit.FighterStats.Restored(23 + by, 20, 20 + by), "3 gained on top of the moved number");
            Eq(23, PrKit.FighterStats.Restored(23, 20, 20 + by), "3 gained on the character's own");
            Eq(20, PrKit.FighterStats.Restored(20, 20, 20 + by), "back already");
        }
    }

    public static void Blows()
    {
        int n = 0;
        foreach (var line in File.ReadLines(Vectors()))
        {
            n++;
            var p = line.Split('|').Select(Numbers).ToArray();
            var a = Flags(new SnesFighter { Attack = p[0][0], HitRate = p[0][1], Multiplier = p[0][2], CritRate = p[0][3], CritBonus = p[0][4] }, p[0][5]);
            var t = Flags(new SnesFighter { Defense = p[1][0], EvadeRate = p[1][1], DefenseMultiplier = p[1][2] }, p[1][3]);
            var dice = new Queue<int>(p[3]);
            var blow = SnesFightRules.Fight(a, t, p[2][0], p[2][1], p[2][2], (_, _) => dice.Dequeue());
            Eq($"{p[4][0]} {p[4][1]} {p[4][2]} {p[4][3]}", $"{blow.Landed} {blow.Evaded} {(blow.Critical ? 1 : 0)} {blow.Damage}", $"blow {n} ({line.Split('|')[0]})");
            Eq(0, dice.Count, $"blow {n}: dice left");
        }
        if (n < 100) throw new Exception($"only {n} blows in the file");
    }

    public static void Sweeps()
    {
        Eq(1, SnesFightRules.SweepMultiplier(1, 8, false), "one hit, halved, is still one");
        // a spell of 8 hits of 37, 3 of them evaded
        Eq(185, SnesFightRules.Fewer(296, 8, 5, 1), "five hits of eight");
        Eq(61, SnesFightRules.Fewer(98, 8, 5, 3), "the same shared by three");
        Eq(98, SnesFightRules.Fewer(98, 8, 8, 3), "nothing evaded");
        Eq(536, SnesFightRules.Fewer(936, 8, 8, 1, 50), "a monster's spell on a monster: its defence in each hit (the CPU's, the running ROM)");
        Eq(1, SnesFightRules.Fewer(936, 8, 8, 1, 200), "never less than 1");
        Eq(8191, SnesFightRules.Fewer(14343, 25, 25, 8), "sixteen bits before it is shared");
        Eq(3, SnesFightRules.SweepMultiplier(7, 8, false), "under eight: half");
        Eq(16, SnesFightRules.SweepMultiplier(8, 8, false), "from eight: twice");
        Eq(14, SnesFightRules.SweepMultiplier(7, 8, true), "the strong: always twice");
        Eq(7, SnesFightRules.SweepMultiplier(7, 0, false), "no rule: as it is");
        Func<int, int, int> low = (a, _) => a, high = (_, b) => b;
        Eq(800, SnesFightRules.Sweep(100, 16, 0, false, 9999, low), "attack x 16 / 2");
        Eq(900, SnesFightRules.Sweep(100, 16, 0, false, 9999, high), "and up to one attack more");
        Eq(225, SnesFightRules.Sweep(100, 16, 0, true, 9999, high), "a quarter");
        Eq(0, SnesFightRules.Sweep(10, 1, 50, false, 9999, high), "no less than nothing");
        Eq(14999, SnesFightRules.Sweep(255, 198, 0, false, 14999, low), "the limit");
        Eq(99, SnesFightRules.StealChance(99, 60, 20), "steal: never sure");
        Eq(1, SnesFightRules.StealChance(10, 5, 90), "nor hopeless");
        // the first battle: pictures at 1 (4 wide), 7 (6) and 13 (8)
        Eq("True True False", string.Join(" ", new[] { (1, 4), (7, 6), (13, 8) }.Select(m => SnesFightRules.InBackRow(m.Item1, m.Item2, 13))), "rows with all three there");
        Eq("True False", string.Join(" ", new[] { (1, 4), (7, 6) }.Select(m => SnesFightRules.InBackRow(m.Item1, m.Item2, 7))), "rows when the rightmost fell");
        Eq(false, SnesFightRules.InBackRow(3, 8, 10), "a picture that reaches the front one's edge");
    }
}
