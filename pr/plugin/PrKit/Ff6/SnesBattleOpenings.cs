using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using OpeningState = Last.Battle.BattlePopPlug.PreeMptiveState;

namespace PrKit.Ff6
{
    public static class SnesBattleOpenings
    {
        static SnesBattleOpeningRules rules;
        static Func<bool> enabled;
        static IReadOnlySet<int> backGuardEquipment, preemptiveEquipment;
        static bool patched;
        static OpeningState? forced;
        static string last = "no opening roll";

        public static void Apply(Harmony harmony, SnesBattleOpeningRules openingRules, Func<bool> enabledForMod,
            IReadOnlySet<int> backGuardContent, IReadOnlySet<int> preemptiveContent)
        {
            rules = openingRules ?? throw new ArgumentNullException(nameof(openingRules));
            enabled = enabledForMod ?? (() => true);
            backGuardEquipment = backGuardContent;
            preemptiveEquipment = preemptiveContent;
            if (patched) return;
            patched = Hooks.Patch(harmony, typeof(BattlePopPlug), "GetWeight", typeof(SnesBattleOpenings),
                postfix: nameof(Weight_Postfix),
                args: new[] { typeof(Il2CppReferenceArray<BattleUnitData>), typeof(Il2CppReferenceArray<BattleUnitData>), typeof(int) });
            if (patched)
                Harness.Register("opening", Probe, "opening [force <state|off>]: report the last opening roll and live state, or select an eligible result for test battles");
        }

        public static void Weight_Postfix(BattlePopPlug __instance, Il2CppReferenceArray<BattleUnitData> __0,
            Il2CppReferenceArray<BattleUnitData> __1, int __2, ref Il2CppStructArray<int> __result)
        {
            if (enabled?.Invoke() != true) return;
            try
            {
                var flags = __instance.preeMptiveFlags;
                if (flags == null || flags.Length != 6 || __0 == null || __1 == null) return;
                BattleOpeningTypes allowed = 0;
                if (flags[(int)OpeningState.Normal] != 0) allowed |= BattleOpeningTypes.Front;
                if (flags[(int)OpeningState.BackAttack] != 0) allowed |= BattleOpeningTypes.Back;
                if (flags[(int)OpeningState.EnemySideAttack] != 0 && __1.Length > 1) allowed |= BattleOpeningTypes.Pincer;
                if (flags[(int)OpeningState.SideAttack] != 0) allowed |= BattleOpeningTypes.Side;
                if (flags[(int)OpeningState.PreeMptive] != 0) allowed |= BattleOpeningTypes.Preemptive;

                bool backGuard = false, preemptive = false;
                foreach (var unit in __0)
                {
                    var equipment = unit?.GetOwnedCharacterData()?.EquipmentData;
                    if (equipment == null) continue;
                    foreach (var slot in equipment)
                    {
                        if (slot.Value == null) continue;
                        int content = slot.Value.ContentId;
                        backGuard |= backGuardEquipment?.Contains(content) == true;
                        preemptive |= preemptiveEquipment?.Contains(content) == true;
                    }
                }
                if (backGuard)
                {
                    var exceptions = global::Misc.MiscAssetDescAccessor.Desc?.except_alarm_earrings_monster_party_list;
                    if (exceptions != null)
                        foreach (var entry in exceptions)
                            if (entry?.monster_party_id == __2) { backGuard = false; break; }
                }

                var weights = rules.Weights(allowed, __0.Length, backGuard, preemptive);
                if (Harness.Active)
                {
                    last = $"party {__0.Length}, enemies {__1.Length}, formation {(int)allowed}, guard {backGuard}, preemptive gear {preemptive}, weights [{string.Join(",", weights)}]";
                    if (forced is OpeningState state)
                    {
                        int index = (int)state;
                        if (weights[index] > 0)
                        {
                            int weight = weights[index];
                            Array.Clear(weights, 0, weights.Length);
                            weights[index] = weight;
                            last += $", selected {state}";
                        }
                        else last += $", ineligible {state}";
                    }
                }
                __result = new Il2CppStructArray<int>(weights);
            }
            catch (Exception e) { Hooks.WarnOnce("battle-opening-weights", e); }
        }

        static string Probe(string[] args)
        {
            if (args.Length != 0)
            {
                if (args.Length != 2 || args[0] != "force") return "error: opening [force <state|off>]";
                if (args[1] == "off") { forced = null; return "opening: force off"; }
                if (!Enum.TryParse<OpeningState>(args[1], true, out var state) || (int)state < 0 || (int)state >= 6)
                    return "error: unknown opening " + args[1];
                forced = state;
                return "opening: force " + state;
            }
            return $"opening: {last}, live {BattlePlugManager.Instance()?.BattlePopPlug?.GetResult()}";
        }
    }
}
