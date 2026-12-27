using HarmonyLib;

namespace PrKit.Ff5
{
    // FF V's battle rewards on the shared hooks (BattleResultHooks): its result builder is the game's own class, which
    // also gives the ABP (BattleRewardContext.AbilityPoints). Its GetExp is copied into StartWinResult, so the EXP total
    // is taken at the builder.
    public static class BattleRewards
    {
        public static bool Apply(Harmony harmony, BattleRewardMod mod) =>
            BattleResultHooks.Apply<Serial.FF5.Management.BattleResultProvider, Last.Systems.StatusUpProvider>(harmony, mod,
                experienceAtBuilder: true);
    }
}
