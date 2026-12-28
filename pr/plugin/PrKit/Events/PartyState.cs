using System;
using System.Collections.Generic;
using System.Linq;
using Last.Data.User;
using Last.Defaine;
using Last.Management;

namespace PrKit.Events
{
    // What an SNES event asks about the party, read from the PR's own party (every game's: Last.* only). A character is
    // named by its character_status.csv id, as the PR's scripts name one.
    static class PartyState
    {
        // the statuses that keep a member from acting in a scene
        static readonly ConditionType[] Down = { ConditionType.UnableFight, ConditionType.Mineralization, ConditionType.Zombie };

        // the party, in its order
#if FF4_BUILD
        internal static List<OwnedCharacterData> Members() => HarnessFixture.Party();      // (FF IV has no party list call)
#else
        // The game's own list call gives nothing at all once one of the party's places is empty (FF V: a party of fewer than
        // four): then the places are gone through one by one.
        internal static List<OwnedCharacterData> Members()
        {
            var user = UserDataManager.Instance();
            var all = user?.GetPartyMemberData()?.ToArray().Where(m => m != null).ToList() ?? new List<OwnedCharacterData>();
            if (all.Count == 0)
                for (int i = 0, places = user?.GetCorpsListClone()?.Count ?? 0; i < places; i++)
                    if (user.GetMemberData(i) is { } m) all.Add(m);
            return all;
        }
#endif

        static OwnedCharacterData Character(int id) => PartyRecords.Of(id);

        static bool Fit(OwnedCharacterData m)
        {
            var p = m.Parameter;
            if (p == null || p.CurrentHP <= 0) return false;
            if (p.CurrentConditionList != null)
                foreach (var c in p.CurrentConditionList)
                    if (c != null && Array.IndexOf(Down, (ConditionType)c.ConditionType) >= 0) return false;
            return true;
        }

        // SnesEventPrHost.Quantity's names that are the party's, or null
        public static int? Quantity(string name)
        {
            int at = name.IndexOf(':');
            if (at < 0 || !int.TryParse(name.Substring(at + 1), out int n)) return null;
            switch (name.Substring(0, at))
            {
                case "fit": return Members().Any(m => m.characterStatusId == n && Fit(m)) ? 1 : 0;
                case "held_monster":
                    {
                        var party = Members();
                        return n >= 0 && n < party.Count ? Math.Max(0, party[n].OwnedMonsterId) : 0;
                    }
                default: return null;
            }
        }

        // whether a member has a condition (ConditionType)
        public static bool Has(OwnedCharacterData m, int condition)
        {
            if (m?.Parameter?.CurrentConditionList is { } list)
                foreach (var c in list)
                    if (c != null && c.ConditionType == condition) return true;
            return false;
        }

        public static bool InParty(int character) => Members().Any(m => m.characterStatusId == character);

        // These characters' HP (or MP) back to its most, those in the party
        public static void Refill(int[] characters, bool mp)
        {
            foreach (var m in Members())
            {
                if (Array.IndexOf(characters, m.characterStatusId) < 0 || m.Parameter is not { } p) continue;
                if (mp) p.CurrentMP = p.ConfirmedMaxMp(); else p.CurrentHP = p.ConfirmedMaxHp();
            }
        }

        // All there is of an item, from the bag and from whoever wears it: how many went
        public static int TakeAll(int content)
        {
            var gear = new OwnedCharacterClient();
            foreach (var m in Members())
                for (var slot = EquipSlotType.Slot1; slot <= EquipSlotType.Slot6; slot++)
                    if (m.EquipmentData is { } worn && worn.ContainsKey(slot) && !gear.IsEmptySlot(m, slot) && worn[slot]?.ContentId == content)
                        gear.RemoveEquipOfTargetSlot(m.Id, slot);
            int have = UserDataManager.Instance()?.SearchOwnedItem(content)?.Count ?? 0;
            if (have > 0) new OwnedItemClient().RemoveOwnedItem(content, have);
            return have;
        }

        public static string Name(int character) => Character(character)?.Name;

        // a script's way to give characters a name: "KIT:rename <character>,<character>... <name>"
        public const string RenameCommand = "KIT:rename";
        public static void EnableRename(HarmonyLib.Harmony h, System.Func<bool> active) =>
            SysCalls.Register(h, RenameCommand, (args, mc) =>
            {
                if (args.Length > 1 && (mc == null || mc.IsFirstClock()))
                    foreach (string who in args[0].Split(','))
                        if (int.TryParse(who, out int id)) Rename(id, string.Join(" ", args, 1, args.Length - 1));
                return 0;
            }, active);

        public static void Rename(int character, string name)
        {
            if (Character(character) is { } m && !string.IsNullOrEmpty(name)) m.Name = name;
        }
    }
}
