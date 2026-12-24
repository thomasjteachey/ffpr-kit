using HarmonyLib;

namespace PrKit.Ff5
{
    // FF V's battle rewards on the shared hooks (BattleResultHooks): its result builder is the game's own class, which
    // also gives the ABP (BattleRewardContext.AbilityPoints).
    public static class BattleRewards
    {
        public static bool Apply(Harmony harmony, BattleRewardMod mod) =>
            BattleResultHooks.Apply<Serial.FF5.Management.BattleResultProvider, Last.Systems.StatusUpProvider>(harmony, mod);
    }
}

namespace PrKit
{
    public sealed partial class FeatureHost
    {
        partial void RegisterGameRewards() => PortRewards.Install = Ff5.BattleRewards.Apply;
    }
}
