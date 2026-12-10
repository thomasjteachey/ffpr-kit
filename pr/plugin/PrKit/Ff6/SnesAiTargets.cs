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
    // when CreateActData was given one unit: the mod's Bomb countering a Fight (F1 45 / Exploder) blew up the whole
    // party instead of its attacker (batch mod-bomb-exploder, 2026-11-28). So an act the host planned (its
    // targets came from the plan in CreateActData_Prefix) keeps only the units it was given, right after
    // CreateActData and after the PR's target extraction (TargetFunction.ExtractTarget /
    // CommonExtractTarget), while any of them is still there, or, when the PR moved the act wholly to the
    // other side, while any of them stands. An attack its script gives no target is planned too where the
    // mod's data has the porter's targeting bytes (SnesAi.DefaultTargets). Acts with no plan (the PR's own
    // picks, a muddled unit's, a mod without those bytes) are left alone.
    public static partial class SnesAiHost
    {
        // Keyed by the act's address, which the game reuses once the act is collected: each entry also names the
        // attacker it was made for and the battle it was made in, and is dropped when either no longer matches.
        // 2026-12-10 Deck: a preemptive battle had no enemy act yet, so the previous battle's entries were still
        // here; a party member's second strike reused an old enemy act's address, its monster had died, and the
        // "moved to the other side" rule below put back that enemy's target, a party member of the earlier
        // battle (the throw then waited on a sprite that no longer exists).
        [ThreadStatic] static Il2CppReferenceArray<BattleUnitData> plannedTargets;
        static readonly Dictionary<IntPtr, HashSet<IntPtr>> keptTargets = new Dictionary<IntPtr, HashSet<IntPtr>>();
        static readonly Dictionary<IntPtr, BattleUnitData[]> keptUnits = new Dictionary<IntPtr, BattleUnitData[]>();
        static readonly Dictionary<IntPtr, IntPtr> keptAttacker = new Dictionary<IntPtr, IntPtr>();
        static int keptSerial = -1;
        public static int StaleKeptDropped;   // self-tests and the log: entries dropped for another act or battle

        // a new battle: nothing planned or kept in the last one applies (Create_Postfix)
        static void ClearKept()
        {
            keptTargets.Clear();
            keptUnits.Clear();
            keptAttacker.Clear();
            keptSerial = battleSerial;
        }

        static void DropKept(IntPtr act)
        {
            keptTargets.Remove(act);
            keptUnits.Remove(act);
            keptAttacker.Remove(act);
            StaleKeptDropped++;
        }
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
            Harness.Register("aikept", KeptCommand, "aikept [stash p<N> | plant [nocheck]]: stash a party member and a monster " +
                "of this battle; in a later one, give the next party act the stashed monster's kept targets, as when " +
                "it reuses an earlier battle's enemy act address (nocheck: no attacker or this-battle check)");
        }

        // test only (aikept): the address-reuse case without waiting for the GC to hand an old address back
        static BattleUnitData stashedAlly, stashedFoe;
        static bool plantNext, reuseCheck = true;

        static string KeptCommand(string[] a)
        {
            if (a.Length >= 2 && a[0] == "stash" && a[1].StartsWith("p") && int.TryParse(a[1].Substring(1), out int n))
            {
                var battle = BattlePlugManager.Instance();
                var party = battle?.GetPlayerUnits();
                var foes = battle?.GetEnemyUnits();
                if (party == null || n >= party.Length || party[n] == null) return $"error: no party member {n}";
                if (foes == null || foes.Length == 0 || foes[0] == null) return "error: no monster";
                stashedAlly = party[n];
                stashedFoe = foes[0];
                return $"aikept: stashed party member {n} and monster 0 of battle {battleSerial}";
            }
            if (a.Length >= 1 && a[0] == "plant")
            {
                if (stashedAlly == null) return "error: nothing stashed (aikept stash p<N> first)";
                plantNext = true;
                reuseCheck = !(a.Length >= 2 && a[1] == "nocheck");
                return $"aikept: the next party act gets the stashed monster's kept targets (check {(reuseCheck ? "on" : "off")})";
            }
            return $"aikept: battle {battleSerial}, {keptTargets.Count} kept, {TargetsKept} narrowed, {StaleKeptDropped} dropped, " +
                   $"plant {(plantNext ? "waiting" : "none")}, check {(reuseCheck ? "on" : "off")}";
        }

        static void Plant(BattleActData act)
        {
            if (!plantNext || act?.AttackUnitData?.TryCast<BattlePlayerData>() == null) return;
            plantNext = false;
            keptTargets[act.Pointer] = new HashSet<IntPtr> { stashedAlly.Pointer };
            keptUnits[act.Pointer] = new[] { stashedAlly };
            keptAttacker[act.Pointer] = stashedFoe.Pointer;
            keptSerial = battleSerial;
            Log(": aikept planted an earlier battle's enemy act entry on a party act");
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
                if (keptSerial != battleSerial || keptTargets.Count > 64) ClearKept();
                var keep = new HashSet<IntPtr>();
                foreach (var u in given) if (u != null) keep.Add(u.Pointer);
                if (keep.Count == 0 || me == null) return;
                keptTargets[__result.Pointer] = keep;
                keptUnits[__result.Pointer] = given.Where(u => u != null).ToArray();
                keptAttacker[__result.Pointer] = me.Pointer;
                Narrow(__result, "CreateActData", __0);
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-kept-targets", e); }
        }

        public static void Extract_Postfix(BattleActData __0, BattleActData __result)
        {
            try
            {
                if (plantNext) Plant(__result ?? __0);
                if (keptTargets.Count == 0) return;
                if (keptSerial != battleSerial) { ClearKept(); return; }
                if (__result != null) Narrow(__result, "ExtractTarget", -1);
                if (__0 != null && (__result == null || __0.Pointer != __result.Pointer)) Narrow(__0, "ExtractTarget", -1);
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-kept-extract", e); }
        }

        static void Narrow(BattleActData act, string where, int ability)
        {
            if (!keptTargets.TryGetValue(act.Pointer, out var keep)) return;
            // the address now holds another act (another attacker's, a party member's): its entry is gone
            if (reuseCheck && (!keptAttacker.TryGetValue(act.Pointer, out var attacker) || act.AttackUnitData == null ||
                act.AttackUnitData.Pointer != attacker))
            {
                DropKept(act.Pointer);
                Log($": {Who(act.AttackUnitData)}'s act is at an old enemy act's address ({where}): that act's kept targets dropped");
                return;
            }
            var now = act.TargetUnitDatas;
            if (now == null || now.Length == 0) return;
            var all = now.Where(u => u != null).ToList();
            var kept = all.Where(u => keep.Contains(u.Pointer)).ToList();
            if (kept.Count == all.Count) return;
            if (kept.Count == 0)
            {
                // the PR moved the act wholly to the other side (an ability range read from the PR's side: the mod's
                // Number 128's HasteX on the party, 2026-11-29): the script's own targets still standing. Any other
                // pick with none of its own (they died, or the PR couldn't take them) stands.
                if (!keptUnits.TryGetValue(act.Pointer, out var mine)) return;
                static bool Enemy(BattleUnitData u) => u.TryCast<BattleEnemyData>() != null;
                bool mineEnemies = mine.All(Enemy), mineParty = !mine.Any(Enemy);
                bool otherSide = mineEnemies ? !all.Any(Enemy) : mineParty && all.All(Enemy);
                if (!otherSide) return;
                kept = mine.Where(u => !IsDead(u) && (!reuseCheck || InThisBattle(u))).ToList();
                if (kept.Count == 0) return;
            }
            act.ChangeTargetUnits(new Il2CppReferenceArray<BattleUnitData>(kept.ToArray()));
            TargetsKept++;
            if (Verbose) Log($": act{(ability >= 0 ? $" (ability {ability})" : "")} kept to its script's {kept.Count} target(s), not {all.Count} ({where})");
        }

        static string Who(BattleUnitData u)
        {
            var p = u?.TryCast<BattlePlayerData>();
            if (p != null) return p.ownedCharacterData?.Name ?? "a party member";
            return u == null ? "nobody" : "a monster";
        }

        // a unit of the running battle (a kept unit from an earlier battle has no sprite to act against)
        static bool InThisBattle(BattleUnitData u)
        {
            var battle = BattlePlugManager.Instance();
            if (battle == null) return false;
            var party = battle.GetPlayerUnits();
            if (party != null) for (int i = 0; i < party.Length; i++) if (party[i] != null && party[i].Pointer == u.Pointer) return true;
            var foes = battle.GetEnemyUnits();
            if (foes != null) for (int i = 0; i < foes.Length; i++) if (foes[i] != null && foes[i].Pointer == u.Pointer) return true;
            return false;
        }
    }
}
