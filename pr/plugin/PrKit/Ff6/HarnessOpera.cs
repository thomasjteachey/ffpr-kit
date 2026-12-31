using System;
using System.Collections.Generic;
using Last.FF6.Opera;
using Last.Management;

namespace PrKit.Ff6
{
    // Test runs: the opera is a scene of the game's own code (OperaController), with a choice window and a timed button the
    // scripts' `answer` and the message key don't reach, and a line not picked in time ends it. The next answers pick its
    // lines by the player's keys, and the button of the dance is pressed when it shows. What it says and offers goes to the
    // log with the scripts' lines. Its hook goes in with the first `answer`, never in a player's game.
    static class HarnessOpera
    {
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
            if (!string.IsNullOrEmpty(__0)) Kit.Info("[script message] " + __0);
        }

        static void OfferedPost(Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStringArray __0)
        {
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
                if (pick is { } want && ask != null && ask.IsSelecting())
                {
                    if (++frames % 15 != 0) return;
                    int on = ask.GetSelectIndex();
                    Harness.HoldKey(on == want ? "action" : on < want ? "down" : "up", 2);
                    return;
                }
                bool button = __instance.interactiveIconCanvasObject is { } icon && icon.activeInHierarchy && !__instance.clickedInteractiveIconButton
                              && __instance.interactiveCanvasGroup is { alpha: > 0.5f };
                shown = button ? shown + 1 : 0;
                if (shown > 0 && shown % 15 == 0) Harness.HoldKey("action", 2);
            }
            catch (Exception e) { Hooks.WarnOnce("harness opera", e); }
        }
    }
}
