using HarmonyLib;
using Last.Data.Master;
using Serial.FF6.Management;

namespace PrKit.Ff6
{
    // The battle result reads learning.csv but the equipment provider has its own stock item
    // table. Use the loaded equipment rows for both rate and spell, including disabled rows.
    public static class EquipmentSpellLearning
    {
        const int EquipmentLearning = 4;
        const int AbilityContent = 4;

        public static bool Apply(Harmony harmony)
        {
            if (!Game.Require(PrGame.FF6)) return false;
            return new HookGroup(harmony, typeof(EquipmentSpellLearning), "equipment spell learning")
                .Add(typeof(EquipmentMagicData), "GetAcquisitionMagnification", postfix: nameof(Rate))
                .Add(typeof(EquipmentMagicData), "GetAbilityIdByEquipContentId", postfix: nameof(Spell))
                .Apply().Success;
        }

        static Learning Row(int item)
        {
            var rows = MasterManager.Instance?.GetList<Learning>();
            if (rows == null) return null;
            foreach (var row in rows.Values)
                if (row != null && row.TypeId == EquipmentLearning && row.Value1 == item) return row;
            return null;
        }

        public static void Rate(int __0, ref int __result)
        {
            var row = Row(__0);
            if (row != null) __result = row.Value2;
        }

        public static void Spell(int __0, ref int __result)
        {
            var row = Row(__0);
            if (row == null) return;
            var content = MasterManager.Instance.GetData<Content>(row.ContentId);
            __result = row.Value2 > 0 && content?.TypeId == AbilityContent ? content.TypeValue : 0;
        }
    }
}
