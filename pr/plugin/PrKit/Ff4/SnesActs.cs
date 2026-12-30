#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Data;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Systems;

namespace PrKit.Ff4
{
    // What an act of the party brings with it beside its own calculation, as a mod's code adds it on the SNES ("acts" of
    // the port's "ff4_battle"; ids are the PR's, `when` an event switch, `unless` one that must be clear):
    //   "casts": {"after": [ability..], "muted": [condition type..], "together": 16383, "weapons": {"<content>": {"chance": 70, "ability": 900}}}
    //        a weapon that struck casts its spell on the same target, `chance` of 100, the right hand's first; the blow and
    //        its casts do `together` to one target at most
    //   "own_hp": {"<ability>": {"divide": 1, "back_row_half": true}}     that spell does what its caster has left in HP
    //   "by_stat": {"<ability>": "Intelligence"}     that healing counts this number of its caster's, not the one of its school
    //   "instead": [{"ability": 174, "held": [content..], "act": 901}]    another act while one of those is in hand,
    //              [{"ability": 330, "boss": true, "act": 902}]            or when it is aimed at a boss
    //   "aims": {"<ability>": [character_status..]}                       it goes to those members, whomever it was aimed at
    //   "raises": {"<ability>": "Vitality"}                               the party's fallen get up with that number as HP
    //   "again": {"<ability>": [content..]}                               the act once more while one of those is in hand
    //   "prices": {"<ability>": {"divide": 8, "plus": 0, "unless": 0xCD, "never_jobs": [15], "drain_kills": true}}
    //        a part of the caster's full HP, paid when the act is done; it can take the last of them
    //   "riders": [{"ability": 168, "when": 0xD7, "who": "self", "condition": 25},
    //              {"ability": 173, "who": "party", "stats": ["Spirit"], "add": 16, "max": 255},
    //              {"ability": 172, "who": "targets", "stats": ["Defense"], "min": 1, "less": {"stat": "Spirit", "divide": 2, "shared": true}}]
    //        a status (condition id) or a change of numbers for the rest of the battle, once the act is done
    // Follow-up acts go on the battle's interrupting stack, so they come before anyone else's.
    public static class SnesActs
    {
        sealed class Cast { public int Chance, Ability; }
        sealed class OwnHp { public int Divide; public bool BackRowHalf; }
        sealed class Price { public int Divide, Plus, Unless; public HashSet<int> NeverJobs; public bool DrainKills; }

        sealed class Rider
        {
            public int Ability, When, Unless, Condition, Add, Min, Max, LessDivide;
            public string Who, LessStat;
            public bool Shared;
            public string[] Stats;
        }

        const int Dead = (int)ConditionType.UnableFight;

        static readonly Dictionary<int, Cast> casts = new Dictionary<int, Cast>();
        static readonly Dictionary<int, OwnHp> ownHp = new Dictionary<int, OwnHp>();
        static readonly Dictionary<int, string> byStat = new Dictionary<int, string>();
        static readonly Dictionary<int, Price> prices = new Dictionary<int, Price>();
        static readonly Dictionary<int, HashSet<int>> again = new Dictionary<int, HashSet<int>>();
        static readonly List<(int Ability, HashSet<int> Held, bool Boss, int Act)> instead = new List<(int, HashSet<int>, bool, int)>();
        static readonly Dictionary<int, HashSet<int>> aims = new Dictionary<int, HashSet<int>>();
        static readonly Dictionary<int, string> raises = new Dictionary<int, string>();
        static readonly List<Rider> riders = new List<Rider>();
        static HashSet<int> castAfter = new HashSet<int>(), muted = new HashSet<int>();
        static readonly HashSet<int> cast = new HashSet<int>();                          // the weapons' spells
        static readonly HashSet<IntPtr> hit = new HashSet<IntPtr>();                     // whom the last blow at them didn't miss
        static readonly Dictionary<IntPtr, int> struck = new Dictionary<IntPtr, int>();  // what the blow and its casts did so far
        static int together;
        static IntPtr repeated;      // the act that is itself the second one
        static readonly Dictionary<IntPtr, HashSet<IntPtr>> aimed = new Dictionary<IntPtr, HashSet<IntPtr>>();    // whom everyone's last act was for

