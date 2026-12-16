using System;
using HarmonyLib;
using Last.Battle;

namespace PrKit.Ff6
{
    // A thrown-weapon Fight (Boomerang, Wing Edge, Hawk Eye...) plays through
    // FF6BattlePlayerAnimatorBase.UpdateThrowingAttack. When the hop ends (HoppingDown, or AttackOnTheSpotMotion
    // for the next throw of a combo) it calls InitThrowingToTarget, which reads the weapon held in that hand,
    // the target's sprite (TargetSpriteEntity, set by FightActFunctionFF6.StartEffect from the act's first target)
    // and that sprite's renderer. If any of them is missing the game throws a NullReferenceException and keeps
    // the state, so it throws again every frame and the battle waits on that action forever (2026-12-07 Deck,
    // e.g. Celes's auto Boomerang at a raging Gau, re-aimed at a monster; decompile tools/decomp/throw_target).
    // When the throw cannot start, play its hit and send the thrower back to its place instead.
    public static class ThrowRecovery
    {
        const int HoppingDown = 2, WaitMoveBack = 5, AttackOnTheSpotMotion = 8;
        static bool applied;
        static string tag = "[kit]";
        static int recovered;
        static string last = "none";

        public static bool Apply(Harmony h, string logTag = "[kit]")
        {
            if (applied) return true;
            applied = true;
            tag = logTag;
            bool ok = Hooks.Patch(h, typeof(FF6BattlePlayerAnimatorBase), nameof(FF6BattlePlayerAnimatorBase.UpdateThrowingAttack),
                typeof(ThrowRecovery), prefix: nameof(Update_Prefix), finalizer: nameof(Update_Finalizer), args: new[] { typeof(bool) });
            Harness.Register("throwguard", Command,
                "throwguard [on|off|break]: thrown-weapon attacks that could not start and were finished without the throw; " +
                "break = the next throw loses its target sprite (the Deck's failure)");
            return ok;
        }

        static bool guard = true, breakNext;

        static string Command(string[] a)
        {
            if (a.Length >= 1 && (a[0] == "on" || a[0] == "off")) guard = a[0] == "on";
            if (a.Length >= 1 && a[0] == "break") breakNext = true;
            return $"throwguard: guard {(guard ? "on" : "off")}{(breakNext ? ", next throw breaks" : "")}, {recovered} throw(s) recovered, last: {last}";
        }

        public static bool Update_Prefix(FF6BattlePlayerAnimatorBase __instance, bool isRightWeapon)
        {
            try
            {
                if (__instance == null) return true;
                int state = (int)__instance.throwingAttackState;
                if (state != HoppingDown && state != AttackOnTheSpotMotion) return true;
                if (breakNext)
                {
                    breakNext = false;
                    __instance.TargetSpriteEntity = null;
                    Kit.Info($"{tag} throw test: {Who(__instance)}'s throw lost its target sprite");
                }
                if (!guard) return true;
                string missing = Missing(__instance, isRightWeapon);
                if (missing == null) return true;
                Recover(__instance, missing);
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("throw-recovery", e); return true; }
        }

        // Anything else that stops the throw's start: finish the action rather than fail again next frame.
        public static Exception Update_Finalizer(Exception __exception, FF6BattlePlayerAnimatorBase __instance)
        {
            if (__exception == null || __instance == null || !guard) return __exception;
            try
            {
                int state = (int)__instance.throwingAttackState;
                if (state != HoppingDown && state != AttackOnTheSpotMotion) return __exception;
                Recover(__instance, "the game's throw set-up failed: " + __exception.Message.Split('\n')[0]);
                return null;
            }
            catch (Exception) { return __exception; }
        }

        static string Missing(FF6BattlePlayerAnimatorBase a, bool right)
        {
            var thrower = a.BattlePlayerEntity;
            if (thrower == null) return "no thrower entity";
            var weapon = right ? thrower.battleWeaponRight : thrower.battleWeaponLeft;
            if (weapon == null) return $"no weapon in the {(right ? "right" : "left")} hand";
            if (weapon.BattleWeaponSR == null) return "the weapon has no sprite";
            var target = a.TargetSpriteEntity;
            if (target == null) return "no target sprite";
            if (target.characterSR == null) return "the target sprite has no renderer";
            return null;
        }

        static void Recover(FF6BattlePlayerAnimatorBase a, string why)
        {
            recovered++;
            last = $"{Who(a)}: {why}";
            Kit.Info($"{tag} throw: {last}; the hit plays without the throw");
            try { a.ExecHitEffectHandler(); }
            catch (Exception e) { Hooks.WarnOnce("throw-recovery-hit", e); }
            a.time = 0f;
            a.throwingAttackState = (FF6BattlePlayerAnimatorBase.ThrowingAttackState)WaitMoveBack;
        }

        static string Who(FF6BattlePlayerAnimatorBase a)
        {
            try { return a.BattlePlayerEntity?.gameObject?.name ?? "a party member"; }
            catch (Exception) { return "a party member"; }
        }
    }
}
