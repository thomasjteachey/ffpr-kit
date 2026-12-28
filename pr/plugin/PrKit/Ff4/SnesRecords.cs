#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Data;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Management;
using Last.Systems;

namespace PrKit.Ff4
{
    // What spells, creatures, monsters' attacks, weapons' casts and items do, counted as the SNES counts it. The remaster has
    // most of the formula, but holds a strong spell's luck at half its power and not at 255, shares out what goes by somebody's
    // HP, lands a cast as one big hit that can be evaded whole, heals a set number with a potion, and lets a monster call a
    // creature as strongly as a character does. The port's "ff4_battle" gives the rows to count here, each with what its
    // record on the SNES says (tools/ff4_spells.py tells the words, SnesSpellRules the arithmetic):
    //   "spells": {"abilities": {"<ability>": {"does", "power", "hit", ..}}, "items": {"<item row>": {..}}}
    // The damage and what comes with it, a status or the caster's share of a drain, go by the same hits: what was rolled
    // for the one stands for the others.
    public static class SnesRecords
    {
        const int OwnShare = 4;
        const int Dead = (int)ConditionType.UnableFight, Undead = 4;                              // of condition.csv and of the species
        const int Weak = 1, HalfOf = 2, Absorbs = 4, VeryWeak = 0x191, Immune = 0x192;            // what a target does with an element

        enum Part { Number, Share, Status }

        sealed class Rolled
        {
            public int Act, Left;
            public int? Number;
            public readonly HashSet<Part> Told = new HashSet<Part>();
        }

        static readonly Dictionary<int, SnesSpell> abilities = new Dictionary<int, SnesSpell>(), items = new Dictionary<int, SnesSpell>();
        static readonly Dictionary<IntPtr, Rolled> last = new Dictionary<IntPtr, Rolled>();       // by the target

        public static string Apply(Harmony h)
        {
            if (SnesBattle.Part("spells") is not JsonElement rows) return "the game's own";
            foreach (var (id, r) in SnesBattle.Rows(rows, "abilities")) abilities[id] = Read(r);
            foreach (var (id, r) in SnesBattle.Rows(rows, "items")) items[id] = Read(r);
            var report = new HookGroup(h, typeof(SnesRecords), "FF IV SNES spells")
                .Add(typeof(CalcControllerProvider), "GetMagicStatus", postfix: nameof(Magic_Postfix), priority: Priority.First + 1)
                .Add(typeof(CalcControllerProvider), "GetFixedBaseValueMagicStatus", postfix: nameof(Based_Postfix), priority: Priority.First + 1)
                .Add(typeof(CalcControllerProvider), "GetRecoveryStatus", postfix: nameof(Heal_Postfix), priority: Priority.First + 1)
                .Add(typeof(CalcControllerProvider), "GetFixedRecoveryStatus", postfix: nameof(Heal_Postfix), args: Type.EmptyTypes, priority: Priority.First + 1)
                .Add(typeof(CalcControllerProvider), "GetFixedBaseValueRecoveryStatus", postfix: nameof(Heal_Postfix), priority: Priority.First + 1)
                .Add(typeof(CalcControllerProvider), "GetFixedResultValueRecoveryStatus", postfix: nameof(Heal_Postfix), priority: Priority.First + 1)
                .Add(typeof(ResultValueFixedHPRecoveryFunction), "Calc", postfix: nameof(Filled_Postfix),
                     args: new[] { typeof(CharacterParameterBase), typeof(CharacterParameterBase), typeof(Ability), typeof(OwnedItemData) })   // its base has a Calc too
                .Apply();
            BattleLifecycle.Entered += _ => last.Clear();
            BattleLifecycle.Exited += _ => last.Clear();
            return $"{report}; {abilities.Count} abilities, {items.Count} items";
        }

        static SnesSpell Read(JsonElement r) => new SnesSpell
        {
            Does = SnesSpellRules.Kind(SnesBattle.Text(r, "does")), Power = SnesBattle.Number(r, "power"), Hit = SnesBattle.Number(r, "hit"),
            Tries = SnesBattle.Number(r, "tries"), Hits = SnesBattle.Number(r, "hits"), Will = SnesBattle.Flag(r, "will"), Least = SnesBattle.Flag(r, "least"),
            Boss = SnesBattle.Flag(r, "boss"), Whole = SnesBattle.Flag(r, "whole"), Called = SnesBattle.Flag(r, "called"), Fills = SnesBattle.Flag(r, "fills"),
            Full = SnesBattle.Flag(r, "full"), Harmed = SnesBattle.Flag(r, "harmed"), Spares = SnesBattle.Numbers(r, "spares"),
        };

        static SnesSpell RuleOf(CalcControllerProvider calc)
        {
            if (abilities.Count + items.Count == 0 || calc == null || BattleLifecycle.Current == null) return null;
            return calc.ability != null ? abilities.GetValueOrDefault(calc.ability.Id) : items.GetValueOrDefault(calc.item?.Item?.Id ?? 0);
        }

