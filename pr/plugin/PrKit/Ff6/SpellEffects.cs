using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Battle.Function;
using Last.Data;
using Last.Data.Master;
using Last.Defaine.Master;
using Last.Management;
using Last.Systems;

namespace PrKit.Ff6
{
    // Applies a mod's SpellEffectRules: what its battle code does with an attack that no function of the PR's does.
    // The ability's row carries everything the PR can do (its damage or healing, its statuses, its range); a rule changes
    // only the step it names:
    //   targets    after the game's own extraction (BattleTargets), once per act, the same for each of its functions;
    //   hits       inside HitCalc: the native loop calculates every entry of the act's targets and sums the entries of
    //              one unit, so the targets are repeated for that loop only, with the act's own number of targets kept
    //              for the damage that is split;
    //   amounts    on the calculator's result, before the mod's and the game's later steps (BattleCalcs);
    //   statuses   in the calculator's add-status results, which decide both what is shown and what is applied;
    //   thefts     in BattleFunction52FF6.StealItem.
    // An act that Runic took is left alone; one that Reflect turned hits the units it was turned to.
    public static class SpellEffects
    {
        // One act of an ability with a rule. Holding the act keeps its address from being used for another one.
        internal sealed class Plan
        {
            public SpellEffectRule Rule;
            public BattleActData Act;
            public int Frame;
            public BattleUnitData[] Units;                 // the targets a rule picked, null: the game's
            public Dictionary<IntPtr, int> Taken;          // attacks per unit, when each picks its own
            public bool Whiff;                             // no target has what the ability asks for: a miss
            public int Strikes;                            // attacks on the same targets
            public int Level = -1;                         // of the target picked for the amount
            public Dictionary<IntPtr, int[]> StatusRolls;  // by the unit's parameters
            public bool? Steals;
        }

        // One function's HitCalc of such an act.
        public sealed class Cast
        {
            internal Cast Previous;
            internal Plan Plan;
            internal IntPtr Function;
            internal FunctionType Type;
            internal Il2CppReferenceArray<BattleUnitData> Targets;   // the act's own while its targets are repeated
            internal int Calculations;
            internal int[] Statuses;                                 // what the current target's group is narrowed to
        }

        static readonly Dictionary<int, SpellEffectRule> rules = new Dictionary<int, SpellEffectRule>();
        static readonly List<Plan> plans = new List<Plan>();
        const int KeptPlans = 12, SameActFrames = 1800;
        static readonly Random Rng = new Random();
        static Func<bool> enabled;
        static string tag = "[kit]";
        static int maxValue;
        [ThreadStatic] static Cast active;

        static int Next(int n) => Rng.Next(n);
        static bool On => rules.Count > 0 && enabled?.Invoke() != false;

        // Whether a rule gives the ability's amount in place of the game's calculation: a mod's own corrections of that
        // calculation have nothing to correct.
        public static bool SetsAmount(int abilityId) =>
            On && rules.TryGetValue(abilityId, out var r) && r.OwnAmount;

        // Whether the act being calculated tries no theft (its "steal" chance failed): for a mod with its own steal rule.
        public static bool StealFailed => active != null && !Steals(active.Plan);

