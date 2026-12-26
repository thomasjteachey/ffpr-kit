#if PRKIT_PORTS
using System;
using System.Text.Json;
using HarmonyLib;

namespace PrKit
{
    // One reward's rule: so many times the battle's own total, and no more than the original game's counter holds.
    public readonly struct RewardScale
    {
        public readonly int Times, Max;

        public RewardScale(int times, int max) { Times = times; Max = max; }

        public int Of(int total) => (int)Math.Min(Math.Max(0L, total) * Times, Max);

        // {"times": 4, "max": 65535}: a missing part changes nothing; null when there is no rule
        public static RewardScale? Read(JsonElement rewards, string name)
        {
            if (rewards.ValueKind != JsonValueKind.Object || !rewards.TryGetProperty(name, out var r) || r.ValueKind != JsonValueKind.Object) return null;
            int Number(string key, int otherwise) =>
                r.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out int n) && n >= 0 ? n : otherwise;
            return new RewardScale(Number("times", 1), Number("max", int.MaxValue));
        }

        public override string ToString() => $"x{Times}" + (Max == int.MaxValue ? "" : $", at most {Max}");
    }

    // What an installed port changes in a won battle's rewards (its combat.json: "rewards": {"experience": {...},
    // "ability_points": {...}}; CombatRules): the total EXP before the game divides it among the fighters still standing,
    // and the ability points each of them gets. Read at each battle, so a port installed at the title counts at once.
    // The game's folder supplies the hooks (Install). Harness: `rewards`.
    public static class PortRewards
    {
        public const string Setting = "rewards";

        // the game's own way to install a reward policy (PrKit.Ff5.BattleRewards.Apply)
        public static Func<Harmony, BattleRewardMod, bool> Install;

        static readonly PortRule rule = new PortRule("rewards", Setting);
        static string last = "no battle won yet";

        public static string State => rule.State;

        public static void Start(Harmony harmony) => rule.Start(() =>
        {
            if (Install == null) return "this game has no reward hooks";
            if (BattleResultHooks.Applied) return "this plugin has a reward policy of its own";
            Harness.Register("rewards", _ => $"rewards: {Rules()}; {State}; last: {last}", "rewards: the port's EXP and ABP rule and the last battle's");
            return Install(harmony, new BattleRewardMod { Prepare = Prepare }) ? null : "the result builder isn't hooked";
        });

        static (RewardScale? Experience, RewardScale? AbilityPoints) Read()
        {
            var r = CombatRules.PortSetting(Setting) ?? default;
            return (RewardScale.Read(r, "experience"), RewardScale.Read(r, "ability_points"));
        }

        static string Rules()
        {
            var (experience, points) = Read();
            return $"EXP {experience?.ToString() ?? "the game's"}, ABP {points?.ToString() ?? "the game's"}";
        }

        static Action<Last.Data.BattleResultData> Prepare(BattleRewardContext reward)
        {
            var (experience, points) = Read();
            int exp = reward.Experience;
            int? ap = reward.AbilityPoints;
            if (experience is { } e) reward.Experience = e.Of(exp);
            if (points is { } p && ap is int a) reward.AbilityPoints = p.Of(a);
            string given = $"EXP {exp} -> {reward.Experience}, ABP {ap?.ToString() ?? "none"} -> {reward.AbilityPoints?.ToString() ?? "none"}";
            last = given;
            return result =>
            {
                last = $"{given}; the result: EXP {result?.GetExp} for {result?.DistributionExpCount}, ABP {result?.GetAbp}";
                Kit.Info("[rewards] " + last);
            };
        }
    }
}
#endif
