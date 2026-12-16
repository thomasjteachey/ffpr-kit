using System;
using HarmonyLib;
using Last.Interpreter;

namespace PrKit
{
    public static class CursedShieldProgress
    {
        const int NativeGoal = 256;
        const int CounterIndex = 9;
        static int goal;
        static Func<bool> active;
        [ThreadStatic] static bool checkingShield;

        // Preserve the engine's eligible battles, equipment swap, and result message.
        // on: while it answers false the engine's own goal stands (null: always on)
        public static bool Apply(Harmony harmony, int battleGoal, Func<bool> on = null)
        {
            if (battleGoal <= 0 || battleGoal >= NativeGoal) return false;
            var systemCalls = AccessTools.TypeByName("Last.Interpreter.Instructions.SystemCall.Current");
            if (systemCalls == null) return false;
            goal = battleGoal;
            active = on;
            return Hooks.Patch(harmony, typeof(DataStorage), nameof(DataStorage.Get), typeof(CursedShieldProgress),
                       postfix: nameof(ReadCounter), args: new[] { typeof(DataStorage.Category), typeof(int) })
                && Hooks.Patch(harmony, systemCalls, "CursedShield", typeof(CursedShieldProgress),
                       prefix: nameof(Begin), finalizer: nameof(End));
        }

        public static void Begin(out bool __state)
        {
            __state = checkingShield;
            checkingShield = true;
        }

        public static void End(bool __state) => checkingShield = __state;

        public static void ReadCounter(DataStorage.Category __0, int __1, ref int __result)
        {
            // The engine reads this counter when it finds a wearer, then increments it. A save
            // already past the mod's goal also uncurses on its next qualifying win.
            if (checkingShield && __0 == DataStorage.Category.kScenarioVariable && __1 == CounterIndex
                && __result >= goal - 1 && (active == null || active()))
                __result = NativeGoal - 1;
        }
    }
}