        // on: while it answers false the game's own way stands (null: always on)
        public static bool Apply(Harmony h, IEnumerable<SpellEffectRule> list, Func<bool> on = null, string logTag = "[kit]")
        {
            if (rules.Count > 0) return true;
            tag = logTag;
            enabled = on;
            var all = list.ToList();
            if (all.Count == 0) return true;
            var hooks = new HookGroup(h, typeof(SpellEffects), "FF6 spell effects")
                .Add(typeof(BattleBasicFunction), "GetCalcInfo", postfix: nameof(CalcInfo_Postfix));
            foreach (var type in new[] { typeof(BattleBasicFunction), typeof(BattleFunction2), typeof(BattleFunction23), typeof(BattleFunction52FF6) })
                hooks.Add(type, "HitCalc", prefix: nameof(HitCalc_Prefix), postfix: nameof(HitCalc_Postfix), finalizer: nameof(HitCalc_Finalizer));
            hooks.Add(typeof(CalcControllerProvider), "GetAddConditionStatus", prefix: nameof(Statuses_Prefix), postfix: nameof(Statuses_Postfix),
                      args: new[] { typeof(Il2CppStructArray<int>) })
                 .Add(typeof(CalcControllerProvider), "GetAddConditionStatus", postfix: nameof(Status_Postfix), args: new[] { typeof(int) })
                 .Add(typeof(BattleFunction52FF6), "StealItem", prefix: nameof(StealItem_Prefix));
            if (!hooks.Apply().Success) return false;
            if (!BattleTargets.Register(h, "spell effects", Targets) || !BattleCalcs.RegisterMultiplier(h, "spell effects", Factor) ||
                !BattleCalcs.RegisterOverride(h, "spell effects", Amount) ||
                !BattleCalcs.RegisterClamp(h, "spell effects", c => Calculating(c) == null ? null : (0, MaxValue()))) return false;
            foreach (var rule in all) rules[rule.AbilityId] = rule;
            Singles();
            Harness.Register("spelleffects", _ => State(), "spelleffects: the abilities whose effect the kit applies, and the last acts of them");
            Kit.Info($"{tag} spell effects: {rules.Count} abilities do what no function of the game's does ({string.Join(" ", rules.Keys.OrderBy(k => k))})");
            return true;
        }

        // The abilities the game's sword acts repeat by their id, each time as an act of its own (SpecialSwordActFunction):
        // a mod's ability there strikes once.
        static void Singles()
        {
            foreach (var rule in rules.Values.Where(r => r.Single))
            {
                try
                {
                    if (Begins(SpecialSwordActFunction.FierceSwordAbilityIds, rule.AbilityId))
                        SpecialSwordActFunction.FierceSwordAbilityIds = None();
                    else if (Begins(SpecialSwordActFunction.DancingSwordAbilityIds, rule.AbilityId))
                        SpecialSwordActFunction.DancingSwordAbilityIds = None();
                    else Kit.Warn($"{tag} spell effects: ability {rule.AbilityId} isn't one the game repeats");
                }
                catch (Exception e) { Hooks.WarnOnce("spell-effects-single", e); }
            }

            static bool Begins(Il2CppStructArray<int> ids, int id) => ids != null && ids.Length > 0 && ids[0] == id;
            static Il2CppStructArray<int> None() => new Il2CppStructArray<int>(new[] { -1, -1, -1, -1 });
        }

        // --- the act ------------------------------------------------------------------------------------------

        static Plan PlanOf(BattleActData act)
        {
            if (act == null || act.isMagicSealSword) return null;
            var abilities = act.abilityList;
            if (abilities == null || abilities.Count == 0 || abilities[0] == null ||
                !rules.TryGetValue(abilities[0].Id, out var rule)) return null;
            int frame = UnityEngine.Time.frameCount;
            var plan = plans.Find(p => p.Act.Pointer == act.Pointer && p.Rule == rule);
            if (plan != null && frame - plan.Frame <= SameActFrames)
            {
                plan.Frame = frame;
                return plan;
            }
            if (plan != null) plans.Remove(plan);
            if (plans.Count >= KeptPlans) plans.RemoveAt(0);
            plan = new Plan { Rule = rule, Act = act, Frame = frame, Strikes = rule.RandomTargets ? 1 : rule.Strikes(Next) };
            plans.Add(plan);
            return plan;
        }