        // whether this act's number, or its status, is counted here: nobody else changes it then
        internal static bool Counts(CalcControllerProvider calc) => RuleOf(calc) is SnesSpell r && r.Does != SnesSpellKind.None;
        internal static bool Rolls(CalcControllerProvider calc) => RuleOf(calc) != null;

        // ---- the two sides -------------------------------------------------------------------------------------------
        // (the calculator's targetCharaData is never filled in FF IV: the unit tells whether a target is of the party)
        static SnesCaster By(CalcControllerProvider calc)
        {
            var a = calc.attack;
            bool hero = calc.userCharaData != null;
            return new SnesCaster
            {
                Hero = hero, Blind = SnesFight.Statuses(a).Contains((int)ConditionType.Blind), First = SnesRanks.First(a, calc.isUserLeader),
                Wisdom = hero ? a.ConfirmedIntelligence() : a.ConfirmedMagic(), Will = hero ? a.ConfirmedSpirit() : a.ConfirmedMagic(),
                Hp = a.CurrentHP, Mp = a.CurrentMP, Attack = Math.Min(a.ConfirmedAttack(), 255),
            };
        }

        static SnesTarget On(CalcControllerProvider calc)
        {
            var t = calc.target;
            var has = SnesFight.Statuses(t);
            var monster = SnesMonsters.Of(t);
            var (halves, absorbs) = Element(calc);
            return new SnesTarget
            {
                Hero = SnesMonsters.IsHero(t), Blind = has.Contains((int)ConditionType.Blind), Small = has.Contains(SnesFight.Frog) || has.Contains(SnesFight.Focus),
                Undead = IsUndead(calc), Boss = SnesBattle.UnitOf(t)?.GetMonster()?.Boss > 0,
                EvadeTimes = monster?.MagicTimes ?? t.ConfirmedMagicDefenseCount(), EvadeRate = monster?.MagicRate ?? t.ConfirmedAbilityEvasionRate(false),
                Defense = Math.Min(t.ConfirmedAbilityDefense(), 255), Halves = halves, Absorbs = absorbs,
                Hp = t.CurrentHP, MaxHp = t.ConfirmedMaxHp(), Mp = t.CurrentMP, Vitality = t.ConfirmedVitality(),
            };
        }

        // the SNES asks in this order: what it is immune to, takes half of or absorbs, is very weak or weak to
        static (int Halves, bool Absorbs) Element(CalcControllerProvider calc)
        {
            int group = calc.ability?.AttributeGroupId ?? 0, one = calc.ability?.AttributeId ?? calc.item?.Item?.AttributeId ?? 0;
            var of = new HashSet<int>();
            var list = group > 0 ? GroupMasterUtility.GetActiveAttributeList(group) : null;
            if (list != null) foreach (int e in new Il2CppSystem.Collections.Generic.List<int>(list.Cast<Il2CppSystem.Collections.Generic.IEnumerable<int>>())) of.Add(e);
            else if (one > 0) of.Add(one);
            var against = calc.target.ConfirmedResistanceAttributeList();
            var levels = against == null ? new HashSet<int>() : of.Where(e => against.ContainsKey(e)).Select(e => against[e]).ToHashSet();
            return levels.Contains(Immune) ? (SnesFightRules.None, false) : levels.Contains(HalfOf) ? (SnesFightRules.Half, false)
                 : levels.Contains(Absorbs) ? (SnesFightRules.Plain, true) : levels.Contains(VeryWeak) ? (SnesFightRules.FourTimes, false)
                 : levels.Contains(Weak) ? (SnesFightRules.Twice, false) : (SnesFightRules.Plain, false);
        }

        // ---- the results ---------------------------------------------------------------------------------------------
        // what the act does to this target: rolled once for all its parts
        static Rolled Roll(CalcControllerProvider calc, SnesSpell r, Part part)
        {
            int act = calc.ability?.Id ?? -(calc.item?.Item?.Id ?? 0);
            if (last.TryGetValue(calc.target.Pointer, out var was) && was.Act == act && was.Told.Add(part)) return was;
            var by = By(calc);
            var on = On(calc);
            int left = SnesSpellRules.Left(r, by, on, SnesBattle.Dice);
            int shares = SnesMonsters.Aimed(calc) is > 0 and int places ? places : Math.Max(1, calc.numTarget);
            if (left > 0 && SnesSalve.Spread(calc) is (int hits, int among)) (left, shares) = (hits, among);
            var now = new Rolled { Act = act, Left = left, Number = SnesSpellRules.Amount(r, by, on, shares, left, SnesHitLimit.Now, SnesBattle.Dice) };
            now.Told.Add(part);
            SnesBattle.Tell(() => $"spell {Harness.Who(SnesBattle.UnitOf(calc.attack))} -> {Harness.Who(SnesBattle.UnitOf(calc.target))} {(act < 0 ? "item " + -act : "ability " + act)}: " +
                $"{r.Does} power {r.Power} hits {SnesSpellRules.Tries(r, by)} evades {SnesSpellRules.Evades(r, by, on)}, {now.Left} left; element {on.Halves}/2{(on.Absorbs ? " absorbed" : "")} " +
                $"defence {on.Defense} x{shares} = {now.Number?.ToString() ?? "nothing"}");
            return last[calc.target.Pointer] = now;
        }

