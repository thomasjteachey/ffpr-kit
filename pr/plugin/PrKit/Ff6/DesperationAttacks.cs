using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Battle;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;

namespace PrKit.Ff6
{
    public sealed class DesperationAttackSettings
    {
        public Func<bool> Enabled = () => true;
        public int SuccessfulRolls = 1;
        public int RollSides = 16;
        public IReadOnlyDictionary<int, int> Abilities = new Dictionary<int, int>();
        public IReadOnlySet<int> BlockingEquipment = new HashSet<int>();
        public Action<BattleActData, BattlePlayerData> OrdinaryFight;
        public Action<BattlePlayerData, int> AttackSelected;
    }

    // Replaces FF6's native selector with repeatable Near Fatal checks. The mod supplies the chance,
    // character status to ability mapping, and any equipment that blocks the attack.
    public static class DesperationAttacks
    {
        const int FightCommand = 1, FightAbility = 1;
        static readonly Random random = new Random();
        static DesperationAttackSettings settings;
        // abilities this hook gave a Fight act. Auto-battle repeats a fighter's last act with them, without asking for the
        // Fight they came from: a repeat starts over as a Fight, so its attack is picked again
        static readonly HashSet<int> given = new HashSet<int>();
        public static int Rolls { get; private set; }

        public static void Apply(Harmony harmony, DesperationAttackSettings rules)
        {
            if (rules == null) throw new ArgumentNullException(nameof(rules));
            if (rules.RollSides < 1 || rules.SuccessfulRolls < 0 || rules.SuccessfulRolls > rules.RollSides)
                throw new ArgumentOutOfRangeException(nameof(rules), "Use a positive roll range and a possible number of successes.");
            bool first = settings == null;
            settings = rules;
            if (first)
                Hooks.Patch(harmony, typeof(BattleProgressATBFF6), "CheckAndChangeDyingSpecialAbility",
                    typeof(DesperationAttacks), prefix: nameof(Select_Prefix));
        }

        static bool CanRoll(BattlePlayerData unit, OwnedCharacterData character, DesperationAttackSettings rules)
        {
            var conditions = unit.BattleUnitDataInfo?.GetConfirmedConditionType();
            if (conditions == null || !conditions.Contains(ConditionType.Dying)) return false;
            var disallowed = BattleProgressATBFF6.CantUseDyingSpecialAbilityConditions;
            if (disallowed != null)
                foreach (var condition in disallowed)
                    if (conditions.Contains(condition)) return false;
            if (character.EquipmentData != null)
                foreach (var item in character.EquipmentData)
                    if (item.Value != null && rules.BlockingEquipment.Contains(item.Value.ContentId)) return false;
            return true;
        }

        static Il2CppSystem.Collections.Generic.List<Ability> One(Ability ability)
        {
            var list = new Il2CppSystem.Collections.Generic.List<Ability>();
            list.Add(ability);
            return list;
        }

        public static bool Select_Prefix(BattleActData battleActData)
        {
            var rules = settings;
            if (rules?.Enabled?.Invoke() != true) return true;
            try
            {
                var unit = battleActData?.AttackUnitData?.TryCast<BattlePlayerData>();
                var character = unit?.ownedCharacterData;
                if (character == null || battleActData.Command?.Id != FightCommand) return false;
                var abilities = battleActData.abilityList;
                if (abilities == null || abilities.Count == 0) return false;
                if (battleActData.IsAutoBattleAct && !battleActData.isCopiedAct && given.Contains(abilities[0]?.Id ?? 0)
                    && Master.Get<Ability>(FightAbility) is Ability fight)
                    battleActData.abilityList = abilities = One(fight);
                if (abilities[0]?.Id != FightAbility) return false;

                if (rules.Abilities.TryGetValue(character.characterStatusId, out int id) && CanRoll(unit, character, rules)
                    && !SnesBlocks(battleActData))
                {
                    Rolls++;
                    if (random.Next(rules.RollSides) < rules.SuccessfulRolls && Master.Get<Ability>(id) is Ability ability)
                    {
                        battleActData.abilityList = One(ability);
                        given.Add(id);
                        rules.AttackSelected?.Invoke(unit, id);
                        return false;
                    }
                }
                rules.OrdinaryFight?.Invoke(battleActData, unit);
                if (battleActData.abilityList is { Count: > 0 } picked && picked[0]?.Id is int other && other != FightAbility) given.Add(other);
            }
            catch (Exception e) { Hooks.WarnOnce("desperation-attacks", e); }
            return false;
        }

