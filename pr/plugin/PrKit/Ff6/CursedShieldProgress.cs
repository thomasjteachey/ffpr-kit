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
        // with Goal, a mod with its own shield rule writes it with Publish. Stored as a Func<int> so a goal
        // that a switch turns off reads as the engine's own.
        const string GoalKey = "prkit.ff6.cursedShieldGoal";
        static int goal;
        static Func<bool> active;
        [ThreadStatic] static bool checkingShield;

        public static int Goal
        {
            get
            {
                int g = AppDomain.CurrentDomain.GetData(GoalKey) is Func<int> f ? f() : NativeGoal;
                return g > 0 && g <= NativeGoal ? g : NativeGoal;
            }
        }

        public static void Publish(int battleGoal, Func<bool> on = null) =>
            AppDomain.CurrentDomain.SetData(GoalKey, (Func<int>)(() => on == null || on() ? battleGoal : NativeGoal));

        // on: while it answers false the engine's own goal stands (null: always on)
        public static bool Apply(Harmony harmony, int battleGoal, Func<bool> on = null)
        {
            if (battleGoal <= 0 || battleGoal >= NativeGoal || !Game.Require(PrGame.FF6)) return false;
            var systemCalls = typeof(Last.Interpreter.Instructions.SystemCall.Current);
            goal = battleGoal;
            active = on;
            bool ok = Hooks.Patch(harmony, typeof(DataStorage), nameof(DataStorage.Get), typeof(CursedShieldProgress),
                       postfix: nameof(ReadCounter), args: new[] { typeof(DataStorage.Category), typeof(int) })
                && Hooks.Patch(harmony, systemCalls, "CursedShield", typeof(CursedShieldProgress),
                       prefix: nameof(Begin), finalizer: nameof(End));
            if (ok) Publish(battleGoal, on);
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
                && __result >= goal - 1 && (active == null || active()))
                __result = NativeGoal - 1;
        }
    }
}
