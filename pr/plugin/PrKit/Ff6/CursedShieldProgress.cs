using System;
using HarmonyLib;
using Last.Interpreter;

namespace PrKit   // FF6-only (Ff6/), named as before: mods call PrKit.CursedShieldProgress
{
    // FF6's cursed shield lifts after a number of qualifying wins (SystemCall "CursedShield": the engine reads
    // scenario variable 9 when it finds a wearer, then increments it, and uncurses at 256). A mod with a
    // different count applies it here; the engine keeps its eligible battles, equipment swap and message.
    public static class CursedShieldProgress
    {
        public const int NativeGoal = 256;
        public const int CounterIndex = 9;
        // The goal in force, shared across plugins (each builds its own copy of the kit): a display reads it
        // with Goal, a mod with its own shield rule writes it with Publish.
        const string GoalKey = "prkit.ff6.cursedShieldGoal";
        static int goal;
        [ThreadStatic] static bool checkingShield;

        public static int Goal =>
            AppDomain.CurrentDomain.GetData(GoalKey) is int g && g > 0 && g <= NativeGoal ? g : NativeGoal;

        public static void Publish(int battleGoal) =>
            AppDomain.CurrentDomain.SetData(GoalKey, battleGoal > 0 && battleGoal <= NativeGoal ? battleGoal : NativeGoal);

        public static bool Apply(Harmony harmony, int battleGoal)
        {
            if (battleGoal <= 0 || battleGoal >= NativeGoal || !Game.Require(PrGame.FF6)) return false;
            var systemCalls = typeof(Last.Interpreter.Instructions.SystemCall.Current);
            goal = battleGoal;
            bool ok = Hooks.Patch(harmony, typeof(DataStorage), nameof(DataStorage.Get), typeof(CursedShieldProgress),
                       postfix: nameof(ReadCounter), args: new[] { typeof(DataStorage.Category), typeof(int) })
                && Hooks.Patch(harmony, systemCalls, "CursedShield", typeof(CursedShieldProgress),
                       prefix: nameof(Begin), finalizer: nameof(End));
            if (ok) Publish(battleGoal);
            return ok;
        }

        public static void Begin(out bool __state)
        {
            __state = checkingShield;
            checkingShield = true;
        }

        public static void End(bool __state) => checkingShield = __state;

        public static void ReadCounter(DataStorage.Category __0, int __1, ref int __result)
        {
            // A save already past the mod's goal also uncurses on its next qualifying win.
            if (checkingShield && __0 == DataStorage.Category.kScenarioVariable && __1 == CounterIndex
                && __result >= goal - 1)
                __result = NativeGoal - 1;
        }
    }
}