        static IReadOnlyList<BattleUnitData> Targets(TargetCheck check)
        {
            if (!On) return null;
            var plan = PlanOf(check.Act);
            if (plan == null || !plan.Rule.PicksTargets || check.Native.Count == 0) return null;
            if (plan.Units != null) return plan.Units;
            var turned = check.Act.ReflectUnitDatas;
            if (plan.Rule.RandomTargets)
            {
                var pool = check.Native.ToList();
                if (turned == null || turned.Length == 0)
                {
                    var side = AirborneTargets.Side(check.Native[0])?.Where(u => u != null && AirborneTargets.Standing(u)).ToList();
                    if (side != null && side.Count > 0) pool = side;
                }
                var taken = plan.Rule.Spread(pool.Count, Next);
                plan.Taken = new Dictionary<IntPtr, int>();
                var hit = new List<BattleUnitData>();
                for (int i = 0; i < pool.Count; i++)
                    if (taken[i] > 0) { hit.Add(pool[i]); plan.Taken[pool[i].Pointer] = taken[i]; }
                plan.Units = hit.ToArray();
            }
            else
            {
                // the rule names the condition's row, a unit's list its type (Reflect: row 24, type 413)
                int only = plan.Rule.OnlyCondition == 0 ? 0 : (int)(Master.Get<Condition>(plan.Rule.OnlyCondition)?.ConditionType ?? 0);
                var has = check.Native.Select(u => only == 0 || AirborneTargets.Has(u, only)).ToList();
                var stay = plan.Rule.Stay(has, Next);
                plan.Whiff = stay.Count == 0;
                plan.Units = plan.Whiff ? new[] { check.Native[0] } : stay.Select(i => check.Native[i]).ToArray();
            }
            Note(plan, () => $"targets {Who(check.Native)} -> " +
                             (plan.Whiff ? "none: a miss" : string.Join(", ", plan.Units.Select(u => Harness.Who(u) + Times(plan, u)))));
            return plan.Units;

            static string Times(Plan p, BattleUnitData u) => p.Taken != null && p.Taken.TryGetValue(u.Pointer, out int n) && n > 1 ? $" x{n}" : "";
        }

        // --- a function's calculation ---------------------------------------------------------------------------

        public static void HitCalc_Prefix(BattleBasicFunction __instance, out Cast __state)
        {
            __state = null;
            try
            {
                // a subclass's HitCalc calls its base's: one calculation
                if (!On || active != null && active.Function == __instance.Pointer || !Hooks.IsA<BattleBasicFunction>(__instance)) return;
                var act = __instance.battleActData;
                var plan = PlanOf(act);
                var targets = act?.TargetUnitDatas;
                if (plan == null || targets == null || targets.Length == 0) return;
                var cast = new Cast { Previous = active, Plan = plan, Function = __instance.Pointer, Type = __instance.typeId };
                if (plan.Rule.ChangesStatus && plan.StatusRolls == null)
                {
                    var rolls = plan.Rule.StatusRolls(targets.Length, Next);
                    plan.StatusRolls = new Dictionary<IntPtr, int[]>();
                    for (int i = 0; i < targets.Length; i++)
                        if (Key(targets[i]) is IntPtr key && key != IntPtr.Zero) plan.StatusRolls[key] = rolls[i];
                }
                __state = active = cast;
                if (cast.Type != FunctionType.Magic && cast.Type != FunctionType.Physical && cast.Type != FunctionType.BaseValueFixedHPMagic) return;
                var repeated = new List<BattleUnitData>();
                for (int round = 0, left = 1; left > 0; round++)
                {
                    left = 0;
                    foreach (var unit in targets)
                    {
                        int hits = Attacks(plan, unit, targets.Length);
                        if (round < hits) repeated.Add(unit);
                        if (round + 1 < hits) left++;
                    }
                }
                if (repeated.Count <= targets.Length) return;
                cast.Targets = targets;
                act.ChangeTargetUnits(new Il2CppReferenceArray<BattleUnitData>(repeated.ToArray()));
            }
            catch (Exception e) { Hooks.WarnOnce("spell-effects-hits", e); }
        }

        // a unit that took the place of the one picked (a guard) takes its attacks
        static int Attacks(Plan plan, BattleUnitData unit, int targets) =>
            plan.Taken == null || unit == null ? plan.Strikes
            : plan.Taken.TryGetValue(unit.Pointer, out int n) ? n
            : targets == 1 ? plan.Rule.BaseHits : 1;

        public static void CalcInfo_Postfix(BattleBasicFunction __instance, ref CalcInfo __result)
        {
            var cast = active;
            if (cast?.Targets == null || cast.Function != __instance.Pointer) return;
            cast.Calculations++;
            if (cast.Plan.Taken != null) __result.targetSum = 1;   // attacks of their own, each on one unit
            else
            {
                var turned = cast.Plan.Act.ReflectUnitDatas;
                __result.targetSum = turned != null && turned.Length > 0 ? turned.Length : cast.Targets.Length;
            }
        }

