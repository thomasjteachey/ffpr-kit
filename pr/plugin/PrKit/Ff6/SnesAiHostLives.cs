using Last.Battle;

namespace PrKit.Ff6
{
    // A display's extra-lives count (EnemyLives): the monster's script run ahead from the fight's state (SnesAiLives).
    public static partial class SnesAiHost
    {
        static int LivesLeft(BattleEnemyData ed)
        {
            if (!Active || ed == null) return 0;
            var f = Current;
            if (f == null || fightSerial != battleSerial || f.ErasingAll) return 0;
            int uid = ed.UniqueId;
            if (!f.Monsters.TryGetValue(uid, out var m) || !f.Slot.TryGetValue(uid, out int slot)) return 0;
            if (f.Dying.Contains(uid) || f.Erased.Contains(uid)) return 0;
            return SnesAiLives.Left(m, 4 + slot, CounterView(f, Units(), slot, true), f.Vars);
        }
    }
}
