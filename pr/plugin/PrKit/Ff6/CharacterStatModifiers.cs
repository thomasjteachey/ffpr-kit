using System;
using HarmonyLib;
using Last.Data;
using Last.Data.User;

namespace PrKit.Ff6
{
    public readonly record struct CharacterStatDelta(int Strength, int Speed, int Stamina, int Magic);

    // Signed bonuses to the effective stats used by FF6's menus and battles. Base stats, equipment
    // and permanent gains stay in the game's own parameter data. The callback can change at runtime.
    public static class CharacterStatModifiers
    {
        static Func<bool> enabled;
        static Func<OwnedCharacterData, CharacterStatDelta> lookup;

        public static void Apply(Harmony harmony, Func<bool> enabled, Func<OwnedCharacterData, CharacterStatDelta> lookup)
        {
            CharacterStatModifiers.enabled = enabled;
            CharacterStatModifiers.lookup = lookup;
            var type = typeof(PlayerCharacterParameter);
            var hooks = typeof(CharacterStatModifiers);
            int patched = 0;
            foreach (var (method, postfix) in new[]
            {
                (nameof(PlayerCharacterParameter.ConfirmedPower), nameof(Power_Postfix)),
                (nameof(PlayerCharacterParameter.ConfirmedAgility), nameof(Speed_Postfix)),
                (nameof(PlayerCharacterParameter.ConfirmedVitality), nameof(Stamina_Postfix)),
                (nameof(PlayerCharacterParameter.ConfirmedMagic), nameof(Magic_Postfix)),
            })
            {
                // Apply before another postfix scales the effective stat, e.g. a mod's extra relics.
                if (Hooks.Patch(harmony, AccessTools.Method(type, method), hooks, postfix: postfix, priority: Priority.First))
                    patched++;
            }
            Kit.Info($"[stats] {patched} of 4 character modifier hooks active");
        }

        static CharacterStatDelta For(PlayerCharacterParameter parameter)
        {
            if (!enabled() || !Hooks.IsA<PlayerCharacterParameter>(parameter)) return default;
            try
            {
                var owner = parameter.parent;
                return owner == null ? default : lookup(owner);
            }
            catch (Exception e) { Hooks.WarnOnce("character-stat-modifiers", e); return default; }
        }

        static void Add(ref int value, int delta)
        {
            if (delta != 0) value = (int)Math.Clamp((long)value + delta, 0, 255);
        }

        static void Power_Postfix(PlayerCharacterParameter __instance, ref int __result) => Add(ref __result, For(__instance).Strength);
        static void Speed_Postfix(PlayerCharacterParameter __instance, ref int __result) => Add(ref __result, For(__instance).Speed);
        static void Stamina_Postfix(PlayerCharacterParameter __instance, ref int __result) => Add(ref __result, For(__instance).Stamina);
        static void Magic_Postfix(PlayerCharacterParameter __instance, ref int __result) => Add(ref __result, For(__instance).Magic);
    }
}
