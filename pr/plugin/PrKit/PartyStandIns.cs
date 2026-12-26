using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Interpreter;
using Last.Management;
using External = Last.Interpreter.Instructions.External;

namespace PrKit
{
    // A script's OrganizePartySlot [slot, member x4] names characters by id and takes them for granted. In a mod's game one
    // of them may never have joined: the slot stays empty, and the fight or scene the script starts next never comes up.
    // Then somebody the player has takes the place: the first of the game's own stand-ins for that character, else the
    // first character not in the slot already.
    public static class PartyStandIns
    {
        const int FirstMember = 1, Members = 4;     // the operands after the slot; a member of 0 or less is no character
        static IReadOnlyDictionary<int, int[]> standIns;

        public static void Enable(Harmony h, IReadOnlyDictionary<int, int[]> of)
        {
            if (standIns != null) return;
            standIns = of;
            Hooks.Patch(h, typeof(External.PartySlot), "OrganizePartySlot", typeof(PartyStandIns), prefix: nameof(Organize_Prefix));
        }

        public static void Organize_Prefix(MainCore __0)
        {
            try
            {
                var values = __0?.op?.iValues;
                var list = UserDataManager.Instance()?.OwnedCharacterList;
                if (values == null || list == null) return;
                var owned = new List<int>();
                foreach (var c in list) if (c != null) owned.Add(c.Id);
                var members = new int[Math.Min(Members, values.Length - FirstMember)];
                for (int i = 0; i < members.Length; i++) members[i] = values[FirstMember + i];
                foreach (var (at, id) in Replace(members, owned, standIns))
                {
                    Kit.Info($"[kit] party slot: character {members[at]} never joined, {id} stands in");
                    values[FirstMember + at] = id;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("PartyStandIns", e); }
        }

        internal static List<(int At, int Id)> Replace(int[] members, List<int> owned, IReadOnlyDictionary<int, int[]> of)
        {
            var taken = new HashSet<int>(members);
            var changes = new List<(int, int)>();
            for (int i = 0; i < members.Length; i++)
            {
                if (members[i] <= 0 || owned.Contains(members[i])) continue;
                var wanted = new List<int>(of.TryGetValue(members[i], out var own) ? own : Array.Empty<int>());
                wanted.AddRange(owned);
                int id = wanted.Find(w => owned.Contains(w) && !taken.Contains(w));
                if (id <= 0) continue;
                taken.Add(id);
                changes.Add((i, id));
            }
            return changes;
        }
    }
}
