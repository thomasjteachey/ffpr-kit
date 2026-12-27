using System;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using Last.Data.User;
using Last.Systems;

namespace PrKit.Ff6
{
    public sealed class DrainWeaponRules
    {
        // content ids of the weapons whose hits take MP instead of HP (the game: 116, the Soul Sabre, by its number)
        public int[] MpWeapons = Array.Empty<int>();
        // false: a hit is worth its whole damage, whatever the target has left or the wielder is missing
        public bool Capped = true;
        public Func<bool> Enabled = () => true;
        public Action<string> Log;
    }

    // Weapons that drain. The drain itself is data (wear function 13: 1 = HP, 2 = MP), but the attack calculation also
    // knows two weapons by content id:
    //   112 (the Blood Sword, CalcExecuteCorrection.bloodSwordId): the damage is never more than the HP its wielder is
    //       missing, so it does nothing at full HP;
    //   116 (the Soul Sabre, a number in the code): the hit takes MP (HitType.MPHit), never more than the target has, and
    //       does nothing while the wielder's MP is full.
    // Both limits are the SNES's (US C2/0DED). A mod that moved these weapons, or took the limits out, says so here.
    // Without limits, the hit stays an ordinary one through the calculation and becomes an MP hit at the end, after the
    // mods' own damage rules (Priority.Low).
    public static class DrainWeapons
    {
        const int BloodSword = 112, SoulSabre = 116;
        static DrainWeaponRules rules;
        [ThreadStatic] static bool asking;
        public static int MpHits { get; private set; }

        public static bool Apply(Harmony h, DrainWeaponRules r)
        {
            if (!Game.Require(PrGame.FF6)) return false;
            rules = r ?? throw new ArgumentNullException(nameof(r));
            var correction = typeof(CalcExecuteCorrection);
            var byId = new[] { typeof(OwnedCharacterData), typeof(int), typeof(BattleActData.ArmType) };
            bool ok = Hooks.Patch(h, correction, "IsEquipWeaponsById", typeof(DrainWeapons), prefix: nameof(ById_Prefix), args: byId);
            ok &= Hooks.Patch(h, correction, "IsEquipNonDmageWeapon", typeof(DrainWeapons), prefix: nameof(NonDamage_Prefix));
            ok &= Hooks.Patch(h, typeof(CalcControllerProvider), "GetFightStatus", typeof(DrainWeapons),
                              postfix: nameof(Fight_Postfix), priority: Priority.Low);
            return ok;
        }

        static bool On => rules != null && rules.Enabled();

        static bool Holds(OwnedCharacterData c, int[] contents, BattleActData.ArmType arm)
        {
            if (c == null) return false;
            asking = true;
            try
            {
                foreach (int id in contents) if (CalcExecuteCorrection.IsEquipWeaponsById(c, id, arm)) return true;
                return false;
            }
            finally { asking = false; }
        }

        public static bool ById_Prefix(OwnedCharacterData __0, int __1, BattleActData.ArmType __2, ref bool __result)
        {
            if (asking || (__1 != BloodSword && __1 != SoulSabre) || !On) return true;
            try
            {
                if (__1 == BloodSword)
                {
                    if (rules.Capped) return true;
                    __result = false;
                    return false;
                }
                __result = rules.Capped && Holds(__0, rules.MpWeapons, __2);
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("DrainWeapons.ById", e); return true; }
        }

        // the drain's own question: does this hand's weapon hit MP?
        public static bool NonDamage_Prefix(OwnedCharacterData __0, BattleActData.ArmType __1, ref bool __result)
        {
            if (!On) return true;
            try { __result = Holds(__0, rules.MpWeapons, __1); return false; }
            catch (Exception e) { Hooks.WarnOnce("DrainWeapons.NonDamage", e); return true; }
        }

        public static void Fight_Postfix(CalcControllerProvider __instance, ICalcResult __result)
        {
            if (!On || rules.Capped || rules.MpWeapons.Length == 0 || __result == null) return;
            try
            {
                var c = __instance?.userCharaData;
                var info = __instance?.calcInfo;
                var weapon = info?.userWeapon;
                if (c == null || weapon == null) return;
                var hit = __result.GetHitType();
                if (hit != HitType.Hit && hit != HitType.Critical) return;
                var arm = info.userLeftWeapon != null && weapon.Id == info.userLeftWeapon.Id && weapon.Id != info.userRightWeapon?.Id
                    ? BattleActData.ArmType.Left : BattleActData.ArmType.Right;
                if (!Holds(c, rules.MpWeapons, arm)) return;
                int value = __result.GetValue(false);
                __result.SetStatus(value, HitType.MPHit, __result.GetHitCount(), __result.GetConditions(), false);
                MpHits++;
                rules.Log?.Invoke($"{c.Name}'s hit takes {value} MP, not HP");
            }
            catch (Exception e) { Hooks.WarnOnce("DrainWeapons.Fight", e); }
        }
    }
}
