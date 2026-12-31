using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.Master;
using Last.Data.User;
using Last.Management;
using Last.Map;
using SysCall = Last.Interpreter.Instructions.SystemCall.Current;

namespace PrKit.Ff6
{
    // Natural magic when a mod moves it. In the SNES a character learns spells from its natural-magic list as it joins
    // and levels; a randomizer that gives the lists to others (a randomizer's natural-magic flags) has the kit's
    // port write them as type-1 learning rows on each learner's job (port_spells). But the PR also builds spells into
    // its characters outside that table: Terra is created knowing Cure and Fire, Celes Blizzard (BuiltIn). Recruit
    // (a first recruit, at its final level) leaves a character knowing its natural magic up to that level and what the
    // mod grants everyone, nothing else; RepairBuiltIns un-learns a built-in spell nothing in the seed teaches (saves
    // recruited before a fix). Moved into the kit from a mod's spell code (2026-11-21).
    public static class SnesNaturalMagic
    {
        public const int First = 31, Last = 84;   // the PR's spells (white 31-39, black 40-63, gray 64-84)
        public static string Tag = "[kit]";

        // the spells the PR builds into a character (status id) outside its learning rows
        public static readonly Dictionary<int, int[]> BuiltIn = new Dictionary<int, int[]>
        {
            [1] = new[] { 31, 40 },   // Terra: Cure, Fire
            [7] = new[] { 41 },       // Celes: Blizzard
        };

        static Func<bool> active;

        // For a port whose natural magic stays with Terra and Celes: what the PR builds into them goes with a scene's first
        // change of map (a new game's opening, or a save from before) and as they first join, unless the mod's own list
        // has it by that level or an owned esper or any gear teaches it. (A mod that hands the lists to others
        // settles its recruits itself: Recruit.) And whoever joins, or is in the roster of a save, knows their own list up to
        // their level, as on the SNES: the PR raises a first join from level 1 and learns only the levels above it, so a
        // spell listed at level 1 was never learned. The port's rows hold the whole list; one from before 2026-12-31 has no row
        // for a spell of level 1, so a Terra with other rows keeps Cure.
        public static bool Apply(Harmony harmony, string tag, Func<bool> isActive = null)
        {
            Tag = tag;
            active = isActive;
            return new HookGroup(harmony, typeof(SnesNaturalMagic), "natural magic")
                .Add(typeof(SysCall), "CorrectLevel", postfix: nameof(Joined)).Apply().Success
                & MapTransitions.Register(harmony, BeforeMap);
        }

        // (UserDataManager.InitializeOwnedCharacter, where a new game makes its characters, is inlined: a hook never runs)
        static (LoadData, bool, bool, System.Action)? BeforeMap(int from, LoadData to, bool skipFade, bool skipBgm)
        {
            if (active != null && !active()) return null;
            RepairBuiltIns(_ => true, c => WithCure(c, Natural(c, c.Parameter.ConfirmedLevel(), out bool learner, out bool cureRow), learner, cureRow), null);
            try
            {
                var roster = UserDataManager.Instance()?.GetOwnedCharactersClone(false);
                if (roster != null) foreach (var c in roster) if (c?.Parameter != null) TeachOwn(c, c.Parameter.ConfirmedLevel());
            }
            catch (Exception e) { Hooks.WarnOnce("natural-magic-roster", e); }
            return null;
        }

        static HashSet<int> WithCure(OwnedCharacterData c, HashSet<int> natural, bool learner, bool cureRow)
        {
            if (learner && !cureRow && c.characterStatusId == 1) natural.Add(31);
            return natural;
        }

        public static void Joined(int characterStatusId, bool isFirstTimeJoin) { if (isFirstTimeJoin) Settle(characterStatusId); }

        static void Settle(int id)
        {
            if (active != null && !active()) return;
            try
            {
                var c = StartSkills.Owned().FirstOrDefault(x => x.characterStatusId == id);
                if (c?.Parameter == null || c.OwnedAbilityList == null) return;
                int level = c.Parameter.ConfirmedLevel();
                if (BuiltIn.TryGetValue(id, out var builtIn))
                {
                    var natural = WithCure(c, Natural(c, level, out bool learner, out bool cureRow), learner, cureRow);
                    var dropped = StartSkills.Forget(c, spell => builtIn.Contains(spell) && !natural.Contains(spell));
                    if (dropped.Count > 0) Kit.Info($"{Tag} natural magic: character {id} at level {level} doesn't know [{string.Join(" ", dropped)}] yet");
                }
                TeachOwn(c, level);
            }
            catch (Exception e) { Hooks.WarnOnce("natural-magic", e); }
        }

        // the spells of a character's own list they should know by now and don't
        static void TeachOwn(OwnedCharacterData c, int level)
        {
            if (c.OwnedAbilityList == null || !Learners().Contains(c.JobId)) return;
            var taught = Natural(c, level).Where(spell => !StartSkills.Knows(c, spell)).OrderBy(x => x).ToList();
            taught.RemoveAll(spell => !StartSkills.Teach(c, spell));
            if (taught.Count > 0) Kit.Info($"{Tag} natural magic: character {c.characterStatusId} at level {level} learned [{string.Join(" ", taught)}]");
        }

