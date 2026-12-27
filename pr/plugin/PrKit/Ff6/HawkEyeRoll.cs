using System;
using HarmonyLib;
using Serial.FF6.Calc;

namespace PrKit.Ff6
{
    // The Hawk-eye weapons' roll (weapon process HAWK_EYE: Hawk Eye, Boomerang, Darts, Cards): one Fight in two the game
    // throws the weapon for x1.5, or x3 on a floating target. Off for a mod whose thrown weapons work another way.
    // The roll is the hook: the factor's own method (CalcExecuteCorrection.GetHawkEyeCorrectionValue) is never called,
    // the game's code has it inlined.
    public static class HawkEyeRoll
    {
        static Func<bool> off;

        public static void Off(Harmony h, Func<bool> when)
        {
            off = when;
            Hooks.Patch(h, typeof(FunctionProvider), "CheckAndSetHawkEyeAttackType", typeof(HawkEyeRoll), prefix: nameof(Roll_Prefix));
        }

        public static bool Roll_Prefix() => off?.Invoke() != true;
    }
}
