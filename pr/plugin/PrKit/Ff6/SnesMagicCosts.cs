using HarmonyLib;
using Serial.FF6.Management;

namespace PrKit.Ff6
{
    // FF6 PR uses fixed item IDs. The SNES checks the equipment effects instead and
    // rounds up when halving (C3/5144 and C2/573D).
    public static class SnesMagicCosts
    {
        const int HalfMp = 291;
        const int OneMp = 292;
        public static void Apply(Harmony harmony)
        {
            if (!Game.Require(PrGame.FF6)) return;
            EquipmentMpCosts.Apply(harmony, typeof(PassiveContentProvider), new EquipmentMpCostRules(EquipAbilitySlots.FnAddEquipAbility, HalfMp, OneMp));
        }
    }
}
