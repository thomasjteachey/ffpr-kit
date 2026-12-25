using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Data;
using Last.Data.User;

namespace PrKit.Ff6
{
    // The relic effects FF6 decides by an id written in its code, with no field to rewrite. Each is claimed like any
    // other table, under the type and the member named here; the ids are the game's own, read from its decompiled
    // code. "armor" ids are the armor master's, the others content ids.
    public static partial class ItemTables
    {
        internal sealed partial class Readers
        {
            const string Passive = "Serial.FF6.Management.PassiveContentProvider", Util = "Serial.FF6.Management.SerialBattleUtility";

            static readonly Dictionary<string, bool> groups = new Dictionary<string, bool>();
            static Func<Harmony, bool> Group(string name, Func<HookGroup, HookGroup> hooks) => h =>
            {
                if (!groups.TryGetValue(name, out bool ok))
                    groups[name] = ok = hooks(new HookGroup(h, typeof(ReaderHooks), "FF6 item id: " + name)).Apply().Success;
                return ok;
            };

            // GetExp(character, base): x2 with content 327 (Exp. Egg) in any slot. GetGil(party, base): x2 when any
            // of them wears content 239 (Cat Hood).
            internal static readonly Readers DoubleExp = Add(Passive, "GetExp", "PassiveContentProvider.GetExp",
                Group("x2 EXP", g => g.Add(typeof(Serial.FF6.Management.PassiveContentProvider), "GetExp", postfix: nameof(ReaderHooks.Exp_Postfix))), 327);
            internal static readonly Readers DoubleGil = Add(Passive, "GetGil", "PassiveContentProvider.GetGil",
                Group("x2 gil", g => g.Add(typeof(Serial.FF6.Management.PassiveContentProvider), "GetGil", postfix: nameof(ReaderHooks.Gil_Postfix))), 239);

            // GetMPDiameter(character, cost): 1 with content 305 (Economizer), else half, rounded up, with 304 (Gold
            // Hairpin). Two members for the one method.
            static readonly Func<Harmony, bool> mpHook = Group("MP cost", g => g.Add(typeof(Serial.FF6.Management.PassiveContentProvider),
                "GetMPDiameter", postfix: nameof(ReaderHooks.Mp_Postfix)));
            internal static readonly Readers OneMp = Add(Passive, "GetMPDiameter.One", "PassiveContentProvider.GetMPDiameter", mpHook, 305);
            internal static readonly Readers HalfMp = Add(Passive, "GetMPDiameter.Half", "PassiveContentProvider.GetMPDiameter", mpHook, 304);

            // IsSecondlyAttack(character): two real weapons in hand and armor 112 (Genji Glove) in an accessory slot.
            // IsDisorderlyShootAttack(unit): armor 114 (Offering) in an accessory slot.
            internal static readonly Readers SecondWeapon = Add(Util, "IsSecondlyAttack", "SerialBattleUtility.IsSecondlyAttack",
                Group("second weapon", g => g.Add(typeof(Serial.FF6.Management.SerialBattleUtility), "IsSecondlyAttack",
                    postfix: nameof(ReaderHooks.SecondWeapon_Postfix), args: new[] { typeof(OwnedCharacterData) }, priority: Priority.First)), 112);
            internal static readonly Readers FourShots = Add(Util, "IsDisorderlyShootAttack", "SerialBattleUtility.IsDisorderlyShootAttack",
                Group("four shots", g => g.Add(typeof(Serial.FF6.Management.SerialBattleUtility), "IsDisorderlyShootAttack",
                    postfix: nameof(ReaderHooks.FourShots_Postfix), args: new[] { typeof(BattleUnitData) }, priority: Priority.First)), 114);
            // EquipmentAbilityData.IsEquipProofOfEveryoneBiography(character): the Offering again, content 310.
            internal static readonly Readers FourShotsEquipped = Add("Serial.FF6.Management.EquipmentAbilityData", "ProofOfEveryoneBiographyContentId",
                "EquipmentAbilityData.IsEquipProofOfEveryoneBiography",
                Group("four shots, equipment", g => g.Add(typeof(Serial.FF6.Management.EquipmentAbilityData), "IsEquipProofOfEveryoneBiography",
                    postfix: nameof(ReaderHooks.FourShotsEquipped_Postfix))), 310);

