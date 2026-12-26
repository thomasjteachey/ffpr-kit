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

        // The three parties as the characters' status ids, each in its order.
        public static int[][] Parties()
        {
            var user = UserDataManager.Instance();
            var statuses = user.OwnedCharacterList.ToArray().Where(c => c != null).ToDictionary(c => c.Id, c => c.characterStatusId);
            return Slots.Select(slot => Members(user, slot).Where(m => statuses.ContainsKey(m.Id)).Select(m => statuses[m.Id]).ToArray()).ToArray();
        }

        // The party that walks about: 0-2.
        public static int Active() => Array.IndexOf(Slots, ActiveSlot(UserDataManager.Instance()));

        // Puts these characters (status ids of joined ones) into the three parties, in this order, and everyone else into
        // the reserve. Each keeps his row. Party `active` (0-2) walks about after it.
        public static void SetParties(IReadOnlyList<int[]> parties, int active)
        {
            var user = UserDataManager.Instance();
            var ids = user.OwnedCharacterList.ToArray().Where(c => c != null).ToDictionary(c => c.characterStatusId, c => c.Id);
            var rows = Slots.SelectMany(slot => Members(user, slot)).GroupBy(m => m.Id).ToDictionary(g => g.Key, g => g.First().Row);
            var lineups = Slots.Select((_, k) => (k < parties.Count ? parties[k] : Array.Empty<int>()).Select(status =>
                ids.TryGetValue(status, out int id) ? new Member(id, rows.TryGetValue(id, out var row) ? row : CorpsId.Front)
                    : throw new InvalidOperationException($"Character {status} never joined")).ToArray()).ToArray();
            if (lineups.Any(l => l.Length > 4) || lineups.SelectMany(l => l).Select(m => m.Id).Distinct().Count() != lineups.Sum(l => l.Length))
                throw new ArgumentException("A party has four places, and a character is in one of them", nameof(parties));
            foreach (var slot in Slots) SetMembers(slot, Array.Empty<Member>());
            for (int k = 0; k < Slots.Length; k++) SetMembers(Slots[k], lineups[k]);
            CorpsClient.Instance().SwitchSlot(Slots[active]);
            Kit.Info($"[field party] parties {string.Join(" | ", Slots.Select(slot => Describe(user, slot)))}; party {active + 1} walks");
        }

        // SysCall "KIT:party_menu <1st>|<2nd>|<3rd> [<absent>]": the game's menu for as many parties as there are lists. The
        // characters listed (status ids, commas between them, a list may be empty) stand in that party and stay, as the
        // game's own opera menu locks two; those of `absent` can't be chosen, and are back when the menu closes.
        public const string MenuCommand = "KIT:party_menu";
        static int[] absent = Array.Empty<int>();
        static bool menuCommand;

        public static void EnableMenu(Harmony harmony, Func<bool> isActive)
        {
            if (menuCommand) return;
            menuCommand = true;
            SysCalls.Register(harmony, MenuCommand, (args, mc) => Menu(args, mc.IsFirstClock()), isActive);
            Harness.Register("partymenu", args =>
            {
                var menu = PartySettingClient.Instance;
                bool open = menu?.IsOpen ?? false;
                if (open && args.Length > 0 && args[0] == "close") menu.Close();
                return $"party menu {(!open ? "not open" : menu.IsOpen ? "open" : "closed")}; parties {string.Join(" | ", Parties().Select(p => string.Join(",", p)))}";
            }, "partymenu [close]: is the game's menu for the parties open; close: leave it with the parties as they stand (a headless run)");
        }

        static int Menu(string[] args, bool first)
        {
            var lists = args[0].Split('|');
            if (first)
            {
                absent = args.Length > 1 ? Statuses(args[1]).Where(status => SnesRecruitLevels.Find(status, false) != null).ToArray() : Array.Empty<int>();
                foreach (int status in absent) SetPresent(status, false);
            }
            var locked = new Il2CppSystem.Collections.Generic.Dictionary<int, Il2CppSystem.Collections.Generic.List<int>>();
            for (int k = 0; k < lists.Length; k++)
            {
                var ids = new Il2CppSystem.Collections.Generic.List<int>();
                foreach (int status in Statuses(lists[k]))
                    if (SnesRecruitLevels.Find(status, false) is { } character) ids.Add(character.Id);
                if (ids.Count > 0) locked.Add(k, ids);
            }
            int waits = Last.Interpreter.Instructions.SystemCall.Current.OrganizePartyCommon(lists.Length, first, locked, false);
            if (waits == 0)
            {
                foreach (int status in absent) SetPresent(status, true);
                absent = Array.Empty<int>();
                Kit.Info($"[field party] menu closed: {string.Join(" | ", Parties().Select(p => string.Join(",", p)))}");
            }
            return waits;
        }

        static IEnumerable<int> Statuses(string list) => list.Split(',', StringSplitOptions.RemoveEmptyEntries).Select(int.Parse);

        static void SetPresent(int status, bool present)
        {
            foreach (var character in UserDataManager.Instance().OwnedCharacterList)
                if (character != null && character.characterStatusId == status) character.IsEnableCorps = present;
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
