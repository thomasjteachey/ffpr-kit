#if FF5_BUILD   // test-only: FF V's battle arithmetic asked directly (docs/ff5-battle-rules.md)
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using Last.Data.Master;
using Last.Defaine;
using Last.Management;
using Last.Systems;

namespace PrKit.Ff5
{
    // What an attack would do, asked of the game itself in a battle, many times over and with no animation: the calculator
    // every hit of FF V goes through (CalcControllerProvider.GetUniqueStatus -> ClacExecuteFF5), with whatever hooks are on
    // it. Nobody is hurt. romjudge/calc_ff5.py asks the ROM the same questions and compares.
    //   calc units                                      every fighter's numbers, a "[calc] {json}" line each
    //   calc <by> <on> <times> <what> [targets]         "[calc] {"by":..,"on":..,"what":..}" lines. what: abilities (381,14-90),
    //                                                   r or l (Fight with that hand; r:18 = command 18 with it),
    //                                                   item:<content id>
    //   calc log on|off                                 every question a real hit asks from now on
    static class HarnessCalc
    {
        const int FightCommand = 1, UseItem = 2, Magic = 3;
        static readonly Dictionary<int, int> waits = new Dictionary<int, int> { [8] = 821, [13] = 607 };     // what Focus and Jump do when their wait is over
        static bool logging, asking;

        internal static void Register(Harmony harmony)
        {
            Harness.Register("calc", Command, "calc units | <by> <on> <times> <abilities|r[:COMMAND]|l|item:ID> [targets] | log on|off: FF V's battle arithmetic, asked directly");
            HarnessUnits.Register();
            Hooks.Patch(harmony, typeof(CalcControllerProvider), "GetUniqueStatus", typeof(HarnessCalc), postfix: nameof(Asked_Postfix),
                        priority: Priority.Last);     // (after the rules': what is logged is what the game goes on with)
        }

        public static void Asked_Postfix(CalcControllerProvider __instance, ICalcResult __result)
        {
            if (!logging || asking) return;
            try
            {
                var c = __instance.calcInfo;
                Kit.Info($"[calc] hit {{\"by\":\"{Tag(__instance.attack)}\",\"on\":\"{Tag(__instance.target)}\",\"ability\":{__instance.ability?.Id ?? 0}," +
                         $"\"item\":{__instance.item?.ContentId ?? 0},\"command\":{c.command?.Id ?? 0},\"right\":{(c.isDominantArm ? 1 : 0)},\"sum\":{c.targetSum}," +
                         $"\"range\":{c.rangeId},\"data\":[{c.dataA},{c.dataB},{c.dataC}],\"got\":\"{Said(__result)}\"}}");
            }
            catch (Exception e) { Hooks.WarnOnce("calc-log", e); }
        }

        static IEnumerable<(string Tag, BattleUnitData Unit)> Fighters()
        {
            var b = BattlePlugManager.Instance();
            if (b == null || !b.IsBattle()) yield break;
            int i = 0;
            foreach (var u in b.GetPlayerUnits()) { if (u != null) yield return ("p" + i, u); i++; }
            i = 0;
            foreach (var u in b.GetEnemyUnits()) { if (u != null) yield return ("e" + i, u); i++; }
        }

        static string Tag(CharacterParameterBase p) =>
            p == null ? "?" : Fighters().FirstOrDefault(f => f.Unit.BattleUnitDataInfo?.Parameter?.Pointer == p.Pointer).Tag ?? "?";

        static int[] Of(Il2CppSystem.Collections.Generic.List<int> l) => l == null ? Array.Empty<int>() : l.ToArray().ToArray();
        static Dictionary<int, int> Of(Il2CppSystem.Collections.Generic.Dictionary<int, int> d)
        {
            var o = new Dictionary<int, int>();
            if (d != null) foreach (var x in d) o[x.Key] = x.Value;
            return o;
        }

