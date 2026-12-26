#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using HarmonyLib;
using Last.Defaine;
using Last.Management;
using PrKit.Events;
using Rules = Serial.FF5.Management.SpcialFlagData;

namespace PrKit.Ff5
{
    // FF V: when the menu's Jobs and Abilities open. The SNES menu opens them with the first released job ($C2/B2A0: any
    // bit of $0840-$0842 but Freelancer's); the remaster's waits for a story flag (ScenarioFlag1 16) only its own Wind
    // Crystal scene sets, which a port plays as the SNES event: there both stayed grey for the whole game. So with a
    // port's events hosted, the released jobs decide too.
    static class JobMenu
    {
        const int Freelancer = 1;
        static bool enabled;

        internal static void Enable(Harmony h)
        {
            if (enabled) return;
            enabled = true;
            Hooks.Patch(h, typeof(Rules), "IsUsableCommand", typeof(JobMenu), postfix: nameof(Usable_Postfix));
        }

        public static void Usable_Postfix(MenuCommandId __0, ref bool __result)
        {
            if (__result || (__0 != MenuCommandId.Job && __0 != MenuCommandId.Ability) || !SnesEventHost.Loaded) return;
            var released = UserDataManager.Instance()?.ReleasedJobs;
            if (released == null) return;
            foreach (var job in released) if (job != null && job.Id != Freelancer) __result = true;
        }
    }
}
#endif
