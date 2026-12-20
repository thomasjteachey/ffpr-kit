using System;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Systems;

namespace PrKit.Ff6
{
    // A Fight with a healing weapon (Heal Rod; BNW's Healing Shiv) is never blocked by Interceptor, as on the SNES.
    // C2/2270-2281 tries the dog block (and Golem) only for a Fight or Capture at one character with no weapon special
    // effect ($11A9 = 0); a healing weapon's is $18 (special effect C, "Curative Attributes"), so its hit always lands.
    // The PR rolls Interceptor in CalcControllerProvider.GetFightStatus (WildFangConditionFunction.CheckDefendInvoke,
    // 50%) for every physical hit, so a heal on Shadow came out as a Miss half the time (the user, 2026-12-20, BNW
    // Deck: Locke's Healing Shiv on Shadow healed 0 at 15:18:34 and 15:22:35, 482 at 15:21:26).
    // Installed by AutoTargets.Apply, which every FF VI mod on the kit calls.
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
                prefix: nameof(GetFightStatus_Prefix), postfix: nameof(GetFightStatus_Postfix));
            bool b = Hooks.Patch(h, typeof(WildFangConditionFunction), "CheckDefendInvoke", typeof(HealWeaponHits),
                prefix: nameof(DefendInvoke_Prefix), priority: Priority.First);
            Kit.Info($"{tag} healing weapons: Interceptor never blocks a healing weapon's Fight {(a && b ? "(on)" : "(hook missing)")}");
        }

        public static void GetFightStatus_Prefix(CalcControllerProvider __instance) => fight = __instance;
        public static void GetFightStatus_Postfix() => fight = null;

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
