using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using Last.Data.User;
using Last.Defaine;

namespace PrKit.Ff6
{
    // Two effects of the SNES item record the remaster has nowhere, table or code (tools/item_tables.py `wearers`
    // lists a mod's items with them):
    //   RandomEvade   byte 12 bit 2, "evade at random": every hit's chance against the wearer is halved, physical and
    //                 magic (C2/2352)
    //   LowHpReflect  byte 13 bit 2: the wearer's first Near Fatal of a battle casts Reflect on them (C2/0A82), as the
    //                 remaster's conditions 46 and 47 do for Shell and Protect
    // Lists of content ids, set again whenever the mod's items change; Innate adds items a character has without
    // wearing them.
    public static class SnesRelics
    {
        const int Reflect = 24;      // the condition the spell gives
        public static int[] RandomEvade, LowHpReflect;
        public static Func<OwnedCharacterData, int[]> Innate;
        public static int Reflected { get; private set; }

        public static bool Apply(Harmony harmony) => Game.Require(PrGame.FF6)
            && new HookGroup(harmony, typeof(SnesRelics), "SNES relic effects")
                .Add(typeof(PlayerCharacterParameter), "ConfirmedEvasionRate", postfix: nameof(Evade), priority: Priority.Last)
                .Add(typeof(PlayerCharacterParameter), "ConfirmedAbilityEvasionRate", postfix: nameof(Evade), priority: Priority.Last)
                .Apply().Success;

        public static void Evade(PlayerCharacterParameter __instance, ref int __result)
        {
            if (RandomEvade is not { Length: > 0 }) return;
            try { if (Wears(__instance?.parent, RandomEvade)) __result = RelicMath.HalvedHits(__result); }
            catch (Exception e) { Hooks.WarnOnce("snes-relics.evade", e); }
        }

        static bool Wears(OwnedCharacterData c, int[] items)
        {
            var equipment = c?.EquipmentData;
            if (equipment == null) return false;
            foreach (var it in equipment.Values)
                if (it != null && Array.IndexOf(items, it.ContentId) >= 0) return true;
            return Innate?.Invoke(c) is { } more && Array.Exists(more, i => Array.IndexOf(items, i) >= 0);
        }

        static readonly HashSet<int> cast = new HashSet<int>();     // characters whose one time this battle is over

        // Call every battle frame.
        public static void Update()
        {
            try
            {
                var battle = BattlePlugManager.Instance();
                if (battle == null || !battle.IsBattle()) { cast.Clear(); return; }
                if (LowHpReflect is not { Length: > 0 }) return;
                foreach (var unit in battle.GetPlayerUnits() ?? Array.Empty<BattlePlayerData>())
                {
                    var c = unit?.ownedCharacterData;
                    if (c == null || cast.Contains(c.Id)) continue;
                    var conditions = unit.BattleUnitDataInfo?.GetConfirmedConditionType();
                    if (conditions == null || !conditions.Contains(ConditionType.Dying) || !Wears(c, LowHpReflect)) continue;
                    cast.Add(c.Id);
                    battle.BattleConditionController?.InterruptAddCondition(unit, Reflect);
                    Reflected++;
                    Kit.Info($"[relics] {c.Name} is Near Fatal: Reflect (their equipment's)");
                }
            }
            catch (Exception e) { Hooks.WarnOnce("snes-relics.reflect", e); }
        }
    }
}
