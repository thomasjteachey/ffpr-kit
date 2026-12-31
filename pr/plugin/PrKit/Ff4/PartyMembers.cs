#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.User;
using Last.Defaine;
using Last.Defaine.User;
using Last.Management;
using PrKit.Events;
using Character = Last.Interpreter.Instructions.External.Character;
using Corps = Last.Interpreter.Instructions.External.Corps;
using Native = Last.Interpreter.Instructions.SystemCall.Current;

namespace PrKit.Ff4
{
    // Who is with the party, as the SNES's events have it (event commands E7 and E8; tools/ff4_party.py writes these from the
    // ROM's tables). There a member is one of 32 numbers, the same person under several, and a number says what the one who
    // joins brings: the record of a new character, or the one they left with. The remaster's own joins go by its story: they
    // dress who comes back, and make Rydia an adult, by scenario flags a mod's story has nothing to do with.
    //
    //   SysCall "KIT:join ID JOB kept"             comes as they left
    //   SysCall "KIT:join ID JOB fresh C,C,..."    as a new character: the level and numbers of the game's record, this gear
    //   SysCall "KIT:join ID JOB geared C,C,..."   as they left, in this gear
    //   SysCall "KIT:leave ID"                     the gear stays on; "KIT:leave ID bag BIT": into the bag once the event bit is on
    //   SysCall "KIT:form ID fresh C,C,..."        somebody the remaster has as two characters turns into the other, as new
    //   SysCall "KIT:form ID OTHER kept"           into whichever of the two they aren't, with their level; each has their own gear
    //
    //   SysCall "KIT:fighters only ID"             the event's next fight is this one's alone, whole and well; the others are back after it
    //   SysCall "KIT:fighters without ID"          or everybody's but this one's
    //   SysCall "KIT:fighters new ID:JOB:C,C ID:JOB:"   or of these two as a new game has them (no C: bare hands), who are after it
    //                                              what they were
    //
    // ID: character_status id. JOB: a job id, or "7/27:4": 7, and 4 once event bit 27 (hex) is on. C: content ids by slot.
    // What was worn by who comes back in other gear is gone, as on the SNES. Harness: `members`.
    public static class PartyMembers
    {
        const string JoinCommand = "KIT:join", LeaveCommand = "KIT:leave", FormCommand = "KIT:form", FightersCommand = "KIT:fighters";

        // the numbers a level-up, a seed or a mod can have raised
        static readonly string[] Raised = { "MaxHp", "MaxMp", "Power", "Vitality", "Agility", "Intelligence", "Spirit", "Magic", "Luck" };

        internal static void Enable(Harmony h, Func<bool> loaded)
        {
            Answer(h, JoinCommand, Join, loaded);
            Answer(h, LeaveCommand, Leave, loaded);
            Answer(h, FormCommand, Form, loaded);
            Answer(h, FightersCommand, Fighters, loaded);
            SnesEventPrHost.FightOver = Together;
            Harness.Register("members", (a, tick) => a.Length == 0 ? State() : Try(a), "members [join|leave|form|fighters ...|together]: everybody the player has met: level, numbers, gear, place; or one of the party's script commands");
        }

        static void Answer(Harmony h, string command, Func<string[], string> run, Func<bool> loaded) => SysCalls.Register(h, command, (args, mc) =>
        {
            if (mc != null && !mc.IsFirstClock()) return 0;
            try { Kit.Info($"[kit] {command} {string.Join(" ", args)}: {run(args)}"); }
            catch (Exception e) { Kit.Error($"[kit] {command} {string.Join(" ", args)}: {e}"); }
            return 0;
        }, loaded);

        static string Try(string[] a) => a[0] switch
        {
            "join" => Join(a[1..]), "leave" => Leave(a[1..]), "form" => Form(a[1..]), "fighters" => Fighters(a[1..]), "together" => Together(true),
            _ => "error: members [join|leave|form|fighters ...|together]",
        };

        static string Join(string[] a)
        {
            int id = int.Parse(a[0]), job = Job(a[1]);
            var who = Record(id, out bool met);
            if (PartyRecords.Places().Contains(id)) return $"{who.Name} is here already";
            if (met && a[2] == "fresh") Renew(who);
            if (met && a[2] != "kept") Dress(who, Contents(a, 3));
            Turn(who, job);
            Native.JoinCharacter(id, -1, CorpsId.Front, true, true);         // (heals and cures)
            return Tell(who);
        }