        // --- The SNES's own conditions ---------------------------------------------------------------------------
        // The PR's selector (BattleProgressATBFF6.CheckAndChangeDyingSpecialAbility, decompiled 2026-12-16) asks for a
        // character's plain Fight, Near Fatal, its 25.6 s battle-time gate, none of CantUseDyingSpecialAbilityConditions
        // and a 1-in-16 roll. The SNES (C2/15C8) also turns the attack down while the attacker is Muddled or has Image,
        // Zombie or Clear, and when no monster is among the Fight's targets ($B9 = 0). Without them a Muddled
        // character at low HP can turn a swing at itself or an ally into its desperation attack and kill them.
        // SnesTargets installs the check in front of the PR's selector and, when a mod replaces the selector (Apply),
        // inside that one too.
        public static readonly ConditionType[] SnesBlocking =
            { ConditionType.Confusion, ConditionType.Blink, ConditionType.Zombie, ConditionType.Transparent };
        public static bool SnesGuard = true;                 // harness: desperation guard on|off
        public static int SnesBlocked { get; private set; }
        static Func<bool> snesOn;
        static string snesTag = "[kit]", lastBlock = "none yet";
        [ThreadStatic] static bool checking;

        // Install once per process; `on` is asked on every Fight (null: always).
        public static void SnesTargets(Harmony harmony, string logTag = "[kit]", Func<bool> on = null)
        {
            if (snesOn != null) return;
            snesOn = on ?? (() => true);
            snesTag = logTag;
            Hooks.Patch(harmony, typeof(BattleProgressATBFF6), "CheckAndChangeDyingSpecialAbility",
                typeof(DesperationAttacks), prefix: nameof(SnesTargets_Prefix), priority: Priority.First);
            Kit.Info($"{snesTag} desperation attacks: the SNES's conditions (not Muddled, Image, Zombie or Clear; a monster among the targets)");
            Harness.Register("desperation", Command,
                "desperation [status | check p<N> <p<M>|e<M>> [tries] | guard on|off]: the SNES's desperation-attack conditions; " +
                "check: a Fight by p<N> at that unit through the game's selector up to [tries] (100) times, its timer open");
        }

        static bool SnesBlocks(BattleActData act) =>
            snesOn != null && SnesGuard && snesOn() && SnesBlock(act) != null;

        // Why the SNES turns a character's desperation attack down for this act, or null.
        public static string SnesBlock(BattleActData act)
        {
            var unit = act?.AttackUnitData;
            if (unit == null || unit.TryCast<BattlePlayerData>() == null) return null;
            var conditions = unit.BattleUnitDataInfo?.GetConfirmedConditionType();
            if (conditions != null)
                foreach (var c in SnesBlocking)
                    if (conditions.Contains(c)) return c == ConditionType.Confusion ? "Muddled" : c.ToString();
            if (unit.IsConfusion(false)) return "Muddled";
            var targets = act.TargetUnitDatas;
            if (targets == null || targets.Length == 0) return null;   // not aimed yet: the game's own check
            for (int i = 0; i < targets.Length; i++)
                if (targets[i]?.TryCast<BattleEnemyData>() != null) return null;
            return "no monster among its targets";
        }

        static bool Dying(BattleUnitData unit)
        {
            var conditions = unit?.BattleUnitDataInfo?.GetConfirmedConditionType();
            return conditions != null && conditions.Contains(ConditionType.Dying);
        }

        static bool PlainFight(BattleActData act) =>
            act?.Command?.Id == FightCommand && act.abilityList is { Count: > 0 } a && a[0]?.Id == FightAbility;

