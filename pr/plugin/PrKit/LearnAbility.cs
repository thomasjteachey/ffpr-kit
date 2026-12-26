#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.User;
using Last.Management;
using Serial.Template.UI;

namespace PrKit
{
    // SysCall "KIT:learn <content> [<content> ...]": every owned character learns those job abilities (content.csv rows
    // of the abilities, as the game's learning table lists them), whatever their jobs' levels. The engine has no such
    // call: a character's job abilities follow its job levels (OwnedJobData: id, level, proficiency; the learning table
    // says which level teaches what), and OwnedCharacterClient.LearningAbility is the level-up list of games without jobs.
    // So the kit keeps its own list of taught abilities per character (a save sidecar, "learned").
    // The ability screen offers them where a game part answers "learned?" for the job system (FF V: Ff5/TaughtAbilities
    // adds them to JobInfomationData's CanEquipped and learned-id lists and sets a chosen one). UpdateList is watched,
    // read only, for `learned`.
    // Any kit plugin answers it (FeatureHost enables it at load): only a port's scripts write it.
    // A chain "a>b>c" teaches its first ability some owned character lacks (taught, or known by the game's own rules:
    // KnownByGame, a game part's answer, FF V's job levels), the last when all have them all: a progressive reward.
    // Every call writes the name of what it taught to the message key PickedNameKey, for the script's line after it
    // (Tag ITEM_N PickedNameKey).
    // Harness: `learned` the taught abilities, the ability screen's last drawn list and the equipped slots.
    public static partial class LearnAbility
    {
        public const string Command = "KIT:learn";
        public const string SidecarName = "learned";
        public const string PickedNameKey = "PRKIT_LEARN_PICKED";

        // a game's own "does this character know it?" (besides the kit's list): FF V's job levels
        public static Func<OwnedCharacterData, int, bool> KnownByGame;

        // characterStatusId -> taught content ids
        static readonly Dictionary<int, SortedSet<int>> taught = new Dictionary<int, SortedSet<int>>();
        static bool enabled;

        // a game whose own lists must count a taught ability as learned adds it here (its folder's PortHosts.cs)
        static partial void EnableForGame(Harmony h);

        public static void Enable(Harmony h)
        {
            if (enabled) return;
            enabled = true;
            SysCalls.Register(h, Command, (args, mc) => { Kit.Info("[kit] " + Run(args)); return 0; });
            SaveSidecars.Add(h, SidecarName, Write, Read, () => taught.Clear());
            Hooks.Patch(h, AccessTools.Method(typeof(AbilityChangeBaseController), "UpdateList"), typeof(LearnAbility),
                prefix: nameof(UpdateList_Prefix));
            EnableForGame(h);
            Harness.Register("learned", Show, "learned: the abilities KIT:learn taught (per character status id) and the " +
                "ability screen's last drawn list (character, contents)");
        }

        public static IReadOnlyCollection<int> Taught(int statusId) =>
            taught.TryGetValue(statusId, out var s) ? s : (IReadOnlyCollection<int>)Array.Empty<int>();

        // (a test: what the last case taught is not known to the next)
        public static void Forget() => taught.Clear();

        // what the call did: "KIT:learn 345: 1 new, 2 had; ..."
        public static string Run(string[] args)
        {
            var owned = UserDataManager.Instance()?.OwnedCharacterList?.ToArray().Where(c => c != null).ToList();
            if (owned == null || owned.Count == 0) return Command + ": no owned characters";
            var done = new List<string>();
            foreach (var token in args)
            {
                string a = token;
                if (a.Contains('>'))
                {
                    var chain = a.Split('>');
                    a = chain[chain.Length - 1];
                    foreach (var step in chain)
                        if (int.TryParse(step, out int sc) && owned.Any(c => !Has(c, sc))) { a = step; break; }
                    done.Add($"chain {token} -> {a}");
                }
                if (!int.TryParse(a, out int content) || content <= 0 || Master.Get<Last.Data.Master.Content>(content) == null)
                {
                    done.Add($"'{a}' is not a content id");
                    continue;
                }
                var name = Master.Get<Last.Data.Master.Content>(content)?.MesIdName;
                if (name != null) GameText.Set(PickedNameKey, GameText.Get(name) ?? name);
                done.Add($"{content}: " + string.Join(", ", owned.Select(c =>
                {
                    if (!taught.TryGetValue(c.characterStatusId, out var s)) taught[c.characterStatusId] = s = new SortedSet<int>();
                    return $"{c.characterStatusId} {(s.Add(content) ? "new" : "had")}";
                })));
            }
            return Command + " " + string.Join("; ", done);
        }