        public static void HitCalc_Postfix(BattleBasicFunction __instance, Cast __state)
        {
            if (__state == null) return;
            Restore(__state);
            Note(__state.Plan, () =>
            {
                var text = new List<string>();
                var results = __instance.ICalcResultDic;
                var targets = __state.Plan.Act.TargetUnitDatas;
                if (results != null && targets != null)
                    foreach (var unit in targets)
                        if (unit != null && results.TryGetValue(unit, out var r) && r != null)
                            text.Add($"{Harness.Who(unit)} {r.GetHitType()} {r.GetValue(false)}{Names(r.GetConditions())}");
                return $"{__state.Type}{(__state.Calculations > 0 ? $" ({__state.Calculations} attacks)" : "")}: {string.Join(", ", text)}";
            });
        }

        public static void HitCalc_Finalizer(Cast __state)
        {
            if (__state != null) Restore(__state);
        }

        static void Restore(Cast cast)
        {
            if (active == cast) active = cast.Previous;
            if (cast.Targets == null) return;
            cast.Plan.Act.ChangeTargetUnits(cast.Targets);
            cast.Targets = null;
        }

        // --- amounts --------------------------------------------------------------------------------------------

        static Plan Calculating(BattleCalc c) => !On ? null : c.Act != null ? PlanOf(c.Act) : active?.Plan;

        static double? Factor(BattleCalc c)
        {
            var plan = Calculating(c);
            if (plan == null || !plan.Rule.Scales || c.Value <= 0 || c.Provider == null) return null;
            var r = plan.Rule;
            var by = c.Provider.attack;
            if (by == null) return null;
            int now = r.Scale(c.Value, r.Humans > 1 && Human(c.Target), by.ConfirmedLevel(), by.ConfirmedVitality(), by.CurrentHP, by.ConfirmedMaxHp());
            if (now == c.Value) return null;
            Note(plan, () => $"scaled on {Harness.Who(c.Target)}: {now} (the game's {c.Value})");
            return (double)now / c.Value;
        }

        // A character counts as human, as on the SNES, which gives each of them the flag.
        static bool Human(BattleUnitData unit) =>
            unit != null && (unit.TryCast<BattlePlayerData>() != null || ((unit.TryCast<BattleEnemyData>()?.GetMonster()?.Species ?? 0) & HumanSpecies) != 0);

        const int HumanSpecies = 2;

        static CalcOverride? Amount(BattleCalc c)
        {
            var plan = Calculating(c);
            if (plan == null || c.Kind == 0) return null;
            if (plan.Whiff) return new CalcOverride(0, HitType.Miss);
            if (c.NativeHitType == HitType.Miss || c.NativeHitType == HitType.Non || !plan.Rule.OwnAmount) return null;
            if ((plan.Rule.MpShare > 0 || plan.Rule.Fixed > 0) && c.Kind != CalcSite.MagicKind) return null;
            var target = c.Provider?.target ?? c.Target?.BattleUnitDataInfo?.Parameter;
            if (plan.Rule.LevelFactor > 0 && plan.Level < 0)
            {
                var units = plan.Act.TargetUnitDatas;
                var one = units != null && units.Length > 0 ? units[Next(units.Length)] : c.Target;
                plan.Level = one?.BattleUnitDataInfo?.Parameter?.ConfirmedLevel() ?? target?.ConfirmedLevel() ?? 0;
            }
            int steps = plan.Rule.StepsDivisor > 0 ? UserDataManager.Instance()?.Steps ?? 0 : 0;
            var value = plan.Rule.Amount(steps, plan.Level, target?.CurrentMP ?? 0, target?.ConfirmedMaxMp() ?? 0, MaxValue());
            if (value.HasValue)
                Note(plan, () => $"amount on {Harness.Who(c.Target)}: {value} (the game's {c.NativeValue})" +
                                 (plan.Rule.StepsDivisor > 0 ? $", {steps} steps" : plan.Rule.LevelFactor > 0 ? $", level {plan.Level}"
                                  : $", MP {target?.CurrentMP}/{target?.ConfirmedMaxMp()}"));
            return value.HasValue ? new CalcOverride(value.Value) : (CalcOverride?)null;
        }

