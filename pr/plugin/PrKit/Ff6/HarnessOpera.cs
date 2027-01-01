using System;
using System.Collections.Generic;
using Last.FF6.Opera;
using Last.Management;

namespace PrKit.Ff6
{
    // Test runs: the opera is a scene of the game's own code (OperaController), with a choice window and a timed button the
    // scripts' `answer` and the message key don't reach, and a line not picked in time ends it. The next answers pick its
    // lines, and the button of the dance is pressed when it shows. What it says and offers goes to the
    // log with the scripts' lines. Its hook goes in with the first `answer`, never in a player's game.
    static class HarnessOpera
    {
        const string Question = "E0318_00_118_a_02";    // "The next line is ...": OperaController.MessageWindowOneFrameActiveMessageId
        static bool installed;
        static Func<int?> next;
        static int? pick;
        static int frames, shown;

        internal static void Install(HarmonyLib.Harmony h, Func<int?> answers)
        {
            if (installed) return;
            installed = true;
            next = answers;
            Hooks.Patch(h, typeof(OperaController), "Update", typeof(HarnessOpera), postfix: nameof(UpdatePost));
            Hooks.Patch(h, typeof(OperaMessageSelectClient), "Play", typeof(HarnessOpera), postfix: nameof(OfferedPost));
            Hooks.Patch(h, typeof(OperaMessageWindowClient), "Play", typeof(HarnessOpera), postfix: nameof(SaidPost));
        }

        static void SaidPost(string __0)
        {
            // (the question is also shown for one frame before other scenes, to have the window up: it counts when asked)
            if (!string.IsNullOrEmpty(__0) && __0 != Question) Kit.Info("[script message] " + __0);
        }

        static void OfferedPost(Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStringArray __0)
        {
            Kit.Info("[script message] " + Question);
            pick = next?.Invoke();
            frames = 0;
            var offered = new List<string>();
            for (int i = 0; __0 != null && i < __0.Length; i++) offered.Add(__0[i]);
            Kit.Info($"[harness] the opera asks: {string.Join(" / ", offered)}; {(pick is { } p ? "answer " + p : "no answer given")}");
        }

        static void UpdatePost(OperaController __instance)
        {
            try
            {
                var ask = OperaMessageSelectClient.instance;
                if (pick is { } want && ask != null)
                {
                    if (ask.IsSelecting()) { if (++frames % 15 == 0) Harness.HoldKey("action", 2); return; }
                    // (the scene reads what was picked right after this. The key that skips what is said confirms the first
                    // line before the cursor could be moved, so the answer is put in its place)
                    if (frames > 0) { Last.Interpreter.DataStorage.Instance?.SetMessageSelection(want); pick = null; }
                    return;
                }
                var (icon, group) = (__instance.interactiveIconCanvasObject, __instance.interactiveCanvasGroup);
                // (Unity's own null: both are gone, not empty, once the scene is taken down)
                bool button = icon != null && group != null && icon.activeInHierarchy && !__instance.clickedInteractiveIconButton && group.alpha > 0.5f;
                shown = button ? shown + 1 : 0;
                if (shown > 0 && shown % 15 == 0) Harness.HoldKey("action", 2);
            }
            catch (Exception e) { Hooks.WarnOnce("harness opera", e); }
        }
    }
}
