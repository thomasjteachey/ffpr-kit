// the reward types keep the names FF VI's callers know them by (they moved to the shared kit)
global using BattleRewardContext = PrKit.BattleRewardContext;
global using BattleRewardMod = PrKit.BattleRewardMod;
using HarmonyLib;

namespace PrKit.Ff6
{
    // FF VI's battle rewards on the shared hooks (BattleResultHooks), with FF VI's own result builder.
    public static class SnesBattleRewards
    {
        public static bool Apply(Harmony harmony, BattleRewardMod mod, int gilPriority = Priority.Normal) =>
            BattleResultHooks.Apply<Last.Systems.BattleResultProvider, Last.Systems.StatusUpProvider>(harmony, mod, gilPriority);
    }
}

namespace PrKit
{
    public sealed partial class FeatureHost
    {
        partial void RegisterGameRewards() => PortRewards.Install = (harmony, mod) => Ff6.SnesBattleRewards.Apply(harmony, mod);
    }
}
