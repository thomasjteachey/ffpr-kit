using System;
using HarmonyLib;
using Last.Battle;
using Last.Data.User;
using Last.Defaine;

namespace PrKit.Ff6
{
    // The Dice weapons roll as on the SNES (SnesDiceRules). The game rolls inside CalcExecuteCorrection.IsDiceWeapon,
    // which also gives the hit's damage; the physical formula ends there, with Berserk's x1.5 on top. Faces are the last
    // roll's, for a mod with its own damage for them.
    public static class SnesDice
    {
        static readonly Random Rng = new Random();
        static Func<bool> enabled;
        [ThreadStatic] static int[] faces;

        public static int[] Faces => faces ?? Array.Empty<int>();

        public static void Apply(Harmony h, Func<bool> on)
        {
            enabled = on;
            Hooks.Patch(h, typeof(CalcExecuteCorrection), "IsDiceWeapon", typeof(SnesDice), postfix: nameof(Roll_Postfix));
        }

        public static void Roll_Postfix(OwnedCharacterData ownedCharacterData, BattleActData.ArmType armType, ref int damageValue, bool __result)
        {
            if (!__result || enabled?.Invoke() != true) return;
            try
            {
                var slot = (EquipSlotType)(int)armType;
                var worn = ownedCharacterData.EquipmentData;
                var weapon = worn != null && worn.ContainsKey(slot) ? worn[slot]?.Weapon : null;
                faces = SnesDiceRules.Faces(weapon?.ProcessProg == "CHEAT_DICE" ? 3 : 2, Rng.Next(256), Rng.Next(60));
                damageValue = SnesDiceRules.Damage(faces, ownedCharacterData.Parameter.ConfirmedLevel());
            }
            catch (Exception e) { Hooks.WarnOnce("SnesDice.Roll", e); }
        }
    }
}