        // the game's limit for one hit, which a mod's data may raise
        static int MaxValue()
        {
            if (maxValue > 0) return maxValue;
            var all = Master.All<GameConstantInt>();
            if (all != null)
                foreach (var kv in all)
                    if (kv.Value?.KeyName == "MAX_HIT_VALUE") maxValue = kv.Value.Value1;
            return maxValue > 0 ? maxValue : 9999;
        }

        // --- statuses ------------------------------------------------------------------------------------------

        static bool AddsStatus(Cast cast) =>
            cast != null && (cast.Plan.Whiff || cast.Plan.Rule.ChangesStatus) &&
            (cast.Type == FunctionType.AddCondition || cast.Type == FunctionType.AddConditionMulti);

        static int[] Left(Cast cast, CalcControllerProvider calculator, int[] ids)
        {
            var plan = cast.Plan;
            if (plan.Whiff) return Array.Empty<int>();
            var target = calculator.target;
            return target != null && plan.StatusRolls != null && plan.StatusRolls.TryGetValue(target.Pointer, out var rolls)
                ? plan.Rule.Pick(ids, rolls) : ids;
        }

        // a group of statuses: the game asks for each of them in turn
        public static void Statuses_Prefix(CalcControllerProvider __instance, Il2CppStructArray<int> __0)
        {
            var cast = active;
            if (!AddsStatus(cast) || __0 == null) return;
            try { cast.Statuses = Left(cast, __instance, __0.ToArray()); }
            catch (Exception e) { Hooks.WarnOnce("spell-effects-statuses", e); }
        }

        public static void Statuses_Postfix()
        {
            if (active != null) active.Statuses = null;
        }

        public static void Status_Postfix(CalcControllerProvider __instance, int __0, ICalcResult __result)
        {
            var cast = active;
            if (__result == null || !AddsStatus(cast)) return;
            try
            {
                var left = cast.Statuses ?? Left(cast, __instance, new[] { __0 });
                if (Array.IndexOf(left, __0) < 0) __result.SetStatus(0, HitType.Miss, 0, null, false);
            }
            catch (Exception e) { Hooks.WarnOnce("spell-effects-status", e); }
        }

        // --- thefts --------------------------------------------------------------------------------------------

        static bool Steals(Plan plan) => plan.Rule.StealChance <= 1 || (plan.Steals ??= Next(plan.Rule.StealChance) == 0);

        public static void StealItem_Prefix(ref bool __0)
        {
            if (!__0 || active == null || Steals(active.Plan)) return;
            __0 = false;
            Note(active.Plan, () => "no theft this time");
        }

        // --- the log ------------------------------------------------------------------------------------------

        static IntPtr? Key(BattleUnitData unit) => unit?.BattleUnitDataInfo?.Parameter?.Pointer;

        static readonly List<string> last = new List<string>();

        static void Note(Plan plan, Func<string> text)
        {
            if (!Harness.Active) return;
            try
            {
                var line = $"[spell effect] ability {plan.Rule.AbilityId} by {Harness.Who(plan.Act.AttackUnitData)}: {text()}";
                last.Add(line);
                if (last.Count > 40) last.RemoveAt(0);
                Harness.Note(line);
            }
            catch (Exception e) { Hooks.WarnOnce("spell-effects-note", e); }
        }

        static string Who(IReadOnlyList<BattleUnitData> units) => string.Join(", ", units.Select(Harness.Who));

        static string Names(Il2CppSystem.Collections.Generic.List<Condition> conditions)
        {
            if (conditions == null || conditions.Count == 0) return "";
            var names = new List<string>();
            foreach (var c in conditions) if (c != null) names.Add(c.Id.ToString());
            return " +" + string.Join("+", names);
        }

        static string State() => $"{rules.Count} rules{(On ? "" : ", off")}: {string.Join(" ", rules.Keys.OrderBy(k => k))}" +
                                 (last.Count > 0 ? "\n" + string.Join("\n", last) : "; none cast yet");
    }
}