        static HashSet<int> learners;

        // the jobs with spells of their own (read once: the port's rows don't change while the game runs)
        static HashSet<int> Learners()
        {
            var rows = MasterManager.Instance?.GetList<Learning>();
            if (learners != null || rows == null) return learners ?? new HashSet<int>();
            var jobs = new HashSet<int>();
            foreach (var kv in rows) if (kv.Value != null && kv.Value.TypeId == 1) jobs.Add(kv.Value.JobId);
            return rows.Count == 0 ? jobs : learners = jobs;
        }

        public static bool IsSpell(int id) => id >= First && id <= Last;

        // a character's natural magic up to `level`: the type-1 learning rows on its job (spells)
        public static HashSet<int> Natural(OwnedCharacterData c, int level) => Natural(c, level, out _, out _);

        // ... and whether it has such rows at all, and a Cure row among them
        public static HashSet<int> Natural(OwnedCharacterData c, int level, out bool learner, out bool cureRow)
        {
            var set = new HashSet<int>();
            learner = cureRow = false;
            var mm = MasterManager.Instance;
            if (c == null || mm == null) return set;
            foreach (var kv in mm.GetList<Learning>())
            {
                var l = kv.Value;
                if (l == null || l.TypeId != 1 || l.JobId != c.JobId) continue;
                var content = mm.GetData<Content>(l.ContentId);
                if (content == null || content.TypeId != 4 || !IsSpell(content.TypeValue)) continue;
                learner = true;
                if (content.TypeValue == 31) cureRow = true;
                if (l.Value1 <= level) set.Add(content.TypeValue);
            }
            return set;
        }

        // a first recruit at `level`: knows `natural` (and keeps `granted`), no other spells
        public static string Recruit(OwnedCharacterData c, int level, HashSet<int> natural, HashSet<int> granted)
        {
            if (c == null || c.OwnedAbilityList == null) return "";
            var keep = new HashSet<int>(natural);
            if (granted != null) keep.UnionWith(granted);
            // any skill level, in either copy (StartSkills: the Abilities menu shows the dictionary's too)
            var dropped = StartSkills.Forget(c, id => IsSpell(id) && !keep.Contains(id));
            var taught = new List<int>();
            foreach (var id in natural.OrderBy(x => x))
                if (!StartSkills.Knows(c, id) && StartSkills.Teach(c, id)) taught.Add(id);
            if (dropped.Count == 0 && taught.Count == 0) return "";
            var what = $"character {c.characterStatusId} at level {level}: spells un-learned [{string.Join(" ", dropped)}] (not its natural magic), learned [{string.Join(" ", taught)}]";
            Kit.Info($"{Tag} natural magic: " + what);
            return what;
        }

        // Owned characters already recruited (isRecruited): a built-in spell nothing could have taught goes. Kept when
        // its natural magic gives it by its level (natural), an owned esper or any gear teaches it, or the mod grants it
        // (granted, asked only when needed): the PR doesn't record where a spell came from.
        public static string RepairBuiltIns(Func<int, bool> isRecruited, Func<OwnedCharacterData, HashSet<int>> natural,
                                            Func<HashSet<int>> granted)
        {
            var udm = UserDataManager.Instance();
            var owned = udm?.OwnedCharacterList;
            if (owned == null) return "";
            var mm = MasterManager.Instance;
            HashSet<int> espers = null, gear = null, grant = null;
            var done = new List<string>();
            foreach (var c in owned)
            {
                if (c == null || !BuiltIn.TryGetValue(c.characterStatusId, out var builtIn) || !isRecruited(c.characterStatusId) ||
                    c.OwnedAbilityList == null) continue;
                HashSet<int> nat = null;
                foreach (var id in builtIn)
                {
                    if (StartSkills.Level(c, id) <= 0) continue;
                    if (espers == null)
                    {
                        espers = new HashSet<int>(); gear = new HashSet<int>();
                        var stones = udm.OwnedMagicStoneList;
                        foreach (var kv in mm.GetList<Learning>())
                        {
                            var l = kv.Value;
                            if (l == null || (l.TypeId != 2 && l.TypeId != 4)) continue;
                            var content = mm.GetData<Content>(l.ContentId);
                            if (content == null || content.TypeId != 4) continue;
                            if (l.TypeId == 4) gear.Add(content.TypeValue);
                            else if (stones != null && stones.Contains(l.Value1)) espers.Add(content.TypeValue);
                        }
                        grant = granted?.Invoke() ?? new HashSet<int>();
                    }
                    nat ??= natural(c);
                    if (nat.Contains(id) || espers.Contains(id) || gear.Contains(id) || grant.Contains(id)) continue;
                    StartSkills.Forget(c, id);
                    done.Add($"{c.characterStatusId}:{id}");
                }
            }
            if (done.Count == 0) return "";
            var what = string.Join(" ", done);
            Kit.Info($"{Tag} natural magic: built-in spells nothing in the seed teaches un-learned ({what})");
            return what;
        }
    }
}
