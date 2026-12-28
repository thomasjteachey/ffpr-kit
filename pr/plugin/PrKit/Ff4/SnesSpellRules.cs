using System;

namespace PrKit.Ff4
{
    // What a spell, a creature, a monster's attack, a weapon's cast or an item does, by its record on the SNES.
    public enum SnesSpellKind
    {
        None,                    // no number: only its hits are counted here
        Damage, Heal, Drain, DrainMp, Mp,
        OwnHp,                   // damage by the caster's HP, its power says what part of them
        MaxHp,                   // by the target's
        Life, AllHp, Rest, Tenth, Third,      // gets up; all HP the caster has; what the target lacks; a tenth of its HP; a third of what it has
        Strike,                  // twice the caster's attack
    }

    public sealed class SnesSpell
    {
        public SnesSpellKind Does;
        public int Power, Hit;
        public int Tries;        // 1: one hit, and one try to evade it; 0: by the caster's number
        public int Hits;         // so many hits that always land (an item's 8, a weapon's own number); 0: by the caster's number
        public bool Will;        // goes by the caster's will, not its wisdom
        public bool Least;       // hits once even if all is evaded, or a boss it would miss
        public bool Boss;        // misses every boss
        public bool Whole;       // not shared out among the targets
        public bool Called;      // a creature: a character's call counts its power twice
        public bool Fills, Full; // one target alone gets all HP back; it gets up with all HP
        public bool Harmed;      // its ailment comes with the harm: not to who absorbs it
        public System.Collections.Generic.HashSet<int> Spares;            // the species its ailment never takes (what kills outright)
    }

    public struct SnesCaster
    {
        public bool Hero, Blind, First;                                  // First: the first place on its side
        public int Wisdom, Will, Hp, Mp, Attack;
    }

    public struct SnesTarget
    {
        public bool Hero, Blind, Small, Undead, Boss, Absorbs;           // Small: a toad, or one who focuses, evades no magic
        public int EvadeTimes, EvadeRate, Defense, Halves;               // Halves: what it does with the element (SnesFightRules.Plain..)
        public int Hp, MaxHp, Mp, Vitality;
    }

    // The arithmetic of FF IV's SNES magic (03/CFxx-DFxx in the US Rev 1 ROM), with the dice handed in as in SnesFightRules.
    // tools/ff4_spells.py has the same rules for the ROM judge; both are held against what the ROM does (PrKit.Tests'
    // ff4-spell-vectors.txt).
    public static class SnesSpellRules
    {
        const int Sure = 99, Unhurt = 255, StrongestRoll = 255, Most = 0xFFFF;
        const int Magic = 4, Calls = 8, HalvedShare = 10;

        // the names a port's data has for them (tools/ff4_spells.py)
        public static SnesSpellKind Kind(string name) => name switch
        {
            "damage" => SnesSpellKind.Damage, "heal" => SnesSpellKind.Heal, "drain" => SnesSpellKind.Drain, "drain_mp" => SnesSpellKind.DrainMp,
            "mp" => SnesSpellKind.Mp, "own_hp" => SnesSpellKind.OwnHp, "max_hp" => SnesSpellKind.MaxHp, "life" => SnesSpellKind.Life,
            "all_hp" => SnesSpellKind.AllHp, "rest" => SnesSpellKind.Rest, "tenth" => SnesSpellKind.Tenth, "third" => SnesSpellKind.Third,
            "strike" => SnesSpellKind.Strike, _ => SnesSpellKind.None,
        };

        static int FirstPlace(int rate) => (rate * 5 / 4) & 0xFF;

        // the hits it tries to land, and those the target tries to evade: each try's chance of 99
        public static (int Rate, int Count) Tries(SnesSpell r, in SnesCaster by)
        {
            if (r.Hits > 0) return (Sure, r.Hits);
            int stat = r.Will ? by.Will : by.Wisdom, rate = Math.Min(255, r.Hit + stat / 2);
            if (by.Blind) rate /= 2;
            if (by.First) rate = FirstPlace(rate);
            return (rate, r.Tries > 0 ? r.Tries : stat / 4 + 1);
        }

