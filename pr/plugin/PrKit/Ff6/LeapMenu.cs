using System;
using HarmonyLib;
using Last.Battle;
using Last.Data.Master;
using Last.Data.User;
using Members = Il2CppSystem.Collections.Generic.IEnumerable<Last.Data.User.OwnedCharacterData>;
using Items = Il2CppSystem.Collections.Generic.IEnumerable<Last.Data.User.OwnedItemData>;

namespace PrKit.Ff6
{
    // Leap on the battle menu away from the Veldt. The PR's battle menu asks CommandUtility.IsAvailable (decompiled
    // tools/decomp/leap_grey), which turns Leap down by place before any command rule runs: its content (346, the
    // ability-16 content) is on UserDataManager.CurrentlyInvalidContentIds on every map but the Veldt, and a Dive
    // ability (type 615) also needs SpcialFlagProvider.IsBeastField(). A mod whose rules let Gau leap elsewhere sets
    // Allow: in a battle where Allow says yes, a Leap the menu turned down gets the game's own command rule instead
    // (CommandAvailableProvider.IsAvailable, where the mod's command policies run), unless the character has one of
    // the command's blocking conditions (Command.ConditionGroupId: Imp). Nothing else that asks about the place
    // (encounters, Gau's return) changes. Added 2026-12-10.
    public static class LeapMenu
    {
        public static Func<OwnedCharacterData, bool> Allow;   // null: the game's own rule
        public static string LastCheck = "";                  // the last Leap check turned down by place (harness, tests)

        public static void Apply(Harmony h) =>
            Hooks.Patch(h, typeof(global::Last.Systems.CommandUtility), "IsAvailable", typeof(LeapMenu),
                        postfix: nameof(Check_Postfix));

        public static void Check_Postfix(OwnedCharacterData __0, Command __1, Members __2, Items __3, ref bool __result)
        {
            if (__result || Allow == null || __0 == null || __1 == null || __1.Id != SnesRages.Leap) return;
            try
            {
                var battle = BattlePlugManager.Instance();
                if (battle == null || !battle.IsBattle() || !Allow(__0)) return;
                if (Blocked(__0, __1)) { LastCheck = "Leap off: a blocking condition"; return; }
                var rule = Serial.ProviderManager.Instance?.CommandAvailableProvider;
                bool ok = rule == null || rule.IsAvailable(__0, __1, __2, __3);
                LastCheck = $"Leap {(ok ? "on" : "off")} by the command rule (the place's rule lifted)";
                if (!ok) return;
                __result = true;
                Hooks.NoteOnce("leap-menu", () => "[kit] Leap offered away from the Veldt (LeapMenu.Allow)");
            }
            catch (Exception e) { Hooks.WarnOnce("leap-menu", e); }
        }

        // the command's own blocking conditions on the character (the first test of CommandUtility.IsAvailable)
        static bool Blocked(OwnedCharacterData c, Command command)
        {
            var have = c.Parameter?.CurrentConditionList;
            if (have == null || have.Count == 0) return false;
            var blocking = global::Last.Systems.GroupMasterUtility.GetConditions(command.ConditionGroupId);
            if (blocking == null) return false;
            var e = blocking.GetEnumerator();
            var walk = e.Cast<Il2CppSystem.Collections.IEnumerator>();
            while (walk.MoveNext())
                foreach (var x in have)
                    if (x != null && x.Id == e.Current) return true;
            return false;
        }
    }
}
