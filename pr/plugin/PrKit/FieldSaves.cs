#if FF4_BUILD || FF5_BUILD || FF6_BUILD
using System;
using HarmonyLib;
using Last.Map;

namespace PrKit
{
    // A place one may save at because an event says so: SysCall "KIT:save_here" makes the player's cell a save point until
    // the player steps off it or leaves the map. The menu's Save and the items only a save point allows ask the game's
    // FieldMapProvisionInformation (CanSave, IsSavePoint); both also answer yes there. A plugin opts in once:
    // FieldSaves.Enable(harmony, () => modActive).
    public static class FieldSaves
    {
        public const string Command = "KIT:save_here";

        static (int Map, int X, int Y)? here;
        static bool enabled;

        public static void Enable(Harmony h, Func<bool> isActive)
        {
            if (enabled) return;
            enabled = true;
            if (!Hooks.Patch(h, typeof(FieldMapProvisionInformation), "CanSave", typeof(FieldSaves), postfix: nameof(Postfix)) |
                !Hooks.Patch(h, typeof(FieldMapProvisionInformation), "IsSavePoint", typeof(FieldSaves), postfix: nameof(Postfix)))
                Kit.Warn($"[kit save] {Command}: the game's save check is not where it was");
            SysCalls.Register(h, Command, (args, mc) =>
            {
                here = At();
                Kit.Info($"[kit save] saving allowed at {here}");
                return 0;
            }, isActive);
            FieldCellEntry.Observe(h, _ => here = null);           // where the kit knows each step; else at the next question
            Harness.Register("kitsave", _ => $"kitsave: allowed at {here?.ToString() ?? "-"}, player at {At()}, " +
                $"CanSave {FieldMapProvisionInformation.Instance?.CanSave()}, IsSavePoint {FieldMapProvisionInformation.Instance?.IsSavePoint()}",
                "kitsave: where KIT:save_here allows saving, and whether the game lets one save now");
        }

        static (int, int, int)? At() => Events.SnesEventRunner.PlayerCell() is var (x, y) ? (MapScripts.MapId, x, y) : null;

        public static void Postfix(ref bool __result)
        {
            if (here == null || __result) return;
            try
            {
                if (At() is not { } now) return;         // no field: the answer waits
                if (now == here) __result = true;
                else here = null;
            }
            catch (Exception e) { Hooks.WarnOnce("kit-save-here", e); }
        }
    }
}
#endif
