using System;
using HarmonyLib;
using Last.Data;
using Last.Data.User;

namespace PrKit.Ff6
{
    // A weapon held in both hands. The game doubles the fighter's attack for it, inside PlayerCharacterParameter's
    // ConfirmedAttack and GetArmConfirmedAttack, while OwnedCharacterData.HasTwohand answers yes. A port whose grip gives
    // another attack passes it; one whose grip raises the damage instead leaves the attack as it is (null) and compares
    // Reads before and after a hit is worked out: it counts the attacks the game asked for under a grip.
    public static class TwoHandGrip
    {
        static Func<bool> enabled;
        static Func<int, int> attack;
        [ThreadStatic] static int depth, reads;
        [ThreadStatic] static bool seen;

        public static int Reads => reads;

        public static void Apply(Harmony h, Func<bool> on, Func<int, int> gripAttack = null)
        {
            enabled = on;
            attack = gripAttack;
            var pcp = typeof(PlayerCharacterParameter);
            Hooks.Patch(h, pcp, "ConfirmedAttack", typeof(TwoHandGrip), prefix: nameof(Attack_Prefix), postfix: nameof(Attack_Postfix));
            Hooks.Patch(h, pcp, "GetArmConfirmedAttack", typeof(TwoHandGrip), prefix: nameof(Attack_Prefix), postfix: nameof(Attack_Postfix));
            Hooks.Patch(h, typeof(OwnedCharacterData), "get_HasTwohand", typeof(TwoHandGrip), postfix: nameof(HasTwohand_Postfix));
        }

        // the game's own answer, also while it works out an attack
        public static bool Gripping(OwnedCharacterData c)
        {
            if (c == null) return false;
            int was = depth;
            depth = 0;
            try { return c.HasTwohand; }
            finally { depth = was; }
        }

        // __state keeps an enclosing call's answer
        public static void Attack_Prefix(out bool __state)
        {
            __state = seen;
            seen = false;
            depth++;
        }

        public static void Attack_Postfix(ref int __result, bool __state)
        {
            if (depth > 0) depth--;
            bool gripped = seen;
            seen = __state;
            if (!gripped) return;
            reads++;
            if (attack == null) return;
            try { __result = attack(__result); }
            catch (Exception e) { Hooks.WarnOnce("TwoHandGrip.Attack", e); }
        }

        public static void HasTwohand_Postfix(ref bool __result)
        {
            if (depth <= 0 || !__result || enabled?.Invoke() != true) return;
            seen = true;
            __result = false;
        }
    }
}
