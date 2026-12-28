#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Management;
using UnityEngine;

namespace PrKit
{
    // SysCall "KIT:teach <character>[,<character> ...] <ability> [<ability> ...]": these characters (character_status ids)
    // know those spells from now on, whoever is with the party. An SNES event writes a spell into a list that belongs to
    // a character or two (FF IV's E2), and the list is there whether they are in the party, gone, or still to come; the
    // PR keeps a character's spells with the character. So the kit keeps what was taught (a save sidecar, "taught") and
    // gives it to a character who hasn't got it, when they are the player's. Harness: `taught`.
    // (KIT:learn, LearnAbility, is for games with jobs: abilities every character gets.)
    public static class TaughtSpells
    {
        public const string Command = "KIT:teach", SidecarName = "taught";

        static readonly SortedDictionary<int, SortedSet<int>> taught = new SortedDictionary<int, SortedSet<int>>();
        static readonly HashSet<(int, int)> refused = new HashSet<(int, int)>();
        static bool enabled;
        static float looked;

        public static void Enable(Harmony h, Func<bool> active)
        {
            if (enabled) return;
            enabled = true;
            SysCalls.Register(h, Command, (args, mc) =>
            {
                if (mc == null || mc.IsFirstClock()) Teach(args);
                return 0;
            }, active);
            SaveSidecars.Add(h, SidecarName, Write, Read, () => taught.Clear());
            Harness.Register("taught", _ => $"taught: {(taught.Count == 0 ? "none" : Write())}", "taught: the spells KIT:teach gave, by character");
        }

        static void Teach(string[] args)
        {
            if (args.Length < 2) return;
            foreach (var who in Numbers(args[0]))
                foreach (var ability in args.Skip(1).SelectMany(Numbers))
                {
                    if (!taught.TryGetValue(who, out var known)) taught[who] = known = new SortedSet<int>();
                    known.Add(ability);
                }
            Give();
        }

        static IEnumerable<int> Numbers(string list) => list.Split(',').Where(s => int.TryParse(s, out _)).Select(int.Parse);

        // every frame: a character who joined since gets theirs
        public static void Tick()
        {
            if (taught.Count == 0 || Time.realtimeSinceStartup - looked < 1 || FieldMaps.Controller == null) return;
            Give();
        }

        static void Give()
        {
            looked = Time.realtimeSinceStartup;
            var owned = UserDataManager.Instance()?.OwnedCharacterList;
            if (owned == null) return;
            foreach (var c in owned)
            {
                if (c == null || !taught.TryGetValue(c.characterStatusId, out var spells)) continue;
                var known = HarnessFixture.Learned(c);
                foreach (var ability in spells)
                    if (!known.Contains(ability) && !refused.Contains((c.characterStatusId, ability)))
                    {
                        // (FF IV's own answer is no for a spell it has just added: the character's list tells)
                        bool ok = new OwnedCharacterClient().LearningAbility(c.Id, ability) || HarnessFixture.Learned(c).Contains(ability);
                        if (!ok) refused.Add((c.characterStatusId, ability));
                        Kit.Info($"[kit] {Command}: character {c.characterStatusId} learns {ability}{(ok ? "" : ": the game won't have it")}");
                    }
            }
        }

        // "<character>:<ability>,<ability> <character>:..."
        static string Write() => string.Join(" ", taught.Select(k => $"{k.Key}:{string.Join(",", k.Value)}"));

        static void Read(string text)
        {
            taught.Clear();
            foreach (var part in (text ?? "").Split(new[] { ' ', '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
            {
                int at = part.IndexOf(':');
                if (at > 0 && int.TryParse(part.Substring(0, at), out int who)) taught[who] = new SortedSet<int>(Numbers(part.Substring(at + 1)));
            }
        }
    }
}
#endif