        static string Leave(string[] a)
        {
            int id = int.Parse(a[0]);
            if (!PartyRecords.Places().Contains(id)) return "not here";
            var who = PartyRecords.Of(id);
            if (a.Length > 2 && a[1] == "bag" && Bit(a[2])) new OwnedCharacterClient().RemoveAllEquip(who.Id);
            Native.SecededCharacter(id, true);
            return Tell(who);
        }

        // The remaster's two characters are one person: the other takes the place, the name and (kept) the numbers.
        static string Form(string[] a)
        {
            bool fresh = a[1] == "fresh";
            int to = int.Parse(a[0]), other = fresh ? 0 : int.Parse(a[1]);
            var places = PartyRecords.Places();
            if (!fresh && places.Contains(to)) (to, other) = (other, to);
            var next = Record(to, out bool met);
            if (places.Contains(to)) return $"{next.Name} is so already";
            var now = PartyRecords.Met().FirstOrDefault(m => m.characterStatusId != to && places.Contains(m.characterStatusId) && (fresh ? SameName(m, next) : m.characterStatusId == other));
            if (now == null) return "error: nobody here to turn";
            int seat = places.IndexOf(now.characterStatusId);
            var row = UserDataManager.Instance().GetCorpsListClone()[seat].Id;
            bool walked = PartyFigure.Walks(places) == now.characterStatusId;
            var before = PartyFigure.Now();
            if (fresh)
            {
                if (met) { Renew(next); Dress(next, Contents(a, 2)); }
            }
            else Follow(next, now);
            next.Name = now.Name;
            Corps.RemoveMemberFromCorps(now.characterStatusId);
            Corps.AddMemberToCorps(to, seat, row);
            if (fresh) Refill(next);
            // A restart loads the new leader with its opening map. The old
            // map may have no asset for the other form after a save reload.
            // Keep the same leader seat, and refresh in place on normal maps.
            if (walked && !(StoryAgain.Pending && PartyFigure.Walks(PartyRecords.Places()) == to))
            {
                Last.Interpreter.Integrator.Instance?.mapAccessor?.ChangePlayableCharacter(seat);
                PartyFigure.Stand(before);
            }
            return Tell(next);
        }

        // --- a fight with a party of its own ---

        sealed class Before
        {
            public List<(int Id, int Seat, CorpsId Row)> Seats;
            public List<Numbers> Guests = new();
        }

        // everything a fight as somebody new changes in a record
        sealed class Numbers
        {
            public int Id, Job, Level, Exp, Hp, Mp;
            public int[] More;
            public List<(EquipSlotType Slot, int Content)> Worn;
            public int[] Lent;

            public static Numbers Of(OwnedCharacterData who)
            {
                var p = who.Parameter;
                return new Numbers { Id = who.characterStatusId, Job = who.JobId, Level = p.AddtionalLevel, Exp = who.AdditionalExp, Hp = p.CurrentHP, Mp = p.CurrentMP,
                    More = Raised.Select(s => (int)PartyMembers.More(s).GetValue(p)).ToArray(), Worn = PartyMembers.Worn(who).Select(w => (w.Slot, w.Item.ContentId)).ToList() };
            }

            public void Back()
            {
                if (PartyRecords.Of(Id) is not { } who) return;
                var p = who.Parameter;
                for (int k = 0; k < Raised.Length; k++) PartyMembers.More(Raised[k]).SetValue(p, More[k]);
                p.AddtionalLevel = Level;
                who.AdditionalExp = Exp;
                Turn(who, Job);
                Undress(who);
                foreach (int c in Lent.Where(c => c != 0 && !Bare(c))) new OwnedItemClient().RemoveOwnedItem(c, 1);
                foreach (var (slot, content) in Worn) Wear(who, slot, content);
                who.UpdateParameter();
                (p.CurrentHP, p.CurrentMP) = (Hp, Mp);
            }
        }

        static Before before;

