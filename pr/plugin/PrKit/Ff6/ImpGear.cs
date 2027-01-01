using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Data.Master;
using Last.Data.User;
using ParameterProvider = Serial.FF6.Management.ParameterProvider;

namespace PrKit.Ff6
{
    // The Imp gear a mod marks. The SNES says so in the item's own data (its equip word's bit 14: Imp Halberd, Tortoise
    // Shield, Titanium, Imp's Armor), and gear so marked counts for 1 on anyone but an Imp. The PR instead keeps the row
    // ids in two fixed lists (ParameterProvider.KappaWeaponIds, KappaArmorIds), so a mod that puts something else in those
    // rows, or drops the rule, has gear worth 1 attack or defense on everybody. A mod's plugin says which rows are Imp gear
    // here; port.py's report names the ones its ROM marks ("Imp gear:"). The lists are the game's own again when the mod
    // is not active.
    public static class ImpGear
    {
        static int[] weapons = { }, armor = { };
        static Il2CppStructArray<int> gameWeapons, gameArmor;
        static Func<bool> active;
        static bool ours;

        public static bool Apply(Harmony harmony, string tag, IEnumerable<int> weaponRows, IEnumerable<int> armorRows, Func<bool> isActive = null)
        {
            weapons = weaponRows?.ToArray() ?? new int[0];
            armor = armorRows?.ToArray() ?? new int[0];
            active = isActive;
            // every caller of the lists: a character's attack and defense, on the menus' side and in battle
            var group = new HookGroup(harmony, typeof(ImpGear), "imp gear");
            foreach (var name in new[] { "GetWeaponOffensivePower", "GetArmorDefence", "GetOffensivePower" })
                foreach (var m in typeof(ParameterProvider).GetMethods().Where(m => m.DeclaringType == typeof(ParameterProvider) && m.Name == name))
                    group.Add(m, prefix: nameof(Sync));
            bool ok = group.Apply().Success;
            if (ok) Kit.Info($"{tag} Imp gear: weapons [{string.Join(" ", weapons)}], armor [{string.Join(" ", armor)}]");
            return ok;
        }

        public static void Sync()
        {
            bool now = active == null || active();
            if (now == ours) return;
            try
            {
                gameWeapons ??= ParameterProvider.KappaWeaponIds;
                gameArmor ??= ParameterProvider.KappaArmorIds;
                ParameterProvider.KappaWeaponIds = now ? new Il2CppStructArray<int>(weapons) : gameWeapons;
                ParameterProvider.KappaArmorIds = now ? new Il2CppStructArray<int>(armor) : gameArmor;
                ours = now;
            }
            catch (Exception e) { Hooks.WarnOnce("imp-gear", e); }
        }
    }
}
