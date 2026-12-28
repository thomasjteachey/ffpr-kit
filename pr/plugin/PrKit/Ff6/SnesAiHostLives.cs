using Last.Battle;

namespace PrKit.Ff6
{
    // A monster's lives: one that gets up again after its death (Life 3), and a display's extra-lives count (EnemyLives:
    // its script run ahead from the fight's state, SnesAiLives).
    public static partial class SnesAiHost
    {
        // A monster the host let die stands again: Life 3 raised it. It is as alive as before, so its script goes on, and
        // runs again at its next death. Without this it stayed marked as dying and idled away the rest of the fight.
        static void Risen(Fight f)
        {
            if (f.Dying.Count == 0 || f.ErasingAll) return;
            var bm = BattlePlugManager.Instance();
            if (bm == null) return;
            foreach (var e in bm.GetEnemyUnits())
            {
                var ed = e?.TryCast<BattleEnemyData>();
                if (ed == null || !f.Dying.Contains(ed.UniqueId) || IsDead(ed)) continue;
                int uid = ed.UniqueId;
                f.Dying.Remove(uid);
                f.Erased.Remove(uid);
                f.ZeroCountered.Remove(uid);
                f.ZeroForced.Remove(uid);
                f.ZeroDropped.Remove(uid);
                if (Verbose) Log($": unique {uid} is back on its feet: its script goes on");
            }
        }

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
