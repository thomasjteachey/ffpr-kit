using System;
using Last.Battle;

namespace PrKit
{
    // How many lives a monster has left, counting the one it is on. A monster whose script brings it back
    // when its HP runs out (an extra life) has more than one. The rules that know (a mod's AI host) answer
    // through Provide; a display asks Left. The answer is shared in the AppDomain, because the display may be
    // another plugin with its own copy of this class: neither plugin needs to know the other.
    public static class EnemyLives
    {
        public const string Key = "pr.battle.enemyLives";

        // lives left (1 = its last), or 0 when nothing installed knows this monster's lives
        public static int Left(BattleEnemyData enemy)
        {
            if (enemy == null || !(AppDomain.CurrentDomain.GetData(Key) is Func<BattleEnemyData, int> ask)) return 0;
            try { return Math.Max(0, ask(enemy)); }
            catch (Exception e) { Hooks.WarnOnce("enemy-lives", e); return 0; }
        }

        // Adds an answer: lives left, or 0 when it doesn't know this monster (an earlier answer is asked then).
        public static void Provide(Func<BattleEnemyData, int> lives)
        {
            if (lives == null) throw new ArgumentNullException(nameof(lives));
            var domain = AppDomain.CurrentDomain;
            lock (domain)
            {
                var before = domain.GetData(Key) as Func<BattleEnemyData, int>;
                Func<BattleEnemyData, int> both = before == null ? lives : e =>
                {
                    int n = lives(e);
                    return n > 0 ? n : before(e);
                };
                domain.SetData(Key, both);
            }
        }
    }
}
