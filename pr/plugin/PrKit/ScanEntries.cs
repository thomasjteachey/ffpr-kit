#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Data.Master;
using Last.Management;
using Last.Systems;
using Counts = Il2CppSystem.Collections.Generic.Dictionary<int, int>;

namespace PrKit
{
    // A monster that was scanned stands in the bestiary, with no win yet (in the game only a win puts it there), and the scan
    // says so after what it tells. A port's combat.json asks for it:
    //   "scan_entries": {"never": [<monster>..], "says": "<message>"}
    // never: monsters whose scan leaves the bestiary as it is. Harness: `scanentries`.
    public static class ScanEntries
    {
        public const string Setting = "scan_entries";

        static readonly PortRule rule = new PortRule("scan entries", Setting);
        static readonly HashSet<int> never = new HashSet<int>();
        static string says = "";
        static string last = "none yet";

        public static string State => rule.State;

        public static void Start(Harmony h) => rule.Start(() =>
        {
            if (CombatRules.PortSetting(Setting) is not { ValueKind: JsonValueKind.Object } data) return $"{Setting} is no object";
            never.Clear();
            if (data.TryGetProperty("never", out var list)) never.UnionWith(list.EnumerateArray().Select(x => x.GetInt32()));
            if (data.TryGetProperty("says", out var key)) says = key.GetString();
            Harness.Register("scanentries", (a, tick) =>
            {
                foreach (var id in a) if (int.TryParse(id, out int monster)) Enter(monster);
                return $"scan entries: last {last}; {PictureBookSaveManager.Instance()?.SaveData?.MonsterDefeats?.Count ?? -1} monsters in the bestiary";
            }, "scanentries [monster..]: what the last scan put into the bestiary, and how many monsters stand there; monsters named are entered as by a scan");
            var report = new HookGroup(h, typeof(ScanEntries), "scan entries")
                .Add(typeof(ScanBattleFunction), "AddDisplayMessages", postfix: nameof(Messages_Postfix)).Apply();
            return report.Success ? null : report.ToString();
        });

        // a scan that worked has just put its lines together
        public static void Messages_Postfix(ScanBattleFunction __instance)
        {
            try
            {
                var target = __instance.battleActData?.TargetUnitDatas?.FirstOrDefault()?.TryCast<BattleEnemyData>()?.GetMonster();
                if (target == null) return;
                last = $"monster {target.Id}: " + (never.Contains(target.Id) ? "never" : Enter(target.Id) ? "entered" : "there already");
                if (last.EndsWith("entered") && says != "") __instance.displayMesIdList?.Add(GameText.Get(says));
                Kit.Info($"[scan] {last}");
            }
            catch (Exception e) { Hooks.WarnOnce("scan entries", e); }
        }

        // the game's count of a monster's kind stops with an error where the bestiary has no page for it
        static bool HasPage(int monster)
        {
            var pages = Master.All<PictureBook>();
            if (pages == null) return false;
            foreach (var p in pages)
                if (p.Value.MonsterId == monster) return true;
            return false;
        }

        static bool Enter(int monster)
        {
            var book = PictureBookSaveManager.Instance();
            var there = book?.SaveData?.MonsterDefeats;
            if (there == null || !HasPage(monster)) return false;
            var one = new Counts();
            one.Add(monster, 0);
            var entries = PictureBookUtility.GetGroupCounts(one);     // a kind of monster has one entry
            bool found = false;
            foreach (var entry in entries) found |= !there.ContainsKey(entry.Key);
            if (!found) return false;
            foreach (var entry in entries) if (!there.ContainsKey(entry.Key)) there.Add(entry.Key, entry.Value);
            book.Save();
            return true;
        }
    }
}
#endif
