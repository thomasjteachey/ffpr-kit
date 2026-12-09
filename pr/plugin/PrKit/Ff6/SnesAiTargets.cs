using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Battle.Function;

namespace PrKit.Ff6
{
    // SnesAiHost, part 3: a script's targets are the act's targets. The SNES's F1 (and a counter's
    // "previous attacker", F1 45) sets the targets outright; the spell's targeting byte only says how many it
    // may take. The PR widens an act whose ability has an "all of a side" range (4) to that whole side, even
    // when CreateActData was given one unit: a mod's Bomb countering a Fight (F1 45 / Exploder) blew up the whole
    // party instead of its attacker (a QA batch, 2026-11-28). So an act the host planned (its
    // targets came from the plan in CreateActData_Prefix) keeps only the units it was given, right after
    // CreateActData and after the PR's target extraction (TargetFunction.ExtractTarget /
    // CommonExtractTarget), while any of them is still there, or, when the PR moved the act wholly to the
    // other side, while any of them stands. An attack its script gives no target is planned too where the
    // mod's data has the porter's targeting bytes (SnesAi.DefaultTargets). Acts with no plan (the PR's own
    // picks, a muddled unit's, a mod without those bytes) are left alone.
    public static partial class SnesAiHost
    {
        [ThreadStatic] static Il2CppReferenceArray<BattleUnitData> plannedTargets;
        static readonly Dictionary<IntPtr, HashSet<IntPtr>> keptTargets = new Dictionary<IntPtr, HashSet<IntPtr>>();
        static readonly Dictionary<IntPtr, BattleUnitData[]> keptUnits = new Dictionary<IntPtr, BattleUnitData[]>();
        static int keptSerial = -1;
        public static int TargetsKept;   // self-tests and the log: acts narrowed back to the script's targets

        internal static void PatchTargets(Harmony h)
        {
            var cad = AccessTools.Method(typeof(ActSelectEnemy), "CreateActData") ?? throw new MissingMethodException("ActSelectEnemy.CreateActData");
            h.Patch(cad, postfix: new HarmonyMethod(typeof(SnesAiHost), nameof(CreateActData_Postfix)) { priority = Priority.Last });
            foreach (var name in new[] { "ExtractTarget", "CommonExtractTarget", "UniqueExtractTarget" })
            {
                var m = AccessTools.Method(typeof(TargetFunction), name);
                if (m != null) h.Patch(m, postfix: new HarmonyMethod(typeof(SnesAiHost), nameof(Extract_Postfix)));
                else Log($": TargetFunction.{name} not found (a script's targets may widen there)");
            }
        }

        public static void CreateActData_Postfix(ActSelectEnemy __instance, int __0, BattleActData __result)
        {
            var given = plannedTargets;
            plannedTargets = null;
            try
            {
                if (!Active || given == null || given.Length == 0 || __result == null) return;
                var me = __instance?.BattleUnitData;
                if (me != null && me.IsConfusion(false) && !me.IsDenialConfusionTarget()) return;   // the PR's muddled pick
                if (keptSerial != battleSerial || keptTargets.Count > 64)
                {
                    keptTargets.Clear();
                    keptUnits.Clear();
                    keptSerial = battleSerial;
                }
                var keep = new HashSet<IntPtr>();
                foreach (var u in given) if (u != null) keep.Add(u.Pointer);
                if (keep.Count == 0) return;
                keptTargets[__result.Pointer] = keep;
                keptUnits[__result.Pointer] = given.Where(u => u != null).ToArray();
                Narrow(__result, "CreateActData", __0);
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-kept-targets", e); }
        }

        public static void Extract_Postfix(BattleActData __0, BattleActData __result)
        {
            try
            {
                if (keptTargets.Count == 0) return;
                if (__result != null) Narrow(__result, "ExtractTarget", -1);
                if (__0 != null && (__result == null || __0.Pointer != __result.Pointer)) Narrow(__0, "ExtractTarget", -1);
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-kept-extract", e); }
        }

        static void Narrow(BattleActData act, string where, int ability)
        {
            if (!keptTargets.TryGetValue(act.Pointer, out var keep)) return;
            var now = act.TargetUnitDatas;
            if (now == null || now.Length == 0) return;
            var all = now.Where(u => u != null).ToList();
            var kept = all.Where(u => keep.Contains(u.Pointer)).ToList();
            if (kept.Count == all.Count) return;
            if (kept.Count == 0)
            {
                // the PR moved the act wholly to the other side (an ability range read from the PR's side: a mod's
                // Number 128's HasteX on the party, 2026-11-29): the script's own targets still standing. Any other
                // pick with none of its own (they died, or the PR couldn't take them) stands.
                if (!keptUnits.TryGetValue(act.Pointer, out var mine)) return;
                static bool Enemy(BattleUnitData u) => u.TryCast<BattleEnemyData>() != null;
                bool mineEnemies = mine.All(Enemy), mineParty = !mine.Any(Enemy);
                bool otherSide = mineEnemies ? !all.Any(Enemy) : mineParty && all.All(Enemy);
                if (!otherSide) return;
                kept = mine.Where(u => !IsDead(u)).ToList();
                if (kept.Count == 0) return;
            }
            act.ChangeTargetUnits(new Il2CppReferenceArray<BattleUnitData>(kept.ToArray()));
            TargetsKept++;
            if (Verbose) Log($": act{(ability >= 0 ? $" (ability {ability})" : "")} kept to its script's {kept.Count} target(s), not {all.Count} ({where})");
        }
    }
}