        public static (int Rate, int Count) Evades(SnesSpell r, in SnesCaster by, in SnesTarget on)
        {
            if (by.Hero && on.Hero) return (0, 0);
            if (!on.Hero && on.Defense >= Unhurt) return (Sure, Sure);
            int rate = on.EvadeRate;
            if (on.Blind) rate /= 2;
            if (by.First) rate = FirstPlace(rate);          // the caster's place, not the target's
            return (rate, on.Small ? 0 : r.Tries > 0 ? Math.Min(on.EvadeTimes, r.Tries) : on.EvadeTimes);
        }

        // how many hits count
        public static int Left(SnesSpell r, in SnesTarget on, int landed, int evaded)
        {
            int left = r.Boss && on.Boss ? 0 : landed - evaded;
            return left > 0 ? left : r.Least ? 1 : 0;
        }

        public static int Left(SnesSpell r, in SnesCaster by, in SnesTarget on, Func<int, int, int> roll)
        {
            var (hit, count) = Tries(r, by);
            var (evade, times) = Evades(r, by, on);
            int landed = r.Hits > 0 ? r.Hits : SnesFightRules.Hits(hit, count, roll);
            return Left(r, on, landed, SnesFightRules.Hits(evade, times, roll));
        }

        // What so many hits take from one of the targets; below zero: what they give it (HP, or MP). null: no number.
        public static int? Amount(SnesSpell r, in SnesCaster by, in SnesTarget on, int targets, int hits, int limit, Func<int, int, int> roll)
        {
            if (hits <= 0) return null;
            int shares = r.Whole ? 1 : Math.Max(1, targets);
            switch (r.Does)
            {
                case SnesSpellKind.None: return null;
                case SnesSpellKind.Life: return on.Undead ? null : -(r.Full ? on.MaxHp : on.Vitality * 5);
                case SnesSpellKind.Rest: return on.Hp - on.MaxHp;
                case SnesSpellKind.Tenth: return -(on.MaxHp / 10);
                case SnesSpellKind.Third: return -(on.Hp / 3);
                case SnesSpellKind.AllHp: return Math.Min(by.Hp, limit);
            }
            bool elements = r.Does is SnesSpellKind.Damage or SnesSpellKind.OwnHp or SnesSpellKind.MaxHp;
            int halves = elements ? on.Halves : SnesFightRules.Plain;
            bool absorbed = elements && on.Absorbs;
            if (r.Does == SnesSpellKind.MaxHp && !absorbed)
                return on.MaxHp / Math.Max(1, halves < SnesFightRules.Plain ? HalvedShare : halves > SnesFightRules.Plain ? r.Power / 2 : r.Power);
            bool turned = on.Undead && (r.Does is SnesSpellKind.Heal or SnesSpellKind.Drain or SnesSpellKind.DrainMp);
            if (r.Does == SnesSpellKind.Heal && r.Fills && shares == 1 && !turned) return on.Hp - on.MaxHp;

            int attack = r.Does == SnesSpellKind.Strike ? by.Attack * 2 : r.Power * (r.Called && by.Hero ? Calls : Magic);
            int defense = by.Hero && on.Hero ? 0 : on.Defense;
            if (r.Does == SnesSpellKind.OwnHp && !absorbed) (attack, defense, hits) = (by.Hp / Math.Max(1, r.Power), 0, 1);
            int n = attack + roll(0, Math.Min(attack / 2, StrongestRoll));
            n = Math.Max(0, n * halves / 2 - defense);
            n = Math.Clamp(Math.Min(n * hits, Most) / shares, 1, limit);
            if (r.Does == SnesSpellKind.DrainMp) n = Math.Min(n, turned ? by.Mp : on.Mp);
            return (absorbed || r.Does is SnesSpellKind.Heal or SnesSpellKind.Mp) != turned ? -n : n;
        }
    }
}
