using System;
using HarmonyLib;
using Last.Battle;
using Last.Defaine;
using Last.Systems;
using Hooks = PrKit.Hooks;

namespace PrKit.Ff6
{
    public static class SnesEquipmentStatus
    {
        static Func<bool> active;
        static bool On => active == null || active();

        // on: while it answers false the game's own rules stand (null: always on)
        public static void Apply(Harmony h, Func<bool> on = null)
        {
            active = on;
            Hooks.Patch(h, typeof(EquipUtility), "RecoveryConditionsFromEquipment", typeof(SnesEquipmentStatus),
                prefix: nameof(RecoverOnEquip));
            Hooks.Patch(h, typeof(BattleConditionController), "Init", typeof(SnesEquipmentStatus),
                prefix: nameof(CureAtBattleStart));
        }

        // C3/91CB skips the field menu's equip cure. The wearer keeps the status until battle.
        public static bool RecoverOnEquip() => !On || BattlePlugManager.Instance()?.IsBattle() == true;

        public static void CureAtBattleStart()
        {
            if (!On) return;
            try
            {
                var players = BattlePlugManager.Instance()?.GetPlayerUnits();
                if (players == null) return;
                foreach (var unit in players)
                {
                    var parameter = unit?.BattleUnitDataInfo?.Parameter;
                    var conditions = parameter?.CurrentConditionList;
                    if (conditions == null || conditions.Count == 0) continue;
                    var resistance = parameter.ConfirmedResistanceCondtionList();
                    if (resistance == null || resistance.Count == 0) continue;
                    for (int i = conditions.Count - 1; i >= 0; i--)
                    {
                        var condition = conditions[i];
                        // KO is never cured by equipment that prevents instant death.
                        if (condition == null || condition.ConditionType == (int)ConditionType.UnableFight) continue;
                        if (resistance.TryGetValue(condition.Id, out int value) && value == (int)ResistanceConditionType.Resist)
                            conditions.RemoveAt(i);
                    }
                }
            }
            catch (Exception e) { Hooks.WarnOnce("SnesEquipmentStatus.entry", e); }
        }
    }
}
