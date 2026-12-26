using System;
using System.Collections.Generic;
using System.Text.Json;

namespace PrKit.Ff6
{
    // What an ability does that none of the PR's functions can: one entry of the list a mod's port writes into its
    // plugin data (tools/snes_spell_effects.py, plugin_rules, which reads the mod's own effect routines). Any of:
    //   "single": true                       the PR's code repeats this ability by its id; the mod's strikes once
    //   "hits": {"base": n, "random": true}  n attacks, each on one random unit of the side
    //   "hits": {"base": n, "extra": [..]}   n attacks on the same targets, one more per threshold a 0-255 roll is under
    //   "status": "one"                      one of its statuses, at random, for each target
    //   "status": {"draws": n}               n times one of its statuses on one of its targets, each at random
    //   "status": {"chance": n}              its statuses one time in n
    //   "amount": {"steps": n}               the party's steps / n
    //   "amount": {"level": n}               the level of one of its targets, picked at random, x n for each target
    //   "amount": {"mp": n, "of": "current"} n sixteenths of the target's current ("max": highest) MP
    //   "amount": {"fixed": n}               n, for what no function deals a set amount of (MP)
    //   "times": {"own_hp": "level"}         x level x (HP / 256 + 1) / (max HP / 256 + 1) / 64 + 1 of the caster;
    //                                        "stamina" instead of its level counts twice, up to 254
    //   "times": {"humans": n, "part": n}    x n on a human; 1/n
    //   "only": condition                    hits only targets that have it
    //   "keep": n                            each target stays one time in n
    //   "steal": n                           its theft is tried one time in n
    // Nothing here needs the game: SpellEffects applies the rules.
    public sealed class SpellEffectRule
    {
        public int AbilityId;
        public bool Single;
        public int BaseHits = 1;
        public bool RandomTargets;
        public int[] ExtraHits = Array.Empty<int>();
        public bool OneStatus;
        public int StatusDraws, StatusChance;
        public int StepsDivisor, LevelFactor, MpShare, Fixed;
        public bool MpOfMax;
        public string OwnHp;
        public int Humans = 1, Part = 1;
        public int OnlyCondition;
        public int Keep = 1;
        public int StealChance;

        public bool PicksTargets => RandomTargets || OnlyCondition > 0 || Keep > 1;
        public bool ChangesStatus => OneStatus || StatusDraws > 0 || StatusChance > 1;
        public bool OwnAmount => StepsDivisor > 0 || LevelFactor > 0 || MpShare > 0 || Fixed > 0;
        public bool Scales => OwnHp != null || Humans > 1 || Part > 1;

        // next(n): a random number under n
        public int Strikes(Func<int, int> next)
        {
            if (ExtraHits.Length == 0) return BaseHits;
            int roll = next(256), hits = BaseHits;
            foreach (int threshold in ExtraHits) if (roll < threshold) hits++;
            return hits;
        }

        // How many of the attacks each of `units` takes when every attack picks its own.
        public int[] Spread(int units, Func<int, int> next)
        {
            var taken = new int[units];
            if (units > 0) for (int i = 0; i < BaseHits; i++) taken[next(units)]++;
            return taken;
        }

        // Which of `targets` stay: `has[i]` whether the target has the condition the ability asks for.
        public List<int> Stay(IReadOnlyList<bool> has, Func<int, int> next)
        {
            var stay = new List<int>();
            for (int i = 0; i < has.Count; i++)
                if ((OnlyCondition == 0 || has[i]) && (Keep <= 1 || next(Keep) == 0)) stay.Add(i);
            return stay;
        }

        // Per target, the rolls that pick its statuses (Pick): null keeps every status.
        public int[][] StatusRolls(int targets, Func<int, int> next)
        {
            if (!ChangesStatus) return null;
            var rolls = new List<int>[targets];
            for (int i = 0; i < targets; i++) rolls[i] = new List<int>();
            if (targets > 0)
                for (int i = 0; i < StatusDraws; i++) rolls[next(targets)].Add(next(RollSides));
            for (int i = 0; i < targets; i++)
            {
                if (OneStatus) rolls[i].Add(next(RollSides));
                else if (StatusChance > 1) rolls[i].Add(next(StatusChance));
            }
            return Array.ConvertAll(rolls, r => r.ToArray());
        }

        const int RollSides = 55440;   // divides by every number of statuses up to 12

        // The conditions of `ids` a target's rolls leave.
        public int[] Pick(int[] ids, int[] rolls)
        {
            if (StatusChance > 1) return rolls.Length > 0 && rolls[0] == 0 ? ids : Array.Empty<int>();
            var picked = new List<int>();
            if (ids.Length > 0)
                foreach (int roll in rolls)
                    if (!picked.Contains(ids[roll % ids.Length])) picked.Add(ids[roll % ids.Length]);
            return picked.ToArray();
        }

