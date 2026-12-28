#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.User;
using Last.Defaine.User;
using Last.Entity.Field;
using Last.Interpreter;
using Last.Management;
using Last.Map;
using Corps = Last.Interpreter.Instructions.External.Corps;
using Character = Last.Interpreter.Instructions.External.Character;
using Native = Last.Interpreter.Instructions.SystemCall.Current;

namespace PrKit.Ff5
{
    // SysCall "KIT:member +ID" / "KIT:member -ID" (character status ids): the SNES's party command (event command B7) as the
    // SNES does it. There the party is four records, and joining or leaving only marks one present or absent, so:
    //   - Galuf and Krile are ONE record. "Krile joins" turns Galuf's into hers, with his level, jobs, abilities, gear, HP and
    //     place; from then on either name means her. The remaster has two characters: its own scenes take Galuf out first and
    //     let her join later. A mod may do it in one command with a full party, where the remaster gives a newcomer no place.
    //   - who comes back takes the place they left (the remaster's joins fill the first empty one);
    //   - nobody is healed or cured (the remaster's joins and departures do both);
    //   - whoever walks for the party (the player picks them) can be the one who leaves: the first one there stands in until
    //     they are back;
    //   - in a scene with the members' own figures, or one that changes the party, the first one there walks (the SNES's
    //     party is Bartz: event command B1 02), and the player's pick again after it. To the remaster "the party" and the own
    //     figure of whoever walks are one figure: a scene that sent Lenna aside took the party with her;
    //   - who takes over walking inside a script stands where the one before them stood (the remaster places the figures of
    //     those who are there when a script starts, and nobody else's: the party ended off the map);
    //   - joining when present and leaving when absent do nothing (the remaster throws for somebody it never met).
    public static class PartyPlaces
    {
        public const string Command = "KIT:member";
        const int Galuf = 3, Krile = 5;
        static readonly int[] NewGame = { 1, 2, Galuf, 4 };

        // The place each one left, for the way back; who walked for the party until they left, and who stands in for them
        // (0: nobody). Kept beside the save: a game can be saved in between.
        static readonly Dictionary<int, int> left = new();
        static int walked, standIn;
        static bool scene;          // a scene plays: the first one there walks
        static FieldEntity stood;   // the figure of who walked last, while nobody does (one leaves, then another joins)

        public static void Enable(Harmony h)
        {
            if (!Game.Require(PrGame.FF5)) return;
            HarnessFixture.Arranging = Arranging;
            SysCalls.Register(h, Command, (args, _) => { Answer(args); return 0; });
            Events.SnesEventPrHost.BeforeScript = Scene;
            Events.SnesEventPrHost.AfterEvent = SceneOver;
            Events.SnesEventPrHost.Walker = () => PartyRecords.Places().Find(who => who != 0);
            SaveSidecars.Add(h, "party", () => Events.SnesEventRunner.State == null ? null : Write(), Read, Fresh);
        }

        static void Answer(string[] args)
        {
            try { Kit.Info("[kit] " + Run(args)); }
            catch (Exception e) { Kit.Error($"[kit] {Command} {string.Join(" ", args)}: {e}"); }     // (each one: somebody is missing)
        }

        static string Write() => string.Join(" ", new[] { walked, standIn }.Concat(left.SelectMany(p => new[] { p.Key, p.Value })));

