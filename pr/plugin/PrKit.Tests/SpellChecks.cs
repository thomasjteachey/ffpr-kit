using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.CompilerServices;
using PrKit.Ff4;

// PrKit/Ff4/SnesSpellRules.cs against what the ROM's own code makes of the same acts: ff4-spell-vectors.txt holds spells,
// attacks and items of the vanilla US Rev 1 ROM with the dice they took (tools/ff4_spell_vectors.py, which tells the columns);
// set PRKIT_FF4_SPELL_VECTORS to the file made from another ROM to check that one instead.
static class SpellChecks
{
    static string Vectors([CallerFilePath] string here = "") =>
        Environment.GetEnvironmentVariable("PRKIT_FF4_SPELL_VECTORS") is { Length: > 0 } own ? own
            : Path.Combine(Path.GetDirectoryName(here), "ff4-spell-vectors.txt");

    static int[] Numbers(IEnumerable<string> of) => of.Select(int.Parse).ToArray();

    public static void Acts()
    {
        int n = 0;
        foreach (var line in File.ReadLines(Vectors()))
        {
            n++;
            var p = line.Split('|').Select(x => x.Split(' ', StringSplitOptions.RemoveEmptyEntries)).ToArray();
            int[] r = Numbers(p[0].Skip(1)), b = Numbers(p[1]), t = Numbers(p[2]);
            var rule = new SnesSpell { Does = SnesSpellRules.Kind(p[0][0]), Power = r[0], Hit = r[1], Tries = r[3], Hits = r[4] };
            bool On(int bit) => (r[2] & 1 << bit) != 0;
            (rule.Will, rule.Least, rule.Boss, rule.Whole, rule.Called, rule.Fills, rule.Full) = (On(0), On(1), On(2), On(3), On(4), On(5), On(6));
            var by = new SnesCaster { Hero = b[0] == 1, Blind = b[1] == 1, First = b[2] == 1, Wisdom = b[3], Will = b[4], Hp = b[5], Mp = b[6], Attack = b[7] };
            var on = new SnesTarget
            {
                Hero = t[0] == 1, Blind = t[1] == 1, Small = t[2] == 1, Undead = t[3] == 1, Boss = t[4] == 1, Absorbs = t[5] == 1,
                EvadeTimes = t[6], EvadeRate = t[7], Defense = t[8], Halves = t[9], Hp = t[10], MaxHp = t[11], Mp = t[12], Vitality = t[13],
            };
            var dice = new Queue<int>(Numbers(p[4]));
            // a chance is one of 0-98 and comes as it is; any other number is as far along as the die is of 255
            int left = SnesSpellRules.Left(rule, by, on, (_, _) => dice.Dequeue());
            int? did = SnesSpellRules.Amount(rule, by, on, int.Parse(p[3][0]), left, int.Parse(p[3][1]), (from, to) => from + ((to - from) * dice.Dequeue() + 127) / 255);
            string got = did?.ToString() ?? "-";
            if (got != p[5][0]) throw new Exception($"act {n} ({string.Join(' ', p[0])}): {got}, the ROM {p[5][0]}");
        }
        if (n < 100) throw new Exception($"only {n} acts in the file");
    }
}
