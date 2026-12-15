using System.Collections.Generic;
using HarmonyLib;
using Last.Interpreter;

namespace PrKit.Events
{
    // Native map scripts can still check scenario flags for events handled by the SNES port. Read the
    // equivalent completed events from the port's state so new games and older saves agree.
    public static class NativeStoryFlags
    {
        static readonly Dictionary<(int Segment, int Index), int> completed = new();

        public static void Add(Harmony harmony, int segment, int index, int snesBit)
        {
            if (completed.Count == 0)
            {
                var get = AccessTools.Method(typeof(DataStorage), nameof(DataStorage.GetFlag));
                if (get == null) return;
                Hooks.Patch(harmony, get, typeof(NativeStoryFlags), postfix: nameof(Get_Postfix));
            }
            completed[(segment, index)] = snesBit;
        }

        public static void Get_Postfix(DataStorage __instance, DataStorage.Flags __0, int __1, int __2, ref int __result)
        {
            if (__result == 0 && SnesEventHost.Loaded && completed.TryGetValue((__2, __1), out int bit)
                && __0 != null && __0.Pointer == __instance.scenario?.Pointer && SnesEventRunner.State?.Bit(bit) == true)
                __result = 1;
        }
    }
}
