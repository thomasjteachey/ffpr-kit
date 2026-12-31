using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Data.Master;
using Last.Defaine;
using Last.Systems;

namespace PrKit.Ff6
{
    // An attack that blows its targets out of the battle (Sneeze and a mod's attacks like it) takes on anybody in any battle, as on
    // the SNES: its routine marks the target as gone and asks nothing (C2/396C TSB $2F4C). The PR works it out with Escape's
    // function (decompiled BattleFucntion16FF6: Value1 2), which
    //  - always fails for a character in a battle the party can't run from (HitCalc reads the monster party's not_escape);
    //  - knows Sneeze by its ability id alone (isAllEscape: 340, 1322, 1429). A character with another such attack is the
    //    one who leaves (ExecuteEscape), and a monster's takes the first of its targets only.
    // Run, Warp, the items and an attack a unit uses on itself (a monster's flight) stay the game's.
    public static class SnesSneeze
    {
        const int Magic = 1, Run = 6;     // Ability.TypeId
        static Func<bool> enabled;
        static bool applied;
        static string tag = "[kit]";
        internal static int Freed;

        public static bool Apply(Harmony h, string logTag, Func<bool> on)
        {
            enabled = on;
            tag = logTag;
            if (applied) return true;
            applied = true;
            bool ok = Hooks.Patch(h, typeof(BattleFucntion16FF6), "HitCalc", typeof(SnesSneeze), postfix: nameof(HitCalc_Postfix));
            Kit.Info($"{tag} Sneeze: takes on its targets in any battle, as on the SNES {(ok ? "(on)" : "(hook missing)")}");
            return ok;
        }

        public static void HitCalc_Postfix(BattleFucntion16FF6 __instance)
        {
            if (enabled?.Invoke() == false) return;
            try
            {
                var act = __instance?.battleActData;
                var abilities = act?.abilityList;
                if (abilities == null || abilities.Count == 0 || abilities[0] == null || __instance.Value1 != BattleFunctions.LeaveBattle) return;
                if (abilities[0].TypeId is Magic or Run) return;
                var results = __instance.ICalcResultDic;
                if (results == null || act.AttackUnitData == null) return;
                var targets = new List<BattleUnitData>();
                foreach (var unit in results.Keys) targets.Add(unit);
                if (targets.Count == 0 || targets.Exists(u => u == null || u.Pointer == act.AttackUnitData.Pointer)) return;
                __instance.isAllEscape = true;
                foreach (var unit in targets)
                {
                    var r = results[unit];
                    if (r == null || r.GetHitType() == HitType.Hit) continue;
                    r.SetStatus(0, HitType.Hit, 1, new Il2CppSystem.Collections.Generic.List<Condition>(), false);
                    Freed++;
                    Hooks.NoteOnce("snes-sneeze", () => $"{tag} Sneeze: ability {abilities[0].Id} takes in a battle nobody runs from");
                }
            }
            catch (Exception e) { Hooks.WarnOnce("SnesSneeze", e); }
        }
    }
}