        // The amount in place of the game's, or null when the ability's own power decides. `level`: of the target picked.
        public int? Amount(int steps, int level, int mp, int maxMp, int max)
        {
            long? value = StepsDivisor > 0 ? Math.Max(0, steps) / StepsDivisor
                        : LevelFactor > 0 ? (long)level * LevelFactor
                        : MpShare > 0 ? (long)Math.Max(0, MpOfMax ? maxMp : mp) * MpShare / 16
                        : Fixed > 0 ? Fixed
                        : (long?)null;
            return value.HasValue ? (int)Math.Min(value.Value, max) : (int?)null;
        }

        // What `value` becomes with the ability's factors, in the SNES's integer steps.
        public int Scale(int value, bool human, int level, int stamina, int hp, int maxHp)
        {
            long v = value;
            if (value <= 0) return value;
            if (OwnHp != null)
            {
                int stat = OwnHp == "stamina" ? 2 * Math.Min(Math.Max(stamina, 0), 127) : level;
                long part = (long)stat * (Math.Max(hp, 0) / 256 + 1) / (Math.Max(maxHp, 0) / 256 + 1);
                v = v * part / 64 + 1;
            }
            if (human) v *= Humans;
            return (int)Math.Min(v / Part, int.MaxValue);
        }

        // The rules of a mod's list (a JSON array); an entry that isn't understood throws, naming its ability.
        public static List<SpellEffectRule> Parse(JsonElement list)
        {
            var rules = new List<SpellEffectRule>();
            if (list.ValueKind != JsonValueKind.Array) throw new FormatException("spell effects: not a list");
            foreach (var e in list.EnumerateArray())
            {
                int id = e.GetProperty("ability_id").GetInt32();
                try { rules.Add(One(e, id)); }
                catch (Exception x) when (x is not FormatException) { throw new FormatException($"spell effects: ability {id}: {x.Message}", x); }
            }
            return rules;
        }

        public static List<SpellEffectRule> Parse(string json)
        {
            using var doc = JsonDocument.Parse(json);
            return Parse(doc.RootElement);
        }

        static SpellEffectRule One(JsonElement e, int id)
        {
            var r = new SpellEffectRule { AbilityId = id };
            foreach (var p in e.EnumerateObject())
            {
                var v = p.Value;
                switch (p.Name)
                {
                    case "ability_id": break;
                    case "single": r.Single = v.GetBoolean(); break;
                    case "keep": r.Keep = Positive(v, id, p.Name); break;
                    case "only": r.OnlyCondition = Positive(v, id, p.Name); break;
                    case "steal": r.StealChance = Positive(v, id, p.Name); break;
                    case "status" when v.ValueKind == JsonValueKind.String && v.GetString() == "one": r.OneStatus = true; break;
                    default:
                        if (v.ValueKind != JsonValueKind.Object) throw Unknown(id, p.Name);
                        foreach (var q in v.EnumerateObject()) Detail(r, id, p.Name + "." + q.Name, q.Value);
                        break;
                }
            }
            return r;
        }

        static void Detail(SpellEffectRule r, int id, string name, JsonElement v)
        {
            switch (name)
            {
                case "hits.base": r.BaseHits = Positive(v, id, name); break;
                case "hits.random": r.RandomTargets = v.GetBoolean(); break;
                case "hits.extra":
                    var extra = new List<int>();
                    foreach (var t in v.EnumerateArray()) extra.Add(Positive(t, id, name));
                    r.ExtraHits = extra.ToArray();
                    break;
                case "status.draws": r.StatusDraws = Positive(v, id, name); break;
                case "status.chance": r.StatusChance = Positive(v, id, name); break;
                case "amount.steps": r.StepsDivisor = Positive(v, id, name); break;
                case "amount.level": r.LevelFactor = Positive(v, id, name); break;
                case "amount.mp": r.MpShare = Positive(v, id, name); break;
                case "amount.fixed": r.Fixed = Positive(v, id, name); break;
                case "amount.of": r.MpOfMax = v.GetString() == "max"; break;
                case "times.humans": r.Humans = Positive(v, id, name); break;
                case "times.part": r.Part = Positive(v, id, name); break;
                case "times.own_hp":
                    r.OwnHp = v.GetString();
                    if (r.OwnHp != "level" && r.OwnHp != "stamina") throw Unknown(id, name);
                    break;
                default: throw Unknown(id, name);
            }
        }

        static int Positive(JsonElement v, int id, string name) =>
            v.TryGetInt32(out int n) && n > 0 ? n : throw new FormatException($"spell effects: ability {id}: {name} {v} isn't a number over 0");

        static FormatException Unknown(int id, string name) => new FormatException($"spell effects: ability {id}: {name} isn't known");
    }
}
