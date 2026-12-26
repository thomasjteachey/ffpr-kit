using System;
using HarmonyLib;
using Last.Management;
using Popup = Last.UI.KeyInput.ChangeNamePopup;

namespace PrKit
{
    // The window a script opens to have the player name a character (a SysCall of every PR: ChangeSingleNameClient). The
    // remaster opens it from a scene its event procedure runs, and that is what keeps the player still and the menu shut.
    // A script the interpreter plays by itself (Integrator.Execute, as the event VM's) has no such procedure: behind the
    // window the party walked, met monsters and opened the menu. So the field takes no input while the window is open.
    public static class NamingWindow
    {
        static bool enabled;

        public static bool IsOpen => ChangeSingleNameClient.Instance?.IsOpen == true;

        public static void Enable(Harmony h)
        {
            if (enabled) return;
            enabled = true;
            Hooks.Patch(h, typeof(FieldMap), "IsGameUiOperable", typeof(NamingWindow), postfix: nameof(Operable_Postfix));   // the menu
            Hooks.Patch(h, typeof(InputDevice), "ObserveInput", typeof(NamingWindow), prefix: nameof(Observe_Prefix));       // walking, talking
        }

        public static void Operable_Postfix(FieldMap __instance, ref bool __result)
        {
            if (__result && Hooks.IsA<FieldMap>(__instance) && IsOpen) __result = false;
        }

        public static bool Observe_Prefix(InputDevice __instance) => !Hooks.IsA<InputDevice>(__instance) || !IsOpen;

        static Popup Field()
        {
            Popup popup = null;
            foreach (var p in UnityEngine.Object.FindObjectsOfType<Popup>())
                if (p != null && p.gameObject.activeInHierarchy) popup = p;
            return popup;
        }

        // a test that has no name to give takes the one the window offers (`press action` then confirms it)
        internal static bool TakeOffered()
        {
            var popup = IsOpen ? Field() : null;
            if (popup?.OnEndEdit == null) return false;
            popup.OnEndEdit.Invoke(popup.DefaultText);
            return true;
        }

        // The harness's `naming`: the window takes its name from the keyboard's own Enter, which no harness key sends.
        internal static string Drive(string[] a)
        {
            if (!IsOpen) return "naming: closed";
            var popup = Field();
            if (popup == null) return "naming: open, no name field";
            if (a.Length == 0) return $"naming: open, '{popup.DefaultText}'";
            string name = string.Join(" ", a);
            if (popup.OnEndEdit == null) return "error: the name field takes no name yet";
            popup.OnEndEdit.Invoke(name);
            return $"naming: entered '{name}'; `press action` confirms it";
        }
    }
}
