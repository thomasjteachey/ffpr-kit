#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using HarmonyLib;

namespace PrKit
{
    // What FF V's build adds to the kit's port hosts (FeatureHost.StartPortHosts).
    public sealed partial class FeatureHost
    {
        // The menu's Jobs and Abilities by the released jobs, and FF V's SNES ATB for an installed port that names it in
        // its combat.json (one plugin hooks it per process), the battles and endings of its own, and its job rule
        partial void StartGameHosts()
        {
            Ff5.JobMenu.Enable(Harmony);
            try { Ff5.OriginalAtb.Start(Harmony); }
            catch (Exception e) { Kit.Error($"[atb] host: {e}"); }
            Ff5.BattleForms.Enable(Harmony);
            Ff5.EndingCards.Enable(Harmony);
            Ff5.OneEachJobs.Start(Harmony);
        }

        partial void RegisterGameRewards() => PortRewards.Install = Ff5.BattleRewards.Apply;
    }

    public static partial class LearnAbility
    {
        static partial void EnableForGame(Harmony h) => Ff5.TaughtAbilities.Enable(h);
    }
}

namespace PrKit.Events
{
    public static partial class SnesEventRunner
    {
        static partial void EnableForGame(Harmony h, Func<bool> loaded) => SnesEventPrHost.StartJobs = Ff5.StartingJobs.Apply;
    }
}
#endif
