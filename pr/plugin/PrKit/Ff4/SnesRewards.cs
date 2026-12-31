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
using Last.Defaine.Master;

namespace PrKit.Ff4
{
    // What a won battle leaves, by the SNES's rule ("rewards" of the port's "ff4_battle"):
    //   "drops": {"rates": {"<monster>": 5}, "weights": [128, 80, 44, 4], "twice": {"held": gear}}
    //        a monster leaves something when 0..98 is under its rate (100: always; halved while someone wears one of those),
    //        and which of its things by the weights
    //   "gil": {"held": gear, "half_more": true}         half as much again, once, while anyone wears one
    //   "experience": {"held": gear, "half_more": true}  half as much again for whoever wears it
    // gear: [content..], or {"<equip slot>": [content..]} (SnesFight.Gear)
    public static class SnesRewards
    {
        static readonly Dictionary<int, int> rates = new Dictionary<int, int>();
        static int[] weights = Array.Empty<int>();
        static SnesFight.Gear dropGear = new SnesFight.Gear(), gilGear = new SnesFight.Gear(), expGear = new SnesFight.Gear();

        public static string Apply(Harmony h)
        {
            if (SnesBattle.Part("rewards") is not JsonElement rewards) return "the game's own";
            var said = new List<string>();
            said.Add("inventory after a win without rewards: " + new HookGroup(h, typeof(SnesRewards), "FF IV battle items")
                .Add(typeof(BattleController), "StartWinFadeOut", prefix: nameof(SaveBag_Prefix), args: Type.EmptyTypes).Apply());
            if (rewards.TryGetProperty("drops", out var drops))
            {
                if (drops.TryGetProperty("rates", out var r)) foreach (var p in r.EnumerateObject()) rates[int.Parse(p.Name)] = p.Value.GetInt32();
                weights = SnesBattle.List(drops, "weights").Select(x => x.GetInt32()).ToArray();
                if (drops.TryGetProperty("twice", out var twice)) dropGear = new SnesFight.Gear(twice, "held");
                said.Add($"drops of {rates.Count} monsters: " + new HookGroup(h, typeof(SnesRewards), "FF IV SNES drops")
                    .Add(typeof(BattleItemDropPlug), "Lot", prefix: nameof(Lot_Prefix)).Apply());
            }
            if (rewards.TryGetProperty("gil", out var gil)) gilGear = new SnesFight.Gear(gil, "held");
            if (rewards.TryGetProperty("experience", out var exp)) expGear = new SnesFight.Gear(exp, "held");
            if (gilGear.Count + expGear.Count > 0)
            {
                if (BattleResultHooks.Applied) said.Add("gil and EXP: this plugin has a reward policy of its own");
                else
                    said.Add("gil and EXP: " + (BattleResultHooks.Apply<Last.Systems.BattleResultProvider, Last.Systems.StatusUpProvider>(h,
                        new BattleRewardMod { GilTotal = gilGear.Count > 0 ? Gil : null, ExperienceShare = expGear.Count > 0 ? Share : null }) ? "hooked" : "not hooked"));
            }
            return string.Join("; ", said);
        }

        // 03/8754 writes the inventory back before checking for rewards. The
        // remaster's NoResultNoSave suppresses both. Commit only the battle bag
        // so queued but unused items, stolen items and actual costs follow play.
        public static void SaveBag_Prefix()
        {
            try
            {
                var battle = BattlePlugManager.Instance();
                if (battle == null || SnesAuto.Playing ||
                    battle.BattleEndJugment?.GetEndJugment() != BattleEndJugment.ResultType.Win ||
                    !battle.IsMatchBattleFlagTypes(BattleFlagType.NoResultNoSave) ||
                    battle.IsMatchBattleFlagTypes(BattleFlagType.NoSaveItem)) return;
                battle.FixedStatusInfo.SaveItem();
                SnesBattle.Tell(() => "saved the battle inventory without rewards");
            }
            catch (Exception e) { Hooks.WarnOnce("FF IV battle inventory", e); }
        }

        static IEnumerable<OwnedCharacterData> Fighters() => BattleProbes.Players().Select(SnesActs.Hero).Where(c => c != null);

        static bool AnyWears(SnesFight.Gear gear) => Fighters().Any(gear.On);

        public static bool Lot_Prefix(Monster __0, ref DropItemData __result)
        {
            try
            {
                if (__0 == null || !rates.TryGetValue(__0.Id, out int rate)) return true;
                if (SnesMonsters.LeavesNothing) rate = 0;
                bool twice = AnyWears(dropGear);
                int roll = SnesBattle.Dice(0, 98), asked = twice ? roll / 2 : roll, slot = -1, pick = -1;
                if (rate >= 100 || asked < rate)
                {
                    pick = SnesBattle.Dice(0, 255);
                    int left = pick;
                    for (slot = 0; slot < weights.Length - 1 && left >= weights[slot]; slot++) left -= weights[slot];
                }
                var (content, count) = slot switch
                {
                    0 => (__0.DropContentId1, __0.DropContentId1Value), 1 => (__0.DropContentId2, __0.DropContentId2Value),
                    2 => (__0.DropContentId3, __0.DropContentId3Value), 3 => (__0.DropContentId4, __0.DropContentId4Value), _ => (0, 0),
                };
                __result = new DropItemData(content, count);
                int id = __0.Id;
                SnesBattle.Tell(() => $"drop of monster {id}: {roll}{(twice ? " halved" : "")} under {rate}: {(slot < 0 ? "nothing" : $"{pick} of 256: thing {slot + 1}, content {content} x{count}")}");
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 drops", e); return true; }
        }

        static int Gil(int total)
        {
            bool more = AnyWears(gilGear);
            int gil = more ? total + total / 2 : total;
            SnesBattle.Tell(() => $"gil {total} -> {gil}");
            return gil;
        }

        static int Share(OwnedCharacterData who, int share)
        {
            int exp = expGear.On(who) ? share + share / 2 : share;
            SnesBattle.Tell(() => $"EXP of {who.Name}: {share} -> {exp}");
            return exp;
        }
    }
}
#endif
