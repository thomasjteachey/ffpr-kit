using System;
using HarmonyLib;
using Last.Battle;
using Last.Management;

namespace PrKit.Ff6
{
    // A raging character's Fight with the weapon they hold. FF VI gives it the raged monster's: the SNES loads the
    // monster's attack graphic over the weapon's, the PR looks the monster up in MiscAssetDesc.
    // like_a_monster_fight_attack_params (monster -> a weapon and a motion) and takes that weapon's sprite, attack effect
    // and sound, hit and critical rates and elements. A mod whose raging characters may equip weapons can ask for their own.
    // The table itself has to stay: Sketch shows a monster's Fight from it (and fails without a row).
    //
    //   RageOwnWeapon.Apply(harmony, () => ModOn);
    public static class RageOwnWeapon
    {
        static Func<bool> active = () => true;
        static bool applied;

        public static void Apply(Harmony h, Func<bool> isActive = null)
        {
            if (applied) return;
            applied = true;
            active = isActive ?? (() => true);
            // the weapon of the hit's numbers (ParameterProvider.GetWeapon: 0 = the equipped one)
            Hooks.Patch(h, typeof(Serial.FF6.Management.ParameterProvider), "GetRampageNormalAttackWeaponId", typeof(RageOwnWeapon), prefix: nameof(HitWeapon));
            // the weapon in the character's hands, whose effect and sound the hit shows. BattleStatusControl sets it at every
            // act and every status update, from three copies of the same code, so it is caught where they all arrive.
            Hooks.Patch(h, typeof(BattleWeapon), nameof(BattleWeapon.Init), typeof(RageOwnWeapon), prefix: nameof(HeldWeapon));
            // the attack's motion
            Hooks.Patch(h, typeof(Serial.FF6.Battle.AnimStateControllerSerial), "GetMotionType", typeof(RageOwnWeapon), postfix: nameof(Motion));
        }

        static bool Raging(BattleUnitData unit)
        {
            var conditions = unit?.BattleUnitDataInfo?.BattleConditionFunction;
            if (conditions == null) return false;
            for (int i = 0; i < conditions.Count; i++) if (conditions[i]?.TryCast<RampageConditionFunction>() != null) return true;
            return false;
        }

        public static bool HitWeapon(ref int __result)
        {
            if (!active()) return true;
            __result = 0;
            return false;
        }

        public static void HeldWeapon(BattleWeapon __instance, ref int __0)
        {
            try
            {
                if (__instance == null || !active()) return;
                var units = BattlePlugManager.Instance()?.GetPlayerUnits();
                if (units == null) return;
                foreach (var unit in units)
                {
                    var player = unit?.BattleUnitDataInfo?.BattleSpriteEntity?.TryCast<BattlePlayerEntity>();
                    if (player == null) continue;
                    bool right = player.BattleWeaponRight?.Pointer == __instance.Pointer;
                    if (!right && player.BattleWeaponLeft?.Pointer != __instance.Pointer) continue;
                    var owned = unit.TryCast<BattlePlayerData>()?.ownedCharacterData;
                    if (owned == null || !Raging(unit)) return;
                    __0 = BattleProviderManager.Instance.GetSerialBattleUtility().GetWeaponId(owned, right);
                    return;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("rageweapon.held", e); }
        }

        public static void Motion(BattleSpriteEntity entity, bool isRight, ref int __result)
        {
            try
            {
                var player = entity?.TryCast<BattlePlayerEntity>();
                if (player == null || !active()) return;
                var units = BattlePlugManager.Instance()?.GetPlayerUnits();
                if (units == null) return;
                foreach (var unit in units)
                {
                    if (unit?.BattleUnitDataInfo?.BattleSpriteEntity?.Pointer != player.Pointer) continue;
                    var weapon = isRight ? player.BattleWeaponRight : player.BattleWeaponLeft;
                    if (weapon == null || !Raging(unit)) return;
                    int game = __result;
                    __result = weapon.GetMotionType();
                    if (TestRun.Running) Harness.Note($"[rage weapon] {(isRight ? "right" : "left")} hand: weapon {weapon.Weapon?.Id ?? 0}, motion {__result} (the monster's {game})");
                    return;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("rageweapon.motion", e); }
        }
    }
}