        // the job's own skills, the remaster's list of them (contents 317-349)
        static IEnumerable<int> Skills(Last.Data.User.OwnedCharacterData own)
        {
            if (own?.OwnedAbilityList == null) yield break;
            foreach (var a in own.OwnedAbilityList) if (a?.Content?.Id is >= 317 and <= 349) yield return a.Content.Id;
        }

        static string Unit(string tag, BattleUnitData u)
        {
            var p = u.BattleUnitDataInfo.Parameter;
            var pd = u.TryCast<BattlePlayerData>();
            var own = pd?.ownedCharacterData;
            var worn = new Dictionary<int, int>();
            if (own?.EquipmentData != null) foreach (var x in own.EquipmentData) if (x.Value != null) worn[(int)x.Key] = x.Value.ContentId;
            return JsonSerializer.Serialize(new
            {
                unit = tag, id = pd != null ? own?.Id ?? 0 : u.TryCast<BattleEnemyData>()?.GetMonster()?.Id ?? 0, person = own?.characterStatusId ?? 0,
                job = own?.JobId ?? 0, worn, skills = Of(own?.EquipmentAbilitys).Concat(Skills(own)).ToArray(), back = pd?.corps?.Id == Last.Defaine.User.CorpsId.Back,
                level = p.ConfirmedLevel(), hp = p.CurrentHP, max_hp = p.ConfirmedMaxHp(), mp = p.CurrentMP, strength = p.ConfirmedPower(), agility = p.ConfirmedAgility(),
                vitality = p.ConfirmedVitality(), magic = p.ConfirmedMagic(), attack = p.ConfirmedAttack(), defense = p.ConfirmedDefense(), evade = p.ConfirmedEvasionRate(),
                mdef = p.ConfirmedAbilityDefense(), mevade = p.ConfirmedAbilityEvasionRate(), accuracy = p.ConfirmedAccuracyRate(), weight = p.ConfirmedWeight(),
                multiplier = p.ConfirmedDamageDiemeter(), critical = p.ConfirmedCriticalRate(), prog_level = p.ConfirmedProgLevel(), prog_magic = p.ConfirmedProgMagic(),
                elements = Of(p.ConfirmedResistanceAttributeList()), active = Of(p.ConfirmedActiveAttributeList()), races = Of(p.ConfirmedRaceList()),
                resists = Of(p.ConfirmedResistanceCondtionList()),
                conditions = p.CurrentConditionList == null ? Array.Empty<int>() : p.CurrentConditionList.ToArray().Where(c => c != null).Select(c => (int)c.ConditionType).ToArray(),
            });
        }

        static string Said(ICalcResult r)
        {
            if (r == null) return "none";
            var c = r.TryCast<CalcResult>();
            string s = $"{(int)r.GetHitType()}:{r.GetValue()}";
            if (c != null)
            {
                if ((int)c.GetSubHitType() > 0 || c.GetSubValue() != 0) s += $"/{(int)c.GetSubHitType()}:{c.GetSubValue()}";
                if ((int)c.GetMissType() != 0) s += $" miss{(int)c.GetMissType()}";
                if (c.GetSpCalcType() != 0) s += $" sp{c.GetSpCalcType()}";
                if (c.GetIsProgCritical()) s += " critical";
                if (c.GetIsDefend()) s += " defended";
            }
            if (r.GetHitCount() > 1) s += $" x{r.GetHitCount()}";
            var conds = r.GetConditions();
            if (conds != null && conds.Count > 0) s += " +" + string.Join("+", conds.ToArray().Where(x => x != null).Select(x => (int)x.ConditionType).OrderBy(x => x));
            return s;
        }

        static IEnumerable<int> Numbers(string s)
        {
            foreach (var part in s.Split(','))
            {
                var ends = part.Split('-');
                if (!int.TryParse(ends[0], out int a)) continue;
                int b = ends.Length > 1 && int.TryParse(ends[1], out int e) ? e : a;
                for (int i = a; i <= b; i++) yield return i;
            }
        }

