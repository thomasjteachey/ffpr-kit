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

        // Party changes an event makes (tools/event_translate.py writes them):
        //   "KIT:party <character>:<party> ..."  the SNES's 3F, a run of them at once: each character (its PR status id)
        //       goes to party 1-3, or out of the parties (0). One already there keeps its place, a full party takes
        //       nobody, and one the player doesn't have yet joins (the game's own JoinCharacter; a guest, id 15 and up,
        //       leaves for good). The active party never empties: a scene that sends everybody away before it brings its
        //       own people in (or loads a map between the two) keeps the old members until the first new one arrives.
        //       With no arguments: the party stands as it is (after a party menu, whose choice is nobody's leftover).
        //   "KIT:party_order <character> ..."  the SNES's 3C, which picks who the party's slots show: those members move
        //       to the front in that order; nobody enters or leaves.
        // A plugin opts in once: FieldParty.EnableEventCommands(harmony, () => modActive).
        public const string AssignCommand = "KIT:party", OrderCommand = "KIT:party_order";
        const int FirstGuest = 15;
        // Out of the active party for the scene, still in the game's list (in its order). Anything else that changes the
        // lineup (a script's OrganizePartySlot, a loaded save) ends that: they count only while they still head the list.
        static readonly List<int> leaving = new();
        static bool eventCommands;

        public static void EnableEventCommands(Harmony harmony, Func<bool> isActive)
        {
            if (eventCommands) return;
            eventCommands = true;
            SysCalls.Register(harmony, AssignCommand, (args, mc) => Assign(args), isActive);
            SysCalls.Register(harmony, OrderCommand, (args, mc) => Order(args), isActive);
            Harness.Register("kitparty", Probe, "kitparty [<character>:<party> ... | order <character> ...]: the three parties " +
                "(status id:row), after KIT:party / KIT:party_order with those arguments");
        }

        static global::Last.Data.User.OwnedCharacterData Owned(int statusId) => SnesRecruitLevels.Find(statusId, false);

        static int Assign(string[] args)
        {
            if (args.Length == 0) { leaving.Clear(); return 0; }
            var changes = new List<(int Who, int Party)>();
            foreach (var arg in args)
            {
                var pair = arg.Split(':');
                if (pair.Length == 2 && int.TryParse(pair[0], out int who) && int.TryParse(pair[1], out int party))
                    changes.Add((who, party));
            }
            foreach (var (who, party) in changes)
                if (party > 0 && Owned(who) == null)
                    global::Last.Interpreter.Instructions.SystemCall.Current.JoinCharacter(who, -1, CorpsId.Front, true, false, false);
            Apply((parties, active) => PartyPlan.Assign(parties, active, changes.Where(c => c.Party == 0 || Owned(c.Who) != null), leaving),
                AssignCommand + " " + string.Join(" ", args));
            foreach (var (who, party) in changes)
                if (party == 0 && who >= FirstGuest && Owned(who) != null && !leaving.Contains(who))
                    global::Last.Interpreter.Instructions.SystemCall.Current.SecedeCharacter(who, true);
            return 0;
        }

        static int Order(string[] args)
        {
            var wanted = args.Select(a => int.TryParse(a, out int who) ? who : 0).Where(who => who > 0).ToList();
            Apply((parties, active) => PartyPlan.Order(parties, active, wanted), OrderCommand + " " + string.Join(" ", args));
            return 0;
        }

        static void Apply(Func<IReadOnlyList<int>[], int, List<int>[]> change, string what)
        {
            var user = UserDataManager.Instance();
            if (user?.OwnedCharacterList == null) return;
            var status = new Dictionary<int, int>();          // the character's own id -> its status id, and back
            var own = new Dictionary<int, int>();
            foreach (var c in user.OwnedCharacterList)
                if (c != null) { status[c.Id] = c.characterStatusId; own[c.characterStatusId] = c.Id; }
            var members = Slots.Select(slot => Members(user, slot).Where(m => status.ContainsKey(m.Id)).ToArray()).ToArray();
            var parties = members.Select(list => (IReadOnlyList<int>)list.Select(m => status[m.Id]).ToList()).ToArray();
            var activeSlot = ActiveSlot(user);
            int active = Array.IndexOf(Slots, activeSlot);
            var after = change(parties, active);
            bool changed = false;
            for (int k = 0; k < Slots.Length; k++)
            {
                if (after[k].SequenceEqual(parties[k])) continue;
                foreach (int who in parties[k].Where(who => !after.Any(list => list.Contains(who))))
                    global::Last.Interpreter.Instructions.SystemCall.Current.SaveCharacterCorpsId(who);
                var rows = members.SelectMany(list => list).ToDictionary(m => m.Id, m => m.Row);
                SetMembers(Slots[k], after[k].Select(who => new Member(own[who], rows.TryGetValue(own[who], out var row) ? row
                    : (CorpsId)global::Last.Interpreter.Instructions.SystemCall.Current.GetCharacterCorpsIdFromStorage(who))).ToList());
                changed = true;
            }
            if (changed)
            {
                CorpsClient.Instance().SwitchSlot(activeSlot);
                FieldMaps.Controller?.ChangeAssetPartyCharacter(true);
            }
            Kit.Info($"[field party] {what}: {string.Join(" / ", after.Select(list => string.Join(",", list)))}"
                + (leaving.Count > 0 ? $" (still shown until someone joins: {string.Join(",", leaving)})" : ""));
        }

        static string Probe(string[] args)
        {
            if (args.Length > 0) { if (args[0] == "order") Order(args[1..]); else Assign(args); }
            var user = UserDataManager.Instance();
            if (user?.OwnedCharacterList == null) return "error: no game loaded";
            return $"kitparty: active {Array.IndexOf(Slots, ActiveSlot(user)) + 1}; " +
                string.Join(" / ", Slots.Select(slot => Describe(user, slot)));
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
