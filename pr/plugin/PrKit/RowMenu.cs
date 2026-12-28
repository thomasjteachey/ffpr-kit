using System;
using System.Linq;
using System.Reflection;
using HarmonyLib;
using Last.Management;
using Last.UI.KeyInput;
using State = Serial.Template.UI.StatusWindowControllerBase.State;

namespace PrKit
{
    // The main menu's Formation changes rows only: picking somebody moves them to the other row at once, and nobody changes
    // places. The game asks for a second pick: the same character again changes the row (SwitchCorps), another swaps the
    // two. With the rule on, the second pick is always the first one. A plugin opts in once:
    // RowMenu.Enable(harmony, () => modActive).
    public static class RowMenu
    {
        static MethodInfo changeRow;
        static Func<bool> active;

        public static void Enable(Harmony h, Func<bool> isActive)
        {
            if (active != null) return;
            active = isActive;
            changeRow = AccessTools.Method(typeof(StatusWindowController), "SwitchCorps");      // a game without rows has none
            if (changeRow == null || !Hooks.Patch(h, typeof(StatusWindowController), "SortTargetSelectUpdate", typeof(RowMenu), prefix: nameof(Prefix)))
                Kit.Warn("[kit rows] the Formation menu is not as expected: places can still be changed");
            Harness.Register("kitrows", _ => $"kitrows: rows only {active()}; party [" + string.Join(" ",
                UserDataManager.Instance()?.GetCorpsListClone()?.ToArray().Where(c => c != null && c.CharacterId > 0)
                    .Select(c => $"{StatusId(c.CharacterId)}:{c.Id}") ?? Array.Empty<string>()) + "]",
                "kitrows: the party's places and rows, and whether the Formation menu changes rows only");
        }

        // a place names an owned character by their number in the owned list; the other commands print the character's id
        static int StatusId(int owned)
        {
            foreach (var d in UserDataManager.Instance().OwnedCharacterList)
                if (d != null && d.Id == owned) return d.characterStatusId;
            return -owned;
        }

        public static bool Prefix(StatusWindowController __instance)
        {
            try
            {
                if (!active()) return true;
                changeRow.Invoke(__instance, null);
                __instance.nextState = State.SortSourceSelect;
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("kit-row-menu", e); return true; }
        }
    }
}
