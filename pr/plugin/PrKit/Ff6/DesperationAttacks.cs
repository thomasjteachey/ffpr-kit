using System;
using System.Collections.Generic;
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
                if (abilities == null || abilities.Count == 0 || abilities[0]?.Id != FightAbility) return false;

                if (rules.Abilities.TryGetValue(character.characterStatusId, out int id) && CanRoll(unit, character, rules))
                {
                    Rolls++;
                    if (random.Next(rules.RollSides) < rules.SuccessfulRolls && Master.Get<Ability>(id) is Ability ability)
                    {
                        var chosen = new Il2CppSystem.Collections.Generic.List<Ability>();
                        chosen.Add(ability);
                        battleActData.abilityList = chosen;
                        rules.AttackSelected?.Invoke(unit, id);
                        return false;
                    }
                }
                rules.OrdinaryFight?.Invoke(battleActData, unit);
            }
            catch (Exception e) { Hooks.WarnOnce("desperation-attacks", e); }
            return false;
        }
    }
}
