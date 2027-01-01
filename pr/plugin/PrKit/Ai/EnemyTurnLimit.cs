using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;

namespace PrKit.Ai
{
    // The PR lets the monsters take only so many acts in a row before somebody of the party does (the game constants
    // ENEMY_CONTINUOUS_ACT_TIMES_LIMIT_<monsters>: one for a lone boss, two for a pair, ...). An act beyond that is thrown
    // away and its monster's gauge emptied, without a word. The SNES has no such rule, and its script has already moved
    // on by then: a boss with two acts in a turn loses the second with the line that goes with it, a jumper stays in the
    // air, a scripted exit never comes. So the acts of monsters that run their SNES scripts don't count.
    public static class EnemyTurnLimit
    {
        static readonly List<Func<BattleEnemyData, bool>> scripted = new List<Func<BattleEnemyData, bool>>();
        static readonly List<Func<bool>> keep = new List<Func<bool>>();
        static bool hooked;

        // runs: whether this monster's turns are its SNES script's now
        public static bool Lift(Harmony h, Func<BattleEnemyData, bool> runs)
        {
            scripted.Add(runs);
            return hooked = hooked || Hooks.Patch(h, typeof(BattleProgressATB), "ActLimitEnemey", typeof(EnemyTurnLimit), prefix: nameof(Limit_Prefix));
        }

        // a time the PR's limit still holds (a fight's opening that keeps the party's gauges still, say)
        public static void KeepWhile(Func<bool> when) => keep.Add(when);

        public static void Limit_Prefix(BattleProgressATB __instance)
        {
            try
            {
                var ready = __instance.readyAct;
                if (ready == null || ready.Count == 0) return;
                foreach (var k in keep) if (k()) return;
                bool any = false;
                foreach (var act in ready)
                {
                    var monster = act?.AttackUnitData?.TryCast<BattleEnemyData>();
                    any |= monster != null && scripted.Exists(s => s(monster));
                }
                if (!any) return;
                // the count so far, which each monster's act adds one to: these add nothing
                __instance.limitUnit = Math.Min(__instance.limitUnit, 0) - ready.Count;
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-turn-limit", e); }
        }
    }
}
