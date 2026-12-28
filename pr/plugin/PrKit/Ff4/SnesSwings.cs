#if PRKIT_PORTS
using System;
using System.Linq;
using HarmonyLib;
using Last.Battle;
using Last.Data;

namespace PrKit.Ff4
{
    // How often a hand is seen to swing in a normal attack, by the attack multiplier, as mods of the SNES game show it; the
    // damage is the same. "swings" of the port's "ff4_battle": [8, 12, 16, 35] = two swings from x8, three from x12, ...
    // The game asks BattleUtility.GetSwingTimes once a hand (IsRepertEffect), always with 2 for a character.
    public static class SnesSwings
    {
        static int[] steps = Array.Empty<int>();

        public static string Apply(Harmony h)
        {
            steps = SnesBattle.NumberList("swings");
            if (steps.Length == 0) return "the game's own";
            var report = new HookGroup(h, typeof(SnesSwings), "FF IV SNES swings")
                .Add(typeof(BattleUtility), "GetSwingTimes", postfix: nameof(Swings_Postfix), args: new[] { typeof(int), typeof(BattleUnitData) })
                .Apply();
            return $"{report}; more from x{string.Join(", x", steps)}";
        }

        internal static int Of(int multiplier) => 1 + steps.Count(s => multiplier >= s);

        public static void Swings_Postfix(BattleUnitData __1, ref int __result)
        {
            try
            {
                if (SnesActs.Hero(__1) == null) return;
                int multiplier = __1.BattleUnitDataInfo.Parameter.ConfirmedDamageDiemeter(), game = __result;
                __result = Of(multiplier);
                SnesBattle.Tell(() => $"swings {Harness.Who(__1)}: x{multiplier}: {game} -> {Of(multiplier)}");
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 swings", e); }
        }
    }
}
#endif
