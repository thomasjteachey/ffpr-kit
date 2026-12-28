#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Battle;
using Last.Defaine.Master;
using Last.Systems;

namespace PrKit
{
    // Fights the story goes on from though they are lost. The game marks them (battle flag LoseEvent) for scenes that nobody can
    // win: no monster falls there at 0 HP, and any end is a forced one, without a result. On the SNES such a fight is like every
    // other until the party is down. A port whose battles have the mark for that asks for it in its combat.json:
    //   "lost_fights": true
    // Then the mark counts from the moment the whole party is down: monsters fall, a win is a win and gives what it gives.
    public static class LostFights
    {
        static readonly PortRule rule = new PortRule("lost fights", "lost_fights");
        static bool told;

        // the fight now on, or the last one, was lost though the story goes on
        public static bool Lost { get; private set; }

        public static void Start(Harmony h) => rule.Start(() =>
        {
            if (!Hooks.Patch(h, AccessTools.Method(typeof(BattlePlugManager), "IsMatchBattleFlagTypes"), typeof(LostFights), postfix: nameof(Marked_Postfix)))
                return "no BattlePlugManager.IsMatchBattleFlagTypes hook";
            BattleLifecycle.Entered += _ => Lost = told = false;
            return null;
        });

        public static void Marked_Postfix(BattleFlagType __0, ref bool __result)
        {
            if (!__result || __0 != BattleFlagType.LoseEvent) return;
            try
            {
                List<BattleUnitData> party = BattleProbes.Players();
                if (party.Count == 0) return;
                __result = party.All(u => ConditionUtility.IsGameOverByUnit(u.BattleUnitDataInfo?.Parameter));
                Lost |= __result;
                if (__result && !told) Kit.Info("[port] the fight is lost, and the story goes on");
                told |= __result;
            }
            catch (Exception e) { Hooks.WarnOnce("lost fights", e); }
        }
    }
}
#endif