        public static bool SnesTargets_Prefix(BattleActData battleActData)
        {
            try
            {
                if (!SnesGuard || snesOn?.Invoke() != true || !PlainFight(battleActData) || !Dying(battleActData.AttackUnitData)) return true;
                string why = SnesBlock(battleActData);
                if (why == null) return true;
                SnesBlocked++;
                lastBlock = $"{Name(battleActData.AttackUnitData)}'s Fight: {why}";
                if (!checking) Kit.Info($"{snesTag} desperation attacks: none for {lastBlock} (SNES)");
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("desperation-snes", e); return true; }
        }

        // Test: a Fight by one party member at one unit through the game's own selector, again and again with its
        // battle-time gate open (the 1-in-16 roll comes up within 100 tries but for 1 in 630). No turn is taken.
        static string Check(string attacker, string target, int n)
        {
            var battle = BattlePlugManager.Instance();
            var atb = battle?.BattleProgress?.TryCast<BattleProgressATBFF6>();
            if (atb == null) return "error: not in an FF6 battle";
            var who = Unit(battle, attacker)?.TryCast<BattlePlayerData>();
            var at = Unit(battle, target);
            if (who == null || at == null) return $"error: desperation check p<N> <p<M>|e<M>> [tries] ({attacker} {target})";
            var gate = atb.dyingSpecialAbilityCurrentTime;
            int id = who.ownedCharacterData?.characterStatusId ?? 0;
            if (gate == null || id == 0) return "error: no desperation timer for that fighter";
            bool atMonster = at.TryCast<BattleEnemyData>() != null;
            var targets = new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppReferenceArray<BattleUnitData>(1);
            targets[0] = at;
            var fight = new Il2CppSystem.Collections.Generic.List<Ability>();
            fight.Add(Master.Get<Ability>(FightAbility));
            var act = new BattleActData(who, targets, Master.Get<Last.Data.Master.Command>(FightCommand), fight, BattleActData.ActType.Normal,
                atMonster ? BattleActData.TargetType.SingleEnemy : BattleActData.TargetType.SingleMember,
                BattleActData.ArmType.Right, BattleActData.ActAbilityType.Non, 1, false);
            int blockedBefore = SnesBlocked, picked = 0, i = 0;
            float was = gate.ContainsKey(id) ? gate[id] : 0f;
            checking = true;
            try
            {
                for (; i < n && picked == 0; i++)
                {
                    act.abilityList = fight;
                    gate[id] = 25.6f;
                    atb.CheckAndChangeDyingSpecialAbility(act);
                    if (!PlainFight(act)) picked = act.abilityList[0]?.Id ?? -1;
                }
            }
            finally { checking = false; gate[id] = was; }
            string line = $"{Name(who)} at {(atMonster ? "monster" : Name(at))}: {i} tries, " +
                          (picked != 0 ? $"desperation attack {picked}" : "no desperation attack") +
                          $", {SnesBlocked - blockedBefore} turned down by the SNES's conditions (guard {(SnesGuard ? "on" : "off")})";
            Kit.Info($"{snesTag} desperation check: {line}");
            return "desperation check: " + line;
        }

        static BattleUnitData Unit(BattlePlugManager battle, string s)
        {
            if (s == null || s.Length < 2 || !int.TryParse(s.Substring(1), out int k) || k < 0) return null;
            if (s[0] == 'p') { var p = battle.GetPlayerUnits(); return p != null && k < p.Length ? p[k] : null; }
            if (s[0] == 'e') { var e = battle.GetEnemyUnits(); return e != null && k < e.Length ? e[k] : null; }
            return null;
        }

        static string Name(BattleUnitData u)
        {
            try { return u?.TryCast<BattlePlayerData>()?.ownedCharacterData?.Name ?? "?"; }
            catch (Exception) { return "?"; }
        }

        static string Command(string[] a)
        {
            if (a.Length >= 2 && a[0] == "guard") { SnesGuard = a[1] != "off"; return $"desperation guard {(SnesGuard ? "on" : "off")}"; }
            if (a.Length >= 3 && a[0] == "check")
                return Check(a[1], a[2], a.Length >= 4 && int.TryParse(a[3], out int n) && n > 0 ? n : 100);
            return $"desperation: guard {(SnesGuard ? "on" : "off")}, {SnesBlocked} turned down, last: {lastBlock}";
        }
    }
}
