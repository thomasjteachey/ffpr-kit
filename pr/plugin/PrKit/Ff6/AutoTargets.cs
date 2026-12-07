using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Serial.FF6.Calc;
using Serial.FF6.Management;

namespace PrKit.Ff6
{
    // Auto-battle carries remembered targets across encounters. GetDefaultTarget can draw from the party
    // when the staging action has a weapon ability substitution and the remembered target counts as an ally.
    // At selection, keep enemy-targeting replays on the current formation.
    // FF6 picks the Hawk Eye action function from its target before it finishes target extraction.
    // Repair an enemy-directed Fight before creating the function and keep the late guard for other
    // rewrites by the extractor. On the Deck, Celes's throw kept a Celes from the previous battle.
    public static class AutoTargets
    {
        public static bool Guard = true;
        static bool applied;
        static string tag = "[kit]";
        static int forceAt = -1;
        static int forceAtExecution = -1;
        static int fixedCount;
        static string last = "none yet";
        static readonly System.Random Rng = new System.Random();

        // Install once per mod, with its log tag.
        public static void Apply(Harmony h, string logTag = "[kit]")
        {
            if (applied) return;
            applied = true;
            tag = logTag;
            var m = AccessTools.Method(typeof(ActSelectAuto), "CreateActDataAuto", new[] { typeof(BattleActData) });
            if (m == null) { Kit.Warn($"{tag} autobattle: ActSelectAuto.CreateActDataAuto(BattleActData) not found: auto acts unguarded"); return; }
            h.Patch(m, postfix: new HarmonyMethod(typeof(AutoTargets), nameof(CreateActDataAuto_Postfix)));
            Hooks.Patch(h, AccessTools.DeclaredMethod(typeof(FunctionProvider), nameof(FunctionProvider.CreateActFunction)),
                typeof(AutoTargets), prefix: nameof(CreateActFunction_Prefix), priority: Priority.First);
            var resolve = AccessTools.DeclaredMethod(typeof(SerialBattleUtility), nameof(SerialBattleUtility.CommonExtractTarget));
            if (resolve == null) Kit.Warn($"{tag} autobattle: FF6 target resolution hook unavailable");
            else h.Patch(resolve, postfix: new HarmonyMethod(typeof(AutoTargets), nameof(CommonExtractTarget_Postfix)));
            Kit.Info($"{tag} autobattle: a party member's auto act at the enemy side keeps to this fight's monsters");
            Harness.Register("autoaim", Command, "autoaim [auto [wait] | p<N> | late p<N> | guard on|off]: enable auto or test targeting at selection or execution");
        }

        public static void CreateActDataAuto_Postfix(BattleActData __result)
        {
            try
            {
                if (__result == null || __result.AttackUnitData?.TryCast<BattlePlayerData>() == null) return;
                if (forceAt >= 0 && Force(__result, forceAt, false)) forceAt = -1;
                if (Guard && IsAutoFight(__result)) Check(__result, false, "", true);
                else if (Guard && EnemyType(__result))
                    Check(__result, __result.CurrentTargetType is BattleActData.TargetType.AllEnemy or BattleActData.TargetType.AllEnemyBySide, "");
            }
            catch (Exception e) { Hooks.WarnOnce("autotargets", e); }
        }

        public static void CreateActFunction_Prefix(BattleActData __0)
        {
            try
            {
                if (Guard && IsAutoFight(__0)) Check(__0, false, " before action creation", true);
            }
            catch (Exception e) { Hooks.WarnOnce("autotargets-create-function", e); }
        }

        public static void CommonExtractTarget_Postfix(BattleActData __result)
        {
            try
            {
                if (!IsAutoFight(__result)) return;
                if (forceAtExecution >= 0 && Force(__result, forceAtExecution, true)) forceAtExecution = -1;
                if (Guard) Check(__result, false, " after target resolution", true);
            }
            catch (Exception e) { Hooks.WarnOnce("autotargets-execution", e); }
        }

        static bool IsAutoFight(BattleActData act) =>
            act != null && act.IsAutoBattleAct && act.Command?.Id == 1 &&
            act.abilityList is { Count: 1 } abilities && abilities[0]?.Id == 1 &&
            act.AttackUnitData?.TryCast<BattlePlayerData>() != null;

        static bool EnemyType(BattleActData act)
        {
            return act.CurrentTargetType is BattleActData.TargetType.SingleEnemy or BattleActData.TargetType.AllEnemy
                or BattleActData.TargetType.RandomEnemy or BattleActData.TargetType.AllEnemyBySide;
        }

