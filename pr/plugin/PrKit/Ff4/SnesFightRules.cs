using System;

namespace PrKit.Ff4
{
    // One side of a hit, as the SNES battle holds it ($26xx the attacker, $27xx the target).
    public struct SnesFighter
    {
        public int Attack, HitRate, Multiplier, CritRate, CritBonus;     // $1D, $1C, $1B, $2D, $2E
        public int Defense, EvadeRate, DefenseMultiplier;                // $2A, $29, $28
        public bool Blind, BackRow, FirstSlot, Berserk, Cursed, Small;   // Small: a toad or mini
        public bool IgnoresRows, Jumping, Focused, Defending;
    }

    // What the SNES's fight routine (03/C489) makes of one blow.
    public readonly record struct SnesBlow(int Landed, int Evaded, bool Critical, int Damage)
    {
        public int Hits => Math.Max(0, Landed - Evaded);
        public bool Missed => Hits == 0;
    }

    // The arithmetic of FF IV's SNES battle, with the dice handed in (roll(a, b): a to b, both included), so that it can
    // be checked without the game. Addresses are the US Rev 1 routines'.
    public static class SnesFightRules
    {
        // the damage factors are kept in halves, as the SNES keeps them: 2 = as it is, 1 = half, 4 = twice, 8 = four times
        public const int Plain = 2, Half = 1, Twice = 4, FourTimes = 8, None = 0;

        // CalcHits: how many of `count` tries come in under `rate` (each 0-98)
        public static int Hits(int rate, int count, Func<int, int, int> roll)
        {
            int hits = 0;
            for (int i = 0; i < count; i++) if (roll(0, 98) < rate) hits++;
            return hits;
        }

        // the first place in the party (or among the monsters) hits and evades a quarter better; the result is one byte
        static int FirstPlace(int rate) => (rate * 5 / 4) & 0xFF;

        // the attacker's hit rate and the target's evasion as this blow rolls them
        public static (int Hit, int Evade) Rates(in SnesFighter a, in SnesFighter t)
        {
            bool rows = !a.IgnoresRows && !a.Jumping;
            int hit = a.HitRate;
            if (a.Blind) hit /= 2;
            if (a.BackRow && rows) hit /= 2;
            if (a.FirstSlot) hit = FirstPlace(hit);
            if (t.BackRow && rows) hit /= 2;
            int evade = t.EvadeRate;
            if (t.Blind) evade /= 2;
            if (t.FirstSlot) evade = FirstPlace(evade);
            return (hit, evade);
        }

        // A monster's row: `first` is where the picture of the rightmost monster still there begins; who doesn't reach it stands behind
        public static bool InBackRow(int left, int width, int first) => left + width - 1 < first;

        // One blow. element and type: factors in halves; limit: the most it can do; sure: neither rolled nor evaded
        public static SnesBlow Fight(in SnesFighter a, in SnesFighter t, int element, int type, int limit, Func<int, int, int> roll)
        {
            var (hit, evade) = Rates(a, t);
            int landed = Hits(hit, a.Multiplier, roll);
            int evaded = Hits(evade, t.Small ? 0 : t.DefenseMultiplier, roll);
            int net = landed - evaded;
            if (net <= 0) return new SnesBlow(landed, evaded, false, 0);

            int attack = a.Attack;
            if (a.Berserk) attack += attack / 2;
            else if (a.Jumping || a.Focused) attack *= 2;
            if (a.Cursed) attack /= 2;
            int defense = t.Defense;
            if (t.BackRow) defense *= 2;
            if (t.Cursed) defense /= 2;
            bool critical = roll(0, 98) < a.CritRate;
            if (t.Defending) defense *= 2;
            if (t.Focused) defense /= 2;
            if (a.Small) attack = 1;
            if (t.Small) { attack *= 2; defense = 0; }
            return new SnesBlow(landed, evaded, critical,
                                Damage(attack, critical && !a.Small ? a.CritBonus : 0, defense, element, type, net, 1, limit, roll));
        }

        // CalcDmg: attack and up to half of it more, the two factors, a critical's bonus, less the defence, times the hits,
        // shared by the targets; at least 1, however immune (03/CA4C)
        public static int Damage(int attack, int bonus, int defense, int element, int type, int hits, int targets, int limit, Func<int, int, int> roll)
        {
            long hit = attack + roll(0, Math.Min(attack / 2, 255));
            hit = Factor(hit, element);
            hit = Factor(hit, type);
            hit = Math.Max(0, hit + bonus - defense);
            hit = Math.Min(hit * hits, MostTogether);
            if (targets > 1) hit /= targets;
            return (int)Math.Max(1, Math.Min(hit, limit));
        }

        // What a spell of `landed` hits does with only `left` of them, from what it did (the damage of one hit isn't told):
        // the total before it was shared is a multiple of the hits. less: what each hit loses besides
        public static int Fewer(int damage, int landed, int left, int shares, int less = 0)
        {
            if (landed <= 0 || left >= landed && less <= 0 && (long)damage * shares <= MostTogether) return damage;
            long low = (long)damage * shares, one = (low + landed - 1) / landed * landed;
            if (one > low + shares - 1) one = low;          // the game's own limit cut it: in proportion
            long kept = less > 0 ? Math.Max(0, one / landed - less) * left : one * left / landed;
            return (int)Math.Max(1, Math.Min(kept, MostTogether) / shares);
        }

        // all hits of one attack together, before they are shared: 16 bits
        public const int MostTogether = 0xFFFF;

        static long Factor(long value, int halves) => halves == Plain ? value : value * halves / 2;

        // The attack on every monster at once (03/E6B9): the attack times its hits, halved, and up to one attack more;
        // nobody evades it. A mod may count a multiplier under `strongFrom` half and any other twice (0: as it is);
        // `strong` = always twice.
        public static int SweepMultiplier(int multiplier, int strongFrom, bool strong)
        {
            int m = strong || (strongFrom > 0 && multiplier >= strongFrom) ? multiplier * 2
                  : strongFrom > 0 ? multiplier / 2 : multiplier;
            return Math.Max(1, m & 0xFF);
        }

        // defense: taken off, or 0 where the sweep ignores it; quarter: the undead against a dark one
        public static int Sweep(int attack, int multiplier, int defense, bool quarter, int limit, Func<int, int, int> roll)
        {
            int hit = attack * multiplier / 2 + roll(0, attack);
            if (quarter) hit /= 4;
            hit -= defense;
            return Math.Max(0, Math.Min(hit, limit));
        }

        // A weapon's status: rolled with what the hit rate has over the evasion, once a hit
        public static bool Inflicts(int hitRate, int evadeRate, int hits, Func<int, int, int> roll) =>
            hitRate > evadeRate && Hits(hitRate - evadeRate, hits, roll) > 0;

        // Steal: a roll of 0-98 under what is left of `base` + the thief's level - the target's
        public static int StealChance(int from, int level, int targetLevel) => Math.Clamp(from + level - targetLevel, 1, 99);
    }
}
