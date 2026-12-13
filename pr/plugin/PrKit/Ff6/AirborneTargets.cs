using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;

namespace PrKit.Ff6
{
    // A unit up in the air (Jump's status) is out of every other unit's targets, as on the SNES, where a jumper
    // leaves the field until its landing. The PR keeps an act's targets from when it was made: a monster's
    // counter to a landing hit, or a spell picked before the jump, hit the jumper in the air. Asked after the
    // game's whole target extraction (BattleTargets): the jumper is dropped from an act that hits several; an act
    // whose only targets are in the air goes to a random unit of that side still on the field. With nobody left
    // there, the game's targets stay. The jumper's own landing is never touched.
    public static class AirborneTargets
    {
        public const int JumpCondition = 420, HideCondition = 416, NotTargetingCondition = 667;
        public static int Dropped, Reaimed;
        static bool applied;
        static string tag = "[kit]";
        static readonly Random Rng = new Random();

        public static void Apply(Harmony h, string logTag = "[kit]")
        {
            if (applied) return;
            applied = true;
            tag = logTag;
            if (BattleTargets.Register(h, "airborne", Decide))
                Kit.Info($"{tag} targets: a unit in the air is out of other units' targets");
            else Kit.Warn($"{tag} targets: airborne rule not hooked (a jumper can be hit in the air)");
        }

        static IReadOnlyList<BattleUnitData> Decide(TargetCheck c)
        {
            var native = c.Native;
            if (native == null || native.Count == 0) return null;
            var attacker = c.Act?.AttackUnitData;
            var keep = new List<BattleUnitData>();
            BattleUnitData firstUp = null;
            foreach (var u in native)
            {
                if (u == null) continue;
                if (InAir(u) && (attacker == null || u.Pointer != attacker.Pointer)) firstUp ??= u;
                else keep.Add(u);
            }
            if (firstUp == null) return null;
            if (keep.Count > 0)
            {
                Dropped++;
                Note($"a unit in the air left out of {Who(attacker)}'s act ({keep.Count} of {native.Count} targets kept)");
                return keep;
            }
            var side = Side(firstUp);
            var standing = new List<BattleUnitData>();
            if (side != null)
                foreach (var u in side)
                    if (u != null && Standing(u)) standing.Add(u);
            if (standing.Count == 0)
            {
                Note($"{Who(attacker)}'s act has only units in the air to hit and nobody else on that side: the game's targets stay");
                return null;
            }
            Reaimed++;
            var pick = standing[Rng.Next(standing.Count)];
            Note($"{Who(attacker)}'s act at a unit in the air goes to {Who(pick)}");
            return new[] { pick };
        }

        static IEnumerable<BattleUnitData> Side(BattleUnitData u)
        {
            var battle = BattlePlugManager.Instance();
            if (battle == null) return null;
            if (u.TryCast<BattlePlayerData>() != null) return battle.GetPlayerUnits();
            return battle.GetEnemyUnits();
        }

        static bool Standing(BattleUnitData u)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            if (p == null || p.CurrentHP <= 0) return false;
            return !Has(u, 5) && !Has(u, 11) && !Has(u, JumpCondition) && !Has(u, HideCondition) && !Has(u, NotTargetingCondition);   // Wound, Petrify
        }

        public static bool InAir(BattleUnitData u) => Has(u, JumpCondition);

        static bool Has(BattleUnitData u, int type)
        {
            var list = u?.BattleUnitDataInfo?.Parameter?.CurrentConditionList;
            if (list == null) return false;
            foreach (var c in list)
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
            if (notes++ < 20) Kit.Info($"{tag} targets: {what}");
        }
    }
}