            // EquipmentAbilityData.IsStrongestEquipAfterChangeEquip(content): the equipment menu optimizes the hands
            // again after a change to or from content 307, 308 or 317 (Gauntlet, Genji Glove, Merit Award).
            internal static readonly Readers Reequip = Add("Serial.FF6.Management.EquipmentAbilityData", "SettingStrongestEquipContentId",
                "EquipmentAbilityData.IsStrongestEquipAfterChangeEquip",
                Group("optimize after a change", g => g.Add(typeof(Serial.FF6.Management.EquipmentAbilityData), "IsStrongestEquipAfterChangeEquip",
                    postfix: nameof(ReaderHooks.Reequip_Postfix))), 307, 308, 317);

            // JobInfomationData.CanEquipped(character, content): content 317 (Merit Award) lets its wearer hold what
            // the game's own lists don't refuse. The lists stay the game's; the id is lent.
            internal static readonly Readers HeavyGear = Add("Serial.FF6.Management.JobInfomationData", "MedalContentId",
                "JobInfomationData.CanEquipped (id lent)",
                Group("heavy gear", g => g.Add(typeof(Serial.FF6.Management.JobInfomationData), "CanEquipped",
                    prefix: nameof(ReaderHooks.HeavyGear_Prefix), finalizer: nameof(ReaderHooks.Lend_Finalizer))), 317);

            // CalcControllerProvider.GetStealStatus tells the roll whether an accessory slot holds armor 102 (Sneak
            // Ring). The roll itself (CalcExecuteFF6.StealExecution) returns a value tuple and can't be hooked, so the
            // slot's Armor master is lent instead.
            internal static readonly Readers BetterSteal = Add("Last.Systems.CalcControllerProvider", "GetStealStatus",
                "CalcControllerProvider.GetStealStatus (armor lent)",
                Group("better Steal", g => g.Add(typeof(Last.Systems.CalcControllerProvider), "GetStealStatus",
                    prefix: nameof(ReaderHooks.Steal_Prefix), finalizer: nameof(ReaderHooks.Steal_Finalizer))), ReaderHooks.StealRing);

            // Sketch lands when a roll of 0-99 is under (level + 20 - target level) * 5, twice that with armor 23
            // (Beret) on the head; Control's test is the same with armor 27 (Coronet). HitCalc, which holds Sketch's,
            // can't be hooked (it takes its results by reference), so the hook sits on the roll: halved when the doubled chance
            // is due and the game won't give it, doubled when the game gives it and it isn't due.
            static readonly Func<Harmony, bool> rollHook = Group("Sketch and Control rolls", g => g
                .Add(typeof(Serial.FF6.Calc.UniqueUpdateParameterProvider), "IsResistanceSketch", postfix: nameof(ReaderHooks.Sketch_Postfix), priority: Priority.First)
                .Add(typeof(Serial.FF6.Battle.UserAddConditionFunctionSerial), "CheckHittable", prefix: nameof(ReaderHooks.Control_Prefix),
                     finalizer: nameof(ReaderHooks.Control_Finalizer))
                .Add(typeof(global::CommonUtility), "GetRandPlus", postfix: nameof(ReaderHooks.Roll_Postfix), args: new[] { typeof(int) }, priority: Priority.First));
            internal static readonly Readers BetterSketch = Add("Serial.FF6.Calc.UniqueUpdateParameterProvider", "HitCalc",
                "UniqueUpdateParameterProvider.HitCalc's roll", rollHook, ReaderHooks.SketchHat);
            internal static readonly Readers BetterControl = Add("Serial.FF6.Battle.UserAddConditionFunctionSerial", "CheckHittable",
                "UserAddConditionFunctionSerial.CheckHittable's roll", rollHook, ReaderHooks.ControlHat);

            // ActSelectUmalo.Init(unit) sets which attacks Umaro picks from by content 296 (Blizzard Orb) and 297 (Rage
            // Ring) in his accessory slots: 0 neither, 1 the ring, 2 the orb, 3 both (4: in Magitek armor).
            static readonly Func<Harmony, bool> umaroHook = Group("Umaro's attacks", g => g.Add(typeof(ActSelectUmalo), "Init",
                postfix: nameof(ReaderHooks.Umaro_Postfix)));
            internal static readonly Readers UmaroOrb = Add("Last.Battle.ActSelectUmalo", "Init.Orb", "ActSelectUmalo.Init", umaroHook, 296);
            internal static readonly Readers UmaroRing = Add("Last.Battle.ActSelectUmalo", "Init.Ring", "ActSelectUmalo.Init", umaroHook, 297);

            // --- beside a static field --------------------------------------------------------------------------
            // These fields are rewritten; the hook adds what the field can't say (Engine.Beyond).