        static void Read(string text)
        {
            Fresh();
            var n = (text ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(x => int.TryParse(x, out int v) ? v : 0).ToArray();
            if (n.Length < 2) return;
            (walked, standIn) = (n[0], n[1]);
            for (int i = 2; i + 1 < n.Length; i += 2) left[n[i]] = n[i + 1];
        }

        static void Fresh() { left.Clear(); walked = standIn = 0; scene = false; }

        // Before a script of a port's event. Between two scripts the party's figure stands where the last one left it, so
        // whoever walks then can change; within one the remaster goes on with the figure it began with.
        static void Scene(Events.PrScriptBuilder script)
        {
            stood = null;
            if (scene) return;
            var places = PartyRecords.Places();
            int walks = Walks(places);
            bool own = walks != 0 && walks != places.Find(who => who != 0) && script.Puppets.Contains(-walks);
            if (!own && !script.Calls(Command)) return;
            scene = true;
            if (Walk(walks, places) is { Length: > 0 } did) Kit.Info($"[kit] {Command}: a scene, {walks} walked{did}");
        }

        static void SceneOver()
        {
            if (!scene) return;
            scene = false;
            var places = PartyRecords.Places();
            if (Walk(Walks(places), places) is { Length: > 0 } did) Kit.Info($"[kit] {Command}: the scene is over{did}");
        }

        static string Run(string[] args)
        {
            if (args.Length != 1 || args[0].Length < 2 || !int.TryParse(args[0].Substring(1), out int who)) return Command + ": +ID or -ID";
            // a game saved with an earlier port can have both of them there, on somebody else's place
            var places = PartyRecords.Places();
            if (places.Contains(Galuf) && places.Contains(Krile)) Native.SecededCharacter(Galuf, false);
            int walks = Walks(PartyRecords.Places());
            var before = Events.PartyFigure.Now() ?? stood;
            string did = args[0][0] == '+' ? Join(who) : Leave(who);
            did += Walk(walks, PartyRecords.Places());
            stood = Events.PartyFigure.Stand(before);
            return $"{Command} {args[0]}: {did}; party {string.Join(",", PartyRecords.Places())}";
        }

        static int Walks(List<int> places) => Events.PartyFigure.Walks(places);

        // After a change, was: who walked before it. The remaster picks somebody itself when that one leaves, but not while the
        // whole party is gone for a moment (one leaves, then another joins): at the script's end it then finds nobody in the
        // place it kept and throws, and its interpreter counts as busy from then on and takes no script again.
        static string Walk(int was, List<int> now)
        {
            if (was != 0 && was != standIn) walked = was;           // the player's own pick
            int walks = Walks(now), next = scene ? 0 : now.Find(who => who != 0 && Same(who, walked));
            if (next == 0 && !scene) next = walks;
            if (next == 0) next = now.Find(who => who != 0);
            if (next == 0) return "";                               // everybody left: whoever comes next
            standIn = Same(next, walked) ? 0 : next;
            if (next == was && next == walks) return "";
            Native.ChangePlayableCharacterCommon(next);
            return $", {next} walks";
        }

        // The remaster's calls look for whoever walks for the party, and throw when nobody stands in the place it kept: it is
        // the one at this place now, who is about to join
        static void WalkFrom(int at)
        {
            if (Walks(PartyRecords.Places()) == 0 && SaveMapManager.Instance?.SaveData is { } map) map.PlayableCharacterCorpsId = at;
        }

        static bool Same(int a, int b) => a == b || (a is Galuf or Krile && b is Galuf or Krile);

        static OwnedCharacterData Record(int who) => PartyRecords.Of(who);

        // Which of Galuf and Krile the shared record is now: the one with the party, else the one who was with it last (the
        // other's experience stands still)
        static int Holder(List<int> places)
        {
            if (places.Contains(Galuf)) return Galuf;
            if (places.Contains(Krile)) return Krile;
            return Record(Krile) is { } k && k.CurrentExp >= (Record(Galuf)?.CurrentExp ?? 0) ? Krile : Galuf;
        }

        internal static string Join(int who)
        {
            var places = PartyRecords.Places();
            if (who is Galuf or Krile)
            {
                int holder = Holder(places);
                if (who == Krile && holder == Galuf) return TakeOver(places);
                who = holder;
            }
            if (places.Contains(who)) return $"{who} is here";
            return Enter(who, left.TryGetValue(who, out int at) ? at : -1) ? $"{who} joins" : $"{who} finds no place";
        }

        internal static string Leave(int who)
        {
            var places = PartyRecords.Places();
            if (who is Galuf or Krile) who = Holder(places);
            int at = places.IndexOf(who);
            if (at < 0) return $"{who} isn't here";
            left[who] = at;
            Native.SecededCharacter(who, false);
            return $"{who} leaves";
        }

        // the place asked for if it is free, else the first that is (-1: none)
        static int Free(List<int> places, int at) => at >= 0 && at < places.Count && places[at] == 0 ? at : places.IndexOf(0);

        static bool Enter(int who, int at)
        {
            at = Free(PartyRecords.Places(), at);
            if (at < 0) return false;
            WalkFrom(at);
            Native.JoinCharacter(who, at, Row(who), Record(who) == null, true);
            return true;
        }

        // the row they stood in when they left (the remaster notes it; it throws for somebody never met: the front row)
        static CorpsId Row(int who) => Record(who) == null ? CorpsId.Front : Native.GetCorpsId(who);

        // Krile with everything of Galuf's, his place too (he can be away): the remaster's own call for it, which wants him
        // gone and her unknown
        static string TakeOver(List<int> places)
        {
            Corps.UnlockCharacter(Galuf);
            bool here = places.Contains(Galuf);
            int at = here ? places.IndexOf(Galuf) : Math.Max(0, Free(places, left.TryGetValue(Galuf, out int kept) ? kept : -1));
            if (here) Native.SecededCharacter(Galuf, false);
            var row = Native.GetCorpsId(Galuf);        // (the row he stood in, noted as he left)
            // with everybody else gone too he stands there meanwhile, in name only: somebody has to (WalkFrom)
            bool alone = Walks(PartyRecords.Places()) == 0;
            if (alone)
            {
                WalkFrom(at);
                Corps.AddMemberToCorps(Galuf, at, row);
            }
            Forget(Krile);
            Native.TakeOverStatusToKrile();
            if (alone) Corps.RemoveMemberFromCorps(Galuf);
            Native.JoinCharacter(Krile, at, row, true, true);
            if (Record(Galuf) is not { Parameter: { } his } galuf || Record(Krile) is not { Parameter: { } hers } krile) return "Krile joins";
            krile.OwnedMonsterId = galuf.OwnedMonsterId;
            hers.CurrentHP = Math.Min(his.CurrentHP, hers.ConfirmedMaxHp());
            hers.CurrentMP = Math.Min(his.CurrentMP, hers.ConfirmedMaxMp());
            if (his.CurrentConditionList != null)
                foreach (var c in his.CurrentConditionList.ToArray())
                    if (c != null) Character.AddCondition(krile.Id, c.ConditionType);
            return here ? "Krile takes Galuf's place" : "Krile joins in Galuf's stead";
        }

        // somebody the party never met again (a record from before: her abilities would add up with his)
        internal static void Forget(int who)
        {
            if (Record(who) is { } r) UserDataManager.Instance().OwnedCharacterList.Remove(r);
        }

        // Harness: a test case's party as play makes it: New Game's four, each in their place, then Krile in Galuf's stead,
        // then those who are away leave (their places are kept for them).
        static bool Arranging(IReadOnlyList<int> want)
        {
            Fresh();
            if (Record(Krile) != null)          // (with Galuf there the party has never met her)
            {
                if (PartyRecords.Places().Contains(Krile)) Native.SecededCharacter(Krile, false);
                Forget(Krile);
            }
            HarnessFixture.Put(NewGame);
            if (want.Contains(Krile)) TakeOver(PartyRecords.Places());
            foreach (int who in PartyRecords.Places().Where(w => w != 0 && !want.Contains(w)).ToList()) Leave(who);
            return want.SequenceEqual(PartyRecords.Places().Where(w => w != 0));
        }
    }
}
#endif
