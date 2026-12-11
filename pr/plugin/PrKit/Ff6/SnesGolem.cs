using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Calc;
using Last.Data;
using Last.Data.User;
using Last.Defaine;
using Last.Defaine.User;
using Last.Systems;
using Conditions = Il2CppSystem.Collections.Generic.List<Last.Data.Master.Condition>;
using ContentFlags = Il2CppSystem.Collections.Generic.List<int>;
using Resistances = Il2CppSystem.Collections.Generic.Dictionary<int, int>;

namespace PrKit.Ff6
{
    // Apply SNES-style wall HP, interception and mitigation for mods that supply their own block chance and defense.
    public static class SnesGolem
    {
        static Func<bool> enabled;
        static int blockChance;
        static int wallDefense;

        public static bool Apply(Harmony h, Func<bool> on, int blockChanceOutOf256, int defense)
        {
            enabled = on;
            blockChance = blockChanceOutOf256;
            wallDefense = defense;
            bool ok = true;
            void P(bool installed) => ok &= installed;
            P(Hooks.Patch(h, typeof(BattleFieldConditionController), "Add", typeof(SnesGolem), prefix: nameof(Field_Prefix),
                          args: new[] { typeof(FieldConditionType), typeof(FieldConditionData) }));
            P(Hooks.Patch(h, typeof(BattleUtility), "IsDefencedGolem", typeof(SnesGolem), postfix: nameof(Golem_Postfix)));
            P(Hooks.Patch(h, typeof(CalcExecuteFF6), "PhysicalExecution", typeof(SnesGolem),
                prefix: nameof(Wall_Prefix), finalizer: nameof(Wall_Finalizer)));
            foreach (var (type, method) in new[]
            {
                (typeof(EnemyCharacterParameter), "ConfirmedAccuracyRate"),
                (typeof(PlayerCharacterParameter), "ConfirmedAccuracyRate"),
                (typeof(PlayerCharacterParameter), "GetArmConfirmedAccuracyRate"),
            })
                P(Hooks.Patch(h, AccessTools.Method(type, method), typeof(SnesGolem),
                    postfix: nameof(WallAccuracy), priority: Priority.Last));
            P(Hooks.Patch(h, typeof(GroupMasterUtility), "GetContentFlagList", typeof(SnesGolem), postfix: nameof(WallMachineFlags)));
            P(Hooks.Patch(h, typeof(PlayerCharacterParameter), "ConfirmedDefense", typeof(SnesGolem), postfix: nameof(WallDefense)));
            P(Hooks.Patch(h, AccessTools.Method(typeof(PlayerCharacterParameter), "ConfirmedResistanceAttributeList"), typeof(SnesGolem),
                postfix: nameof(WallElements), priority: Priority.Last));
            P(Hooks.Patch(h, typeof(BattleUtility), "CheckHaveCondition", typeof(SnesGolem),
                postfix: nameof(WallStatus), args: new[] { typeof(Conditions), typeof(ConditionType) }));
            return ok;
        }

        static BattleActData Staging() => BattlePlugManager.Instance()?.BattleActExection?.InStagingBattleActData;

        public static void Field_Prefix(FieldConditionType __0, FieldConditionData __1)
        {
            if (enabled?.Invoke() != true || __0 != FieldConditionType.Golem || __1 == null) return;
            try
            {
                var caster = Staging()?.AttackUnitData?.BattleUnitDataInfo?.Parameter;
                if (caster == null) return;
                int was = __1.DataA, max = caster.ConfirmedMaxHp();
                if (max <= 0 || max == was) return;
                __1.DataA = max;
                Hooks.NoteOnce("items-golem-hp", () => $"[golem] wall HP {was} -> {max}, the caster's max HP");
            }
            catch (Exception e) { Hooks.WarnOnce("SnesGolemHp", e); }
        }

