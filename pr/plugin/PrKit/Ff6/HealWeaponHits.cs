using System;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Data;
using Last.Data.Master;
using Last.Systems;

namespace PrKit.Ff6
{
    // SNES C2/2270 skips Interceptor for a weapon with a special effect, including healing.
    // C2/2315 tests for guaranteed accuracy before testing Image. The PR checks Image separately
    // through BlinkConditionFunction, even on an accurate heal.
    public static class HealWeaponHits
    {
        static bool applied;
        static string tag = "[kit]";
        [ThreadStatic] static CalcControllerProvider fight;
        internal static int Skips;

        public static void Apply(Harmony h, string logTag = "[kit]")
        {
            if (applied) return;
            applied = true;
            tag = logTag;
            bool a = Hooks.Patch(h, typeof(CalcControllerProvider), nameof(CalcControllerProvider.GetFightStatus), typeof(HealWeaponHits),
                prefix: nameof(GetFightStatus_Prefix), finalizer: nameof(GetFightStatus_Finalizer));
            bool b = Hooks.Patch(h, typeof(WildFangConditionFunction), "CheckDefendInvoke", typeof(HealWeaponHits),
                prefix: nameof(DefendInvoke_Prefix), priority: Priority.First);
            bool image = Hooks.Patch(h, typeof(BlinkConditionFunction), "IsInvalid", typeof(HealWeaponHits),
                postfix: nameof(Image_Postfix), args: new[] { typeof(Ability) });
            Kit.Info($"{tag} healing weapons: Interceptor never blocks a healing weapon's Fight {(a && b ? "(on)" : "(hook missing)")}");
            Kit.Info($"{tag} healing weapons: guaranteed hits bypass Image {(image ? "(on)" : "(hook missing)")}");
        }

        public static void GetFightStatus_Prefix(CalcControllerProvider __instance) => fight = __instance;
        // a finalizer: a throwing GetFightStatus must not leave its provider for a later Interceptor check
        public static void GetFightStatus_Finalizer() => fight = null;

        public static bool DefendInvoke_Prefix(WildFangConditionFunction __instance, ref bool __result)
        {
            try
            {
                var c = fight;
                if (c == null || __instance == null || !Heals(c)) return true;
                __instance.isDefendInvoke = false;
                __result = false;
                Skips++;
                Hooks.NoteOnce("heal-weapon-interceptor", () => $"{tag} healing weapons: Interceptor doesn't block a healing weapon's Fight (SNES)");
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("HealWeaponHits.DefendInvoke", e); return true; }
        }

        public static void Image_Postfix(Ability __0, ref bool __result)
        {
            if (!__result || __0 == null) return;
            try
            {
                var act = BattlePlugManager.Instance()?.BattleActExection?.InStagingBattleActData;
                var abilities = act?.abilityList;
                var attacker = act?.AttackUnitData?.TryCast<BattlePlayerData>();
                if (attacker?.ownedCharacterData == null || abilities == null || abilities.Count == 0 ||
                    abilities[0]?.Id != __0.Id) return;
                var arm = act.GetFightAttackArmType();
                if (!CalcExecuteCorrection.IsNomarlAttackHealWeapon(attacker.ownedCharacterData, __0, arm)) return;
                var parameter = attacker.BattleUnitDataInfo?.Parameter?.TryCast<PlayerCharacterParameter>();
                if (parameter == null || parameter.GetArmConfirmedAccuracyRate(arm, true) < 255) return;
                __result = false;
                Hooks.NoteOnce("heal-weapon-image", () => $"{tag} healing weapons: guaranteed hit bypassed Image");
            }
            catch (Exception e) { Hooks.WarnOnce("HealWeaponHits.Image", e); }
        }

        // the swing in this GetFightStatus is a party member's Fight with a healing weapon in the striking hand
        static bool Heals(CalcControllerProvider c)
        {
            var owned = c.userCharaData;
            var ability = c.ability;
            if (owned == null || ability == null) return false;
            var info = c.calcInfo;
            var weapon = info?.userWeapon;
            var left = info?.userLeftWeapon;
            var arm = weapon != null && left != null && weapon.Id == left.Id && (info.userRightWeapon == null || info.userRightWeapon.Id != left.Id)
                ? BattleActData.ArmType.Left : BattleActData.ArmType.Right;
            return CalcExecuteCorrection.IsNomarlAttackHealWeapon(owned, ability, arm);
        }

        // a party member's Fight that heals with either hand's weapon (auto-battle keeps its ally target)
        public static bool HealingFight(BattleActData act)
        {
            try
            {
                var owned = act?.AttackUnitData?.TryCast<BattlePlayerData>()?.ownedCharacterData;
                var abilities = act?.abilityList;
                if (owned == null || abilities == null || abilities.Count == 0 || abilities[0] == null) return false;
                return CalcExecuteCorrection.IsNomarlAttackHealWeapon(owned, abilities[0], BattleActData.ArmType.Right)
                    || CalcExecuteCorrection.IsNomarlAttackHealWeapon(owned, abilities[0], BattleActData.ArmType.Left);
            }
            catch (Exception) { return false; }
        }
    }
}
