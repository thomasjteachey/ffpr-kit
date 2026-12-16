using HarmonyLib;
using Last.Data.User;
using Serial.FF6.Management;

namespace PrKit.Ff6
{
    // FF6 PR uses two fixed content IDs in the MP calculation shared by the ability menu and battle.
    // Read their equip abilities from the caster's current gear so ports can move the effects.
    public static class SnesMagicCosts
    {
        const int HalfMp = 291;
        const int OneMp = 292;
        static bool patched;

        public static void Apply(Harmony harmony)
        {
            if (patched || !Game.Require(PrGame.FF6)) return;
            patched = Hooks.Patch(harmony, typeof(PassiveContentProvider), nameof(PassiveContentProvider.GetMPDiameter),
                typeof(SnesMagicCosts), prefix: nameof(GetMPDiameter_Prefix));
        }

        public static bool GetMPDiameter_Prefix(OwnedCharacterData targetData, int baseValue, ref int __result)
        {
            if (baseValue <= 0) return true;

            bool halve = false;
            foreach (int ability in EquipAbilitySlots.EquippedAbilities(targetData))
            {
                if (ability == OneMp)
                {
                    __result = 1;
                    return false;
                }
                if (ability == HalfMp) halve = true;
            }

            // SNES C3/5144 and C2/573D both round odd costs up.
            __result = halve ? baseValue / 2 + baseValue % 2 : baseValue;
            return false;
        }
    }
}
