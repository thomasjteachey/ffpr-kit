using System;
using HarmonyLib;
using Last.Data;
using Last.Data.User;

namespace PrKit.Ff6
{
    // hits on|off: one log line for every number a battle act works out, with what the game worked it out from: the
    // attacker's level, attack and strength, the weapon, its row and side, the target's defense, the game's own value
    // and the one it does. A test reads a hit that is off by some percent here instead of guessing from its size.
    static class HarnessHits
    {
        static bool on, observed;

        public static void Register() => Harness.Register("hits", a =>
        {
            on = a.Length == 0 || a[0] != "off";
            if (on && !observed) observed = BattleCalcs.Observe(new Harmony("prkit.harness.hits"), Log);
            return $"hits: {(!on ? "off" : observed ? "on" : "error: the battle calculator isn't hooked")}";
        }, "hits on|off: log each hit's inputs (level, attack, strength, weapon, row, defense) and its values, the game's and the mod's");

        static void Log(BattleCalcOutcome o)
        {
            if (!on) return;
            var c = o.Provider;
            string from = "";
            var a = c?.attack;
            if (a != null)
            {
                var info = c.calcInfo;
                var arm = a.TryCast<PlayerCharacterParameter>();
                from = $" by {c.userCharaData?.Name ?? "a monster"} Lv {a.ConfirmedLevel()} attack {a.ConfirmedAttack()}" +
                       $"{(arm != null ? $" (right {arm.GetArmConfirmedAttack(Last.Battle.BattleActData.ArmType.Right)}, left {arm.GetArmConfirmedAttack(Last.Battle.BattleActData.ArmType.Left)})" : "")}" +
                       $" strength {a.ConfirmedPower()} magic {a.ConfirmedMagic()} weapon {info?.userWeapon?.Id ?? 0} row {info?.userCorpsId}" +
                       $"{(info?.isSideAttack == true ? " from behind" : "")}, ability {c.ability?.Id ?? 0} on defense {c.target?.ConfirmedDefense()}/{c.target?.ConfirmedAbilityDefense()} row {info?.targetCorpsId}";
            }
            Kit.Info($"[hits] {CalcSite.Name(o.Site)}: the game's {o.NativeValue} {o.NativeHitType} -> {o.Value} {o.HitType}{from}");
        }
    }
}
