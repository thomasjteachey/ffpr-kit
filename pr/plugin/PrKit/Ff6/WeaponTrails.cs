#if FF6_BUILD
using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime;
using Last.Battle.Animation.FF6;

namespace PrKit
{
    // A weapon's swing trail. The game keeps the trail effects in a table by weapon id (WeaponsTrailEffect), for its own
    // weapons only: a mod's new weapon swings without one, and one it made of another keeps the old color. Each weapon in
    // `trails` gets the trail of the game's weapon it names, and swings its trail as a rod where that one is a rod.
    //
    //   WeaponTrails.Install(harmony, trails);      weapon id -> the game's weapon id
    public static class WeaponTrails
    {
        static IReadOnlyDictionary<int, int> trails;
        public static int Set;

        public static void Install(Harmony h, IReadOnlyDictionary<int, int> twins)
        {
            if (trails != null || twins == null || twins.Count == 0) return;
            trails = twins;
            Hooks.Patch(h, typeof(WeaponsTrailEffect), nameof(WeaponsTrailEffect.Load), typeof(WeaponTrails), prefix: nameof(Loading));
        }

        static void Loading()
        {
            if (Set > 0) return;
            try
            {
                IL2CPP.il2cpp_runtime_class_init(Il2CppClassPointerStore<WeaponsTrailEffect>.NativeClassPtr);   // its tables exist now
                var table = WeaponsTrailEffect.TrailAssetIdDictionary;
                var rods = new List<int>(WeaponsTrailEffect.RodWeaponIds);
                var game = new Dictionary<int, int>();
                foreach (var twin in trails.Values)
                    if (!game.ContainsKey(twin)) game[twin] = table.TryGetValue(twin, out int effect) ? effect : 0;
                var rod = new HashSet<int>(rods);
                foreach (var (weapon, twin) in trails)
                {
                    if (game[twin] > 0) table[weapon] = game[twin];
                    else table.Remove(weapon);
                    rods.Remove(weapon);
                    if (rod.Contains(twin)) rods.Add(weapon);
                    Set++;
                }
                WeaponsTrailEffect.RodWeaponIds = rods.ToArray();
                Kit.Info($"[weapon trails] {Set} weapons swing the trail of the game's likest");
            }
            catch (Exception e) { Set = Math.Max(Set, 1); Hooks.WarnOnce("weapontrails", e); }
        }
    }
}
#endif
