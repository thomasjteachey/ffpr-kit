using System.Collections.Generic;
using HarmonyLib;
using Last.Interpreter;

namespace PrKit.Events
{
    // Native map scripts can still check scenario flags for events handled by the SNES port. Read the
    // equivalent completed events from the port's state so new games and older saves agree. The pairs are the
    // hosted package's "native_flags" (the game's rows of data/snes_native_flags.json); Add puts one more in by code. A row
    // the port marked cut (the mod's version of the scene's SNES event plays none) reads as set from the start.
    public static class NativeStoryFlags
    {
        static readonly Dictionary<(int Segment, int Index), int> completed = new();
        static bool patched;

        public static void Enable(Harmony harmony)
        {
            if (patched) return;
            var get = AccessTools.Method(typeof(DataStorage), nameof(DataStorage.GetFlag));
            if (get == null) return;
            patched = true;
            Hooks.Patch(harmony, get, typeof(NativeStoryFlags), postfix: nameof(Get_Postfix));
        }

        public static void Add(Harmony harmony, int segment, int index, int snesBit)
        {
            Enable(harmony);
            completed[(segment, index)] = snesBit;
        }

        public static void Get_Postfix(DataStorage __instance, DataStorage.Flags __0, int __1, int __2, ref int __result)
        {
            if (__result != 0 || !SnesEventHost.Loaded || __0 == null || __0.Pointer != __instance.scenario?.Pointer) return;
            var key = (__2, __1);
            var pkg = SnesEventRunner.Package;
            if (pkg?.NativeCut.Contains(key) == true)
            {
                __result = 1;          // the mod cut the scene: the remaster's own one stays cut too
                return;
            }
            if ((completed.TryGetValue(key, out int bit) || pkg?.NativeFlags.TryGetValue(key, out bit) == true
                 || (pkg != null && pkg.RoomFlags.TryGetValue(key, out var rooms) && rooms.TryGetValue(MapScripts.MapId, out bit)))
                && SnesEventRunner.State?.Bit(bit) == true)
                __result = 1;
        }
    }
}
