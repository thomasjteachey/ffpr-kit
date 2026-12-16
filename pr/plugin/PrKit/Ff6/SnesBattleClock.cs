using System;
using Last.Management;
using Last.UI;
using UnityEngine;

namespace PrKit.Ff6
{
    // The battle clock's seconds this frame, for what runs on the SNES's battle time outside the PR's own ATB update:
    // the AI scripts' battle timer and monster timers (C2/5BFC: every 16 frames of battle time; SnesAiHost asks its
    // mod, SnesAiMod.BattleClockDt). On the SNES those stop and go with everything else on the clock (C2/111B's
    // frame loop): not in Wait's menus, not while a mod's nATB holds time for an animation (C2/1124),
    // twice as fast under its Quickfill (EF/FBC8). The PR's counterparts:
    //  * the game's own pause: FF6's battle update (BattleProgressATBFF6.Update, tools/decomp/battle) returns while
    //    BattleUIManager.IsForceWaiting, and in Wait (SystemConfig.ATBBattleType) while IsWaiting (a sub-menu);
    //  * SnesActionFreeze.Held() (0) and SnesQuickfill.Factor() (x2): each answers "no change" unless its mod turned
    //    it on, so a mod that only wants the pause gets just that.
    // Off unless a mod asks (a mod's AI module); a mod that doesn't keeps the frame's time.
    public static class SnesBattleClock
    {
        public static float Dt()
        {
            float dt = Time.deltaTime;
            try
            {
                if (Paused() || SnesActionFreeze.Held() || HeldByAnotherMod()) return 0f;
                return dt * SnesQuickfill.Factor();
            }
            catch (Exception e)
            {
                Hooks.WarnOnce("battleclock", e);
                return dt;
            }
        }

        // The frame's seconds, or 0 while the battle is paused (the game's own pause, or another mod holding battle
        // time): for what plays out on screen over battle time and has to hold with it (a monster's form change).
        public static float PausableDt()
        {
            try { return Paused() || HeldByAnotherMod() ? 0f : Time.deltaTime; }
            catch (Exception e)
            {
                Hooks.WarnOnce("battleclock-pausable", e);
                return Time.deltaTime;
            }
        }

        // Another mod holding the battle's time (a Pause battle mode that stops every gauge while a command is chosen):
        // it writes the held frame to BattleTimeHooks' key from the status timers' update. Without this the scripts'
        // timers ran on while every gauge stood still, so a timed script (hide a part when the battle timer reaches
        // n) acted again before the monsters it timed had a turn (2026-12-13). The previous frame counts too: the
        // caller's update may run before the battle's in a frame.
        public static bool HeldByAnotherMod()
        {
            int f = Time.frameCount;
            return BattleTimeHooks.IsHeldFrame(f) || BattleTimeHooks.IsHeldFrame(f - 1);
        }

        // the game's own pause this frame (FF6's battle update doesn't run)
        public static bool Paused()
        {
            var ui = BattleUIManager.Instance;
            if (ui == null) return false;
            if (ui.IsForceWaiting()) return true;
            var sys = SystemConfig.Instance();
            return sys != null && sys.ATBBattleType == ATBBattleType.Wait && ui.IsWaiting();
        }
    }
}
