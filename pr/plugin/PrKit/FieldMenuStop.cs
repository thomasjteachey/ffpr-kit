#if FF4_BUILD || FF5_BUILD || FF6_BUILD
using System;
using HarmonyLib;
using Last.Defaine;
using State = Last.Management.SubSceneManagerMainGame.State;

namespace PrKit
{
    // The party's own menu in the middle of a scene: a SNES mod's event can open it (a stop before a forced battle, to look
    // over everybody's equipment), which the remaster's scripts have no command for. SysCall "KIT:menu" opens the main menu
    // as the player would from the field and returns 1 (the script engine repeats the call) until it is closed, then puts the
    // field back in its Event state for the rest of the scene. Saving and loading are off in it: the scene isn't over.
    // A plugin opts in once: FieldMenuStop.Enable(harmony, () => modActive).
    //
    // TestSkip (harness `kitmenu off`): a test that only wants the scene notes the menu and goes on.
    public static class FieldMenuStop
    {
        public const string Command = "KIT:menu";

        public static int Opened;
        public static bool TestSkip;
        static bool enabled, shown, open;
        static float since;

        public static void Enable(Harmony h, Func<bool> isActive)
        {
            if (enabled) return;
            enabled = true;
            SysCalls.Register(h, Command, Run, isActive);
            // hook-audit: OnCommandMenuKeyAction's 4-byte body is shared with other setters; Pick_Prefix leaves every instance but a MainMenuController alone (Hooks.IsA)
            var pick = AccessTools.Method(typeof(Last.UI.KeyInput.MainMenuController), "OnCommandMenuKeyAction");
            if (pick != null) Hooks.Patch(h, pick, typeof(FieldMenuStop), prefix: nameof(Pick_Prefix));
            Harness.Register("kitmenu", args =>
            {
                if (args.Length == 1 && (args[0] == "on" || args[0] == "off")) TestSkip = args[0] == "off";
                return $"kitmenu: {Command} {(TestSkip ? "is noted and goes on (not opened)" : "opens the main menu")}, {Opened} opened, open now {open}, field {FieldMaps.MainGameState}";
            }, "kitmenu on|off: off = KIT:menu logs '[kit menu] reached' and goes on without opening the main menu");
        }

        static float Now => UnityEngine.Time.realtimeSinceStartup;

        static int Run(string[] args, global::Last.Interpreter.MainCore mc)
        {
            if (mc == null) return 0;
            var state = FieldMaps.MainGameState;
            if (mc.IsFirstClock())
            {
                Kit.Info(TestSkip ? "[kit menu] reached (test run: not opened)" : $"[kit menu] opened from {state}");
                if (TestSkip) return 0;
                shown = false;
                open = FieldMaps.OpenMainMenu();
                since = Now;
                if (open) Opened++;
                return open ? 1 : 0;
            }
            if (!open) return 0;
            if (state == State.Menu) { shown = true; since = Now; return 1; }
            if (shown && state == State.Player) FieldMaps.BeginEventState();       // the menu gives the field back to the player: the scene isn't over
            if (state != State.Event && Now - since < 10) return 1;
            if (!shown && Now - since < 10) return 1;                              // on its way
            open = false;
            Kit.Info($"[kit menu] closed, field {state}");
            return 0;
        }

        // Quick Save, Save and Load, while a scene waits for the menu
        public static bool Pick_Prefix(Last.UI.KeyInput.MainMenuController __instance, MenuCommandId id) =>
            !open || !(id is MenuCommandId.Interruption or MenuCommandId.Save or MenuCommandId.Load)
            || !Hooks.IsA<Last.UI.KeyInput.MainMenuController>(__instance);
    }
}
#endif