        // a party member knows the content (taught here or by the game's own rules): a tracker's "taken"
        public static bool KnownByAnyone(int content)
        {
            try
            {
                var list = UserDataManager.Instance()?.OwnedCharacterList;
                if (list == null) return false;
                foreach (var c in list.ToArray()) if (c != null && Has(c, content)) return true;
            }
            catch (Exception) { }
            return false;
        }

        static bool Has(OwnedCharacterData c, int content)
        {
            if (taught.TryGetValue(c.characterStatusId, out var s) && s.Contains(content)) return true;
            try { return KnownByGame?.Invoke(c, content) ?? false; }
            catch (Exception) { return false; }
        }

        // sidecar text: "status:content,content;status:..."
        static string Write() => taught.Count == 0 ? null :
            string.Join(";", taught.Where(kv => kv.Value.Count > 0).Select(kv => kv.Key + ":" + string.Join(",", kv.Value)));

        static void Read(string text)
        {
            taught.Clear();
            if (string.IsNullOrEmpty(text)) return;
            foreach (var part in text.Split(';', StringSplitOptions.RemoveEmptyEntries))
            {
                var kv = part.Split(':');
                if (kv.Length != 2 || !int.TryParse(kv[0], out int who)) continue;
                var s = new SortedSet<int>();
                foreach (var c in kv[1].Split(',', StringSplitOptions.RemoveEmptyEntries))
                    if (int.TryParse(c, out int id)) s.Add(id);
                taught[who] = s;
            }
        }

        // the ability screen's list as drawn (UpdateList: "Remove" first, then every job's abilities; the screen blanks
        // the rows the character's job levels don't reach): recorded for `learned`, unchanged
        static string lastDrawn = "none";
        public static void UpdateList_Prefix(AbilityChangeBaseController __instance,
            Il2CppSystem.Collections.Generic.IEnumerable<AbilityEquipData> dataList)
        {
            if (dataList == null || !TestRun.Running) return;
            var who = __instance.GetTargetCharacterData();
            taught.TryGetValue(who?.characterStatusId ?? -1, out var mine);
            var ids = new List<int>();
            var rows = new List<string>();
            foreach (var d in new Il2CppSystem.Collections.Generic.List<AbilityEquipData>(dataList))
            {
                if (d == null) continue;
                ids.Add(d.ContentId);
                if (mine != null && mine.Contains(d.ContentId)) rows.Add($"{d.ContentId}@{d.Job?.Id ?? 0}:{d.JobLevel}");
            }
            lastDrawn = $"{who?.characterStatusId ?? 0} {ids.Count} rows, taught rows (content@job:level) [{string.Join(",", rows)}]";
        }

        static string Show(string[] a)
        {
            var parts = taught.Select(kv => $"{kv.Key} [{string.Join(",", kv.Value)}]").ToList();
            // the equipped slots of the character on the ability screen (its controller loads with the main menu)
            string slots = "";
            foreach (var m in UnityEngine.Resources.FindObjectsOfTypeAll<AbilityChangeBaseController>())
            {
                var who = m?.GetTargetCharacterData();
                var cur = who == null ? null : m.GetCurrentAbility(who);
                if (cur == null) continue;
                slots = $"; {who.characterStatusId} equips [{string.Join(",", cur.Where(d => d != null).Select(d => d.ContentId))}]" +
                    (m.gameObject.activeInHierarchy ? "" : " (screen hidden)");
                if (m.gameObject.activeInHierarchy) break;
            }
            // the characters' own ability lists (ability ids, skill levels below 100 after a slash)
            var own = UserDataManager.Instance()?.OwnedCharacterList?.ToArray().Where(c => c?.OwnedAbilityList != null)
                .Select(c => $"{c.characterStatusId} [{string.Join(",", c.OwnedAbilityList.ToArray().Where(x => x?.Ability != null).Select(x => x.Ability.Id + (x.SkillLevel < 100 ? "/" + x.SkillLevel : "")))}]");
            return $"learned: taught {(parts.Count == 0 ? "none" : string.Join("; ", parts))}; list drawn {lastDrawn}{slots}; " +
                $"own {(own == null ? "none" : string.Join("; ", own))}";
        }
    }
}
#endif