        static void Check(BattleActData act, bool allEnemies, string phase, bool plainFight = false)
        {
            var foes = BattlePlugManager.Instance()?.GetEnemyUnits();
            if (foes == null || foes.Length == 0) return;
            var targets = act.TargetUnitDatas;
            bool stray = targets == null || targets.Length == 0;
            string what = stray ? "no target" : "";
            for (int i = 0; !stray && i < targets.Length; i++)
            {
                var u = targets[i];
                bool here = false;
                for (int j = 0; !here && u != null && j < foes.Length; j++) here = foes[j] != null && foes[j].Pointer == u.Pointer;
                if (!here)
                {
                    stray = true;
                    what = u == null ? "an empty slot" : u.TryCast<BattlePlayerData>() != null ? $"party member {Name(u)}" : "a unit of an earlier battle";
                }
            }
            if (!stray) return;
            var valid = new List<BattleUnitData>();
            for (int i = 0; i < foes.Length; i++)
                if (SnesAutobattle.Muggable(foes[i], foes)) valid.Add(foes[i]);
            if (valid.Count == 0) return;   // nothing to hit: the game's own handling
            int t = (int)act.CurrentTargetType;
            var arr = new Il2CppReferenceArray<BattleUnitData>(allEnemies ? valid.Count : 1);
            if (allEnemies)
                for (int i = 0; i < valid.Count; i++) arr[i] = valid[i];
            else
                arr[0] = valid[Rng.Next(valid.Count)];
            if (plainFight)
            {
                act.ChangeTargetUnits(arr);
                act.SetBeforeTargetUnitDatas(arr);
            }
            else act.TargetUnitDatas = arr;
            fixedCount++;
            last = $"{Name(act.AttackUnitData)}'s auto act (target type {t}) was aimed at {what}: now at {arr.Length} monster(s)";
            last += phase;
            Kit.Info($"{tag} autobattle: {last}");
        }

        static bool Force(BattleActData act, int index, bool atExecution)
        {
            var party = BattlePlugManager.Instance()?.GetPlayerUnits();
            if (party == null || index >= party.Length || party[index] == null) return false;
            var arr = new Il2CppReferenceArray<BattleUnitData>(1);
            arr[0] = party[index];
            if (atExecution) act.ChangeTargetUnits(arr);
            else act.TargetUnitDatas = arr;
            string phase = atExecution ? " after target resolution" : "";
            Kit.Info($"{tag} autobattle test: {Name(act.AttackUnitData)}'s auto act aimed at party member {index} ({Name(party[index])}){phase}");
            return true;
        }

        static string Name(BattleUnitData u)
        {
            try { return u?.TryCast<BattlePlayerData>()?.ownedCharacterData?.Name ?? "a monster"; }
            catch (Exception) { return "?"; }
        }

        // Tests use Active and restore party HP by default. The Wait option keeps the player's battle mode and HP.
        static string Auto(bool keepWait)
        {
            var battle = BattlePlugManager.Instance();
            if (battle == null || !battle.IsBattle()) return "error: not in battle";
            if (!keepWait)
            {
                var cfg = Last.Management.UserDataManager.Instance()?.Config;
                if (cfg != null) cfg.BattleModeIndex = 0;
            }
            Last.UI.BattleUIManager.Instance?.SetIsAuto(true);
            if (keepWait) return "autoaim auto: battle mode and HP kept";
            foreach (var pu in battle.GetPlayerUnits())
            {
                var pr = pu?.BattleUnitDataInfo?.Parameter;
                if (pr != null && pr.CurrentHP > 0) { if (pr.BaseMaxHp < 9999) pr.BaseMaxHp = 9999; pr.CurrentHP = 9999; }
            }
            return "autoaim auto: Active mode, the party on auto at 9999 HP";
        }

        static string Command(string[] a)
        {
            if (a.Length >= 1 && a[0] == "auto") return Auto(a.Length >= 2 && a[1] == "wait");
            if (a.Length >= 2 && a[0] == "guard") { Guard = a[1] != "off"; return $"autoaim guard {(Guard ? "on" : "off")}"; }
            if (a.Length >= 2 && a[0] == "late" && a[1].StartsWith("p") && int.TryParse(a[1].Substring(1), out int lateIndex))
            {
                forceAtExecution = lateIndex;
                return $"autoaim: the next auto Fight goes at party member {lateIndex} after target resolution";
            }
            if (a.Length >= 1 && a[0].StartsWith("p") && int.TryParse(a[0].Substring(1), out int n)) { forceAt = n; return $"autoaim: the next party auto act goes at party member {n}"; }
            return $"autoaim: guard {(Guard ? "on" : "off")}, {fixedCount} re-aimed, last: {last}";
        }
    }
}