        public static string Apply(Harmony h)
        {
            BattleActionEvents.Observe(h, act => { if (act.AttackUnitData != null) aimed[act.AttackUnitData.Pointer] = Targets(act).Select(u => u.Pointer).ToHashSet(); }, null);
            BattleLifecycle.Entered += _ => aimed.Clear();
            if (SnesBattle.Part("acts") is not JsonElement acts) return "none";
            if (acts.TryGetProperty("casts", out var c))
            {
                castAfter = SnesBattle.Numbers(c, "after");
                muted = SnesBattle.Numbers(c, "muted");
                together = SnesBattle.Number(c, "together", int.MaxValue);
                foreach (var (weapon, r) in SnesBattle.Rows(c, "weapons"))
                    casts[weapon] = new Cast { Chance = SnesBattle.Number(r, "chance"), Ability = SnesBattle.Number(r, "ability") };
            }
            cast.UnionWith(casts.Values.Select(x => x.Ability));
            foreach (var (ability, r) in SnesBattle.Rows(acts, "own_hp"))
                ownHp[ability] = new OwnHp { Divide = Math.Max(1, SnesBattle.Number(r, "divide", 1)), BackRowHalf = SnesBattle.Flag(r, "back_row_half") };
            foreach (var (ability, r) in SnesBattle.Rows(acts, "prices"))
                prices[ability] = new Price
                {
                    Divide = Math.Max(1, SnesBattle.Number(r, "divide", 1)), Plus = SnesBattle.Number(r, "plus"), Unless = SnesBattle.Number(r, "unless", -1),
                    NeverJobs = SnesBattle.Numbers(r, "never_jobs"), DrainKills = SnesBattle.Flag(r, "drain_kills"),
                };
            if (acts.TryGetProperty("again", out var twice) && twice.ValueKind == JsonValueKind.Object)
                foreach (var p in twice.EnumerateObject()) if (int.TryParse(p.Name, out int ability)) again[ability] = SnesBattle.Numbers(twice, p.Name);
            foreach (var r in SnesBattle.List(acts, "instead"))
                instead.Add((SnesBattle.Number(r, "ability"), SnesBattle.Numbers(r, "held"), SnesBattle.Flag(r, "boss"), SnesBattle.Number(r, "act")));
            if (acts.TryGetProperty("aims", out var to))
                foreach (var p in to.EnumerateObject()) aims[int.Parse(p.Name)] = SnesBattle.Numbers(to, p.Name);
            if (acts.TryGetProperty("by_stat", out var by))
                foreach (var p in by.EnumerateObject()) byStat[int.Parse(p.Name)] = p.Value.GetString();
            if (acts.TryGetProperty("raises", out var up))
                foreach (var p in up.EnumerateObject()) raises[int.Parse(p.Name)] = p.Value.GetString();
            foreach (var r in SnesBattle.List(acts, "riders"))
            {
                var less = r.TryGetProperty("less", out var l) ? l : default;
                riders.Add(new Rider
                {
                    Ability = SnesBattle.Number(r, "ability"), When = SnesBattle.Number(r, "when", -1), Unless = SnesBattle.Number(r, "unless", -1),
                    Condition = SnesBattle.Number(r, "condition"), Add = SnesBattle.Number(r, "add"), Min = SnesBattle.Number(r, "min"), Max = SnesBattle.Number(r, "max", 255),
                    Who = SnesBattle.Text(r, "who") ?? "self", Stats = SnesBattle.Texts(r, "stats"),
                    LessStat = SnesBattle.Text(less, "stat"), LessDivide = Math.Max(1, SnesBattle.Number(less, "divide", 1)), Shared = SnesBattle.Flag(less, "shared"),
                });
            }
            var report = new HookGroup(h, typeof(SnesActs), "FF IV SNES acts")
                .Add(typeof(BattleActExection), "InitFinishingState", prefix: nameof(Finishing_Prefix), postfix: nameof(Finished_Postfix))
                .Add(typeof(Last.Battle.Function.TargetFunction), "ExtractTarget", prefix: nameof(MonsterSide_Prefix))
                .Add(typeof(BattleProgressATB), "ActLimitEnemey", prefix: nameof(Limit_Prefix), finalizer: nameof(Limit_Finalizer))
                .Add(typeof(ActSelectAuto), "CreateActDataAuto", postfix: nameof(AutoTarget_Postfix), args: new[] { typeof(BattleActData) })
                .Apply();
            bool swaps = instead.Count + aims.Count > 0 && BattleActCreation.Observe(h, Swap);
            SnesFight.OwnAmount = Amount;
            return $"{report}; {casts.Count} weapons cast after {castAfter.Count} acts, {ownHp.Count} spells of own HP, {prices.Count} prices, " +
                   $"{again.Count} twice, {(swaps ? instead.Count : 0)} swapped, {riders.Count} riders";
        }

