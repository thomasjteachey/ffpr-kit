using System;
using HarmonyLib;
using Last.Battle;
using Last.UI;
using UnityEngine;

namespace PrKit
{
    // Auto-battle speed: the Pixel Remasters run a battle faster while auto-battle is on. Every frame
    // BattleController.UpdateBattle (decompiled 2026-12-09) sets Time.timeScale to the battle's game speed
    // (BattlePlugManager.Instance().BattleOption.GetGameSpeed(), normally 1) times 1.5 while
    // BattleUIManager.IsAuto(), and to 0 while the battle is paused. A postfix on it puts the mod's
    // multiplier in place of the 1.5 in the same frame, so everything in the battle (ATB gauges, cast
    // times, status timers, effects, sound) runs at that rate together, as it does at the game's own 1.5.
    // Mods choose the multiplier; GameMultiplier leaves the game alone.
    // Battle is a second multiplier for every battle, auto-battle or not, applied on top of the first
    // (2x here with auto-battle at 1.5x runs at 3x); 1 leaves the game alone.
    public static class AutoBattleSpeed
    {
        public const float GameMultiplier = 1.5f;

        // what the mod sets: the time-scale multiplier while auto-battle is on
        public static Func<float> Current = () => GameMultiplier;
        // what the mod sets: the time-scale multiplier for every battle, multiplied with Current under auto-battle
        public static Func<float> Battle = () => 1f;

        // what happened (tests, logs)
        public static int Frames;
        public static float LastScale;

        static bool applied, hooked;
        public static bool Hooked => hooked;

        public static bool Apply(Harmony h, string logTag = "[kit]")
        {
            if (applied) return hooked;
            applied = true;
            hooked = Hooks.Patch(h, typeof(BattleController), "UpdateBattle", typeof(AutoBattleSpeed), postfix: nameof(UpdateBattle_Postfix));
            // the field must not keep a battle's speed: the mod's runner calls BattleLifecycle.Update
            if (hooked) BattleLifecycle.Exited += _ => Restore();
            Kit.Info($"{logTag} auto-battle speed hook {(hooked ? "on" : "missing")}");
            return hooked;
        }

        // a battle ended: if the time scale is still the one set here, the game didn't reset it; back to normal
        public static void Restore()
        {
            try
            {
                if (LastScale > 0f && Math.Abs(Time.timeScale - LastScale) < 0.001f)
                {
                    Kit.Info($"[kit] auto-battle speed: battle over, time scale {Time.timeScale:0.##} back to 1");
                    Time.timeScale = 1f;
                }
                LastScale = 0f;
            }
            catch (Exception e) { Hooks.WarnOnce("auto-battle speed restore", e); }
        }

        public static void UpdateBattle_Postfix()
        {
            try
            {
                float auto = Current?.Invoke() ?? GameMultiplier, battle = Battle?.Invoke() ?? 1f;
                if (auto <= 0f) auto = GameMultiplier;
                if (battle <= 0f) battle = 1f;
                bool autoChanged = Math.Abs(auto - GameMultiplier) >= 0.001f, battleChanged = Math.Abs(battle - 1f) >= 0.001f;
                if (!autoChanged && !battleChanged) return;
                float scale = Time.timeScale;
                if (scale == 0f) return;                                  // the battle is paused
                var ui = BattleUIManager.Instance;
                bool isAuto = ui != null && ui.IsAuto();
                if (!isAuto && !battleChanged) return;
                var option = BattlePlugManager.Instance()?.BattleOption;
                float game = option != null ? option.GetGameSpeed() : isAuto ? scale / GameMultiplier : scale;
                if (game <= 0f) return;
                Time.timeScale = LastScale = game * battle * (isAuto ? auto : 1f);
                Frames++;
            }
            catch (Exception e) { Hooks.WarnOnce("auto-battle speed", e); }
        }
    }
}
