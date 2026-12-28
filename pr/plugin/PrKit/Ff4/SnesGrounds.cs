#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Scene;
using PrKit.Events;

namespace PrKit.Ff4
{
    // What stands behind a fight. The remaster gives each monster party one background of its own; the SNES takes the
    // map's, whatever the fight (field/rand_battle.asm GetBattleBG), so a party met in two places has two. "grounds" of the
    // port's "ff4_battle": {"<SNES map>": battle_background_asset id}. The world maps go by the ground, as the game has it.
    public static class SnesGrounds
    {
        static readonly Dictionary<int, int> grounds = new Dictionary<int, int>();

        public static string Apply(Harmony h)
        {
            foreach (var p in SnesBattle.Rows("grounds")) grounds[p.Key] = p.Value.GetInt32();
            if (grounds.Count == 0) return "each party's own";
            return new HookGroup(h, typeof(SnesGrounds), "FF IV battle backgrounds")
                .Add(typeof(Battle), nameof(Battle.CreateBattleArugments), prefix: nameof(Begin_Prefix)).Apply() + $"; {grounds.Count} maps";
        }

        public static void Begin_Prefix(ref int __1)
        {
            try
            {
                if (SnesEventRouter.Current() is not { } room || !grounds.TryGetValue(room.SnesMap, out int ground) || ground == __1) return;
                __1 = ground;
                SnesBattle.Tell(() => $"battle on SNES map {room.SnesMap}: background {ground}");
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 battle background", e); }
        }
    }
}
#endif
