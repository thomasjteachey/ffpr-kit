#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Defaine.User;
using Last.Systems;

namespace PrKit.Ff4
{
    // A weapon's hit by the SNES's own arithmetic (SnesFightRules) on the game's numbers: attack, defence, rates and
    // multipliers are the parameters the game shows, the statuses, rows, elements and species its own. The game rolls the
    // same way in ClacExecuteFF4.PhysicalExecution; what a port needs else is in its data ("ff4_battle"):
    //   "fight": {"critical_rates": {"<character>": 8},   a character's own critical rate (character_status id)
    //             "critical_bonus": "strength",      a critical adds the attack + strength, not the character's own number
    //             "critical_two_weapons": true,      twice the rate and half the left hand's attack for two weapons too, as
    //                                                for one (vanilla gives them only to one)
    //             "critical_doublers": [content..],  worn: twice the critical rate, 100 when that leaves the byte
    //             "fixed_items": {"<item>": 14999},  an item that hits: exactly that
    //             "pierce": [{"weapon": [content..], "species": 7, "shift": 3}]   the defence of that species >> 3
    //             "sure": {"<ability>": {"hit_rate": 100, "critical": true, "no_rows": true, "no_evasion": true}}}
    //   "sweeps": {"<ability>": {"strong_from": 8, "strong_jobs": [15], "defense": false, "undead_quarter": true,
    //                            "spares": [species..]}}
    // The whole result is replaced in a postfix: the game's own roll decides nothing but what it does beside the damage.
    public static class SnesFight
    {
        const int UndeadSpecies = 4;
        internal const int Jump = 420, Focus = 421, Curse = 406, Frog = 402, Mini = 401, Pig = 403;
        const int AlwaysHits = 443, NeverEvades = 444;   // the game's own statuses behind Jump's and some songs' acts

        sealed class Pierce { public HashSet<int> Weapons; public int Species, Shift; }
        sealed class Sweep { public int StrongFrom; public HashSet<int> StrongJobs, Spares; public bool Defense, UndeadQuarter; }
        sealed class Sure { public int HitRate; public bool Critical, NoRows, NoEvasion; }

        // the damage of a spell that has a rule of its own (SnesActs); null: the game's
        internal static Func<CalcControllerProvider, int?> OwnAmount;

        static bool strengthBonus, twoWeapons, on;
        internal static bool On => on;
        static int limit = SnesHitLimit.Vanilla;
        static HashSet<int> doublers = new HashSet<int>();
        static readonly Dictionary<int, int> fixedItems = new Dictionary<int, int>(), criticalRates = new Dictionary<int, int>();
        static readonly List<Pierce> pierces = new List<Pierce>();
        static readonly Dictionary<int, (HashSet<int> Elements, int[] Conditions)> blows = new Dictionary<int, (HashSet<int>, int[])>();
        static readonly Dictionary<(int Monster, int Element), int> weakFirst = new Dictionary<(int, int), int>();
        static readonly Dictionary<int, Sweep> sweeps = new Dictionary<int, Sweep>();
        static readonly Dictionary<int, Sure> sure = new Dictionary<int, Sure>();

