using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Defaine.User;
using Last.Management;

namespace PrKit.Ff6
{
    public static class FieldParty
    {
        static Func<bool> ignoreAbsentReserveMoves;

        public static void AllowReserveMovesForAbsentCharacters(Harmony harmony, Func<bool> enabled)
        {
            ignoreAbsentReserveMoves = enabled;
            Hooks.Patch(harmony, typeof(Last.Interpreter.Instructions.SystemCall.Current), "MoveReserveCommon",
                typeof(FieldParty), prefix: nameof(Reserve_Prefix));
        }

        // A SNES event can clear a party slot for a character who was never recruited.
        public static bool Reserve_Prefix(int characterStatusId, ref int __result)
        {
            if (!ignoreAbsentReserveMoves()) return true;
            try
            {
                var roster = UserDataManager.Instance()?.OwnedCharacterList;
                if (roster == null) return true;
                foreach (var character in roster)
                    if (character != null && character.characterStatusId == characterStatusId) return true;
                __result = 0;
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("field-reserve-absent", e); return true; }
        }

        internal record Member(int Id, CorpsId Row);
        internal static readonly UserDataManager.CorpsSlot[] Slots =
            { UserDataManager.CorpsSlot.Slot1, UserDataManager.CorpsSlot.Slot2, UserDataManager.CorpsSlot.Slot3 };

        internal static Member[] Members(UserDataManager user, UserDataManager.CorpsSlot slot) =>
            user.GetCorpsListClone((int)slot)?.ToArray()
                .Where(member => member != null && member.CharacterId > 0)
                .Select(member => new Member(member.CharacterId, member.Id)).ToArray() ?? Array.Empty<Member>();

        internal static UserDataManager.CorpsSlot ActiveSlot(UserDataManager user)
        {
            // The Narshe defense can switch the live party while CorpsSlotIndex still reports slot 1.
            var live = user.GetPartyMemberData().ToArray().Where(member => member != null).Select(member => member.Id).ToArray();
            return Slots.Single(slot => Members(user, slot).Select(member => member.Id).SequenceEqual(live));
        }

        internal static void SetMembers(UserDataManager.CorpsSlot slot, IReadOnlyList<Member> members)
        {
            var user = UserDataManager.Instance();
            var client = CorpsClient.Instance();
            var current = user.GetCorpsListClone((int)slot);
            for (int i = (current?.Count ?? 0) - 1; i >= 0; i--)
                client.RemoveSlot(slot, i);
            for (int i = 0; i < members.Count; i++)
                client.SetSlot(slot, i, members[i].Id, members[i].Row);
        }

        internal static string Describe(UserDataManager user, UserDataManager.CorpsSlot slot)
        {
            var statuses = user.OwnedCharacterList.ToArray().Where(c => c != null)
                .ToDictionary(c => c.Id, c => c.characterStatusId);
            return string.Join(",", Members(user, slot).Select(m => $"{statuses[m.Id]}:{m.Row}"));
        }

        // An event may temporarily change the active lineup for one encounter.
        // Its continuation restores the same slot before it handles the battle outcome.
        public sealed class EncounterLineup
        {
            IntPtr owner;
            UserDataManager.CorpsSlot slot;
            Member[] original;

            public void BeginSolo(int statusId) => Begin(statusId);

            public void BeginSoloWithReserve(int statusId) => Begin(new[] { statusId }, true);

            public void Begin(params int[] statusIds) => Begin(statusIds, false);

            void Begin(int[] statusIds, bool allowReserve)
            {
                var user = UserDataManager.Instance();
                if (user == null) throw new InvalidOperationException("No active party for the encounter");
                if (statusIds.Length == 0 || statusIds.Distinct().Count() != statusIds.Length)
                    throw new ArgumentException("The encounter lineup needs distinct characters", nameof(statusIds));
                slot = ActiveSlot(user);
                var party = Members(user, slot);
                var owned = user.OwnedCharacterList.ToArray();
                var lineup = new List<Member>();
                foreach (int statusId in statusIds)
                {
                    var character = owned.FirstOrDefault(c => c?.characterStatusId == statusId);
                    var member = party.FirstOrDefault(m => m.Id == character?.Id);
                    if (member == null && allowReserve && character != null &&
                        !Slots.Any(other => other != slot && Members(user, other).Any(m => m.Id == character.Id)))
                        member = new Member(character.Id, CorpsId.Front);
                    if (member == null) throw new InvalidOperationException($"Character {statusId} is outside the active party");
                    lineup.Add(member);
                }
                owner = user.Pointer;
                original = party;
                string encounter = lineup.Count == 1 ? "solo" : "encounter";
                Kit.Info($"[field party] slot {(int)slot + 1} before {encounter}: {Describe(user, slot)}");
                try
                {
                    SetMembers(slot, lineup);
                    CorpsClient.Instance().SwitchSlot(slot);
                }
                catch
                {
                    Restore();
                    throw;
                }
            }

            public void Restore()
            {
                var user = UserDataManager.Instance();
                if (original == null || user == null || user.Pointer != owner)
                    throw new InvalidOperationException("No saved lineup for the current encounter");
                SetMembers(slot, original);
                CorpsClient.Instance().SwitchSlot(slot);
                original = null;
                Kit.Info($"[field party] slot {(int)slot + 1} restored: {Describe(user, slot)}");
            }
        }

        // A field trap can hurt the active party without knocking anyone out or reviving them.
        public static void DamageNonlethal(int amount)
        {
            var user = UserDataManager.Instance();
            var party = user?.GetPartyMemberData();
            if (amount <= 0 || party == null || user.OwnedCharacterList == null) return;

            var active = new HashSet<int>();
            foreach (var member in party)
                if (member != null) active.Add(member.Id);

            foreach (var character in user.OwnedCharacterList)
            {
                var parameter = character?.Parameter;
                if (parameter != null && parameter.CurrentHP > 1 && active.Contains(character.Id))
                    parameter.CurrentHP = Math.Max(1, parameter.CurrentHP - amount);
            }
        }
    }
}