        static string Fighters(string[] a)
        {
            Together();
            var places = PartyRecords.Places();
            var corps = UserDataManager.Instance().GetCorpsListClone();
            var was = new Before { Seats = places.Select((id, seat) => (id, seat, corps[seat].Id)).Where(s => s.id != 0).ToList() };
            var stay = a[0] switch
            {
                "only" => places.Where(id => id == int.Parse(a[1])).ToList(),
                "without" => places.Where(id => id != 0 && id != int.Parse(a[1])).ToList(),
                _ => new List<int>(),
            };
            if (a[0] == "new")
                foreach (var g in a.Skip(1).Select(t => t.Split(':')))
                {
                    int id = int.Parse(g[0]);
                    var who = Record(id, out _);
                    var kept = Numbers.Of(who);
                    kept.Lent = g[2] == "" ? Array.Empty<int>() : g[2].Split(',').Select(int.Parse).ToArray();
                    was.Guests.Add(kept);
                    Renew(who);
                    Turn(who, int.Parse(g[1]));
                    Undress(who);
                    Put(who, kept.Lent);
                    stay.Add(id);
                }
            if (stay.Count == 0) return "error: none of them is here; the fight is everybody's";
            before = was;
            foreach (int id in places.Where(id => id != 0 && !stay.Contains(id))) Corps.RemoveMemberFromCorps(id);
            if (a[0] == "new") for (int k = 0; k < stay.Count; k++) Corps.AddMemberToCorps(stay[k], k, was.Seats.Count > k ? was.Seats[k].Row : CorpsId.Front);
            if (a[0] != "without") foreach (int id in stay) { Cure(id); Refill(PartyRecords.Of(id)); }
            return "fighting: " + string.Join("; ", stay.Select(id => Tell(PartyRecords.Of(id))));
        }

        // whoever stood aside is back in their place
        static void Together() => Together(false);

        static string Together(bool say)
        {
            if (before == null) return say ? "nobody stands aside" : null;
            var was = before;
            before = null;
            foreach (int id in PartyRecords.Places().Where(id => id != 0)) Corps.RemoveMemberFromCorps(id);
            foreach (var g in was.Guests) g.Back();
            foreach (var (id, seat, row) in was.Seats) Corps.AddMemberToCorps(id, seat, row);
            Kit.Info("[kit] members together again: " + string.Join(" ", PartyRecords.Places()));
            return say ? State() : null;
        }

        static void Cure(int id)
        {
            // the list itself: the command that removes one also looks for the person on the field, and fails without them
            PartyRecords.Of(id)?.Parameter?.CurrentConditionList?.Clear();
        }

        // the names of the game's two records of one person are one message
        static bool SameName(OwnedCharacterData a, OwnedCharacterData b) => a.characterStatus?.MesIdName == b.characterStatus?.MesIdName;

        static OwnedCharacterData Record(int id, out bool met)
        {
            met = PartyRecords.Of(id) != null;
            if (!met) Corps.UnlockCharacter(id);
            return PartyRecords.Of(id) ?? throw new ArgumentException($"no character {id}");
        }

        // the numbers of the game's own record again: nothing gained since
        static void Renew(OwnedCharacterData who)
        {
            var p = who.Parameter;
            foreach (var stat in Raised) More(stat).SetValue(p, 0);
            p.AddtionalLevel = p.BaseLevel;       // (the game's own level is this one alone: a new character's is their record's)
            who.AdditionalExp = 0;
            who.UpdateParameter();
            Refill(who);
        }

        static void Refill(OwnedCharacterData who)
        {
            who.Parameter.CurrentHP = who.Parameter.ConfirmedMaxHp();
            who.Parameter.CurrentMP = who.Parameter.ConfirmedMaxMp();
        }

        // `to` as far as `from` is, though they start from other records
        static void Follow(OwnedCharacterData to, OwnedCharacterData from)
        {
            var (p, q) = (to.Parameter, from.Parameter);
            foreach (var stat in Raised) More(stat).SetValue(p, (int)Own(stat).GetValue(q) + (int)More(stat).GetValue(q) - (int)Own(stat).GetValue(p));
            p.AddtionalLevel = q.AddtionalLevel;
            to.AdditionalExp = from.CurrentExp - (to.CurrentExp - to.AdditionalExp);
            to.UpdateParameter();
            p.CurrentHP = Math.Min(q.CurrentHP, p.ConfirmedMaxHp());
            p.CurrentMP = Math.Min(q.CurrentMP, p.ConfirmedMaxMp());
        }