        public static string Apply(Harmony h, JsonElement data)
        {
            if (SnesBattle.Part("fight") is not JsonElement fight) return "the game's own (the port names no fight rules)";
            limit = SnesHitLimit.Now;
            strengthBonus = fight.TryGetProperty("critical_bonus", out var b) && b.ValueKind == JsonValueKind.String && b.GetString() == "strength";
            doublers = SnesBattle.Numbers(fight, "critical_doublers");
            twoWeapons = SnesBattle.Flag(fight, "critical_two_weapons");
            foreach (var (table, name) in new[] { (fixedItems, "fixed_items"), (criticalRates, "critical_rates") })
                if (fight.TryGetProperty(name, out var rows) && rows.ValueKind == JsonValueKind.Object)
                    foreach (var p in rows.EnumerateObject())
                        if (int.TryParse(p.Name, out int id) && p.Value.TryGetInt32(out int n)) table[id] = n;
            if (fight.TryGetProperty("pierce", out var pierce) && pierce.ValueKind == JsonValueKind.Array)
                foreach (var p in pierce.EnumerateArray())
                    pierces.Add(new Pierce { Weapons = SnesBattle.Numbers(p, "weapon"), Species = SnesBattle.Number(p, "species"), Shift = SnesBattle.Number(p, "shift") });
            if (fight.TryGetProperty("sure", out var acts) && acts.ValueKind == JsonValueKind.Object)
                foreach (var p in acts.EnumerateObject())
                    if (int.TryParse(p.Name, out int ability))
                        sure[ability] = new Sure
                        {
                            HitRate = SnesBattle.Number(p.Value, "hit_rate"), Critical = SnesBattle.Flag(p.Value, "critical"),
                            NoRows = SnesBattle.Flag(p.Value, "no_rows"), NoEvasion = SnesBattle.Flag(p.Value, "no_evasion"),
                        };
            foreach (var (monster, r) in SnesBattle.Rows("blows"))
            {
                blows[monster] = (SnesBattle.Numbers(r, "elements"), SnesBattle.NumberList(r, "conditions"));
                foreach (int e in SnesBattle.NumberList(r, "very_weak")) weakFirst[(monster, e)] = VeryWeak.First();
                foreach (int e in SnesBattle.NumberList(r, "weak")) weakFirst[(monster, e)] = Weak.First();
            }
            foreach (var (ability, r) in SnesBattle.Rows("sweeps"))
                sweeps[ability] = new Sweep
                {
                    StrongFrom = SnesBattle.Number(r, "strong_from"), StrongJobs = SnesBattle.Numbers(r, "strong_jobs"),
                    Spares = SnesBattle.Numbers(r, "spares"), Defense = SnesBattle.Flag(r, "defense"),
                    UndeadQuarter = SnesBattle.Flag(r, "undead_quarter"),
                };
            SnesBattle.RegisterTell();
            Harness.Register("ff4force", Force, "ff4force <Attack|HitRate|Multiplier|CritRate> <n> ..|off: every attacker's number from now on (a blow at the limit without the gear for it)");
            var report = new HookGroup(h, typeof(SnesFight), "FF IV SNES fight")
                .Add(typeof(CalcControllerProvider), "GetFightStatus", postfix: nameof(Fight_Postfix), priority: Priority.First)
                .Add(typeof(CalcControllerProvider), "GetUniqueStatus", postfix: nameof(Unique_Postfix), priority: Priority.First)
                .Add(typeof(CalcControllerProvider), "GetMagicStatus", postfix: nameof(Magic_Postfix), priority: Priority.First)
                .Add(typeof(CalcControllerProvider), "GetFixedBaseValueMagicStatus", postfix: nameof(Magic_Postfix), priority: Priority.First)
                .Apply();
            on = true;
            return $"{report}; {doublers.Count} critical doublers, {fixedItems.Count} fixed items, {pierces.Count} pierce, {sure.Count} sure acts, {sweeps.Count} sweeps";
        }

        // tests only: a player's attack and hit count come from the gear, so no written stat reaches the limits
        static readonly Dictionary<string, int> forced = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);

        static int Forced(string name, int own) => forced.Count > 0 && forced.TryGetValue(name, out int n) ? n : own;

        static string Force(string[] a)
        {
            forced.Clear();
            for (int i = 0; i + 1 < a.Length; i += 2) if (int.TryParse(a[i + 1], out int n)) forced[a[i]] = n;
            return "ff4force " + (forced.Count == 0 ? "off" : string.Join(" ", forced.Select(f => $"{f.Key} {f.Value}")));
        }

        internal static HashSet<int> Statuses(CharacterParameterBase p)
        {
            var has = new HashSet<int>();
            var list = p?.ConfirmedConditionList();
            if (list != null) foreach (var c in list) if (c != null) has.Add(c.ConditionType);
            return has;
        }

        internal static HashSet<int> Set(Il2CppSystem.Collections.Generic.List<int> list)
        {
            var s = new HashSet<int>();
            if (list != null) foreach (int i in list) s.Add(i);
            return s;
        }

        // what a character wears, by equip slot (the game's empty hands are items of their own)
        internal static OwnedItemData Worn(OwnedCharacterData c, int slot)
        {
            var e = c?.EquipmentData;
            var key = (EquipSlotType)slot;
            return e != null && e.ContainsKey(key) ? e[key] : null;
        }

        // Pieces that count while they are worn: [content..] in any place, or {"<equip slot>": [content..]} (1 the right hand, 2 the
        // left, 3 body, 4 head, 5 arm)
        internal sealed class Gear
        {
            readonly HashSet<int> any = new HashSet<int>();
            readonly Dictionary<int, HashSet<int>> places = new Dictionary<int, HashSet<int>>();

            public Gear() { }