            // ParameterProvider.RingsOfTheDeadId: one armor id, looked for in the accessory slots.
            internal static readonly Readers Undead = Add("Serial.FF6.Management.ParameterProvider", "RingsOfTheDeadId", "ParameterProvider.IsUndead",
                Group("undead", g => g
                    .Add(typeof(Serial.FF6.Management.ParameterProvider), "IsUndead", postfix: nameof(ReaderHooks.Undead_Postfix), args: new[] { typeof(OwnedCharacterData) })
                    .Add(typeof(Serial.FF6.Battle.AddConditionFunctionSerial), "CheckOverrideUnnableFightToUndead", postfix: nameof(ReaderHooks.UndeadDeath_Postfix))));

            // CalcExecuteCorrection.GetEquipAccessoryNum(character, armor ids) counts the accessory slots only, for the
            // Physical- and MagicCorrectionAccessoryIds lists. A list with more to say carries a negative mark (no item
            // has such an id) that names its content ids here.
            internal static readonly Readers AccessoryCount = Add("Last.Battle.CalcExecuteCorrection", "GetEquipAccessoryNum", "CalcExecuteCorrection.GetEquipAccessoryNum",
                Group("accessory counts", g => g.Add(typeof(CalcExecuteCorrection), "GetEquipAccessoryNum", postfix: nameof(ReaderHooks.Accessory_Postfix), priority: Priority.First)));
            internal static readonly Dictionary<int, int[]> AccessoryContent = new Dictionary<int, int[]>();

            internal static int AccessoryMark(string member, int? key) => member switch
            {
                "PhysicalCorrectionAccessoryIds" => -100 - (key ?? 0),
                "MagicCorrectionAccessoryIds" => -200 - (key ?? 0),
                _ => 0,
            };
        }

        static partial class ReaderHooks
        {
            internal const int SketchHat = 23, ControlHat = 27, StealRing = 102, StealRingContent = 298;   // armor ids, a content id

            static OwnedCharacterData OwnerOf(CharacterParameterBase p) => p?.TryCast<PlayerCharacterParameter>()?.parent;

            public static void Exp_Postfix(Serial.FF6.Management.PassiveContentProvider __instance, OwnedCharacterData targetData, int baseValue, ref int __result)
            {
                var content = Readers.DoubleExp.Content;
                if (content == null || !Hooks.IsA<Serial.FF6.Management.PassiveContentProvider>(__instance)) return;
                try { __result = Wears(targetData, content) ? baseValue * 2 : baseValue; }
                catch (Exception e) { Hooks.WarnOnce("item-tables.exp", e); }
            }

