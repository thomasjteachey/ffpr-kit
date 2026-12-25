using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using Last.Data.User;
using Last.Defaine;

namespace PrKit.Ff6
{
    // Effects of the SNES item record the remaster has nowhere, table or code (tools/item_tables.py `wearers` lists a
    // mod's items with them):
    //   RandomEvade   byte 12 bit 2, "evade at random": every hit's chance against the wearer is halved, physical and
    //                 magic (C2/2352)
    //   LowHpReflect  byte 13 bit 2: the wearer's first Near Fatal of a battle casts Reflect on them (C2/0A82), as the
    //                 remaster's conditions 46 and 47 do for Shell and Protect
    //   DearCriticals weapon special 15: a critical hit for 28-35 MP, where special 7 takes 12-19 (C2/3F50); the
    //                 weapon is in the game's own list of MP criticals too
    // Lists of content ids, set again whenever the mod's items change; Innate adds items a character has without
    // wearing them.
    public static class SnesItemEffects
    {
        const int Reflect = 24;      // the condition the spell gives
        public static int[] RandomEvade, LowHpReflect, DearCriticals;
        public static Func<OwnedCharacterData, int[]> Innate;
        public static int Reflected { get; private set; }

        public static bool Apply(Harmony harmony) => Game.Require(PrGame.FF6)
            && new HookGroup(harmony, typeof(SnesItemEffects), "SNES item effects")
                .Add(typeof(PlayerCharacterParameter), "ConfirmedEvasionRate", postfix: nameof(Evade), priority: Priority.Last)
                .Add(typeof(PlayerCharacterParameter), "ConfirmedAbilityEvasionRate", postfix: nameof(Evade), priority: Priority.Last)
                .Add(typeof(CalcExecuteCorrection), "IsUseMpCriticalOccurrence", postfix: nameof(Critical))
                .Apply().Success;

        public static void Evade(PlayerCharacterParameter __instance, ref int __result)
        {
            if (RandomEvade is not { Length: > 0 }) return;
            try { if (Wears(__instance?.parent, RandomEvade)) __result = RelicMath.HalvedHits(__result); }
            catch (Exception e) { Hooks.WarnOnce("snes-item-effects.evade", e); }
        }

        // useMp: the game's own 10-19, spent if the hit is one
        public static void Critical(OwnedCharacterData ownedCharacterData, BattleActData.ArmType armType, ref int useMp, ref bool __result)
        {
            if (!__result || DearCriticals is not { Length: > 0 }) return;
            try
            {
                var hands = ownedCharacterData?.EquipmentData;
                var hand = armType == BattleActData.ArmType.Right ? EquipSlotType.Slot1 : EquipSlotType.Slot2;
                if (hands == null || !hands.ContainsKey(hand) || Array.IndexOf(DearCriticals, hands[hand]?.ContentId ?? 0) < 0) return;
                useMp = RelicMath.DearCritical(Rng.Next(256));
                __result = ownedCharacterData.Parameter.CurrentMP >= useMp;
            }
            catch (Exception e) { Hooks.WarnOnce("snes-item-effects.critical", e); }
        }

        static readonly Random Rng = new Random();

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
                    Kit.Info($"[items] {c.Name} is Near Fatal: Reflect (their equipment's)");
                }
            }
            catch (Exception e) { Hooks.WarnOnce("snes-item-effects.reflect", e); }
        }
    }
}
