#if PRKIT_PORTS
using System;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Defaine;

namespace PrKit.Ff4
{
    // The SNES's Regen (03/E3FA, 03/A9FF): one party-wide healing for the rest of the battle, by the level of who prayed. The
    // remaster heals a part of each member's full HP at a pace set by intellect. "regen" of the port's "ff4_battle":
    //   {"condition": 24, "ticks": 6, "divide": 2, "more": {"when": 240, "times": 6}, "ends_with": 12}
    // every member who isn't dead or stone gets level / divide, `times` as much while the switch is set, each `ticks` ticks of
    // the SNES's timers. ends_with: it is over once that character is out (dead, stone, paralysed, asleep, charmed, berserk).
    public static class SnesRegen
    {
        const float Step = 0.13333334f;      // what the remaster's countdown takes one off for
        static readonly ConditionType[] Out = { ConditionType.UnableFight, ConditionType.Mineralization, ConditionType.Paralysis, ConditionType.Sleep, ConditionType.Confusion, ConditionType.Bersak };

        static int condition, type, ticks, divide, more, times, endsWith;
        static int amount;                   // what a tick heals in this battle
        static float cycle;

        public static string Apply(Harmony h)
        {
            if (SnesBattle.Part("regen") is not JsonElement r) return "the game's own";
            (condition, ticks, divide, endsWith) = (SnesBattle.Number(r, "condition"), SnesBattle.Number(r, "ticks"), Math.Max(1, SnesBattle.Number(r, "divide", 1)), SnesBattle.Number(r, "ends_with"));
            if (r.TryGetProperty("more", out var m)) (more, times) = (SnesBattle.Number(m, "when", -1), SnesBattle.Number(m, "times", 1));
            else more = -1;
            BattleLifecycle.Entered += _ => amount = 0;
            TicksHoldNoTurn.Patch(h, () => cycle > 0);
            return new HookGroup(h, typeof(SnesRegen), "FF IV SNES Regen")
                .Add(typeof(RegenerationConditionFunction), "Start", postfix: nameof(Start_Postfix))
                .Add(typeof(RegenerationConditionFunction), "GenerateRegeneHeal", prefix: nameof(Heal_Prefix)).Apply().ToString();
        }

        // the act is over: did it bring the status? (its function: 9, a condition for as long as it lasts)
        internal static void Acted(BattleUnitData who, Last.Data.Master.Ability ability)
        {
            if (condition != 0 && Brings(ability)) Prayed(who);
        }

        static bool Brings(Last.Data.Master.Ability ability)
        {
            var g = PrKit.Master.Get<Last.Data.Master.FunctionGroup>(ability?.BattleFunctionGroupId ?? 0);
            return g != null && (g.Function1Id == 9 && g.Function1Value1 == condition || g.Function2Id == 9 && g.Function2Value1 == condition || g.Function3Id == 9 && g.Function3Value1 == condition);
        }

        static void Prayed(BattleUnitData who)
        {
            int level = FighterStats.Get(who, "Level");
            amount = level / divide * (more >= 0 && SnesBattle.Switch(more) ? times : 1);
            cycle = Math.Max(1f, ticks * SnesTimers.TickSeconds() / Step);
            foreach (var u in BattleProbes.Players())
                if (u.BattleUnitDataInfo?.BattleConditionFunction is { } all)
                    foreach (var f in all) if (f?.TryCast<RegenerationConditionFunction>() is { } own) Start_Postfix(own);
            SnesBattle.Tell(() => $"regen of {Harness.Who(who)}, level {level}: {amount} every {ticks} ticks ({cycle * Step:0.0} s)");
        }

        public static void Start_Postfix(RegenerationConditionFunction __instance)
        {
            try { if (cycle > 0) __instance.initRegeneGenerateCount = __instance.regeneGenerateCount = cycle; }
            catch (Exception e) { Hooks.WarnOnce("ff4 regen start", e); }
        }

        public static bool Heal_Prefix(RegenerationConditionFunction __instance)
        {
            try
            {
                var control = BattlePlugManager.Instance()?.BattleConditionController;
                var party = BattleProbes.Players().ToList();
                if (amount == 0) Prayed(party.FirstOrDefault(SnesActs.Stands));        // something else brought the status
                if (endsWith > 0 && party.Any(u => SnesActs.Hero(u)?.characterStatusId == endsWith && Out.Any(c => SnesActs.Has(u, (int)c))))
                {
                    foreach (var u in party) control?.InterruptRemoveCondition(u, condition);
                    SnesBattle.Tell(() => "regen is over");
                    return false;
                }
                __instance.healValue = amount;
                if (cycle > 0) __instance.initRegeneGenerateCount = cycle;
                // whoever was down when it began, or fell and got up, is healed with the others
                type = type > 0 ? type : PrKit.Master.Get<Last.Data.Master.Condition>(condition)?.ConditionType ?? 0;
                foreach (var u in party)
                    if (SnesActs.Stands(u) && !SnesActs.Has(u, type) && !SnesActs.Has(u, (int)ConditionType.Mineralization)) control?.InterruptAddCondition(u, condition);
                SnesBattle.Tell(() => $"regen: {amount}");
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 regen", e); }
            return true;
        }
    }
}
#endif
