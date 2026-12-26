using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Interpreter;
using Last.Management;
using External = Last.Interpreter.Instructions.External;

namespace PrKit
{
    // A script's OrganizePartySlot [slot, member x4] names characters by id and takes them for granted. In a mod's game one
    // of them may not be with the player: the slot stays empty, and the fight the script starts next never comes up. Then
    // somebody the player has takes the place: the first of the game's own stand-ins for that character, else the first
    // character not in the slot already. Until the next lineup, that fight's scripts mean the stand-in by the absent one's
    // id too: a game's own folder asks for it (Current) or has a loaded script's operands say so (Retarget).
    public static class PartyStandIns
    {
        const int FirstMember = 1, Members = 4;     // the operands after the slot; a member of 0 or less is no character
        static IReadOnlyDictionary<int, int[]> standIns;
        static readonly Dictionary<int, int> current = new();
        static readonly List<(Il2CppStructArray<int> Values, int At, int Id)> retargeted = new();

        public static void Enable(Harmony h, IReadOnlyDictionary<int, int[]> of)
        {
            if (standIns != null) return;
            standIns = of;
            Hooks.Patch(h, typeof(External.PartySlot), "OrganizePartySlot", typeof(PartyStandIns), prefix: nameof(Organize_Prefix), finalizer: nameof(Restore));
        }

        // who stands in for a character in the lineup of now (the character itself when nobody does)
        public static int Current(int character) => current.TryGetValue(character, out int id) ? id : character;

        // (the operands belong to the loaded script: put back once the command ran)
        public static void Organize_Prefix(MainCore __0, out (Il2CppStructArray<int> Values, int[] Before) __state)
        {
            __state = default;
            try
            {
                PutBack();
                current.Clear();
                var values = __0?.op?.iValues;
                // (those with the player: a character can have a record and no place, as one who joins a full party)
                var list = UserDataManager.Instance()?.GetOwnedCharactersClone(false);
                if (values == null || list == null) return;
                var owned = new List<int>();
                foreach (var c in list) if (c != null) owned.Add(c.Id);
                var members = new int[Math.Min(Members, values.Length - FirstMember)];
                for (int i = 0; i < members.Length; i++) members[i] = values[FirstMember + i];
                var changes = Replace(members, owned, standIns);
                if (changes.Count == 0) return;
                __state = (values, Copy(values));
                foreach (var (at, id) in changes)
                {
                    Kit.Info($"[kit] party slot: character {members[at]} is not with the player, {id} stands in");
                    current[members[at]] = id;
                    values[FirstMember + at] = id;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("PartyStandIns", e); }
        }

        // The operand of every such instruction in a running script that names an absent character names the stand-in, until
        // PutBack (for an instruction that can't be hooked itself).
        public static void Retarget(MainCore script, string instruction, int operand)
        {
            if (current.Count == 0 || script?.mnemonics == null) return;
            foreach (var line in script.mnemonics)
            {
                if (line?.mnemonic != instruction) continue;
                var values = line.operands?.iValues;
                if (values == null || values.Length <= operand || Current(values[operand]) == values[operand]) continue;
                retargeted.Add((values, operand, values[operand]));
                values[operand] = Current(values[operand]);
            }
        }

        public static void PutBack()
        {
            foreach (var (values, at, id) in retargeted) values[at] = id;
            retargeted.Clear();
        }

        public static void Restore((Il2CppStructArray<int> Values, int[] Before) __state)
        {
            if (__state.Values == null) return;
            for (int i = 0; i < __state.Before.Length; i++) __state.Values[i] = __state.Before[i];
        }

        static int[] Copy(Il2CppStructArray<int> values)
        {
            var copy = new int[values.Length];
            for (int i = 0; i < copy.Length; i++) copy[i] = values[i];
            return copy;
        }

        static List<(int At, int Id)> Replace(int[] members, List<int> owned, IReadOnlyDictionary<int, int[]> of)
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
