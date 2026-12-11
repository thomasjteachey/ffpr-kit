using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Management;

namespace PrKit.Ff6
{
    // FF6 PR can miss a percentage HP/MP passive granted by equipment's wear function 62.
    // The SNES uses the strongest equipped bonus of each kind, rather than stacking copies.
    // Shared by FF6 mods whose equipment keeps those abilities (including those that rework the equipment tables).
    public static class SnesEquipmentMax
    {
        static readonly Dictionary<int, (int Hp, int Mp)> bonuses = new Dictionary<int, (int, int)>();
        static Func<bool> enabled = () => true;

        static bool patched;

        public static void Apply(Harmony h, Func<bool> on = null)
        {
            enabled = on ?? (() => true);   // a second call: its switch (the hook is in once)
            if (patched) return;
            patched = true;
            Hooks.Patch(h, typeof(Serial.FF6.Management.PassiveAbilityData), "GetValue",
                typeof(SnesEquipmentMax), postfix: nameof(GetValue_Postfix));
        }

        // The menu function groups (200/201, 226–229) define 244/245 as 12.5% MP/HP,
        // 286/287 as 25% HP/MP, and 288/289 as 50% HP/MP.
        static (int Hp, int Mp) GroupBonus(int groupId)
        {
            if (groupId == 0) return default;
            lock (bonuses)
                if (bonuses.TryGetValue(groupId, out var known)) return known;
            var group = MasterManager.Instance?.GetData<FunctionGroup>(groupId);
            if (group == null) return default;
            int hp = 0, mp = 0;
            foreach (var (fn, ability) in new[] {
                (group.Function1Id, group.Function1Value1),
                (group.Function2Id, group.Function2Value1),
                (group.Function3Id, group.Function3Value1) })
            {
                if (fn != 62) continue;
                hp = Math.Max(hp, ability switch { 245 => 1, 286 => 2, 288 => 4, _ => 0 });
                mp = Math.Max(mp, ability switch { 244 => 1, 287 => 2, 289 => 4, _ => 0 });
            }
            lock (bonuses) bonuses[groupId] = (hp, mp);
            return (hp, mp);
        }

        static int EquipmentBonus(OwnedCharacterData c, bool hp)
        {
            if (c?.Parameter == null || c.EquipmentData == null) return 0;
            int eighths = 0;
            for (int slot = 1; slot <= 6; slot++)
            {
                var key = (EquipSlotType)slot;
                if (!c.EquipmentData.ContainsKey(key)) continue;
                var item = c.EquipmentData[key];
                int groupId = item?.Armor?.WearFunctionGroupId ?? item?.Weapon?.WearFunctionGroupId ?? 0;
                var bonus = GroupBonus(groupId);
                eighths = Math.Max(eighths, hp ? bonus.Hp : bonus.Mp);
            }
            int natural = hp ? c.Parameter.NaturalMaxHp() : c.Parameter.NaturalMaxMp();
            return natural * eighths / 8;
        }

        public static void GetValue_Postfix(OwnedCharacterData targetData, ParameterType type, ref int __result)
        {
            if (type != ParameterType.HP && type != ParameterType.MP) return;
            try
            {
                if (enabled()) __result = Math.Max(__result, EquipmentBonus(targetData, type == ParameterType.HP));
            }
            catch (Exception e) { Hooks.WarnOnce("equipment-max", e); }
        }
    }
}
