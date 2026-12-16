using System;
using HarmonyLib;
using Last.Data.User;
using Last.Defaine;
using Last.Systems;
using Equipment = Il2CppSystem.Collections.Generic.Dictionary<Last.Defaine.EquipSlotType, Last.Data.User.OwnedItemData>;

namespace PrKit.Ff6
{
    // These PR calculations index specific hand and relic slots even when the slot is empty.
    // Keep their null placeholders local: native equipment copies and victory scan real items.
    public static class BattleCalcEquipmentSlots
    {
        public static void Patch(Harmony harmony)
        {
            var calc = typeof(CalcControllerProvider);
            foreach (var (method, prefix) in new[] {
                (nameof(CalcControllerProvider.GetFightStatus), nameof(BeforeFight)),
                (nameof(CalcControllerProvider.GetMagicStatus), nameof(BeforeMagic)),
                (nameof(CalcControllerProvider.GetStealStatus), nameof(BeforeSteal)),
            })
                Hooks.Patch(harmony, calc, method, typeof(BattleCalcEquipmentSlots),
                    prefix: prefix, finalizer: nameof(AfterCalculation));
        }

        public static void BeforeFight(CalcControllerProvider __instance, out Slots __state) =>
            __state = new Slots(new SlotPair(__instance.userCharaData, EquipSlotType.Slot1),
                                new SlotPair(__instance.targetCharaData, EquipSlotType.Slot5));

        public static void BeforeMagic(CalcControllerProvider __instance, out Slots __state) =>
            __state = new Slots(default, new SlotPair(__instance.targetCharaData, EquipSlotType.Slot5));

        public static void BeforeSteal(CalcControllerProvider __instance, out Slots __state) =>
            __state = new Slots(new SlotPair(__instance.userCharaData, EquipSlotType.Slot5), default);

        public static Exception AfterCalculation(Slots __state, Exception __exception)
        {
            __state.Target.Restore();
            __state.User.Restore();
            return __exception;
        }

        public readonly record struct Slots(SlotPair User, SlotPair Target);

        public readonly struct SlotPair
        {
            readonly Equipment equipment;
            readonly EquipSlotType first;
            readonly bool addedFirst;
            readonly bool addedSecond;

            internal SlotPair(OwnedCharacterData character, EquipSlotType first)
            {
                equipment = character?.EquipmentData;
                this.first = first;
                addedFirst = Fill(equipment, first);
                addedSecond = Fill(equipment, first + 1);
            }

            static bool Fill(Equipment equipment, EquipSlotType slot)
            {
                if (equipment == null || equipment.ContainsKey(slot)) return false;
                equipment.Add(slot, null);
                return true;
            }

            internal void Restore()
            {
                if (addedFirst) RemoveEmpty(first);
                if (addedSecond) RemoveEmpty(first + 1);
            }

            void RemoveEmpty(EquipSlotType slot)
            {
                if (equipment.TryGetValue(slot, out var item) && item == null)
                    equipment.Remove(slot);
            }
        }
    }
}