        // whom a fighter's last act was for; null when it has not acted
        internal static HashSet<IntPtr> TargetsOf(BattleUnitData who) => who != null && aimed.TryGetValue(who.Pointer, out var at) ? at : null;

        // The PR discards excess consecutive enemy turns unless the ability is
        // on its retry list. The SNES script has already advanced by this point.
        // A discarded act can leave a jumper in the air or lose a scripted exit.
        // Preserve the PR's turn limit and let it retry the original act and target.
        public static void Limit_Prefix(BattleProgressATB __instance,
            out (global::Misc.MiscAssetDesc.AbilityNoContinuouseActTimesLimit Rule, Il2CppStructArray<int> Ids) __state)
        {
            __state = default;
            var ready = __instance.readyAct;
            // During a scripted opening the party's gauges are held. There is
            // no player turn to clear the limit, so leave that sequence alone.
            if (ready == null || ready.Count == 0 || SnesHeld.Waiting) return;
            if (!(Ai.SnesAiPort.Dialect is SnesAiFf4 ai) || !CombatRules.Snes) return;
            List<int> extra = null;
            foreach (var act in ready)
            {
                var monster = act?.AttackUnitData?.TryCast<BattleEnemyData>()?.GetMonster();
                if (monster == null || !ai.Runs(monster.Id)) continue;
                int id = AbilityOf(act);
                if (id > 0) (extra ??= new List<int>()).Add(id);
            }
            if (extra == null) return;
            var rule = global::Misc.MiscAssetDescAccessor.Desc?.ability_no_continuous_act_times_limit;
            if (rule?.ability_ids == null) return;
            __state = (rule, rule.ability_ids);
            rule.ability_ids = __state.Ids.Union(extra).ToArray();
        }

        public static void Limit_Finalizer(
            (global::Misc.MiscAssetDesc.AbilityNoContinuouseActTimesLimit Rule, Il2CppStructArray<int> Ids) __state)
        {
            if (__state.Rule != null) __state.Rule.ability_ids = __state.Ids;
        }

        // Auto repeats a previous Fight through GetDefaultTarget. When the last
        // enemy jumps, it can fall back to a party member. Keep the attack on
        // the enemy so the ordinary miss and retarget rules apply.
        public static void AutoTarget_Postfix(BattleActData __0, BattleActData __result)
        {
            if (AbilityOf(__result) != 1 || __result.Command?.Id != 1 || AbilityOf(__0) != 1 || !CombatRules.Snes) return;
            var targets = Targets(__result);
            if (targets.Count != 1 || Hero(targets[0]) == null) return;
            var prior = Targets(__0);
            if (prior.Count != 1 || prior[0].TryCast<BattleEnemyData>() == null) return;
            var foes = BattleProbes.Enemies().Where(Stands).ToList();
            if (foes.Count == 0 || !foes.All(u => Has(u, SnesFight.Jump))) return;
            __result.ChangeTargetUnits(Array(new List<BattleUnitData> { foes[0] }));
        }

        // The remaster infers AllMember from an array of players and AllEnemy
        // from monsters. ExtractTarget reads those sides relative to the caster.
        // Give it the side the FF IV monster selected before it builds the live
        // target list and handles forced targets, Reflect and spell absorption.
        public static void MonsterSide_Prefix(BattleActData __0)
        {
            if (__0 == null || !CombatRules.Snes || Ai.SnesAiPort.Dialect is not SnesAiFf4) return;
            var side = __0.CurrentTargetType;
            if (side != BattleActData.TargetType.AllMember && side != BattleActData.TargetType.AllEnemy) return;
            var who = __0.AttackUnitData;
            if (who?.TryCast<BattleEnemyData>() == null || !SnesAiFf4.Planned(who, AbilityOf(__0))) return;
            var at = Targets(__0);
            if (at.Count == 0) return;
            if (side == BattleActData.TargetType.AllMember && at.All(u => u.TryCast<BattlePlayerData>() != null))
                __0.SetTargetType(BattleActData.TargetType.AllEnemy);
            else if (side == BattleActData.TargetType.AllEnemy && at.All(u => u.TryCast<BattleEnemyData>() != null))
                __0.SetTargetType(BattleActData.TargetType.AllMember);
        }