        static string Command(string[] a)
        {
            if (a.Length == 2 && a[0] == "log") { logging = a[1] == "on"; return "calc log " + (logging ? "on" : "off"); }
            var fighters = Fighters().ToList();
            if (fighters.Count == 0) return "error: not in a battle";
            if (a.Length == 1 && a[0] == "units")
            {
                foreach (var (tag, u) in fighters) Kit.Info("[calc] " + Unit(tag, u));
                return $"calc: {fighters.Count} fighters";
            }
            if (a.Length < 4 || !int.TryParse(a[2], out int times)) return "error: calc units | <by> <on> <times> <abilities|r|l|item:ID> [targets] | log on|off";
            var by = fighters.FirstOrDefault(f => f.Tag == a[0]).Unit;
            var on = fighters.FirstOrDefault(f => f.Tag == a[1]).Unit;
            if (by == null || on == null) return "error: no such unit";
            int sum = a.Length > 4 && int.TryParse(a[4], out int n) ? n : 1;
            var clock = System.Diagnostics.Stopwatch.StartNew();
            int asked = 0, failed = 0;
            asking = true;
            try
            {
                var hand = a[3].Split(':');
                bool strike = hand[0] == "r" || hand[0] == "l";
                int fight = hand.Length > 1 && int.TryParse(hand[1], out int c) ? c : FightCommand;
                int item = a[3].StartsWith("item:") && int.TryParse(a[3].Substring(5), out int id) ? id : 0;
                foreach (int ability in strike || item > 0 ? new[] { 0 } : Numbers(a[3]))
                {
                    var got = new Dictionary<string, int>();
                    try { for (int k = 0; k < times; k++, asked++) { string s = Ask(by, on, ability, strike ? hand[0] == "r" : null, fight, item, sum); got[s] = got.GetValueOrDefault(s) + 1; } }
                    catch (Exception e) { failed++; got["error " + e.Message.Split('\n')[0]] = 1; }
                    if (got.Count == 1 && got.ContainsKey("no such ability")) continue;
                    Kit.Info("[calc] " + JsonSerializer.Serialize(new { by = a[0], on = a[1], what = strike || item > 0 ? a[3] : ability.ToString(), sum, times, got }));
                }
            }
            finally { asking = false; }
            return $"calc: {asked} asked, {failed} failed, {clock.ElapsedMilliseconds} ms";
        }

        static string Ask(BattleUnitData by, BattleUnitData on, int ability, bool? right, int fight, int item, int sum)
        {
            var masters = MasterManager.Instance;
            var command = masters.GetData<Last.Data.Master.Command>(right != null ? fight : item > 0 ? UseItem : Magic);
            if (right != null) ability = waits.GetValueOrDefault(command?.AbilityId ?? 0, command?.AbilityId ?? 0);   // a blow goes through the command's own ability
            var row = ability > 0 ? masters.GetData<Ability>(ability) : null;
            if (ability > 0 && row == null) return "no such ability";
            var me = by.TryCast<BattlePlayerData>()?.ownedCharacterData;
            var them = on.TryCast<BattlePlayerData>()?.ownedCharacterData;
            var provider = BattleControllerManagement.Instance().GetCurrentProvider().Cast<CalcControllerProvider>();
            Last.Data.User.OwnedItemData used = null;
            if (item > 0)
            {
                var content = masters.GetData<Content>(item);
                used = new Last.Data.User.OwnedItemData(content, masters.GetData<Item>(content.TypeValue), 1);
            }
            BattleUtility.SetCalcInfo(me, them, sum, row, command, BattleUtility.GetCorpsId(by), BattleUtility.GetCorpsId(on), on.TryCast<BattleEnemyData>()?.GetMonster());
            if (right != null)
            {
                var info = provider.GetCalcInfo();
                info.isDominantArm = right.Value;
                provider.SetCalcInfo(info);
            }
            provider.SetStatus(by.BattleUnitDataInfo.Parameter, on.BattleUnitDataInfo.Parameter, row, used);
            return Said(provider.GetUniqueStatus());
        }
    }
}
#endif
