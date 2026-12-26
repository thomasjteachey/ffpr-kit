#if FF4_BUILD || FF5_BUILD || FF6_BUILD
using System;
using System.Runtime.CompilerServices;
using Last.Battle;
using Last.Data.Master;
using Last.Management;

namespace PrKit
{
    // Whether an enemy still has something to steal, as the game's own Steal records it, and the way to record a steal a
    // mod makes itself (so the game's Steal then finds nothing, and the other way round).
    //
    // FF V and FF VI count a successful steal per enemy: BattleStealItemPlug.stealedTargetsDic[monster id * 100 + the
    // enemy's unique id] (decompiled BattleFunction52FF6). The dictionary is read directly: the plug's
    // StealCountMaxByMonster(int, int) looks like the test but bumps an existing count, so asking changes the answer.
    // FF IV has no such dictionary; its StealCountMaxByMonster(monster) is the game's own "nothing more to steal" test,
    // reached by reflection because the member's signature differs, and a mod's steal can't be recorded there.
    public static class StealRecord
    {
        public static bool Taken(BattleEnemyData enemy, Monster monster)
        {
            if (enemy == null || monster == null) return false;
            try
            {
                var plug = BattlePlugManager.Instance()?.BattleStealItemPlug;
                return plug != null && ReadTaken(plug, enemy, monster);
            }
            catch (Exception e) { Hooks.WarnOnce("StealRecord.Taken", e); return false; }
        }

        // false: not recorded (no battle, or a game that keeps no per-enemy record)
        public static bool Mark(BattleEnemyData enemy, Monster monster)
        {
            if (enemy == null || monster == null) return false;
            try
            {
                var plug = BattlePlugManager.Instance()?.BattleStealItemPlug;
                return plug != null && WriteTaken(plug, enemy, monster);
            }
            catch (Exception e) { Hooks.WarnOnce("StealRecord.Mark", e); return false; }
        }

#if FF4_BUILD
        static System.Reflection.MethodInfo nothingLeft;

        static bool ReadTaken(BattleStealItemPlug plug, BattleEnemyData enemy, Monster monster)
        {
            nothingLeft ??= plug.GetType().GetMethod("StealCountMaxByMonster");
            return nothingLeft != null && nothingLeft.Invoke(plug, new object[] { monster }) is bool b && b;
        }

        static bool WriteTaken(BattleStealItemPlug plug, BattleEnemyData enemy, Monster monster) => false;
#else
        static int Key(BattleEnemyData enemy, Monster monster) => monster.Id * 100 + enemy.UniqueId;

        [MethodImpl(MethodImplOptions.NoInlining)]
        static bool ReadTaken(BattleStealItemPlug plug, BattleEnemyData enemy, Monster monster)
        {
            var counts = plug.stealedTargetsDic;
            int key = Key(enemy, monster);
            return counts != null && counts.ContainsKey(key) && counts[key] >= 1;
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static bool WriteTaken(BattleStealItemPlug plug, BattleEnemyData enemy, Monster monster)
        {
            var counts = plug.stealedTargetsDic;
            if (counts == null) return false;
            int key = Key(enemy, monster);
            if (!counts.ContainsKey(key) || counts[key] < 1) counts[key] = 1;
            return true;
        }
#endif
    }
}
#endif