        static int AbilityOf(BattleActData act)
        {
            var list = act?.abilityList;
            return list != null && list.Count > 0 && list[0] != null ? list[0].Id : 0;
        }

        // the act as it comes off the stack, before the game builds its function
        static void Swap(BattleActData act)
        {
            var hero = Hero(act?.AttackUnitData);
            int ability = AbilityOf(act);
            if (hero == null) return;
            if (aims.TryGetValue(ability, out var members))
            {
                var them = BattleProbes.Players().Where(u => members.Contains(Hero(u)?.characterStatusId ?? 0)).ToList();
                if (them.Count == 0) return;
                act.ChangeTargetUnits(Array(them));
                act.SetTargetType(them.Count > 1 ? BattleActData.TargetType.AllMember : BattleActData.TargetType.SingleMember);
                SnesBattle.Tell(() => $"ability {ability} goes to {string.Join(", ", them.Select(Harness.Who))}");
                return;
            }
            foreach (var (from, held, boss, to) in instead)
                if (from == ability && (boss ? Targets(act).Any(IsBoss) : InHand(hero, held)) && PrKit.Master.Get<Ability>(to) is Ability other)
                {
                    var rest = boss ? Targets(act).Where(u => !IsBoss(u)).ToList() : new List<BattleUnitData>();
                    if (rest.Count > 0)
                    {
                        // the others get what the spell does to them, the boss a blow of its own
                        Queue(act.AttackUnitData, Targets(act).Where(IsBoss).ToList(), other, null);
                        act.ChangeTargetUnits(Array(rest));
                        return;
                    }
                    act.abilityList[0] = other;
                    SnesBattle.Tell(() => $"{Harness.Who(act.AttackUnitData)}: ability {to} instead of {from}");
                    return;
                }
        }

        internal static OwnedCharacterData Hero(BattleUnitData u) => u?.TryCast<BattlePlayerData>()?.ownedCharacterData;

        internal static bool InHand(OwnedCharacterData hero, HashSet<int> contents) =>
            (SnesFight.Worn(hero, 1) is OwnedItemData r && contents.Contains(r.ContentId)) || (SnesFight.Worn(hero, 2) is OwnedItemData l && contents.Contains(l.ContentId));

        internal static bool Has(BattleUnitData u, int condition)
        {
            var list = u?.BattleUnitDataInfo?.Parameter?.ConfirmedConditionList();
            if (list != null) foreach (var c in list) if (c != null && c.ConditionType == condition) return true;
            return false;
        }

        internal static bool IsBoss(BattleUnitData u) => u?.GetMonster()?.Boss > 0;

        internal static bool Stands(BattleUnitData u) => u?.BattleUnitDataInfo?.Parameter?.CurrentHP > 0 && !Has(u, Dead);

        // A queued attack can lose its only target to Jump. IsCounter uses every
        // target as a dictionary key and EndFinishingState dereferences each one.
        // Give both an empty array for a missed attack. Keep all non-null targets,
        // even fallen ones, so the game can still process their reactions.
        public static void Finishing_Prefix(BattleActExection __instance)
        {
            var act = __instance.InStagingBattleActData;
            var targets = act?.TargetUnitDatas;
            if (targets == null) return;
            for (int i = 0; i < targets.Length; i++)
            {
                if (targets[i] != null) continue;
                var present = Targets(act);
                SnesBattle.Tell(() => $"ability {AbilityOf(act)}: {present.Count} of {targets.Length} targets present at the end of the act");
                var kind = act.CurrentTargetType;
                act.ChangeTargetUnits(Array(present));
                act.SetTargetType(kind);
                break;
            }
        }

