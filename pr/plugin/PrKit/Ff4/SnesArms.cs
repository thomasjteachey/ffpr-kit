#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Text.Json;
using HarmonyLib;
using Last.Data.User;
using ParameterProvider = Serial.FF4.Management.ParameterProvider;

namespace PrKit.Ff4
{
    // What a fighter's attack is with what his hands hold, in battle and in the menus (03/9C90-9D13). The remaster has the
    // SNES's sum for one weapon and for the ninja's two, but
    //   * who holds two weapons counts his level and his strength with each, whoever he is (the remaster: only the ninja);
    //   * a bow held in the hand he does everything with loses a fifth (the remaster has nothing of the kind); who uses
    //     either hand loses it in both;
    //   * what a fighter with his bare fists has over his level and strength is the port's own number.
    // "arms" of the port's "ff4_battle": {"fists": [job..], "fist_bonus": 2}
    public static class SnesArms
    {
        static readonly HashSet<int> fists = new HashSet<int>();
        static int bonus;

        public static string Apply(Harmony h)
        {
            if (!(SnesBattle.Part("arms") is JsonElement arms)) return "none";
            foreach (var j in arms.GetProperty("fists").EnumerateArray()) fists.Add(j.GetInt32());
            bonus = arms.GetProperty("fist_bonus").GetInt32();
            return new HookGroup(h, typeof(SnesArms), "attack by the hands")
                .Add(typeof(ParameterProvider), "GetOffensivePower", postfix: nameof(Attack_Postfix), args: new[] { typeof(OwnedCharacterData) })
                .Apply().ToString();
        }

        public static void Attack_Postfix(OwnedCharacterData data, ref int __result)
        {
            try
            {
                var p = data?.Parameter;
                if (p == null) return;
                int level = p.ConfirmedLevel(), power = p.ConfirmedPower();
                if (fists.Contains(data.JobId)) { __result = SnesArmsRules.Fists(level, power, bonus); return; }
                var (right, left) = SnesFight.Hands(data);
                bool bow = SnesFight.HoldsBow(data);
                if (!bow && (SnesFight.Worn(data, 1)?.IsArrow == true || SnesFight.Worn(data, 2)?.IsArrow == true)) return;    // arrows alone: the remaster has the SNES's sum
                if (right == null || left == null) { __result = SnesArmsRules.One((right ?? left)?.Attack ?? 0, level, power); return; }
                bool arrowRight = SnesFight.Worn(data, 1).IsArrow;
                __result = !bow ? SnesArmsRules.Two(right.Attack, left.Attack, level, power)
                    : SnesArmsRules.Bow((arrowRight ? left : right).Attack, (arrowRight ? right : left).Attack, power,
                                        SnesArmsRules.Handy(PrKit.Master.Get<Last.Data.Master.CharacterStatus>(data.characterStatusId)?.DominantArm ?? 0, arrowRight));
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 arms", e); }
        }
    }
}
#endif