            public Gear(System.Text.Json.JsonElement of, string name)
            {
                if (of.ValueKind != System.Text.Json.JsonValueKind.Object || !of.TryGetProperty(name, out var e)) return;
                if (e.ValueKind != System.Text.Json.JsonValueKind.Object) { any = SnesBattle.Numbers(of, name); return; }
                foreach (var p in e.EnumerateObject()) places[int.Parse(p.Name)] = SnesBattle.Numbers(e, p.Name);
            }

            public int Count => any.Count + places.Values.Sum(p => p.Count);
            public bool On(OwnedCharacterData c) => Count > 0 && c != null && (Wears(c, any) || places.Any(p => Worn(c, p.Key) is OwnedItemData o && p.Value.Contains(o.ContentId)));
        }

        internal static bool Wears(OwnedCharacterData c, HashSet<int> contents)
        {
            if (c == null || contents.Count == 0) return false;
            for (int slot = 1; slot <= 6; slot++) if (Worn(c, slot) is OwnedItemData o && contents.Contains(o.ContentId)) return true;
            return false;
        }

        const int EmptyHand = 2;   // weapon.csv type_id of the fists

        // the weapons in a character's hands: the first equip slot's, the second's; null for a shield or an empty hand
        internal static (Weapon Right, Weapon Left) Hands(OwnedCharacterData c)
        {
            Weapon In(int slot) => Worn(c, slot)?.Weapon is Weapon w && w.TypeId != EmptyHand ? w : null;
            return c == null ? (null, null) : (In(1), In(2));
        }

        internal static bool HoldsBow(OwnedCharacterData c) =>
            c != null && ((Worn(c, 1)?.IsBow == true && Worn(c, 2)?.IsArrow == true) || (Worn(c, 1)?.IsArrow == true && Worn(c, 2)?.IsBow == true));

