using System;
using HarmonyLib;
using Last.Battle;

namespace PrKit
{
    // Whether one of a mod's chosen abilities is being used now: for a FlashLimiter level that holds for those alone (an
    // attack known for its flashing, with the rest of the game as it is).
    //
    //   ActFlashes.Install(harmony, id => ids.Contains(id));
    //   FlashLimiter.Current = () => ActFlashes.Running ? FlashLimiter.Level.Most : FlashLimiter.Level.Off;
    public static class ActFlashes
    {
        static Func<int, bool> chosen;
        public static bool Running { get; private set; }

        public static bool Install(Harmony h, Func<int, bool> ability)
        {
            bool first = chosen == null;
            chosen = ability;
            return !first || BattleActionEvents.Observe(h, Starting, null) & BattleActionEnd.Observe(h, (_, _, _) => Running = false);
        }

        static void Starting(BattleActData act)
        {
            Running = false;
            var abilities = act.abilityList;
            for (int i = 0; abilities != null && i < abilities.Count; i++)
                if (abilities[i] != null && chosen(abilities[i].Id)) { Running = true; return; }
        }
    }
}
