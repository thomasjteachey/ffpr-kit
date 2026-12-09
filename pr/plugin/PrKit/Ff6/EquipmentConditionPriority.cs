using System;
using System.Collections.Generic;
using System.Threading;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using ResistanceMap = Il2CppSystem.Collections.Generic.Dictionary<int, int>;

namespace PrKit.Ff6
{
    public sealed class EquipmentConditionRule
    {
        public int[] RequiredContentIds = Array.Empty<int>();
        public int[] ConditionIds = Array.Empty<int>();
    }

    // A mod can opt into worn conditions taking priority over immunity. On battle entry, the game
    // removes immune conditions from the worn list itself. Mod-supplied rules mask only the
    // matching immunities during that calculation, before the game can remove the conditions.
    public static class EquipmentConditionPriority
    {
        static Func<bool> enabled;
        static IReadOnlyList<EquipmentConditionRule> battleEntryRules = Array.Empty<EquipmentConditionRule>();
        static bool battleEntryPatched;
        static readonly object equipmentResolution = new object();
        [ThreadStatic] static bool inside;

        public sealed class BattleEntryState
        {
            internal ResistanceMap Original;
            internal ResistanceMap Masked;
        }

        public static void Apply(Harmony harmony, Func<bool> enabledForMod,
            IReadOnlyList<EquipmentConditionRule> rules = null)
        {
            bool first = enabled == null;
            enabled = enabledForMod ?? (() => true);
            battleEntryRules = rules ?? Array.Empty<EquipmentConditionRule>();
            if (first)
                Hooks.Patch(harmony, typeof(PlayerCharacterParameter), "ConfirmedResistanceCondtionList",
                    typeof(EquipmentConditionPriority), postfix: nameof(Resistances_Postfix));
            if (battleEntryRules.Count > 0 && !battleEntryPatched)
                battleEntryPatched = Hooks.Patch(harmony, typeof(PlayerCharacterParameter), "GetEquipmentConfirmedConditionList",
                    typeof(EquipmentConditionPriority), prefix: nameof(WornConditions_Prefix), finalizer: nameof(WornConditions_Finalizer));
        }

        public static void WornConditions_Prefix(PlayerCharacterParameter __instance, out BattleEntryState __state)
        {
            __state = null;
            if (!Hooks.IsA<PlayerCharacterParameter>(__instance) || enabled?.Invoke() != true ||
                battleEntryRules.Count == 0 || BattlePlugManager.Instance()?.IsBattle() != true) return;
            try
            {
                var equipment = __instance.parent?.EquipmentData;
                if (equipment == null) return;

                var worn = new HashSet<int>();
                foreach (var slot in equipment)
                    if (slot.Value != null) worn.Add(slot.Value.ContentId);
                var allowed = new HashSet<int>();
                foreach (var rule in battleEntryRules)
                {
                    if (rule.RequiredContentIds.Length == 0 || !worn.IsSupersetOf(rule.RequiredContentIds)) continue;
                    allowed.UnionWith(rule.ConditionIds);
                }
                if (allowed.Count == 0) return;

                var state = new BattleEntryState();
                // Matching queries must not race a temporary swap, even when the map is already masked
                // by an outer query on this thread. The finalizer releases the lock in every case.
                Monitor.Enter(equipmentResolution);
                __state = state;
                var resistance = __instance.EquipResistanceCondtionList;
                if (resistance == null || resistance.Count == 0) return;

                var masked = new ResistanceMap();
                foreach (var pair in resistance)
                    if (!allowed.Contains(pair.Key)) masked.Add(pair.Key, pair.Value);
                if (masked.Count == resistance.Count) return;
                state.Original = resistance;
                state.Masked = masked;
                __instance.EquipResistanceCondtionList = masked;
                Hooks.NoteOnce("equipment-conditions-entry", () =>
                    $"equipment conditions protected at battle entry [{string.Join(",", allowed)}]");
            }
            catch (Exception e) { Hooks.WarnOnce("equipment-conditions-entry", e); }
        }

        public static void WornConditions_Finalizer(PlayerCharacterParameter __instance, BattleEntryState __state)
        {
            if (__state == null) return;
            try
            {
                if (__state.Original != null && __instance.EquipResistanceCondtionList?.Pointer == __state.Masked.Pointer)
                {
                    __instance.EquipResistanceCondtionList = __state.Original;
                    if (Harness.Active)
                        Hooks.NoteOnce("equipment-conditions-entry-restored", () => "equipment resistance map restored after battle-entry check");
                }
            }
            catch (Exception e) { Hooks.WarnOnce("equipment-conditions-entry-restore", e); }
            finally { Monitor.Exit(equipmentResolution); }
        }

        public static void Resistances_Postfix(PlayerCharacterParameter __instance,
            ref ResistanceMap __result)
        {
            if (inside || __instance == null || __result == null || __result.Count == 0 || enabled?.Invoke() != true) return;
            inside = true;
            try
            {
                var worn = __instance.GetEquipmentConfirmedConditionList();
                if (worn == null || worn.Count == 0) return;
                var drop = new HashSet<int>();
                foreach (var c in worn) if (c != null && __result.ContainsKey(c.Id)) drop.Add(c.Id);
                if (drop.Count == 0) return;
                var dst = new ResistanceMap();
                foreach (var kv in __result) if (!drop.Contains(kv.Key)) dst[kv.Key] = kv.Value;
                __result = dst;
                Hooks.NoteOnce("equipment-conditions-resistance", () =>
                    $"equipment statuses beat immunity: conditions [{string.Join(",", drop)}] stay on the wearer");
            }
            catch (Exception e) { Hooks.WarnOnce("equipment-conditions-resistance", e); }
            finally { inside = false; }
        }
    }
}