        public static void Fight_Postfix(CalcControllerProvider __instance, ICalcResult __result)
        {
            if (!on || __result == null) return;
            try
            {
                var a = __instance.attack;
                var t = __instance.target;
                if (a == null || t == null) return;
                if (SnesForms.Untouched(__instance, __result)) return;
                int ability = __instance.ability?.Id ?? 0;
                if (sweeps.TryGetValue(ability, out var sweep)) { SweepResult(__instance, __result, sweep, ability); return; }
                if (BattleUtility.HavePhysicalInvalidationCondition(t.ConfirmedConditionList())) return;   // an image or a barrier took it
                Blow(__instance, __result, a, t, ability);
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 fight", e); }
        }

        public static void Unique_Postfix(CalcControllerProvider __instance, ICalcResult __result)
        {
            if (!on || __result == null) return;
            try
            {
                if (SnesForms.Untouched(__instance, __result)) return;
                int ability = __instance.ability?.Id ?? 0;
                if (sweeps.TryGetValue(ability, out var sweep)) SweepResult(__instance, __result, sweep, ability);
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 sweep", e); }
        }

        // spells and items keep the game's arithmetic, the SNES's too; an item with a damage of its own does that
        public static void Magic_Postfix(CalcControllerProvider __instance, ICalcResult __result)
        {
            if (!on || __result == null) return;
            try
            {
                if (SnesForms.Untouched(__instance, __result)) return;
                int item = __instance.item?.ContentId ?? 0;
                if (item > 0 && fixedItems.TryGetValue(item, out int damage) && __result.GetHitType() is HitType.Hit or HitType.Critical)
                    __result.SetValue(damage);
                else if (OwnAmount?.Invoke(__instance) is int amount)
                {
                    amount = SnesActs.Within(__instance, Math.Clamp(amount, 1, limit));
                    __result.SetStatus(amount, HitType.Hit, Math.Max(1, __result.GetHitCount()), __result.GetConditions(), false);
                    __result.SetValue(amount);
                }
                else SnesMonsters.Spell(__instance, __result);
                SnesBattle.Tell(() => $"magic {Harness.Who(SnesBattle.UnitOf(__instance.attack))} -> {Harness.Who(SnesBattle.UnitOf(__instance.target))} " +
                    $"ability {__instance.ability?.Id ?? 0} item {item}: {__result.GetHitType()} x{__result.GetHitCount()} = {__result.GetValue(true)}");
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 magic", e); }
        }

        static void Blow(CalcControllerProvider calc, ICalcResult result, CharacterParameterBase a, CharacterParameterBase t, int ability)
        {
            var hero = calc.userCharaData;
            var (right, left) = Hands(hero);
            var mine = Statuses(a);
            var theirs = Statuses(t);
            sure.TryGetValue(ability, out var act);

            var by = new SnesFighter
            {
                Attack = Math.Min(a.ConfirmedAttack(), 255), HitRate = Math.Min(a.ConfirmedAccuracyRate(false), 255),
                Multiplier = a.ConfirmedDamageDiemeter(), CritRate = a.ConfirmedCriticalRate(), CritBonus = 0,
                Blind = mine.Contains((int)ConditionType.Blind), BackRow = SnesRanks.Back(a, calc.userCorpsId),
                FirstSlot = SnesRanks.First(a, calc.isUserLeader),
                Berserk = mine.Contains((int)ConditionType.Bersak), Cursed = mine.Contains(Curse),
                Small = mine.Contains(Frog) || mine.Contains(Mini), Jumping = mine.Contains(Jump), Focused = mine.Contains(Focus),
                IgnoresRows = act?.NoRows == true || (hero != null && Reaches(right, left)),
            };
            if (calc.calcInfo.baseHitRate > 0) by.HitRate = Math.Min(calc.calcInfo.baseHitRate, 255);
            if (act != null && act.HitRate > 0) by.HitRate = act.HitRate;
            if (hero != null)
            {
                bool bow = HoldsBow(hero), armed = right != null || left != null, two = right != null && left != null;
                if (criticalRates.TryGetValue(hero.characterStatusId, out int own)) by.CritRate = own;
                by.CritBonus = strengthBonus ? Math.Min(255, by.Attack + a.ConfirmedPower()) : a.ConfirmedLuck();
                if (bow)
                {
                    by.CritRate = Math.Min(by.CritRate, 33) * 3;
                    by.CritBonus = Math.Min(255, by.CritBonus + ((Worn(hero, 1)?.IsArrow == true ? right : left)?.Attack ?? 0));
                }
                else if (armed && (!two || twoWeapons))
                {
                    by.CritRate = by.CritRate * 2 > 255 ? 99 : by.CritRate * 2;
                    by.CritBonus = Math.Min(255, by.CritBonus + (left ?? right).Attack / 2);
                }
                if (Wears(hero, doublers)) by.CritRate = by.CritRate * 2 > 255 ? 100 : by.CritRate * 2;
            }
            if (act?.Critical == true) by.CritRate = 255;
            var on = new SnesFighter
            {
                Defense = Math.Min(t.ConfirmedDefense(), 255), EvadeRate = t.ConfirmedEvasionRate(false), DefenseMultiplier = t.ConfirmedDefenseCount(),
                Blind = theirs.Contains((int)ConditionType.Blind), BackRow = SnesRanks.Back(t, calc.targetCorpsId),
                FirstSlot = SnesRanks.First(t, calc.isTargetLeader),
                Cursed = theirs.Contains(Curse), Small = theirs.Contains(Frog) || theirs.Contains(Mini),
                Defending = theirs.Contains((int)ConditionType.Defend), Focused = theirs.Contains(Focus),
            };
            if (SnesMonsters.Of(t) is SnesMonsters.Monster guard) (on.DefenseMultiplier, on.EvadeRate) = (guard.Times, guard.Rate);
            bool sureHit = mine.Contains(AlwaysHits) || theirs.Contains(NeverEvades);
            if (sureHit) { by.HitRate = 100; by.Blind = by.BackRow = by.FirstSlot = false; by.IgnoresRows = true; }
            if (sureHit || act?.NoEvasion == true) on.EvadeRate = 0;

            var species = Set(t.ConfirmedRaceList());
            foreach (var p in pierces)
                if (species.Contains(p.Species) && ((right != null && Holds(hero, 1, p.Weapons)) || (left != null && Holds(hero, 2, p.Weapons))))
                    on.Defense >>= p.Shift;

            by.Attack = Forced("Attack", by.Attack);
            by.HitRate = Forced("HitRate", by.HitRate);
            by.Multiplier = Forced("Multiplier", by.Multiplier);
            by.CritRate = Forced("CritRate", by.CritRate);
            int element = Element(hero, right, left, a, t);
            int type = Type(SnesActs.Hero(SnesBattle.UnitOf(t)), hero, right, left, a, species);
            var blow = SnesFightRules.Fight(by, on, element, type, limit, SnesBattle.Dice);
            int damage = blow.Damage;
            if (hero != null) SnesActs.Struck(t, blow.Missed, damage);

            var conditions = new Il2CppSystem.Collections.Generic.List<Condition>();
            if (!blow.Missed) Inflict(a, t, hero != null, right, left, by.HitRate, on.EvadeRate, blow.Hits, conditions);
            result.GetConditions()?.Clear();
            result.SetStatus(damage, blow.Missed ? HitType.Miss : blow.Critical ? HitType.Critical : HitType.Hit, blow.Hits, conditions, false);
            result.SetValue(damage);
            SnesBattle.Tell(() => $"fight {Harness.Who(SnesBattle.UnitOf(a))} -> {Harness.Who(SnesBattle.UnitOf(t))} ability {ability}: " +
                $"attack {by.Attack} rate {by.HitRate} x{by.Multiplier} crit {by.CritRate}% +{by.CritBonus}{Marks(by)}; defence {on.Defense} evade {on.EvadeRate} x{on.DefenseMultiplier}{Marks(on)}; " +
                $"element {element}/2 species {type}/2; landed {blow.Landed} evaded {blow.Evaded}{(blow.Critical ? " critical" : "")} = {damage}" +
                (conditions.Count > 0 ? $", {conditions.Count} statuses" : ""));
        }

        static string Marks(in SnesFighter f)
        {
            var on = new List<string>();
            if (f.Blind) on.Add("blind");
            if (f.BackRow) on.Add("back");
            if (f.FirstSlot) on.Add("first");
            if (f.Berserk) on.Add("berserk");
            if (f.Cursed) on.Add("cursed");
            if (f.Small) on.Add("small");
            if (f.IgnoresRows) on.Add("no rows");
            if (f.Jumping) on.Add("jump");
            if (f.Focused) on.Add("focus");
            if (f.Defending) on.Add("defend");
            return on.Count == 0 ? "" : $" [{string.Join(" ", on)}]";
        }

        static bool Holds(OwnedCharacterData hero, int slot, HashSet<int> contents) => Worn(hero, slot) is OwnedItemData o && contents.Contains(o.ContentId);

        // every weapon in hand hits from the back row as from the front
        static bool Reaches(Weapon right, Weapon left)
        {
            bool any = false;
            foreach (var w in new[] { right, left })
            {
                if (w == null || w.TypeId == EmptyHand) continue;
                any = true;
                if (w.BackFlag != 1) return false;
            }
            return any;
        }

        const int Absorption = 13;   // the function a weapon that gives its wielder what it takes has at its hit

        internal static bool Drains(OwnedCharacterData hero)
        {
            var (right, left) = Hands(hero);
            return new[] { right, left }.Any(w => w != null && w.WearFunctionGroupId > 0 &&
                PrKit.Master.Get<FunctionGroup>(w.WearFunctionGroupId)?.Function1Id == Absorption);
        }

        static readonly int[] VeryWeak = { 0x191, 0x193 }, Weak = { 1 }, Immune = { 0x192 }, Strong = { 2, 4 };

        // the elements: very weak first, then weak, immune, strong, as the SNES asks
        static readonly (HashSet<int> Elements, int[] Conditions) Bare = (new HashSet<int>(), System.Array.Empty<int>());

        static (HashSet<int> Elements, int[] Conditions) MonsterBlow(CharacterParameterBase a) =>
            blows.TryGetValue(SnesBattle.UnitOf(a)?.GetMonster()?.Id ?? 0, out var b) ? b : Bare;

        static int Element(OwnedCharacterData hero, Weapon right, Weapon left, CharacterParameterBase a, CharacterParameterBase t)
        {
            var attack = new HashSet<int>();
            if (hero == null) attack = MonsterBlow(a).Elements;
            else
                foreach (var w in new[] { right, left })
                {
                    var list = w == null || w.WeakAttribute == 0 ? null : GroupMasterUtility.GetActiveAttributeList(w.WeakAttribute);
                    if (list == null) continue;
                    var all = new Il2CppSystem.Collections.Generic.List<int>(list.Cast<Il2CppSystem.Collections.Generic.IEnumerable<int>>());
                    foreach (int i in all) attack.Add(i);
                }
            if (attack.Count == 0) return SnesFightRules.Plain;
            var levels = new HashSet<int>();
            var against = t.ConfirmedResistanceAttributeList();
            int monster = weakFirst.Count > 0 && hero != null ? SnesBattle.UnitOf(t)?.GetMonster()?.Id ?? 0 : 0;
            bool worn = SnesMonsters.IsHero(t);
            foreach (int e in attack)
            {
                if (worn && SnesWards.Open(against, e) is int open and > 0) levels.Add(open);
                if (weakFirst.TryGetValue((monster, e), out int level)) levels.Add(level);
                else if (against != null && against.ContainsKey(e)) levels.Add(against[e]);
            }
            return levels.Overlaps(VeryWeak) ? SnesFightRules.FourTimes : levels.Overlaps(Weak) ? SnesFightRules.Twice
                 : levels.Overlaps(Immune) ? SnesFightRules.None : levels.Overlaps(Strong) ? SnesFightRules.Half : SnesFightRules.Plain;
        }

        // a weapon against a species (four times), a monster of a species against the armor that wards it off (half); ally: the target's own
        // character (the calculator's targetCharaData is never filled in FF IV)
        static int Type(OwnedCharacterData ally, OwnedCharacterData hero, Weapon right, Weapon left, CharacterParameterBase a, HashSet<int> species)
        {
            if (hero != null)
            {
                if (ally != null) return SnesFightRules.Plain;
                foreach (var w in new[] { right, left })
                    if (w != null && w.EffectiveSpecies > 0 && Set(GroupMasterUtility.GetSpeciesList(w.EffectiveSpecies)).Overlaps(species)) return SnesFightRules.FourTimes;
                return SnesFightRules.Plain;
            }
            if (ally == null) return SnesFightRules.Plain;
            var mine = Set(a.ConfirmedRaceList());
            for (int slot = 1; slot <= 6; slot++)
                if (Worn(ally, slot)?.Armor is Armor worn && worn.ResistanceSpecies > 0 && Set(GroupMasterUtility.GetSpeciesList(worn.ResistanceSpecies)).Overlaps(mine))
                    return SnesFightRules.Half;
            return SnesFightRules.Plain;
        }

        // the statuses of the weapons or of a monster's blow: all of them or none, by what the hit rate has over the evasion;
        // never a boss
        static void Inflict(CharacterParameterBase a, CharacterParameterBase t, bool hero, Weapon right, Weapon left, int hitRate, int evade, int hits,
                            Il2CppSystem.Collections.Generic.List<Condition> conditions)
        {
            var all = hero ? new[] { right, left }.Where(w => w != null && w.AdditionalConditionGroupId > 0).Select(w => w.AdditionalConditionGroupId).Distinct()
                                                  .SelectMany(g => GroupMasterUtility.GetConditionMasters(g).ToArray()).ToList()
                           : MonsterBlow(a).Conditions.Select(c => PrKit.Master.Get<Condition>(c)).ToList();
            if (all.Count == 0) return;
            if (SnesBattle.UnitOf(t)?.GetMonster()?.Boss > 0) return;
            if (!SnesFightRules.Inflicts(hitRate, evade, hits, SnesBattle.Dice)) return;
            var immune = t.ConfirmedResistanceCondtionList();
            if (all.Any(c => c != null && immune != null && immune.ContainsKey(c.Id))) return;
            foreach (var c in all) if (c != null) conditions.Add(c);
        }

        static void SweepResult(CalcControllerProvider calc, ICalcResult result, Sweep rule, int ability)
        {
            var a = calc.attack;
            var t = calc.target;
            if (a == null || t == null) return;
            var species = Set(t.ConfirmedRaceList());
            int attack = Forced("Attack", Math.Min(a.ConfirmedAttack(), 255)), times = Forced("Multiplier", a.ConfirmedDamageDiemeter());
            int job = calc.userCharaData?.JobId ?? 0;
            int multiplier = SnesFightRules.SweepMultiplier(times, rule.StrongFrom, rule.StrongJobs.Contains(job));
            bool quarter = rule.UndeadQuarter && species.Contains(UndeadSpecies);
            int defense = rule.Defense ? t.ConfirmedDefense() * t.ConfirmedDefenseCount() : 0;
            int damage = species.Overlaps(rule.Spares) ? 0 : SnesFightRules.Sweep(attack, multiplier, defense, quarter, limit, SnesBattle.Dice);
            result.GetConditions()?.Clear();
            result.SetStatus(damage, damage > 0 ? HitType.Hit : HitType.Miss, 1, new Il2CppSystem.Collections.Generic.List<Condition>(), false);
            result.SetValue(damage);
            SnesBattle.Tell(() => $"sweep {Harness.Who(SnesBattle.UnitOf(a))} -> {Harness.Who(SnesBattle.UnitOf(t))} ability {ability}: " +
                $"attack {attack} x{times} counted x{multiplier}, defence {defense}{(quarter ? ", a quarter" : "")} = {damage}");
        }
    }
}
#endif
