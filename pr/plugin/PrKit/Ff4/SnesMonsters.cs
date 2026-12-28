#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using Last.Defaine;
using Last.Systems;
using Il2CppDictionary = Il2CppSystem.Collections.Generic.Dictionary<int, int>;

namespace PrKit.Ff4
{
    // How the SNES's monsters evade blows and magic, each hit by itself, as the party does. The original loads no rates (both
    // are 0, as in the remaster's rows): a monster evades from the moment its script gives it another defence, and magic only
    // with 255 magic defence. The port's "ff4_battle" says what its game loads:
    //   "monsters": {"<monster>": [times, rate, times against magic, rate against magic]}
    //   "one_try": [ability..]        spells with one hit: a monster tries once to evade them, however often it could
    //   "sure_spells": [ability..]    one hit of these always lands (the monsters' own attacks are such)
    //   "boss_once": [ability..]      and no more than that one on a boss
    //   "by_wisdom": [ability..]      white magic by its row, but the caster's wisdom says how it hits (SnesSpells)
    //   "mixed": {"<monster party>": {"scripts": [n..], "counters": [n..], "carries": [[content x4]..], "strong": [3, 9, [times, rate, base]]}}
    //        a battle whose monsters are put together anew each time: a script and a counter script (the port's AI knows
    //        them by number), what can be stolen (nothing is left behind), and 3 times in 9 one of attack, defence and magic
    //        defence as given
    // A monster with 255 magic defence evades 99 hits of 99, as the SNES has it. What a monster's script changes in the
    // middle of a battle (SnesAiFf4) is written here too. Everything lasts the battle.
    public static class SnesMonsters
    {
        const int Unhurt = 255, Always = 99;

        internal sealed class Monster
        {
            public int Times, Rate, MagicTimes, MagicRate;
            public bool Boss;
            public int Script = -1, Counter = -1;                                // its own for this battle
            public int Weak = -1, VeryWeak = -1, Strong = -1, Immune = -1;       // element bits a script set
        }

        static readonly Dictionary<int, int[]> rows = new Dictionary<int, int[]>();
        static readonly Dictionary<IntPtr, Monster> now = new Dictionary<IntPtr, Monster>();
        static readonly List<Action> after = new List<Action>();
        static HashSet<int> oneTry = new HashSet<int>(), sure = new HashSet<int>(), bossOnce = new HashSet<int>(), byWisdom = new HashSet<int>();
        static Dictionary<int, JsonElement> mixed = new Dictionary<int, JsonElement>();

        public static string Apply(Harmony h)
        {
            foreach (var (monster, r) in SnesBattle.Rows("monsters"))
                rows[monster] = r.EnumerateArray().Select(x => x.GetInt32()).ToArray();
            oneTry = SnesBattle.NumberList("one_try").ToHashSet();
            sure = SnesBattle.NumberList("sure_spells").ToHashSet();
            bossOnce = SnesBattle.NumberList("boss_once").ToHashSet();
            byWisdom = SnesBattle.NumberList("by_wisdom").ToHashSet();
            mixed = SnesBattle.Rows("mixed");
            if (rows.Count == 0) return "the game's own (no evasion)";
            var report = new HookGroup(h, typeof(SnesMonsters), "FF IV SNES monsters")
                .Add(typeof(CalcControllerProvider), "GetRecoveryStatus", postfix: nameof(Spell_Postfix))
                .Add(typeof(CalcControllerProvider), "GetFixedBaseValueRecoveryStatus", postfix: nameof(Spell_Postfix))
                .Add(typeof(CalcControllerProvider), "GetAddConditionStatus", postfix: nameof(Status_Postfix), args: new[] { typeof(int) })
                .Add(typeof(CalcControllerProvider), "GetAddConditionStatus", postfix: nameof(Status_Postfix),
                     args: new[] { typeof(Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<int>) })
                .Apply();
            if (report.Success) SnesHitLimit.OpenSpells();
            BattleLifecycle.Entered += _ => Clear();
            BattleLifecycle.Exited += _ => Clear();
            BattleLifecycle.FormationReady += Mix;
            return $"{report}; {rows.Count} evade, {mixed.Count} mixed battles; spells {(SnesHitLimit.SpellsOpen ? "exact" : "scaled from the game's limit")}";
        }

        static void Clear()
        {
            now.Clear();
            SnesAiFf4.Forget();
            foreach (var undo in after) try { undo(); } catch (Exception e) { Hooks.WarnOnce("ff4 monsters", e); }
            after.Clear();
        }