        static System.Reflection.PropertyInfo Own(string stat) => AccessTools.Property(typeof(Last.Data.CharacterParameterBase), "Base" + stat);
        static System.Reflection.PropertyInfo More(string stat) => AccessTools.Property(typeof(Last.Data.PlayerCharacterParameter), "Addtional" + stat);

        // New gear on, what was worn is gone.
        static void Dress(OwnedCharacterData who, int[] gear)
        {
            var worn = Worn(who).Select(w => w.Item.ContentId).ToList();
            Undress(who);
            foreach (int content in worn) if (!Bare(content)) new OwnedItemClient().RemoveOwnedItem(content, 1);
            Put(who, gear);
        }

        static void Undress(OwnedCharacterData who) => new OwnedCharacterClient().RemoveAllEquip(who.Id);        // (into the bag)

        // new pieces on, by slot
        static void Put(OwnedCharacterData who, int[] gear)
        {
            for (int k = 0; k < gear.Length; k++)
            {
                if (gear[k] == 0 || Bare(gear[k])) continue;
                new OwnedItemClient().AddOwnedItem(gear[k], 1);
                Wear(who, (EquipSlotType)(k + 1), gear[k]);
            }
            who.UpdateEquipParameter();
        }

        static void Wear(OwnedCharacterData who, EquipSlotType slot, int content)
        {
            if (UserDataManager.Instance().SearchOwnedItem(content) is { } item) new OwnedCharacterClient().SetEquip(who.Id, slot, item);
            who.UpdateEquipParameter();
        }

        // what a slot holds with nothing in it: the game's own "Empty" pieces, which are no item of the bag's
        static bool Bare(int content) => UserDataManager.Instance().SearchOwnedItem(content) is { IsRemoveItem: true };

        static IEnumerable<(EquipSlotType Slot, OwnedItemData Item)> Worn(OwnedCharacterData who)
        {
            if (who.EquipmentData is not { } worn) yield break;
            for (var slot = EquipSlotType.Slot1; slot <= EquipSlotType.Slot6; slot++)
                if (worn.ContainsKey(slot) && worn[slot] is { IsRemoveItem: false } item) yield return (slot, item);
        }

        static void Turn(OwnedCharacterData who, int job)
        {
            if (who.JobId == job) return;
            new UserDataClient().AddReleaseJob(job);
            new OwnedCharacterClient().SwitchJob(who.Id, job);
        }

        static int Job(string text)
        {
            var parts = text.Split('/', ':');
            return int.Parse(parts.Length == 3 && Bit(parts[1]) ? parts[2] : parts[0]);
        }

        static bool Bit(string hex) => SnesBattle.Switch(Convert.ToInt32(hex, 16));
        static int[] Contents(string[] a, int at) => a.Length > at ? a[at].Split(',').Select(int.Parse).ToArray() : Array.Empty<int>();

        static string Tell(OwnedCharacterData who)
        {
            var p = who.Parameter;
            int seat = PartyRecords.Places().IndexOf(who.characterStatusId);
            return $"{who.Name} (character {who.characterStatusId}, job {who.JobId}) {(seat < 0 ? "away" : $"place {seat}")}, level {p.ConfirmedLevel()}, exp {who.CurrentExp}, " +
                   $"HP {p.CurrentHP}/{p.ConfirmedMaxHp()}, MP {p.CurrentMP}/{p.ConfirmedMaxMp()}, " +
                   $"numbers {string.Join(" ", Raised.Skip(2).Take(5).Select(s => (int)Own(s).GetValue(p) + (int)More(s).GetValue(p)))}, " +
                   $"gear {string.Join(" ", Worn(who).Select(w => $"{(int)w.Slot}:{w.Item.ContentId}"))}, " +
                   $"commands {string.Join(" ", who.CommandList?.ToArray().Select(c => c?.Id ?? 0) ?? Array.Empty<int>())}, {who.OwnedAbilityList?.Count ?? 0} abilities";
        }

        static string State() => string.Join("\n", new[] { "members: places " + string.Join(" ", PartyRecords.Places()) }.Concat(PartyRecords.Met().Select(Tell)));
    }
}
#endif
