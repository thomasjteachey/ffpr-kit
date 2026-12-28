#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using Last.Battle;
using Last.Defaine;

namespace PrKit.Ff4
{
    // The SNES's battle clock beside the remaster's gauges (03/8E40 on): a fighter's turn is 5 ticks times the leader's agility
    // over their own, one tick at least. What a mod counts in ticks is told in turns or seconds through this.
    static class SnesTimers
    {
        const int TurnTicks = 5;

        static BattleUnitData Leader(IReadOnlyCollection<BattleUnitData> party) =>
            party.FirstOrDefault(u => SnesActs.Hero(u)?.characterStatusId is 1 or 13) ?? party.FirstOrDefault();

        // the fighter's turn in ticks
        internal static float Turn(BattleUnitData u, IReadOnlyCollection<BattleUnitData> party)
        {
            int leader = FighterStats.Get(Leader(party), "Agility"), own = Math.Max(1, FighterStats.Get(u, "Agility"));
            return Math.Max(1f, TurnTicks * Math.Max(1, leader) / (float)own);
        }

        // one tick in seconds, from how fast a gauge fills now
        internal static float TickSeconds()
        {
            float frame = BattleUtility.GetTime();
            var atb = BattlePlugManager.Instance()?.BattleProgress?.TryCast<BattleProgressATB>();
            var party = BattleProbes.Players().Where(SnesActs.Stands).ToList();
            // haste and slow aren't in the ticks
            var u = party.FirstOrDefault(x => !SnesActs.Has(x, (int)ConditionType.Heist) && !SnesActs.Has(x, (int)ConditionType.Slow)) ?? party.FirstOrDefault();
            float filled = atb == null || u == null || frame <= 0 ? 0 : atb.ATBCalc(u) / frame;
            return filled <= 0 ? 1f : 100f / filled / Turn(u, party);
        }
    }
}
#endif
