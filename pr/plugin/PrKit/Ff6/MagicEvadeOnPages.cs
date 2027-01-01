using System;
using HarmonyLib;
using Last.Data;

namespace PrKit.Ff6
{
    // A character's magic evade on the Status, Equip and Relic pages. The pages show it as a percentage of 255, and the
    // remaster turns the character's own part into one twice: ConfirmedAbilityEvasionRate(false) takes that part already
    // as a percentage from NaturalAbilityEvasionRate(false), adds the gear, and makes a percentage of the sum.
    // ConfirmedEvasionRate asks for the plain number (true) and is right. Here magic evade asks as evade does. Battles
    // read the plain number and never had the fault. The unmodified game has it too.
    public static class MagicEvadeOnPages
    {
        static Func<bool> active;
        static int asking;          // inside ConfirmedAbilityEvasionRate

        public static bool Apply(Harmony harmony, string tag, Func<bool> isActive = null)
        {
            if (!Game.Require(PrGame.FF6)) return false;
            active = isActive;
            bool ok = new HookGroup(harmony, typeof(MagicEvadeOnPages), "magic evade on the pages")
                .Add(typeof(PlayerCharacterParameter), "ConfirmedAbilityEvasionRate", prefix: nameof(Ask), finalizer: nameof(Asked))
                .Add(typeof(PlayerCharacterParameter), "NaturalAbilityEvasionRate", prefix: nameof(Plain))
                .Apply().Success;
            if (ok) Kit.Info($"{tag} magic evade on the pages: the character's own part counted once");
            return ok;
        }

        public static void Ask() => asking++;
        public static void Asked() => asking--;

        public static void Plain(ref bool __0)
        {
            if (asking > 0 && !__0 && (active == null || active())) __0 = true;
        }
    }
}
