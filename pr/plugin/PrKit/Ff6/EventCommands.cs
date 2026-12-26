using System;

namespace PrKit.Ff6
{
    // Every script command (SysCall "KIT:...") of FINAL FANTASY VI that the event translator (tools/event_translate.py)
    // writes: tile changes, one character's equipment, field timers, who is in the parties, the party's average level,
    // how loud the scene's sounds are.
    // A plugin that ships translated events opts in once, after its own settings: EventCommands.Enable(harmony, () =>
    // modActive). One it has enabled itself (FieldTiles with the mod's walkability table) stays as it set it.
    public static class EventCommands
    {
        public static void Enable(HarmonyLib.Harmony h, Func<bool> isActive)
        {
            FieldTiles.Enable(h, isActive);
            FieldEquip.Enable(h, isActive);
            FieldTimers.Enable(h, isActive);
            FieldParty.EnableEventCommands(h, isActive);
            SnesRecruitLevels.EnableLevelAverage(h, isActive);
            Events.SceneSounds.Enable(h, isActive);
        }
    }
}
