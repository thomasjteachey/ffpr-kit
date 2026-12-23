using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Management;
using Last.Map;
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
            if (applied || !Game.Require(PrGame.FF6)) return;
            applied = true;
            tag = logTag;
            // the SNES's desperation-attack conditions (no Muddled swing at the fighter's own side turns into one):
            // installed here so every port that keeps acts on the right side gets them
            DesperationAttacks.SnesTargets(h, logTag);
            // a healing weapon's Fight is never blocked by Interceptor (SNES C2/2270)
            HealWeaponHits.Apply(h, logTag);
            var m = AccessTools.Method(typeof(ActSelectAuto), "CreateActDataAuto", new[] { typeof(BattleActData) });
            if (m == null) { Kit.Warn($"{tag} autobattle: ActSelectAuto.CreateActDataAuto(BattleActData) not found: auto acts unguarded"); return; }
            h.Patch(m, postfix: new HarmonyMethod(typeof(AutoTargets), nameof(CreateActDataAuto_Postfix)));
            Hooks.Patch(h, AccessTools.Method(typeof(UserDataManager), "Initialize", Type.EmptyTypes),
                typeof(AutoTargets), postfix: nameof(ClearManualFightTargets));
            Hooks.Patch(h, AccessTools.Method(typeof(LoadData), "RestoreSaveData", Type.EmptyTypes),
                typeof(AutoTargets), postfix: nameof(ClearManualFightTargets));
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
                else if (Guard && EnemyType(__result) && !Uncontrolled(__result.AttackUnitData))
                    Check(__result, __result.CurrentTargetType is BattleActData.TargetType.AllEnemy or BattleActData.TargetType.AllEnemyBySide, "");
            }
            catch (Exception e) { Hooks.WarnOnce("autotargets", e); }
        }

        public static void CreateActFunction_Prefix(BattleActData __0)
        {
            try
            {
                if (StaleGuard) RepairStale(__0, " before action creation");
                if (Guard && IsAutoFight(__0)) Check(__0, false, " before action creation", true);
                Remember(__0);
            }
            catch (Exception e) { Hooks.WarnOnce("autotargets-create-function", e); }
        }

        public static void CommonExtractTarget_Postfix(BattleActData __result)
        {
            try
            {
                if (__result == null) return;
                bool autoFight = IsAutoFight(__result);
                if (autoFight && forceAtExecution >= 0 && Force(__result, forceAtExecution, true)) forceAtExecution = -1;
                if (StaleGuard) RepairStale(__result, " after target resolution");
                if (Guard && autoFight) Check(__result, false, " after target resolution", true);
            }
            catch (Exception e) { Hooks.WarnOnce("autotargets-execution", e); }
        }

        // A battle unit from an earlier battle is never a valid target, in any act (auto or not, replayed, copied
        // for a combo): the game hits it and then animates against a sprite that no longer exists. A thrown weapon
        // then threw every frame (2026-12-07 Deck: Celes's Boomerang hit "Gau" for 75 and froze; headless
        // a QA batch reproduces it with a kept unit). A party member is swapped for the same
        // character in this battle, a monster for one of this fight's monsters. An old party member that turns up
        // after the act was made, in a party act the player aimed only at monsters (2026-12-10 Deck: a two-strike
        // Fight's second strike went at a party member of an earlier battle), goes to a monster instead: the player
        // never picked an ally. A Fight the player aimed at an ally, a Zombie, Muddled or Charmed attacker, and a monster's act keep
        // the same character.
        public static bool StaleGuard = true;
        static int staleCount;

        // What each party act was aimed at when its action was made: "monsters", "party" or "both". Keyed by the
        // act's address; each creation overwrites, so a reused address never keeps an older act's answer.
        static readonly Dictionary<IntPtr, string> picked = new Dictionary<IntPtr, string>();
        // Owned character IDs follow the party across encounters. Resolve the ally against each new formation.
        static readonly Dictionary<int, int> manualFightAllies = new Dictionary<int, int>();

        public static void ClearManualFightTargets() => manualFightAllies.Clear();

        static void Remember(BattleActData act)
        {
            if (act == null || act.AttackUnitData?.TryCast<BattlePlayerData>() == null) return;
            var targets = act.TargetUnitDatas;
            var battle = BattlePlugManager.Instance();
            var party = battle?.GetPlayerUnits();
            var foes = battle?.GetEnemyUnits();
            if (picked.Count > 256) picked.Clear();
            if (targets == null || targets.Length == 0 || party == null || foes == null) { picked.Remove(act.Pointer); return; }
            bool anyFoe = false, anyAlly = false;
            for (int i = 0; i < targets.Length; i++)
            {
                var u = targets[i];
                if (u == null) continue;
                if (Contains(foes, u)) anyFoe = true;
                else if (Contains(party, u)) anyAlly = true;
            }
            if (anyFoe || anyAlly) picked[act.Pointer] = anyFoe && anyAlly ? "both" : anyFoe ? "monsters" : "party";
            else picked.Remove(act.Pointer);

            if (!act.IsAutoBattleAct && !act.isCopiedAct && !act.isCounter &&
                act.CurrentActType == BattleActData.ActType.Normal && IsPlainFight(act))
            {
                var attacker = act.AttackUnitData.GetOwnedCharacterData();
                if (attacker == null) return;
                // only a healing weapon's Fight: a normal swing at a confused ally isn't a heal to repeat
                var ally = anyAlly && targets.Length == 1 && HealWeaponHits.HealingFight(act)
                    ? targets[0].GetOwnedCharacterData() : null;
                if (ally != null) manualFightAllies[attacker.Id] = ally.Id;
                else manualFightAllies.Remove(attacker.Id);
            }
        }

        static void RepairStale(BattleActData act, string phase)
        {
            var targets = act?.TargetUnitDatas;
            if (targets == null || targets.Length == 0) return;
            var battle = BattlePlugManager.Instance();
            var party = battle?.GetPlayerUnits();
            var foes = battle?.GetEnemyUnits();
            if (party == null || foes == null) return;
            Il2CppReferenceArray<BattleUnitData> arr = null;
            var notes = new List<string>();
            var attacker = act.AttackUnitData;
            picked.TryGetValue(act.Pointer, out string aim);
            bool atMonsters = aim == "monsters" && attacker?.TryCast<BattlePlayerData>() != null && !Uncontrolled(attacker);
            if (OutOfReach(act, targets, foes, phase)) return;
            for (int i = 0; i < targets.Length; i++)
            {
                var u = targets[i];
                if (u == null || Contains(party, u) || Contains(foes, u)) continue;
                BattleUnitData now = null;
                var pd = u.TryCast<BattlePlayerData>();
                if (pd != null && !atMonsters)
                {
                    int id = pd.ownedCharacterData?.Id ?? -1;
                    for (int j = 0; now == null && j < party.Length; j++)
                        if (party[j]?.TryCast<BattlePlayerData>()?.ownedCharacterData?.Id == id) now = party[j];
                }
                else
                {
                    var valid = new List<BattleUnitData>();
                    for (int j = 0; j < foes.Length; j++) if (SnesAutobattle.Muggable(foes[j], foes)) valid.Add(foes[j]);
                    if (valid.Count > 0) now = valid[Rng.Next(valid.Count)];
                }
                if (now == null) continue;
                if (arr == null)
                {
                    arr = new Il2CppReferenceArray<BattleUnitData>(targets.Length);
                    for (int j = 0; j < targets.Length; j++) arr[j] = targets[j];
                }
                arr[i] = now;
                notes.Add($"{Name(u)} -> {Name(now)}");
            }
            if (arr == null) return;
            act.ChangeTargetUnits(arr);
            act.SetBeforeTargetUnitDatas(arr);
            staleCount++;
            last = $"{Name(act.AttackUnitData)}'s act (command {act.Command?.Id ?? -1}, auto {act.IsAutoBattleAct}, copied " +
                   $"{act.isCopiedAct}, combo {act.continuousCount}) aimed at a unit of an earlier battle: {string.Join(", ", notes)}{phase} " +
                   $"(made aimed at {aim ?? "nothing recorded"}, target type {(int)act.CurrentTargetType})";
            Kit.Info($"{tag} targets: {last}");
        }

        // A party member's act aimed at a monster that left reach after it was chosen (another monster's script hid
        // it: untargetable and out of sight) goes at another monster, as on the SNES; an act at several monsters
        // drops it. Seen 2026-12-12: a queued Fight swung at a hidden monster after it was hidden.
        static int reachCount;
        static bool OutOfReach(BattleActData act, Il2CppReferenceArray<BattleUnitData> targets,
                               Il2CppReferenceArray<BattleEnemyData> foes, string phase)
        {
            var attacker = act.AttackUnitData;
            if (attacker?.TryCast<BattlePlayerData>() == null || Uncontrolled(attacker)) return false;
            var keep = new List<BattleUnitData>();
            var gone = new List<BattleUnitData>();
            for (int i = 0; i < targets.Length; i++)
            {
                var u = targets[i];
                if (u == null) continue;
                bool hidden = Contains(foes, u) && BattleUtility.IsNotTargeting(u) && (u.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0) > 0;
                (hidden ? gone : keep).Add(u);
            }
            if (gone.Count == 0) return false;
            if (keep.Count == 0)
            {
                var valid = new List<BattleUnitData>();
                for (int j = 0; j < foes.Length; j++) if (SnesAutobattle.Muggable(foes[j], foes)) valid.Add(foes[j]);
                if (valid.Count == 0) return false;
                keep.Add(valid[Rng.Next(valid.Count)]);
            }
            var arr = new Il2CppReferenceArray<BattleUnitData>(keep.ToArray());
            act.ChangeTargetUnits(arr);
            act.SetBeforeTargetUnitDatas(arr);
            reachCount++;
            if (reachCount <= 20)
                Kit.Info($"{tag} targets: {Name(attacker)}'s act (command {act.Command?.Id ?? -1}) aimed at {string.Join(", ", gone.ConvertAll(Name))}, " +
                         $"out of reach now: {string.Join(", ", keep.ConvertAll(Name))}{phase}");
            return true;
        }

        static bool Contains<T>(Il2CppReferenceArray<T> units, BattleUnitData u) where T : BattleUnitData
        {
            for (int i = 0; i < units.Length; i++) if (units[i] != null && units[i].Pointer == u.Pointer) return true;
            return false;
        }

        static bool IsAutoFight(BattleActData act) => act != null && act.IsAutoBattleAct && IsPlainFight(act);

        static bool IsPlainFight(BattleActData act) =>
            act.Command?.Id == 1 &&
            act.abilityList is { Count: 1 } abilities && abilities[0]?.Id == 1 &&
            act.AttackUnitData?.TryCast<BattlePlayerData>() != null && !Uncontrolled(act.AttackUnitData);

        // A party member under Zombie, Muddle or Charm acts on its own and may aim at its own side (a Zombie
        // fights the party, as on the SNES), with auto-battle on or off: its acts are never re-aimed.
        static readonly Last.Defaine.ConditionType[] UncontrolledStatuses =
            { Last.Defaine.ConditionType.Zombie, Last.Defaine.ConditionType.Confusion, Last.Defaine.ConditionType.Temptation };

        static bool Uncontrolled(BattleUnitData u)
        {
            try
            {
                if (u == null) return false;
                if (u.IsConfusion(false)) return true;
                var list = u.BattleUnitDataInfo?.GetConfirmedConditionType();
                if (list == null) return false;
                foreach (var t in UncontrolledStatuses) if (list.Contains(t)) return true;
                return false;
            }
            catch (Exception) { return false; }
        }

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
            if (plainFight && HealWeaponHits.HealingFight(act) && KeepHealingTarget(act, targets)) return;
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
                    what = u == null ? "an empty slot" : u.TryCast<BattlePlayerData>() != null
                        ? $"party member {Name(u)}{(InParty(u) ? "" : " of an earlier battle")}" : "a unit of an earlier battle";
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

        static bool KeepHealingTarget(BattleActData act, Il2CppReferenceArray<BattleUnitData> targets)
        {
            var party = BattlePlugManager.Instance()?.GetPlayerUnits();
            if (party == null) return false;
            var attacker = act.AttackUnitData.GetOwnedCharacterData();
            // The native auto replay can choose an enemy before the guard runs. Restore the last manual
            // Fight's ally, including in later encounters where that character is still a valid target.
            if (attacker != null && manualFightAllies.TryGetValue(attacker.Id, out int allyId))
            {
                foreach (var ally in party)
                {
                    if (ally?.GetOwnedCharacterData()?.Id != allyId ||
                        ally.BattleUnitDataInfo?.Parameter?.CurrentHP is not > 0 || BattleUtility.IsNotTargeting(ally))
                        continue;

                    bool redirected = targets?.Length != 1 || targets[0]?.Pointer != ally.Pointer;
                    if (redirected)
                    {
                        var aim = new Il2CppReferenceArray<BattleUnitData>(new BattleUnitData[] { ally });
                        act.ChangeTargetUnits(aim);
                        act.SetBeforeTargetUnitDatas(aim);
                    }
                    act.SetTargetType(BattleActData.TargetType.SingleMember);
                    Hooks.NoteOnce("autotargets-heal", () => $"{tag} autobattle: {Name(act.AttackUnitData)}'s healing-weapon Fight keeps its ally target" +
                        (redirected ? $" (restored {Name(ally)} after the replay picked a different target)" : ""));
                    return true;
                }
            }

            if (targets == null || targets.Length == 0) return false;
            for (int i = 0; i < targets.Length; i++)
                if (targets[i] == null || !Contains(party, targets[i])) return false;
            Hooks.NoteOnce("autotargets-heal", () => $"{tag} autobattle: {Name(act.AttackUnitData)}'s healing-weapon Fight keeps its ally target");
            return true;
        }

        // Test: a party member's battle unit kept from one battle and aimed at in a later one, as a replay's
        // remembered target would be.
        static BattleUnitData stashed;
        const int StashIndex = 99;

        static bool Force(BattleActData act, int index, bool atExecution)
        {
            var party = BattlePlugManager.Instance()?.GetPlayerUnits();
            BattleUnitData unit = index == StashIndex ? stashed
                : party != null && index < party.Length ? party[index] : null;
            if (unit == null) return false;
            var arr = new Il2CppReferenceArray<BattleUnitData>(1);
            arr[0] = unit;
            if (atExecution) act.ChangeTargetUnits(arr);
            else act.TargetUnitDatas = arr;
            string phase = atExecution ? " after target resolution" : "";
            string who = index == StashIndex ? "the kept party member" : $"party member {index}";
            Kit.Info($"{tag} autobattle test: {Name(act.AttackUnitData)}'s auto act aimed at {who} ({Name(unit)}){phase}");
            return true;
        }

        static bool InParty(BattleUnitData u)
        {
            var party = BattlePlugManager.Instance()?.GetPlayerUnits();
            if (party == null) return false;
            for (int i = 0; i < party.Length; i++) if (party[i] != null && party[i].Pointer == u.Pointer) return true;
            return false;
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
            if (a.Length >= 2 && a[0] == "stale") { StaleGuard = a[1] != "off"; return $"autoaim stale guard {(StaleGuard ? "on" : "off")}"; }
            if (a.Length >= 2 && a[0] == "stash" && a[1].StartsWith("p") && int.TryParse(a[1].Substring(1), out int keep))
            {
                var party = BattlePlugManager.Instance()?.GetPlayerUnits();
                if (party == null || keep >= party.Length || party[keep] == null) return $"error: no party member {keep}";
                stashed = party[keep];
                return $"autoaim: kept party member {keep} ({Name(stashed)}) of this battle";
            }
            if (a.Length >= 2 && a[0] == "late" && a[1] == "stash")
            {
                if (stashed == null) return "error: nothing kept (autoaim stash p<N> first)";
                forceAtExecution = StashIndex;
                return "autoaim: the next auto Fight goes at the kept party member after target resolution";
            }
            if (a.Length >= 2 && a[0] == "late" && a[1].StartsWith("p") && int.TryParse(a[1].Substring(1), out int lateIndex))
            {
                forceAtExecution = lateIndex;
                return $"autoaim: the next auto Fight goes at party member {lateIndex} after target resolution";
            }
            if (a.Length >= 1 && a[0].StartsWith("p") && int.TryParse(a[0].Substring(1), out int n)) { forceAt = n; return $"autoaim: the next party auto act goes at party member {n}"; }
            return $"autoaim: guard {(Guard ? "on" : "off")}, stale guard {(StaleGuard ? "on" : "off")}, {fixedCount} re-aimed, " +
                   $"{staleCount} earlier-battle target(s) swapped, last: {last}";
        }
    }
}