        // a monster of this battle; null for the party and for a monster the port says nothing about
        internal static Monster Of(CharacterParameterBase p)
        {
            if (p == null || rows.Count == 0) return null;
            if (now.TryGetValue(p.Pointer, out var m)) return m;
            int id = SnesBattle.UnitOf(p)?.GetMonster()?.Id ?? 0;
            if (id > 0 && rows.TryGetValue(id, out var r))
                m = new Monster { Times = r[0], Rate = r[1], MagicTimes = r[2], MagicRate = r[3], Boss = PrKit.Master.Get<Last.Data.Master.Monster>(id)?.Boss > 0 };
            return now[p.Pointer] = m;
        }

        // a battle the party can't run from
        internal static bool NoEscape => (BattleLifecycle.Current?.InstantiateManager?.battleEnemyInstanceData?.monsterParty ?? BattleLifecycle.Current?.MonsterParty)?.NotEscape is > 0 and < 4;   // 4: the monsters can't

        // the battle put together anew leaves nothing behind
        internal static bool LeavesNothing => after.Count > 0;

        internal static Monster Of(BattleUnitData u) => Of(u?.BattleUnitDataInfo?.Parameter);

        // ---- magic ------------------------------------------------------------------------------------------------
        public static void Spell_Postfix(CalcControllerProvider __instance, ICalcResult __result)
        {
            try { Spell(__instance, __result); }
            catch (Exception e) { Hooks.WarnOnce("ff4 monster magic", e); }
        }

        // The game's result for a spell on anyone: a monster's evasion and the limit. The game rolled the caster's hits.
        internal static void Spell(CalcControllerProvider calc, ICalcResult result)
        {
            if (SnesRecords.Counts(calc)) return;
            if (result == null || SnesForms.Untouched(calc, result) || result.GetHitType() is not (HitType.Hit or HitType.Critical or HitType.Recovery)) return;
            int value = result.GetValue(true);
            if (SnesActs.Healing(calc) is int own) result.SetValue(value = value < 0 ? -own : own);
            int landed = Math.Max(1, result.GetHitCount()), left = landed, evaded = 0, less = 0;
            if (Of(calc.target) is Monster m)
            {
                left = Left(calc, landed, out evaded);
                if (calc.userCharaData == null && SnesSpells.Plain) less = calc.target.ConfirmedAbilityDefense();    // from a monster too
            }
            if (evaded > 0 || (result.GetHitCount() > 0 && (less > 0 || (long)Math.Abs(value) * Shares(calc) > SnesFightRules.MostTogether)))
            {
                int before = value;
                value = left == 0 ? 0 : Math.Sign(value) * SnesFightRules.Fewer(Math.Abs(value), landed, left, Shares(calc), less);
                SnesBattle.Tell(() => $"{Harness.Who(SnesBattle.UnitOf(calc.target))} evades {evaded} of {landed} (ability {calc.ability?.Id ?? 0}){(less > 0 ? $", defence {less}" : "")}: {before} -> {(left == 0 ? "a miss" : value)}");
                if (left == 0) { Miss(result); return; }
                result.SetStatus(value, result.GetHitType(), left, result.GetConditions(), false);
                result.SetValue(value);
            }
            if (value != 0 && Places(calc) is int places && places > 0)
            {
                int before = value;
                value = Math.Sign(value) * (int)Math.Max(1, (long)Math.Abs(value) * Shares(calc) / places);
                result.SetValue(value);
                SnesBattle.Tell(() => $"shared by {places} places, not {Shares(calc)}: {before} -> {value}");
            }
            int most = SnesActs.Within(calc, Math.Clamp(value, -SnesHitLimit.Now, SnesHitLimit.Now));
            if (most != value) result.SetValue(most);
        }

