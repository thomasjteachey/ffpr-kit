using System;

namespace PrKit.Ff5
{
    // What the party's equipment does after a job or ability change, game-free (KeepEquipment applies it, PrKit.Tests
    // checks it): the best equipment only after a job change with the Re-Equip setting on Optimal; else everything stays
    // but what the character can't wear any more.
    public static class ReequipRules
    {
        public static bool PutsOnTheBest(bool optimalSetting, bool jobChanged) => optimalSetting && jobChanged;

        // slot: the item goes in that hand or place (the second weapon hand needs Dual-Wield); job: the job wears it;
        // ability: an ability lets the character wear it
        public static bool Fits(bool slot, bool job, bool ability) => slot && (job || ability);

        // the game's question before leaving the ability menu (only after an ability that changes equipment, `linked`):
        // asked only if something comes off
        public static bool Asks(bool linked, int comesOff) => linked && comesOff > 0;
    }

    // The texts of the rules, in the mod's words
    public sealed class ReequipTexts
    {
        public string Setting = "Keep";
        public string SettingHelp = "Keep what the character can still wear after a job or ability change.";
        public string SomeComesOff = "*Equipment that can no longer be worn will be removed.";
        public string AllStays = "*Equipment will stay as it is.";
    }
}
