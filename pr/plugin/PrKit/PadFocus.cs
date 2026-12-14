using System;
using UnityEngine.InputSystem;

namespace PrKit
{
    // Gamepads keep working while the game's window doesn't have focus. Unity's Input System by default
    // switches gamepads off when the application loses focus and back on when it regains it. Under Proton
    // (Steam Deck) the game's window can lose focus to a helper window (a console, the touch keyboard) while
    // it is still the one on screen, and the controller then does nothing until something focuses the game
    // again. IgnoreFocus keeps every device on. Every plugin's FeatureHost applies it once the Input System is
    // up; several plugins in one game set the same value.
    // Config [Input] PadWithoutFocus (default on).
    public static class PadFocus
    {
        const int IgnoreFocus = 2;   // InputSettings.BackgroundBehavior.IgnoreFocus
        static bool done;
        public static string State { get; private set; } = "not applied";

        // once (true when done or switched off)
        public static bool Apply(bool on)
        {
            if (done) return true;
            if (!on) { done = true; State = "off in the config"; return true; }
            try
            {
                var s = InputSystem.settings;
                if (s == null) return false;   // not up yet: the next frame
                done = true;
                var was = (int)s.backgroundBehavior;
                if (was != IgnoreFocus) s.backgroundBehavior = (InputSettings.BackgroundBehavior)IgnoreFocus;
                State = was == IgnoreFocus ? "already on" : $"on (background behavior {was} -> {IgnoreFocus})";
                Kit.Info($"[pad] gamepads work without window focus: {State}");
            }
            catch (Exception e)
            {
                done = true;
                State = "failed: " + e.Message;
                Kit.Warn("[pad] gamepads without focus: " + e.Message);
            }
            return true;
        }
    }
}
