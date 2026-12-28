#if FF4_BUILD || FF5_BUILD || FF6_BUILD
using System;
using System.Collections.Generic;
using System.Linq;
using Last.Battle;
using Last.Data;
using Last.Data.User;
using Last.Defaine;

namespace PrKit
{
    // Who fights in the running battle, for the kit's battle rules, and probes over the harness beside HarnessUnits' (units,
    // unithp, cond, act, equip, finishfight). FF IV and V have them in every test run; an FF VI plugin opts in
    // (Ff6.HarnessBattle.Register, which adds that game's own).
    //   stats <unit>                   a fighter's numbers as the battle's formulas read them (equipment included)
    //   setstat <unit> <name> <value>  write one of them into the fighter's base value for this battle (names as `stats` prints)
    //   partyheal                      the party back to full HP, KO and Petrify removed
    public static class BattleProbes
    {
        static bool registered;

        public static void Register()
        {
            if (registered) return;
            registered = true;
            HarnessUnits.Register();
            Harness.Register("stats", Stats, "stats <unit>: a fighter's numbers as the battle's formulas read them");
            Harness.Register("setstat", SetStat, "setstat <unit> <name> <value>: write a fighter's number for this battle (names as stats prints them)");
            Harness.Register("partyheal", _ => PartyHeal(), "partyheal: every party member back to full HP, KO and Petrify removed (a long idle test fight the monsters would otherwise end)");
        }

        internal static List<BattleUnitData> Players() => HarnessUnits.Players();

        internal static List<BattleUnitData> Enemies() => HarnessUnits.Enemies();

        internal static Il2CppSystem.Collections.Generic.List<ConditionType> Conditions(BattleUnitData u) =>
#if FF6_BUILD
            u?.BattleUnitDataInfo?.GetConfirmedConditionType();
#else
            u?.BattleUnitDataInfo?.GetConditionType();
#endif

        static string Stats(string[] a)
        {
            var u = a.Length > 0 ? HarnessUnits.Unit(a[0]) : null;
            CharacterParameterBase p = u?.BattleUnitDataInfo?.Parameter;
            string who = u == null ? null : HarnessUnits.Describe(a[0], u);
            if (p == null && a.Length > 0 && HarnessUnits.Member(a[0]) is OwnedCharacterData m) (p, who) = (m.Parameter, $"{a[0]} {m.Name}, no battle");
            if (p == null) return "error: stats <unit>";
            return $"{who}: {string.Join(", ", FighterStats.Names.Where(FighterStats.Has).Select(n => $"{n} {FighterStats.Get(p, n)}"))}";
        }

        static string SetStat(string[] a)
        {
            var p = a.Length > 2 ? HarnessUnits.Unit(a[0])?.BattleUnitDataInfo?.Parameter : null;
            if (p == null || !int.TryParse(a[2], out int value)) return "error: setstat <unit> <name> <value>";
            if (!FighterStats.CanSet(a[1])) return $"error: no number {a[1]}";
            int before = FighterStats.Get(p, a[1]);
            return $"setstat {a[0]} {a[1]}: {before} -> {FighterStats.Set(p, a[1], value)}";
        }

        // a long idle test fight (nobody acts, the monsters' turns are what's tested): the party kept standing
        static string PartyHeal()
        {
            var cc = BattlePlugManager.Instance()?.BattleConditionController;
            if (cc == null) return "error: no battle";
            int n = 0;
            foreach (var u in Players())
            {
                var p = u?.BattleUnitDataInfo?.Parameter;
                if (p == null) continue;
                bool fixedOne = false;
                var has = new HashSet<ConditionType>();
                if (p.CurrentConditionList != null) foreach (var c in p.CurrentConditionList) if (c != null) has.Add((ConditionType)c.ConditionType);
                foreach (var t in new[] { ConditionType.UnableFight, ConditionType.Mineralization })
                    if (has.Contains(t)) { cc.InterruptRemoveCondition(u, t); fixedOne = true; }
                if (p.CurrentHP < p.ConfirmedMaxHp()) { p.CurrentHP = p.ConfirmedMaxHp(); fixedOne = true; }
                if (fixedOne) n++;
            }
            return $"partyheal: {n} healed";
        }
    }
}
#endif