        // one 50% roll per act and target (the game asks several times a hit)
        static readonly Dictionary<(IntPtr, IntPtr), bool> golemRoll = new Dictionary<(IntPtr, IntPtr), bool>();
        static int golemFrame = -1;

        const int AlwaysHit = 255, AlwaysHitFlag = 1;
        [ThreadStatic] static (IntPtr Target, IntPtr Status, IntPtr Attacker, int? MachineFlagGroup) wallTarget;

        public static void Wall_Prefix(CharacterParameterBase user, CharacterParameterBase target, OwnedItemData item,
            int contentFlagGroupId, ref CorpsId targetCorpsId, ref bool isDefendInvoked, bool isDefencedGolem,
            out (IntPtr Target, IntPtr Status, IntPtr Attacker, int? MachineFlagGroup) __state)
        {
            __state = wallTarget;
            wallTarget = default;
            if (enabled?.Invoke() != true || !isDefencedGolem || target == null) return;
            wallTarget = (target.Pointer, target.CurrentConditionList?.Pointer ?? IntPtr.Zero,
                user?.Pointer ?? IntPtr.Zero, item?.IsMachine == true ? contentFlagGroupId : (int?)null);
            targetCorpsId = CorpsId.Front;
            isDefendInvoked = false;
        }

        public static void Wall_Finalizer((IntPtr Target, IntPtr Status, IntPtr Attacker, int? MachineFlagGroup) __state) => wallTarget = __state;

        // PhysicalExecution returns Miss before it charges the wall if its regular evasion roll
        // fails. An accepted Golem block uses the native 255 accuracy branch, which skips that roll.
        public static void WallAccuracy(CharacterParameterBase __instance, ref int __result)
        {
            if (wallTarget.Attacker != IntPtr.Zero && __instance.Pointer == wallTarget.Attacker) __result = AlwaysHit;
        }

        // Tools load accuracy from the item after reading the attacker. Give this calculation
        // the native always-hit flag without modifying the shared flag group.
        public static void WallMachineFlags(int groupId, ref ContentFlags __result)
        {
            if (wallTarget.MachineFlagGroup != groupId || __result?.Contains(AlwaysHitFlag) == true) return;
            var flags = new ContentFlags();
            if (__result != null)
                foreach (int flag in __result) flags.Add(flag);
            flags.Add(AlwaysHitFlag);
            __result = flags;
        }

        public static void WallDefense(PlayerCharacterParameter __instance, ref int __result)
        {
            if (wallTarget.Target != IntPtr.Zero && __instance.Pointer == wallTarget.Target) __result = wallDefense;
        }

        public static void WallElements(PlayerCharacterParameter __instance, ref Resistances __result)
        {
            if (wallTarget.Target != IntPtr.Zero && __instance.Pointer == wallTarget.Target) __result = new Resistances();
        }

        public static void WallStatus(Conditions __0, ConditionType __1, ref bool __result)
        {
            if (__result && wallTarget.Status != IntPtr.Zero && __0?.Pointer == wallTarget.Status &&
                (__1 == ConditionType.Proteus || __1 == ConditionType.Defend || __1 == ConditionType.Trance)) __result = false;
        }

        public static void Golem_Postfix(CharacterParameterBase __0, ref bool __result)
        {
            if (!__result || enabled?.Invoke() != true || __0 == null) return;
            try
            {
                var act = Staging();
                int f = UnityEngine.Time.frameCount;
                if (f != golemFrame) { golemRoll.Clear(); golemFrame = f; }
                var key = (act?.Pointer ?? IntPtr.Zero, __0.Pointer);
                if (!golemRoll.TryGetValue(key, out bool block))
                {
                    block = Random.Shared.Next(256) < blockChance;
                    golemRoll[key] = block;
                    Hooks.NoteOnce("items-golem-roll", () => $"[golem] wall block chance {blockChance}/256");
                }
                if (!block) __result = false;
            }
            catch (Exception e) { Hooks.WarnOnce("SnesGolem", e); }
        }

    }
}
