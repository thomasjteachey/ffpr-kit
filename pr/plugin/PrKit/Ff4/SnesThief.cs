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
using Last.Management;
using Last.Systems;
using Last.UI;
using UnityEngine;

namespace PrKit.Ff4
{
    // Stealing by the SNES's rule ("steal" of the port's "ff4_battle"):
    //   "base": 99, "margin": 10    it works when 0..98 is not over base + own level - (the monster's level + margin), 1 to 99
    //   "hurt": 16                  a thief who fails is seen when 0..98 is not under the monster's level + margin, and loses
    //                               1/16 of the full HP
    //   "nothing": [monster..]      monsters that hold on to what they have
    //   "slots": {"held": [content..], "odds": [[1, 3], [64, 2]]}    worn: of 256, under 1 the third item, under 64 the second
    //   "mug": {"after": [ability..], "held": [content..], "chance": 102}   a weapon's blow of someone wearing one of those
    //                               also takes the item, that many times of 256; never from a boss
    // The game rolls the result in CalcControllerProvider.GetStealStatus (value: the thief's damage, on a miss; the slot
    // apart); BattleFunction52 then gives the item, moves the HP and says so.
    public static class SnesThief
    {
        const int Most = 99, MessageSeconds = 2;

        static int start, margin, hurt, mugChance;
        static HashSet<int> nothing = new HashSet<int>(), mugAfter = new HashSet<int>();
        static SnesFight.Gear slotGear = new SnesFight.Gear(), mugGear = new SnesFight.Gear();
        static readonly List<(int Under, int Slot)> odds = new List<(int, int)>();
        static float hideAt;

        public static string Apply(Harmony h)
        {
            if (SnesBattle.Part("steal") is not JsonElement steal) return "the game's own";
            start = SnesBattle.Number(steal, "base", Most);
            margin = SnesBattle.Number(steal, "margin");
            hurt = SnesBattle.Number(steal, "hurt");
            nothing = SnesBattle.Numbers(steal, "nothing");
            if (steal.TryGetProperty("slots", out var slots))
            {
                slotGear = new SnesFight.Gear(slots, "held");
                foreach (var o in SnesBattle.List(slots, "odds")) odds.Add((o[0].GetInt32(), o[1].GetInt32()));
            }
            if (steal.TryGetProperty("mug", out var mug))
            {
                mugAfter = SnesBattle.Numbers(mug, "after");
                mugGear = new SnesFight.Gear(mug, "held");
                mugChance = SnesBattle.Number(mug, "chance");
            }
            var report = new HookGroup(h, typeof(SnesThief), "FF IV SNES steal")
                .Add(typeof(CalcControllerProvider), "GetStealStatus", postfix: nameof(Steal_Postfix)).Apply();
            return $"{report}; {nothing.Count} monsters keep theirs, {odds.Count} rarer slots, {mugGear.Count} pieces steal with a blow";
        }

        internal static int Chance(int own, int monster) =>
            start + own < monster + margin ? 1 : Math.Min(Most, start + own - (monster + margin));

        static int Slot(OwnedCharacterData hero)
        {
            if (odds.Count == 0 || !slotGear.On(hero)) return 1;
            int roll = SnesBattle.Dice(0, 255);
            foreach (var (under, slot) in odds) if (roll < under) return slot;
            return 1;
        }

        public static void Steal_Postfix(CalcControllerProvider __instance, ICalcResult __result)
        {
            try
            {
                var result = __result?.TryCast<CalcResult>();
                var (a, t) = (__instance.attack, __instance.target);
                var hero = __instance.userCharaData;
                if (result == null || a == null || t == null || hero == null) return;
                var monster = SnesBattle.UnitOf(t)?.GetMonster();
                if (monster == null) return;
                int own = a.ConfirmedLevel(), level = t.ConfirmedLevel(), chance = Chance(own, level), roll = SnesBattle.Dice(0, 98);
                bool works = chance >= roll && !nothing.Contains(monster.Id);
                int slot = works ? Slot(hero) : 0, loss = 0;
                if (chance < roll && hurt > 0 && SnesBattle.Dice(0, 98) >= level + margin) loss = a.ConfirmedMaxHp() / hurt;
                result.SetStatus(loss, works ? HitType.Hit : HitType.Miss, 1, new Il2CppSystem.Collections.Generic.List<Condition>(), false);
                result.SetStealContentId(slot);
                SnesBattle.Tell(() => $"steal level {own} from {Harness.Who(SnesBattle.UnitOf(t))} level {level}: {roll} of {chance}: {(works ? "slot " + slot : loss > 0 ? $"caught, {loss} HP" : "nothing")}");
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 steal", e); }
        }

        // after a blow, from those it hit (SnesActs)
        internal static void Mug(OwnedCharacterData hero, int ability, IEnumerable<BattleUnitData> targets)
        {
            if (mugChance == 0 || !mugAfter.Contains(ability) || !mugGear.On(hero)) return;
            foreach (var u in targets)
            {
                var monster = u.GetMonster();
                if (monster == null || monster.Boss > 0) continue;
                int roll = SnesBattle.Dice(0, 255);
                bool works = roll < mugChance;
                int slot = works && !nothing.Contains(monster.Id) ? Slot(hero) : 0;
                int content = slot switch { 1 => monster.StealContentId1, 2 => monster.StealContentId2, 3 => monster.StealContentId3, _ => 0 };
                bool taken = content > 0 && Take(content);
                SnesBattle.Tell(() => $"mug {Harness.Who(u)}: {roll} under {mugChance}{(slot > 0 ? $": slot {slot}, content {content}{(taken ? "" : " (none taken)")}" : works ? ": it keeps its own" : "")}");
                if (slot > 0) Say(taken ? content : 0);
            }
        }

        static bool Take(int content)
        {
            var battle = BattlePlugManager.Instance();
            var stock = battle?.FixedStatusInfo;
            if (stock == null || stock.IsMaxHaveItem(content)) return false;
            battle.BattleStealItemPlug?.StealItem(content, 1);
            stock.AddItemData(content, 1);
            return true;
        }

        static void Say(int content)
        {
            var messages = MessageManager.Instance;
            string text = messages?.GetMessage(content > 0 ? UiMessageConstants.BATTLE_STEAL_SUCCESSFUL : UiMessageConstants.BATTLE_STEAL_FAILURE_1);
            if (string.IsNullOrEmpty(text)) return;
            if (content > 0) text = text.Replace("(ITEM_N)", PrKit.Master.Get<Content>(content)?.MesIdName is string key ? messages.GetMessage(key) : "");
            BattleUIManager.Instance?.SetCommadnMessage(text);
            BattleUIManager.Instance?.SetActiveCommadnMessage(true);
            hideAt = Time.time + MessageSeconds;
        }

        internal static void Update()
        {
            if (hideAt == 0 || Time.time < hideAt) return;
            hideAt = 0;
            BattleUIManager.Instance?.SetActiveCommadnMessage(false);
        }
    }
}
#endif
