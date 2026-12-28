using System;
using Last.Management;
using Popup = Last.UI.KeyInput.ChangeNamePopup;

namespace PrKit
{
    // The window a script opens to have the player name a character (a SysCall of every PR: ChangeSingleNameClient). In a
    // scene without the remaster's event procedure the field takes no input behind it (FieldInput): the party walked, met
    // monsters and opened the menu.
    public static class NamingWindow
    {
        public static bool IsOpen => ChangeSingleNameClient.Instance?.IsOpen == true;

#if FF4_BUILD
        // Namingway's window, the whole party at once
        public static bool ListIsOpen => ChangeNameClient.Instance()?.IsOpen() == true;
        internal static void CloseList() => ChangeNameClient.Instance()?.Close();
#else
        public static bool ListIsOpen => false;
        internal static void CloseList() { }
#endif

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
