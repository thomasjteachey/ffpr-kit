using System;
using System.Linq;
using HarmonyLib;
using Last.Battle;
using Last.Systems;
using Last.UI;
using Serial.FF6.Calc;

namespace PrKit.Ff6
{
    // The most one hit or heal can do. The game has a MAX_HIT_VALUE constant (game_constant_int.csv), but its damage
    // calculators never ask for it: 9999 is written into the damage calculators themselves (every 9999 in the DLL's battle code,
    // 2026-12-26). So a mod's higher limit in the data alone does nothing. Set changes all of them or none; the number
    // itself is the mod's data.
    public static class HitLimit
    {
        public const int Vanilla = 9999;

        // where the game's own 9999 stands, and how often. Not here: DamageAppliedResistanceAttribute's 9999 is a
        // "no attribute yet" mark, SerialBattleUtility.GetViewEntityFunction's fills a result nothing takes HP from.
        static readonly (Type Type, string Method, int Literal, int Count)[] Sites =
        {
            (typeof(CalcExecuteFF6), "PhysicalExecution", Vanilla, 1),
            (typeof(CalcExecuteFF6), "PhysicalExecution", -Vanilla, 1),
            (typeof(CalcExecuteFF6), "MagicExecution", Vanilla, 3),            // spells, and percent damage (Gravity)
            (typeof(CalcExecuteFF6), "ThrowExecution", Vanilla, 1),
            (typeof(CalcExecuteCorrection), "IsDiceWeapon", Vanilla, 3),       // the Dice weapons' damage
            (typeof(UniqueUpdateParameterProvider), "HitCalc", Vanilla, 1),    // the Super Ball and its like
            (typeof(CalcControllerProvider), "GetFixedResultValueRecoveryStatus", Vanilla, 1),
            (typeof(DamageViewUIManager), "CreateDamgeView", -Vanilla, 1),     // the number shown for a heal
        };

        public static int Now { get; private set; } = Vanilla;

        // Null when the limit is `max` now, else why the game keeps the one it had.
        public static string Set(int max)
        {
            if (!Game.Require(PrGame.FF6)) return "not FF VI";
            if (max <= 0) return $"no limit of {max}";
            var sites = Sites.Select(s => (Method: AccessTools.Method(s.Type, s.Method), s.Type, Name: s.Method, s.Literal, s.Count)).ToList();
            foreach (var s in sites)
            {
                if (s.Method == null) return $"{s.Type.Name}.{s.Name} not found";
                if (NativeLiterals.Find(s.Method, s.Literal, s.Count, out var why) == null) return why;
            }
            foreach (var s in sites)
            {
                var why = NativeLiterals.Set(s.Method, s.Literal, s.Literal < 0 ? -max : max, s.Count);
                if (why != null) return why;
            }
            Now = BattleCalcRules.MaxValue = max;
            return null;
        }
    }
}
