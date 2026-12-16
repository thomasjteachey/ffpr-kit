using System.Collections.Generic;
using Last.Data.Master;
using Last.Data.User;

namespace PrKit
{
    // Read the active tables so effects follow the current gear, including on saves made
    // before a mod changed an item's wear functions.
    public static class EquipmentEffects
    {
        public static int GroupId(OwnedItemData item) =>
            item?.Weapon?.WearFunctionGroupId ?? item?.Armor?.WearFunctionGroupId ?? 0;

        public static IEnumerable<int> EquippedGroups(OwnedCharacterData character)
        {
            var equipment = character?.EquipmentData;
            if (equipment == null) yield break;
            foreach (var item in equipment.Values)
            {
                int group = GroupId(item);
                if (group > 0) yield return group;
            }
        }

        public static IEnumerable<(int Id, int Value1, int Value2, int Value3)> Functions(FunctionGroup group)
        {
            if (group == null) yield break;
            if (group.Function1Id != 0)
                yield return (group.Function1Id, group.Function1Value1, group.Function1Value2, group.Function1Value3);
            if (group.Function2Id != 0)
                yield return (group.Function2Id, group.Function2Value1, group.Function2Value2, group.Function2Value3);
            if (group.Function3Id != 0)
                yield return (group.Function3Id, group.Function3Value1, group.Function3Value2, group.Function3Value3);
        }

        public static IEnumerable<(int Id, int Value1, int Value2, int Value3)> WornFunctions(OwnedCharacterData character)
        {
            var master = MasterManager.Instance;
            if (master == null) yield break;
            foreach (int id in EquippedGroups(character))
                foreach (var function in Functions(master.GetData<FunctionGroup>(id)))
                    yield return function;
        }
    }
}