        public static void Finished_Postfix(BattleActExection __instance)
        {
            try
            {
                var act = __instance.InStagingBattleActData;
                var who = act?.AttackUnitData;
                int ability = AbilityOf(act);
                if (who == null || ability == 0) return;
                var hero = Hero(who);
                SnesBattle.Tell(() => $"act {Harness.Who(who)}: ability {ability} type {act.abilityList[0].TypeId}, command {act.Command?.Id ?? 0}, {act.CurrentActType}, " +
                    $"{act.TargetUnitDatas?.Length ?? 0} targets, {act.CurrentTargetType}");
                SnesForms.Acted(who, ability, Targets(act));
                SnesArrivals.Acted(ability);
                SnesHeld.Acted(ability);
                Ride(act, who, ability);
                SnesRegen.Acted(who, act.abilityList[0]);
                if (raises.TryGetValue(ability, out string life)) Raise(life);
                if (hero == null) return;
                SnesThief.Mug(hero, ability, Targets(act).Where(u => hit.Contains(u.BattleUnitDataInfo?.Parameter?.Pointer ?? IntPtr.Zero)));
                bool second = act.Pointer == repeated;
                repeated = IntPtr.Zero;
                Casts(act, who, hero, ability);
                Pay(who, hero, ability);
                if (!second && again.TryGetValue(ability, out var held) && InHand(hero, held) && Stands(who) && Targets(act).Any(Stands))
                    repeated = Queue(who, Targets(act), act.abilityList[0], act.Command)?.Pointer ?? IntPtr.Zero;
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 act end", e); }
        }

        static List<BattleUnitData> Targets(BattleActData act)
        {
            var l = new List<BattleUnitData>();
            var t = act.TargetUnitDatas;
            if (t != null) foreach (var u in t) if (u != null) l.Add(u);
            return l;
        }

        static void Casts(BattleActData act, BattleUnitData who, OwnedCharacterData hero, int ability)
        {
            if (!castAfter.Contains(ability) || !Stands(who) || muted.Any(m => Has(who, m))) return;
            for (int slot = 1; slot <= 2; slot++)
            {
                int content = SnesFight.Worn(hero, slot)?.ContentId ?? 0;
                if (!casts.TryGetValue(content, out var spell)) continue;
                int roll = SnesBattle.Dice(0, 99);
                bool on = roll < spell.Chance;
                SnesBattle.Tell(() => $"weapon {content} of {Harness.Who(who)}: {roll} under {spell.Chance}: {(on ? "ability " + spell.Ability : "no cast")}");
                if (!on) continue;
                var targets = Targets(act).Where(Stands).ToList();
                if (targets.Count > 0) Queue(who, targets, PrKit.Master.Get<Ability>(spell.Ability), null);
            }
        }

        internal static void Struck(CharacterParameterBase target, bool missed, int damage)
        {
            if (missed) hit.Remove(target.Pointer); else hit.Add(target.Pointer);
            struck[target.Pointer] = missed ? 0 : Math.Max(0, damage);
        }

        // what a weapon's cast may still do to who was struck
        internal static int Within(CalcControllerProvider calc, int value)
        {
            if (value <= 0 || !cast.Contains(calc.ability?.Id ?? 0) || calc.target == null) return value;
            struck.TryGetValue(calc.target.Pointer, out int before);
            int now = Math.Min(value, Math.Max(0, together - before));
            struck[calc.target.Pointer] = before + now;
            return now;
        }

        internal static Il2CppReferenceArray<BattleUnitData> Array(List<BattleUnitData> units)
        {
            var at = new Il2CppReferenceArray<BattleUnitData>(units.Count);
            for (int i = 0; i < units.Count; i++) at[i] = units[i];
            return at;
        }

        static void Raise(string stat)
        {
            var control = BattlePlugManager.Instance()?.BattleConditionController;
            foreach (var u in BattleProbes.Players())
            {
                if (!Has(u, Dead) || control == null) continue;
                int hp = Math.Max(1, FighterStats.Get(u, stat));
                control.InterruptRemoveCondition(u, ConditionType.UnableFight);
                u.BattleUnitDataInfo.Parameter.CurrentHP = hp;
                SnesBattle.Tell(() => $"{Harness.Who(u)} gets up with {hp} HP");
            }
        }

        // One more act of `who`, before anyone else's
        internal static BattleActData Queue(BattleUnitData who, List<BattleUnitData> targets, Ability ability, Command command,
                                            BattleActData.ActType type = BattleActData.ActType.Interrupt)
        {
            var battle = BattlePlugManager.Instance();
            if (battle?.BattleActExection == null || ability == null || targets.Count == 0) return null;
            var at = Array(targets);
            var abilities = new Il2CppSystem.Collections.Generic.List<Ability>();
            abilities.Add(ability);
            bool foes = (who.TryCast<BattlePlayerData>() != null) != (targets[0].TryCast<BattlePlayerData>() != null);
            var to = targets.Count > 1 ? (foes ? BattleActData.TargetType.AllEnemy : BattleActData.TargetType.AllMember)
                                       : (foes ? BattleActData.TargetType.SingleEnemy : BattleActData.TargetType.SingleMember);
            var act = new BattleActData(who, at, command, abilities, type, to, BattleActData.ArmType.Right);
            battle.BattleActExection.SetBattleActData(act);
            return act;
        }

        static void Pay(BattleUnitData who, OwnedCharacterData hero, int ability)
        {
            if (!prices.TryGetValue(ability, out var price) || price.NeverJobs.Contains(hero.JobId)) return;
            if (price.Unless >= 0 && SnesBattle.Switch(price.Unless)) return;
            var p = who.BattleUnitDataInfo.Parameter;
            int cost = p.ConfirmedMaxHp() / price.Divide + price.Plus, before = p.CurrentHP;
            if (before <= 0) return;
            bool dies = before <= cost || (price.DrainKills && SnesFight.Drains(hero));
            p.CurrentHP = dies ? 0 : before - cost;
            if (dies) BattlePlugManager.Instance()?.BattleConditionController?.InterruptAddCondition(who, ConditionType.UnableFight);
            SnesBattle.Tell(() => $"price of ability {ability}: {cost} HP of {Harness.Who(who)}, {before} -> {p.CurrentHP}");
        }

        static void Ride(BattleActData act, BattleUnitData who, int ability)
        {
            foreach (var r in riders)
            {
                if (r.Ability != ability || (r.When >= 0 && !SnesBattle.Switch(r.When)) || (r.Unless >= 0 && SnesBattle.Switch(r.Unless))) continue;
                var on = (r.Who == "party" ? BattleProbes.Players() : r.Who == "targets" ? Targets(act) : new List<BattleUnitData> { who }).Where(Stands).ToList();
                int less = r.LessStat == null ? 0 : FighterStats.Get(who, r.LessStat) / r.LessDivide;
                if (r.Shared && on.Count > 0) less /= on.Count;
                foreach (var u in on)
                {
                    if (r.Condition > 0) BattlePlugManager.Instance()?.BattleConditionController?.InterruptAddCondition(u, r.Condition);
                    foreach (string stat in r.Stats)
                    {
                        int before = FighterStats.Get(u, stat), after = FighterStats.Set(u, stat, Math.Clamp(before + r.Add - less, r.Min, r.Max));
                        SnesBattle.Tell(() => $"rider of ability {ability} on {Harness.Who(u)}: {stat} {before} -> {after}");
                    }
                    if (r.Condition > 0) SnesBattle.Tell(() => $"rider of ability {ability} on {Harness.Who(u)}: condition {r.Condition}");
                }
            }
        }

        // healing by another number of its caster's: the SNES's hits, each four times the power and up to half as much again
        internal static int? Healing(CalcControllerProvider calc)
        {
            var a = calc.attack;
            if (a == null || calc.ability == null || calc.userCharaData == null || !byStat.TryGetValue(calc.ability.Id, out string name)) return null;
            int stat = name == "Spirit" ? a.ConfirmedSpirit() : a.ConfirmedIntelligence(), power = 4 * calc.ability.StandardValue;
            int hits = Math.Max(1, SnesFightRules.Hits(Math.Min(255, calc.ability.AccuracyRate + stat / 2), stat / 4 + 1, SnesBattle.Dice));
            return Math.Min(SnesHitLimit.Now, (power + SnesBattle.Dice(0, Math.Min(255, power / 2))) * hits / SnesMonsters.Shares(calc));
        }

        // the damage of a spell that has its own rule; null: the game's
        static int? Amount(CalcControllerProvider calc)
        {
            if (!ownHp.TryGetValue(calc.ability?.Id ?? 0, out var rule) || calc.attack == null) return null;
            int divide = rule.Divide;
            if (rule.BackRowHalf && (SnesRanks.Back(calc.attack, calc.userCorpsId) || SnesRanks.Back(calc.target, calc.targetCorpsId))) divide++;
            return calc.attack.CurrentHP / divide;
        }
    }
}
#endif
