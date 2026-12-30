#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Defaine;

namespace PrKit.Ff4
{
    // A party member who comes in the middle of a battle (03/E000, 02/E149): they are among the party from the start, out of
    // sight, without a turn and out of anyone's reach, until a monster's script lets them in. Their turn comes at once.
    // "arrivals" of the port's "ff4_battle":
    //   {"<monster party>": {"who": <character status>, "job": <job>, "by": [ability..]}}
    public static class SnesArrivals
    {
        const float Full = 100f;

        static Dictionary<int, JsonElement> battles = new Dictionary<int, JsonElement>();
        static BattleUnitData waiting;
        static HashSet<int> by = new HashSet<int>();

        public static string Apply(Harmony h)
        {
            battles = SnesBattle.Rows("arrivals");
            if (battles.Count == 0) return "none";
            BattleLifecycle.FormationReady += Begin;
            BattleLifecycle.Exited += _ => waiting = null;
            return $"{battles.Count} battles: " + new HookGroup(h, typeof(SnesArrivals), "FF IV late arrivals")
                .Add(typeof(BattleProgressATBFF0), "ATBCalc", postfix: nameof(Wait_Postfix))
                .Add(typeof(BattleProgressATBFF6), "ATBCalc", postfix: nameof(Wait_Postfix)).Apply();
        }

        // UpdateGaugeIncrease can still add time to a hidden unit on the no-update list.
        // Keep just this member's gauge empty until the scripted entrance.
        public static void Wait_Postfix(BattleUnitData battleUnitData, ref float __result)
        {
            if (waiting != null && battleUnitData?.Pointer == waiting.Pointer) __result = 0f;
        }

        static BattleProgressATB Gauges => BattlePlugManager.Instance()?.BattleProgress?.TryCast<BattleProgressATB>();

        static void Begin(BattlePlugManager battle)
        {
            waiting = null;
            try
            {
                int party = BattleLedger.PartyId(battle) ?? 0;
                if (!battles.TryGetValue(party, out var a)) return;
                int job = SnesBattle.Number(a, "job");
                var who = BattleProbes.Players().FirstOrDefault(u => SnesActs.Hero(u) is { } hero && hero.characterStatusId == SnesBattle.Number(a, "who") && (job == 0 || hero.JobId == job));
                if (who == null) { Kit.Info($"[ff4battle] battle {party}: the one who comes later isn't in the party"); return; }
                (waiting, by) = (who, SnesBattle.Numbers(a, "by"));
                battle.BattleConditionController.InterruptAddCondition(who, ConditionType.Hide);
                Gauges?.SetNotUpdateATBGaugeUnit(who);
                Gauges?.ChangeATBGaugeByUnitData(who, 0);
                Show(false);
                Kit.Info($"[ff4battle] battle {party}: {Harness.Who(who)} waits out of sight");
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 arrival's wait", e); }
        }

        internal static void Acted(int ability)
        {
            if (waiting == null || !by.Contains(ability)) return;
            var who = waiting;
            Show(true);
            waiting = null;
            BattlePlugManager.Instance()?.BattleConditionController?.InterruptRemoveCondition(who, ConditionType.Hide);
            Gauges?.RemoveNotUpdateATBGaugeUnit(who);
            Gauges?.ChangeATBGaugeByUnitData(who, Full);
            Kit.Info($"[ff4battle] {Harness.Who(who)} arrives");
        }

        static void Show(bool on)
        {
            var sprite = waiting?.BattleUnitDataInfo?.BattleSpriteEntity;
            if (sprite == null) return;
            sprite.gameObject.SetActive(on);
            if (sprite.Shadow != null) sprite.Shadow.gameObject.SetActive(on);
        }
    }
}
#endif