        // an item's status on a monster: the game only says that it took, so the hits behind it are rolled again, one of them sure
        public static void Status_Postfix(CalcControllerProvider __instance, ICalcResult __result)
        {
            try
            {
                if (SnesRecords.Rolls(__instance)) return;
                if (__result == null || SnesForms.Untouched(__instance, __result) || __result.GetHitType() == HitType.Miss || Of(__instance.target) is not Monster m || m.MagicTimes == 0) return;
                if (__instance.attack == null || (__instance.item == null && SnesSpells.Statuses)) return;          // a spell's are rolled there, evasion and all
                const int landed = 8;                                                // an item tries so often
                int left = Left(__instance, landed, out int evaded);
                SnesBattle.Tell(() => $"{Harness.Who(SnesBattle.UnitOf(__instance.target))} evades {evaded} of {landed} (status, ability {__instance.ability?.Id ?? 0}){(left == 0 ? ": a miss" : "")}");
                if (left == 0) Miss(__result);
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 monster status", e); }
        }

        internal static void Miss(ICalcResult result)
        {
            result.SetStatus(0, HitType.Miss, 0, new Il2CppSystem.Collections.Generic.List<Last.Data.Master.Condition>(), false);
            result.SetValue(0);
        }

        // The hits of a spell that are left (03/D0A9-D152). The party evades nothing of its own.
        internal static int Left(CalcControllerProvider calc, int landed, out int evaded)
        {
            evaded = 0;
            var t = calc.target;
            var m = Of(t);
            bool hero = m == null && IsHero(t);
            if (m == null && (!hero || calc.userCharaData != null)) return landed;
            int ability = calc.ability?.Id ?? 0, times = m?.MagicTimes ?? t.ConfirmedMagicDefenseCount(), rate = m?.MagicRate ?? t.ConfirmedAbilityEvasionRate(false);
            if (m?.Boss == true && bossOnce.Contains(ability)) { evaded = Math.Max(0, landed - 1); return 1; }
            var has = SnesFight.Statuses(t);
            if (has.Contains((int)ConditionType.Blind)) rate /= 2;
            if (SnesRanks.First(calc.attack, calc.isUserLeader)) rate = (rate * 5 / 4) & 0xFF;       // the caster's place, not the monster's
            if (times > 0 && oneTry.Contains(ability)) times = 1;
            if (has.Contains(SnesFight.Frog) || has.Contains(SnesFight.Focus)) times = 0;
            if (!hero && t.ConfirmedAbilityDefense() >= Unhurt) times = rate = Always;
            evaded = SnesFightRules.Hits(rate, times, SnesBattle.Dice);
            int left = landed - evaded;
            return left > 0 ? left : calc.item == null && sure.Contains(ability) ? 1 : 0;
        }

        internal static bool IsHero(CharacterParameterBase p) => SnesBattle.UnitOf(p) is BattleUnitData u && u.TryCast<BattleEnemyData>() == null;

        internal static bool OneTry(int ability) => oneTry.Contains(ability);
        internal static bool ByWisdom(int ability) => byWisdom.Contains(ability);

        // by how many the game divided the damage: not where the spell always strikes all (range 2 and 4)
        internal static int Shares(CalcControllerProvider calc) => calc.ability?.BattleRengeId is 2 or 4 ? 1 : Math.Max(1, calc.numTarget);

        // By how many the SNES divides instead, where that is another number (0: it isn't): a monster's spell at a whole side, and
        // one of a battle that plays itself, is aimed at every place there is, and only who has fallen or is out of reach is
        // taken from the count (03/D2BC). So a party of two takes the fifths of a spell. The player's own choice counts who is there.
        static int Places(CalcControllerProvider calc) => calc.ability?.BattleRengeId is 2 or 4 ? 0 : Aimed(calc);

        internal static int Aimed(CalcControllerProvider calc)
        {
            if (calc.item != null || calc.ability == null) return 0;
            var foes = SnesBattle.UnitOf(calc.target)?.TryCast<BattleEnemyData>() != null;
            int places = calc.userCharaData == null ? SnesAiFf4.Places(SnesBattle.UnitOf(calc.attack), calc.ability.Id) : SnesAuto.Playing && foes ? 8 : 0;
            if (places == 0) return 0;
            return Math.Max(1, places - (foes ? BattleProbes.Enemies() : BattleProbes.Players()).Count(OutOfReach));
        }

        internal static bool OutOfReach(BattleUnitData u)
        {
            var has = SnesFight.Statuses(u?.BattleUnitDataInfo?.Parameter);
            return !SnesActs.Stands(u) || has.Contains((int)ConditionType.Mineralization) || has.Contains(SnesFight.Jump) || has.Contains((int)ConditionType.Hide);
        }

        // ---- the battle put together anew ---------------------------------------------------------------------------
        static void Mix(BattlePlugManager battle)
        {
            try
            {
                int party = BattleLedger.PartyId(battle) ?? 0;
                if (!mixed.TryGetValue(party, out var by)) return;
                int[] scripts = SnesBattle.NumberList(by, "scripts"), counters = SnesBattle.NumberList(by, "counters");
                var carries = SnesBattle.List(by, "carries").Select(c => c.EnumerateArray().Select(x => x.GetInt32()).ToArray()).ToList();
                var strong = SnesBattle.List(by, "strong").ToList();
                foreach (var kind in BattleProbes.Enemies().Where(u => u.GetMonster() != null).GroupBy(u => u.GetMonster().Id))
                {
                    int script = Pick(scripts), counter = Pick(counters), stat = strong.Count < 3 ? 9 : SnesBattle.Dice(0, strong[1].GetInt32() - 1);
                    foreach (var u in kind)
                    {
                        if (Of(u) is not Monster m) continue;
                        (m.Script, m.Counter) = (script, counter);
                        if (stat >= 3) continue;
                        var of = strong[2].EnumerateArray().Select(x => x.GetInt32()).ToArray();
                        Triple(u, stat, stat == 0 ? of : new[] { of[0], stat == 1 ? m.Rate : m.MagicRate, of[2] });     // loaded as the row's own is
                    }
                    var row = kind.First().GetMonster();
                    var held = carries.Count > 0 ? carries[SnesBattle.Dice(0, carries.Count - 1)] : null;
                    if (held != null) Carry(row, held);
                    Kit.Info($"[ff4battle] mixed battle {party}: monster {kind.Key} script {script}, counter script {counter}" +
                             $"{(held == null ? "" : ", carries " + string.Join(" ", held))}{(stat < 3 ? ", strong " + new[] { "attack", "defence", "magic defence" }[stat] : "")}");
                }
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 mixed battle", e); }
        }

        static int Pick(int[] from) => from.Length == 0 ? -1 : from[SnesBattle.Dice(0, from.Length - 1)];

        static void Carry(Last.Data.Master.Monster row, int[] held)
        {
            int[] own = { row.StealContentId1, row.StealContentId2, row.StealContentId3, row.StealContentId4 };
            void Set(int[] c) => (row.StealContentId1, row.StealContentId2, row.StealContentId3, row.StealContentId4) = (c[0], c[1], c[2], c[3]);
            Set(held);
            after.Add(() => Set(own));
        }

        // ---- what a script changes ------------------------------------------------------------------------------------
        // which: 0 attack, 1 defence, 2 magic defence; of = [times, rate, base]
        internal static void Triple(BattleUnitData u, int which, int[] of)
        {
            var m = Of(u);
            switch (which)
            {
                case 0:
                    FighterStats.Set(u, "DamageDiameter", of[0]);
                    FighterStats.Set(u, "AccuracyRate", of[1]);
                    FighterStats.Set(u, "Attack", of[2]);
                    break;
                case 1:
                    if (m != null) (m.Times, m.Rate) = (of[0], of[1]);
                    FighterStats.Set(u, "Defense", of[2]);
                    break;
                default:
                    if (m != null) (m.MagicTimes, m.MagicRate) = (of[0], of[1]);
                    FighterStats.Set(u, "AbilityDefense", of[2]);
                    break;
            }
        }

        // element bits (fire, ice, lightning, dark, holy, air = the remaster's 1-6) as the levels its calculator reads
        const int IsWeak = 1, IsHalf = 2, Absorbs = 4, IsVeryWeak = 0x191, IsImmune = 0x192, Elements = 6;

        internal static void Element(BattleUnitData u, bool weak, int bits)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            var m = Of(u);
            if (p == null || m == null) return;
            var levels = new Dictionary<int, int>();
            var game = p.BaseResistanceAttributeList;
            if (game != null) foreach (var e in game) levels[e.Key] = e.Value;
            // the first change starts from what the monster's row says
            int Bits(params int[] of) => levels.Where(l => l.Key is >= 1 and <= Elements && of.Contains(l.Value)).Aggregate(0, (b, l) => b | 1 << (l.Key - 1));
            if (m.Weak < 0) (m.Weak, m.VeryWeak, m.Strong, m.Immune) = (Bits(IsWeak), Bits(IsVeryWeak), Bits(IsHalf) | (Bits(Absorbs) is int a and > 0 ? a | 0x40 : 0), Bits(IsImmune));
            if (weak) { if ((bits & 0x80) != 0) m.VeryWeak = bits; m.Weak = bits; }
            else if ((bits & 0x80) != 0) (m.Immune, m.Strong) = (bits, 0);
            else m.Strong = bits;

            var set = new Il2CppDictionary();
            foreach (var (element, level) in levels) if (element > Elements || element < 1) set[element] = level;
            for (int i = 0; i < Elements; i++)
            {
                int bit = 1 << i;
                int level = (m.VeryWeak & bit) != 0 ? IsVeryWeak : (m.Weak & bit) != 0 ? IsWeak : (m.Immune & bit) != 0 ? IsImmune
                          : (m.Strong & bit) == 0 ? 0 : (m.Strong & 0x40) != 0 ? Absorbs : IsHalf;
                if (level != 0) set[i + 1] = level;
            }
            typeof(CharacterParameterBase).GetProperty(nameof(p.BaseResistanceAttributeList)).SetValue(p, set);
        }

        internal static void Species(BattleUnitData u, IEnumerable<int> kinds)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            if (p == null) return;
            var set = new Il2CppSystem.Collections.Generic.List<int>();
            foreach (int k in kinds) set.Add(k);
            typeof(CharacterParameterBase).GetProperty(nameof(p.BaseRaceList)).SetValue(p, set);
        }
    }
}
#endif