            public static void Gil_Postfix(Serial.FF6.Management.PassiveContentProvider __instance,
                Il2CppSystem.Collections.Generic.IEnumerable<OwnedCharacterData> targetData, int baseValue, ref int __result)
            {
                var content = Readers.DoubleGil.Content;
                if (content == null || targetData == null || !Hooks.IsA<Serial.FF6.Management.PassiveContentProvider>(__instance)) return;
                try
                {
                    bool any = false;
                    foreach (var c in new Il2CppSystem.Collections.Generic.List<OwnedCharacterData>(targetData)) any |= Wears(c, content);
                    __result = any ? baseValue * 2 : baseValue;
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.gil", e); }
            }

            public static void Mp_Postfix(Serial.FF6.Management.PassiveContentProvider __instance, OwnedCharacterData targetData, int baseValue, ref int __result)
            {
                int[] one = Readers.OneMp.Content, half = Readers.HalfMp.Content;
                if ((one == null && half == null) || baseValue <= 0 || targetData == null
                    || !Hooks.IsA<Serial.FF6.Management.PassiveContentProvider>(__instance)) return;
                try
                {
                    __result = Wears(targetData, one ?? Readers.OneMp.Literal) ? 1
                        : Wears(targetData, half ?? Readers.HalfMp.Literal) ? RelicMath.HalfCost(baseValue) : baseValue;
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.mp", e); }
            }

            const int Unarmed = 2;   // the weapon type of an empty hand

            public static void SecondWeapon_Postfix(OwnedCharacterData ownedCharacterData, ref bool __result)
            {
                var content = Readers.SecondWeapon.Content;
                var equipment = ownedCharacterData?.EquipmentData;
                if (content == null || equipment == null) return;
                try
                {
                    Last.Data.Master.Weapon Hand(Last.Defaine.EquipSlotType slot) => equipment.ContainsKey(slot) ? equipment[slot]?.Weapon : null;
                    var right = Hand(Last.Defaine.EquipSlotType.Slot1);
                    var left = Hand(Last.Defaine.EquipSlotType.Slot2);
                    __result = right != null && left != null && right.TypeId != Unarmed && left.TypeId != Unarmed && Wears(ownedCharacterData, content);
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.second-weapon", e); }
            }

            public static void FourShots_Postfix(BattleUnitData battleUnitData, ref bool __result)
            {
                var content = Readers.FourShots.Content;
                if (content == null) return;
                try { __result = Wears(battleUnitData?.TryCast<BattlePlayerData>()?.ownedCharacterData, content); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.four-shots", e); }
            }

            public static void FourShotsEquipped_Postfix(OwnedCharacterData characterData, ref bool __result)
            {
                var content = Readers.FourShotsEquipped.Content;
                if (content == null) return;
                try { __result = Wears(characterData, content); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.four-shots-equipped", e); }
            }

            public static void Reequip_Postfix(int contentId, ref bool __result)
            {
                var content = Readers.Reequip.Content;
                if (content != null) __result = content.Contains(contentId);
            }

            public static void HeavyGear_Prefix(OwnedCharacterData target, out List<Lent> __state)
            {
                __state = null;
                if (Readers.HeavyGear.Content == null) return;
                try { __state = LendTo(target, Readers.HeavyGear); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.heavy-gear", e); }
            }

            // The accessory slots as Steal reads them: the ring in one when the effect is due, in none when it isn't.
            public sealed class LentArmor { public OwnedCharacterData Who; public Last.Defaine.EquipSlotType Slot; public OwnedItemData Item; public Last.Data.Master.Armor Was; public bool Placed; }

            public static void Steal_Prefix(Last.Systems.CalcControllerProvider __instance, out List<LentArmor> __state)
            {
                __state = null;
                var content = Readers.BetterSteal.Content;
                if (content == null || !Hooks.IsA<Last.Systems.CalcControllerProvider>(__instance)) return;
                try
                {
                    var c = __instance.userCharaData;
                    var equipment = c?.EquipmentData;
                    if (equipment == null) return;
                    var slots = new[] { Last.Defaine.EquipSlotType.Slot5, Last.Defaine.EquipSlotType.Slot6 };
                    var given = slots.Where(s => equipment.ContainsKey(s) && equipment[s]?.Armor?.Id == StealRing).ToArray();
                    bool due = Wears(c, content);
                    if (due == given.Length > 0) return;
                    var lent = new List<LentArmor>();
                    __state = lent;
                    foreach (var slot in due ? slots.Take(1) : given)
                    {
                        var item = equipment.ContainsKey(slot) ? equipment[slot] : null;
                        if (item == null)   // nothing in the slot: the ring itself for the call
                        {
                            var ring = ContentMaster(StealRingContent);
                            if (ring == null) return;
                            equipment[slot] = new Last.Management.OwnedItemClient().CreateOwnedItem(ring, 1);
                            lent.Add(new LentArmor { Who = c, Slot = slot, Placed = true });
                            continue;
                        }
                        lent.Add(new LentArmor { Item = item, Was = item.Armor });
                        item.Armor = due ? Last.Data.Master.MasterManager.Instance?.GetData<Last.Data.Master.Armor>(StealRing) : null;
                    }
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.steal", e); }
            }

            public static Exception Steal_Finalizer(List<LentArmor> __state, Exception __exception)
            {
                try
                {
                    if (__state != null)
                        foreach (var l in __state)
                            if (l.Placed) l.Who.EquipmentData[l.Slot] = null;
                            else l.Item.Armor = l.Was;
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.steal-return", e); }
                return __exception;
            }

            // +1: the next roll of 100 counts half (the chance doubles); -1: double (the chance halves); 0: as it is.
            [ThreadStatic] static int rollScale;
            [ThreadStatic] static int rollFrame;

            static int Scale(Readers reader, int hat)
            {
                if (reader.Content == null) return 0;
                var execution = BattlePlugManager.Instance()?.BattleActExection;
                var action = execution?.GetActFunction()?.BattleActData ?? execution?.InStagingBattleActData;
                var c = action?.AttackUnitData?.TryCast<BattlePlayerData>()?.ownedCharacterData;
                var equipment = c?.EquipmentData;
                if (equipment == null) return 0;
                var head = equipment.ContainsKey(Last.Defaine.EquipSlotType.Slot4) ? equipment[Last.Defaine.EquipSlotType.Slot4]?.Armor : null;
                return RelicMath.RollScale(head != null && head.Id == hat, Wears(c, reader.Content));
            }

            // Runs just before the roll; a target the game excuses without one leaves the scale to the frame's end.
            public static void Sketch_Postfix(bool __result)
            {
                rollScale = 0;
                if (__result) return;
                try { rollScale = Scale(Readers.BetterSketch, SketchHat); rollFrame = UnityEngine.Time.frameCount; }
                catch (Exception e) { Hooks.WarnOnce("item-tables.sketch", e); }
            }

            public static void Control_Prefix()
            {
                rollScale = 0;
                try { rollScale = Scale(Readers.BetterControl, ControlHat); rollFrame = UnityEngine.Time.frameCount; }
                catch (Exception e) { Hooks.WarnOnce("item-tables.control", e); }
            }

            public static Exception Control_Finalizer(Exception __exception)
            {
                rollScale = 0;
                return __exception;
            }

            public static void Roll_Postfix(int max, ref int __result)
            {
                if (rollScale == 0 || max != 100) return;
                int scale = rollScale;
                rollScale = 0;
                try { if (rollFrame == UnityEngine.Time.frameCount) __result = RelicMath.ScaleRoll(__result, scale); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.roll", e); }
            }

            public static void Umaro_Postfix(ActSelectUmalo __instance, BattleUnitData battleUnitData)
            {
                int[] orb = Readers.UmaroOrb.Content, ring = Readers.UmaroRing.Content;
                if ((orb == null && ring == null) || !Hooks.IsA<ActSelectUmalo>(__instance)) return;
                try
                {
                    var c = battleUnitData?.TryCast<BattlePlayerData>()?.ownedCharacterData;
                    if (c == null || (int)__instance.umaloType > 3) return;
                    __instance.umaloType = (ActSelectUmalo.UmaloType)RelicMath.UmaroSet(
                        Wears(c, orb ?? Readers.UmaroOrb.Literal), Wears(c, ring ?? Readers.UmaroRing.Literal));
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.umaro", e); }
            }

            public static void Undead_Postfix(OwnedCharacterData data, ref bool __result)
            {
                var content = Readers.Undead.Content;
                if (content == null || __result) return;
                try { __result = Wears(data, content); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.undead", e); }
            }

            // An undead target turns a death blow into a cure, but the ring's wearer dies of a level-5 one.
            public static void UndeadDeath_Postfix(CharacterParameterBase targetParameter, Last.Data.Master.Ability ability, ref bool __result)
            {
                var content = Readers.Undead.Content;
                if (content == null || !__result || ability == null) return;
                try { if (ability.ProcessProg == "LEVEL5" && Wears(OwnerOf(targetParameter), content)) __result = false; }
                catch (Exception e) { Hooks.WarnOnce("item-tables.undead-death", e); }
            }

            public static void Accessory_Postfix(OwnedCharacterData ownedCharacterData, Il2CppStructArray<int> equipIds, ref int __result)
            {
                if (equipIds == null || equipIds.Length == 0) return;
                int mark = equipIds[equipIds.Length - 1];   // Want puts it last
                if (mark > -100 || !Readers.AccessoryContent.TryGetValue(mark, out var content)) return;
                try { __result = Count(ownedCharacterData, content); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.accessory-count", e); }
            }
        }
    }

    // The arithmetic of the relic readers, without the game.
    public static class RelicMath
    {
        // GetMPDiameter: Math.Round(cost * 0.5, AwayFromZero)
        public static int HalfCost(int cost) => (int)Math.Round(cost * 0.5f, MidpointRounding.AwayFromZero);

        // ActSelectUmalo.UmaloType: 0 neither, 1 the ring, 2 the orb, 3 both
        public static int UmaroSet(bool orb, bool ring) => (ring ? 1 : 0) + (orb ? 2 : 0);

        // Whether the next roll's chance must double (+1) or halve (-1) for the one the item gives.
        public static int RollScale(bool given, bool due) => given == due ? 0 : due ? 1 : -1;

        // A roll of 0-99 against an even threshold 2n: roll / 2 < n is the same as roll < 2n, and roll * 2 < 2n as roll < n.
        public static int ScaleRoll(int roll, int scale) =>
            roll < 0 || roll > 99 || scale == 0 ? roll : scale > 0 ? roll / 2 : roll * 2;

        // Special 15's MP: 28 and a roll's low three bits (C2/3F50, C2/3F35)
        public static int DearCritical(int roll) => 0x1C + (roll & 7);

        // The evasion that halves what is left of a hit's chance: a hit lands (128 - evasion) in 128 times.
        public static int HalvedHits(int evasion) => evasion >= 128 ? evasion : 128 - (128 - evasion) / 2;
    }
}
