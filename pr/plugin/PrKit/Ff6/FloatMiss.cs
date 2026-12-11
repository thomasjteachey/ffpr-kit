using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Data;
using Last.Data.Master;

namespace PrKit.Ff6
{
    // Which abilities miss a floating target. On the SNES it is the spell's special effect $25 (Quake's,
    // C2/432B; the effect takes floating fighters off the target list, all of them only when every
    // target floats). The PR keeps a fixed list of its own ability ids instead
    // (Last.Battle.CalcControllerSpecialConditions.ForceMissAbilityIdsForLeviteto, read by
    // IsForceMissAbilityForLeviteto: a listed ability misses a target with the Float condition). A mod
    // that moves its spells to other ability ids keeps vanilla's numbers in that list, so its own Quake
    // hits floating fighters and whatever spell took vanilla Quake's id misses them.
    //
    // The porter reads effect $25 from both ROMs (port_spells.float_miss): On = the mod's abilities with
    // it, Off = vanilla's abilities that lost it. While the mod's switch is on, the game's own check runs
    // with (the game's list - Off) + On, so PR-only entries stay.
    public static class FloatMiss
    {
        static Func<bool> enabled = () => true;
        static int[] on = Array.Empty<int>(), off = Array.Empty<int>();
        static Il2CppStructArray<int> modList;
        static string tag = "[float miss]";
        public static bool Applied { get; private set; }
        public static int[] GameList { get; private set; } = Array.Empty<int>();
        public static int[] ModList { get; private set; } = Array.Empty<int>();

        public static void Apply(Harmony h, IEnumerable<int> missOn, IEnumerable<int> missOff, string modTag = null, Func<bool> active = null)
        {
            on = (missOn ?? Enumerable.Empty<int>()).Where(id => id > 0).Distinct().ToArray();
            off = (missOff ?? Enumerable.Empty<int>()).Where(id => id > 0).Distinct().ToArray();
            if (on.Length == 0 && off.Length == 0) return;
            if (!Game.Require(PrGame.FF6)) return;
            enabled = active ?? (() => true);
            if (modTag != null) tag = modTag + " float miss:";
            Applied = Hooks.Patch(h, typeof(CalcControllerSpecialConditions), "IsForceMissAbilityForLeviteto", typeof(FloatMiss),
                prefix: nameof(Check_Prefix), finalizer: nameof(Check_Finalizer));
            Harness.Register("floatmiss", _ => Report(), "floatmiss: the abilities that miss a floating target (the game's list and the mod's)");
        }

        static Il2CppStructArray<int> Build(Il2CppStructArray<int> game)
        {
            var list = new List<int>();
            if (game != null) foreach (var id in game) list.Add(id);
            GameList = list.ToArray();
            ModList = list.Where(id => !off.Contains(id)).Concat(on).Distinct().OrderBy(id => id).ToArray();
            Kit.Info($"{tag} the game's list [{string.Join(",", GameList)}] -> the mod's [{string.Join(",", ModList)}]");
            return new Il2CppStructArray<int>(ModList);
        }

        public static void Check_Prefix(out Il2CppStructArray<int> __state)
        {
            __state = null;
            try
            {
                if (!enabled()) return;
                var game = CalcControllerSpecialConditions.ForceMissAbilityIdsForLeviteto;
                if (modList == null) modList = Build(game);
                if (game != null && game.Pointer == modList.Pointer) return;
                __state = game;
                CalcControllerSpecialConditions.ForceMissAbilityIdsForLeviteto = modList;
            }
            catch (Exception e) { Hooks.WarnOnce("FloatMiss", e); }
        }

        public static void Check_Finalizer(Il2CppStructArray<int> __state)
        {
            if (__state == null) return;
            try { CalcControllerSpecialConditions.ForceMissAbilityIdsForLeviteto = __state; }
            catch (Exception e) { Hooks.WarnOnce("FloatMiss.restore", e); }
        }

        static string Report() =>
            $"floatmiss: applied {Applied}, on {enabled()}; game [{string.Join(",", GameList)}]; mod [{string.Join(",", ModList)}]; " +
            $"added [{string.Join(",", on)}], removed [{string.Join(",", off)}]";
    }
}