        // what so many hits of an item do to the target, in so many shares; null: "spells" doesn't have it
        internal static int? OfItem(CalcControllerProvider calc, int item, int hits, int shares) =>
            hits > 0 && calc?.attack != null && calc.target != null && items.TryGetValue(item, out var r)
                ? SnesSpellRules.Amount(r, By(calc), On(calc), Math.Max(1, shares), hits, SnesHitLimit.Now, SnesBattle.Dice) : null;

        static bool Mine(CalcControllerProvider calc, ICalcResult result, out SnesSpell r)
        {
            r = result == null || calc?.attack == null || calc.target == null ? null : RuleOf(calc);
            return r != null && !SnesForms.Untouched(calc, result) && (r.Does == SnesSpellKind.Life || !SnesFight.Statuses(calc.target).Contains(Dead));
        }

        static bool IsUndead(CalcControllerProvider calc) => SnesFight.Set(calc.target.ConfirmedRaceList()).Contains(Undead);

        static void Count(CalcControllerProvider calc, ICalcResult result, Part part, bool heals)
        {
            try
            {
                if (!Mine(calc, result, out var r) || r.Does == SnesSpellKind.None) return;
                if (r.Does == SnesSpellKind.Life && IsUndead(calc)) return;                          // kills them: the game's own
                var roll = Roll(calc, r, part);
                if (roll.Number is not int n) { SnesMonsters.Miss(result); return; }
                bool undead = calc.userCharaData != null && !SnesMonsters.IsHero(calc.target) && IsUndead(calc);
                if (r.Does is SnesSpellKind.Drain or SnesSpellKind.DrainMp) n = Math.Abs(n);      // of the undead: the game turns both shares round
                else if (heals && !undead) n = -n;                                                // a healing result gives, and is turned round for the undead
                if (n > 0 && !heals) n = SnesActs.Within(calc, n);
                result.SetStatus(n, heals ? HitType.Recovery : HitType.Hit, Math.Max(1, roll.Left), result.GetConditions(), false);
                result.SetValue(n);
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 spell", e); }
        }

        // baseHitRate: only the function that gives the caster its share asks with one
        public static void Magic_Postfix(CalcControllerProvider __instance, ICalcResult __result, int baseHitRate) =>
            Count(__instance, __result, baseHitRate > 0 ? Part.Share : Part.Number, false);

        public static void Based_Postfix(CalcControllerProvider __instance, ICalcResult __result) => Count(__instance, __result, Part.Number, false);
        public static void Heal_Postfix(CalcControllerProvider __instance, ICalcResult __result) => Count(__instance, __result, Part.Number, true);

        // a share of the HP, a raise's too, that the function writes into the result itself (its second value is 4)
        // (calcResult: GetCalcResult only gives out a copy)
        public static void Filled_Postfix(FunctionBase __instance)
        {
            if (__instance?.Value2 == OwnShare)
                Count(BattleControllerManagement.Instance()?.currentProvider?.TryCast<CalcControllerProvider>(), __instance.calcResult, Part.Number, true);
        }

        // whether the statuses of this act take, or its raise: by the hits its number goes by. null: no rule for it (SnesSpells
        // rolls them)
        internal static bool? Takes(CalcControllerProvider calc)
        {
            if (calc?.attack == null || calc.target == null || RuleOf(calc) is not SnesSpell r) return null;
            return Roll(calc, r, Part.Status).Left > 0 && !Barred(calc, r);
        }

        // whom the statuses of this act never take, whatever is rolled
        internal static bool Barred(CalcControllerProvider calc) =>
            calc?.attack != null && calc.target != null && RuleOf(calc) is SnesSpell r && Barred(calc, r);

        static bool Barred(CalcControllerProvider calc, SnesSpell r)
        {
            string why = r.Boss && !r.Least && SnesBattle.UnitOf(calc.target)?.GetMonster()?.Boss > 0 ? "a boss" : r.Harmed && Element(calc).Absorbs ? "it absorbs the harm"
                       : r.Spares.Count > 0 && !SnesMonsters.IsHero(calc.target) && r.Spares.Overlaps(SnesFight.Set(calc.target.ConfirmedRaceList())) ? "its kind is spared" : null;
            if (why == null) return false;
            SnesBattle.Tell(() => $"status on {Harness.Who(SnesBattle.UnitOf(calc.target))}: none, {why}");
            return true;
        }
    }
}
#endif
