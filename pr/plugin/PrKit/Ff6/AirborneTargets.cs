using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Battle.Function;
using Serial.FF6.Management;

namespace PrKit.Ff6
{
    // A unit up in the air (Jump's status) is out of every other unit's targets, as on the SNES, where a jumper
    // leaves the field until its landing. The PR keeps an act's targets from when it was made: a monster's
    // counter to a landing hit, or a spell picked before the jump, hit the jumper in the air. Checked after the
    // game's target extraction (TargetFunction.ExtractTarget / CommonExtractTarget and the FF6
    // SerialBattleUtility.CommonExtractTarget, at Priority.Last): the jumper is dropped from an act that hits
    // several; an act whose only targets are in the air goes to a random unit of that side still on the field.
    // With nobody left there, the game's targets stay. The jumper's own acts (its landing) are never touched.
    public static class AirborneTargets
    {
        public const int JumpCondition = 420, HideCondition = 416, NotTargetingCondition = 667;
        public static int Seen, Dropped, Reaimed;
        public static string Last = "none";   // the last act checked: attacker -> targets (a mod's harness command reads these counters)
        static bool applied;
        static string tag = "[kit]";
        static readonly Random Rng = new Random();
        static Func<bool> active;

        // on: while it answers false the game's targets stand (null: always on)
        public static void Apply(Harmony h, string logTag = "[kit]", Func<bool> on = null)
        {
            if (applied) return;
            applied = true;
            active = on;
            tag = logTag;
            int n = 0;
            foreach (var name in new[] { "ExtractTarget", "CommonExtractTarget" })
            {
                var m = AccessTools.Method(typeof(TargetFunction), name);
                if (m == null) continue;
                h.Patch(m, postfix: new HarmonyMethod(typeof(AirborneTargets), nameof(Extract_Postfix)) { priority = Priority.Last });
                n++;
            }
            var serial = AccessTools.DeclaredMethod(typeof(SerialBattleUtility), nameof(SerialBattleUtility.CommonExtractTarget));
            if (serial != null)
            {
                h.Patch(serial, postfix: new HarmonyMethod(typeof(AirborneTargets), nameof(Extract_Postfix)) { priority = Priority.Last });
                n++;
            }
            if (n > 0) Kit.Info($"{tag} targets: a unit in the air is out of other units' targets ({n} extraction hooks)");
            else Kit.Warn($"{tag} targets: airborne rule not hooked (a jumper can be hit in the air)");
        }

        public static void Extract_Postfix(BattleActData __0, BattleActData __result)
        {
            if (active != null && !active()) return;
            try
            {
                var act = __result ?? __0;
                if (act != null) Check(act);
                if (__0 != null && __result != null && __0.Pointer != __result.Pointer) Check(__0);
            }
            catch (Exception e) { Hooks.WarnOnce("airborne-targets", e); }
        }

        static void Check(BattleActData act)
        {
            Seen++;
            var targets = act.TargetUnitDatas;
            if (targets == null || targets.Length == 0) return;
            var attacker = act.AttackUnitData;
            var names = new List<string>();
            for (int i = 0; i < targets.Length; i++) if (targets[i] != null) names.Add(Who(targets[i]) + (InAir(targets[i]) ? " (in the air)" : ""));
            Last = $"{Who(attacker)} -> {string.Join(", ", names)}";
            var keep = new List<BattleUnitData>();
            BattleUnitData firstUp = null;
            for (int i = 0; i < targets.Length; i++)
            {
                var u = targets[i];
                if (u == null) continue;
                if (InAir(u) && (attacker == null || u.Pointer != attacker.Pointer)) firstUp ??= u;
                else keep.Add(u);
            }
            if (firstUp == null) return;
            if (keep.Count > 0)
            {
                Dropped++;
                act.ChangeTargetUnits(new Il2CppReferenceArray<BattleUnitData>(keep.ToArray()));
                Note($"a unit in the air left out of {Who(attacker)}'s act ({keep.Count} of {targets.Length} targets kept)");
                return;
            }
            var standing = new List<BattleUnitData>();
            var side = Side(firstUp);
            if (side != null)
                for (int i = 0; i < side.Length; i++)
                    if (side[i] != null && Standing(side[i])) standing.Add(side[i]);
            if (standing.Count == 0)
            {
                Note($"{Who(attacker)}'s act has only units in the air to hit and nobody else on that side: the game's targets stay");
                return;
            }
            Reaimed++;
            var pick = standing[Rng.Next(standing.Count)];
            act.ChangeTargetUnits(new Il2CppReferenceArray<BattleUnitData>(new[] { pick }));
            Note($"{Who(attacker)}'s act at a unit in the air goes to {Who(pick)}");
        }

        internal static BattleUnitData[] Side(BattleUnitData u)
        {
            var battle = BattlePlugManager.Instance();
            if (battle == null) return null;
            if (u.TryCast<BattlePlayerData>() != null)
            {
                var p = battle.GetPlayerUnits();
                if (p == null) return null;
                var a = new BattleUnitData[p.Length];
                for (int i = 0; i < p.Length; i++) a[i] = p[i];
                return a;
            }
            var e = battle.GetEnemyUnits();
            if (e == null) return null;
            var b = new BattleUnitData[e.Length];
            for (int i = 0; i < e.Length; i++) b[i] = e[i];
            return b;
        }

        internal static bool Standing(BattleUnitData u)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            if (p == null || p.CurrentHP <= 0) return false;
            return !Has(u, 5) && !Has(u, 11) && !Has(u, JumpCondition) && !Has(u, HideCondition) && !Has(u, NotTargetingCondition);   // Wound, Petrify
        }

        public static bool InAir(BattleUnitData u) => Has(u, JumpCondition);

        // the unit's statuses as the game reads them (BattleUnitDataInfo.GetConfirmedConditionType: the list the
        // harness prints; a status from the battle's own condition system as well as a forced one)
        internal static bool Has(BattleUnitData u, int type)
        {
            var list = u?.BattleUnitDataInfo?.GetConfirmedConditionType();
            if (list != null)
                foreach (var c in list)
                    if ((int)c == type) return true;
            var own = u?.BattleUnitDataInfo?.Parameter?.CurrentConditionList;
            if (own != null)
                foreach (var c in own)
                    if (c != null && (int)c.ConditionType == type) return true;
            return false;
        }

        static string Who(BattleUnitData u)
        {
            var p = u?.TryCast<BattlePlayerData>();
            if (p != null) return p.ownedCharacterData?.Name ?? "a party member";
            return u == null ? "nobody" : "a monster";
        }

        static int notes;
        static void Note(string what)
        {
            if (notes++ < 40) Kit.Info($"{tag} targets: {what}");
        }
    }
}
