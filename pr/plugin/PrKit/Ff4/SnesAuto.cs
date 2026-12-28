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
using Last.Management;
using Last.UI;
using Last.UI.KeyInput;
using UnityEngine;

namespace PrKit.Ff4
{
    // Battles that play themselves: a story fight's fighters act by a list the ROM holds, not by the player's choice
    // (03/A439, 03/A4D9). "auto" of the port's "ff4_battle":
    //   {"<monster party>": {"acts": [{"command", "ability" or "item", "all"}..], "who": <character status>, "own": [..],
    //    "agility": <n>}}
    // Everyone goes through "acts" together, from the start again at its end; "who" has a list of their own. An act is for every
    // monster, or for any one of them. "agility": what everyone's own is in that battle (03/89A7), with what they wear on top.
    // Nothing is paid: no MP, no item. The monsters' turns come sixteen times as fast (03/907A), a tick apart at least.
    public static class SnesAuto
    {
        sealed class Script { public List<JsonElement> Acts, Own; public int Who, Agility, Next, OwnNext; }

        const float MonsterPace = 16f;
        const int Gap = 5;                      // frames without the window: the next one that opens is another turn's

        static readonly Dictionary<int, Script> scripts = new Dictionary<int, Script>();
        static readonly Dictionary<int, int> had = new Dictionary<int, int>();         // what the inventory held of a used item
        static readonly Dictionary<int, int> power = new Dictionary<int, int>();       // the fighters' MP
        static Script playing;
        internal static bool Playing => playing != null;
        static int seen = -100;
        static bool done;

        public static string Apply(Harmony h)
        {
            foreach (var p in SnesBattle.Rows("auto"))
                scripts[p.Key] = new Script { Acts = SnesBattle.List(p.Value, "acts").ToList(), Own = SnesBattle.List(p.Value, "own").ToList(), Who = SnesBattle.Number(p.Value, "who", -1), Agility = SnesBattle.Number(p.Value, "agility") };
            if (scripts.Count == 0) return "none";
            BattleLifecycle.Entered += Begin;
            BattleLifecycle.FormationReady += _ => Hasten();
            BattleLifecycle.Exited += _ => End();
            return $"{scripts.Count} battles: " + new HookGroup(h, typeof(SnesAuto), "FF IV battles that play themselves")
                .Add(typeof(BattleCommandSelectController), "NormalUpdate", postfix: nameof(Update_Postfix))
                .Add(typeof(BattleProgressATBFF0), "ATBCalc", postfix: nameof(Speed_Postfix))
                .Add(typeof(BattleProgressATBFF6), "ATBCalc", postfix: nameof(Speed_Postfix)).Apply();
        }

        static void Begin(BattlePlugManager battle)
        {
            had.Clear(); power.Clear();
            int party = BattleLedger.PartyId(battle) ?? 0;
            if (!scripts.TryGetValue(party, out playing)) return;
            (playing.Next, playing.OwnNext) = (0, 0);
            Kit.Info($"[ff4battle] battle {party} plays itself: {playing.Acts.Count} acts, {playing.Own.Count} of character {playing.Who}");
        }

        static void Hasten()
        {
            if (playing is not { Agility: > 0 }) return;
            foreach (var u in BattleProbes.Players())
                if (SnesActs.Hero(u)?.Parameter is PlayerCharacterParameter p)
                {
                    int now = FighterStats.Set(u, "Agility", FighterStats.Get(u, "Agility") + playing.Agility - p.NaturalAgility());
                    SnesBattle.Tell(() => $"{Harness.Who(u)} has agility {now} in this battle");
                }
        }

        static void End()
        {
            if (playing == null) return;
            playing = null;
            try
            {
                foreach (var (content, count) in had) Settle(content, count);
                foreach (var m in UserDataManager.Instance().OwnedCharacterList)
                    if (m?.Parameter != null && power.TryGetValue(m.Id, out int mp)) m.Parameter.CurrentMP = Math.Min(mp, m.Parameter.ConfirmedMaxMp());
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 self-playing battle's end", e); }
        }

        static int Count(int content) => UserDataManager.Instance().SearchOwnedItem(content)?.Count ?? 0;

        // as many of the item as before the battle
        static void Settle(int content, int count)
        {
            int now = Count(content);
            if (now > count) new OwnedItemClient().RemoveOwnedItem(content, now - count);
            else if (now < count) new OwnedItemClient().AddOwnedItem(content, count - now);
        }

        public static void Speed_Postfix(BattleUnitData battleUnitData, ref float __result)
        {
            try
            {
                if (playing == null || battleUnitData?.TryCast<BattlePlayerData>() != null) return;
                float turn = SnesTimers.Turn(battleUnitData, BattleProbes.Players().ToList());
                __result *= turn / Math.Max(1f, turn / MonsterPace);
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 self-playing battle's pace", e); }
        }

        public static void Update_Postfix()
        {
            if (playing == null) return;
            try
            {
                if (Time.frameCount - seen > Gap) done = false;
                seen = Time.frameCount;
                if (done) return;
                var who = BattleUIManager.Instance?.GetSelectedTarget();
                var menu = UnityEngine.Object.FindObjectOfType<BattleMenuController>();
                if (who == null || menu == null || menu.IsPause) return;
                done = true;                                      // one act a window, whatever comes of it
                if (Next(who) is not BattleActData act) return;
                var acts = new Il2CppSystem.Collections.Generic.List<BattleActData>();
                acts.Add(act);
                menu._CommandSelectingInit_b__73_0(acts);          // what the window does once an act is chosen
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 self-playing battle", e); }
        }

        static BattleActData Next(BattleUnitData who)
        {
            var hero = SnesActs.Hero(who);
            bool own = playing.Own.Count > 0 && hero?.characterStatusId == playing.Who;
            var list = own ? playing.Own : playing.Acts;
            if (list.Count == 0) return null;
            var step = list[(own ? playing.OwnNext++ : playing.Next++) % list.Count];
            var foes = BattleProbes.Enemies().Where(SnesActs.Stands).ToList();
            if (foes.Count == 0) return null;
            if (!SnesBattle.Flag(step, "all")) foes = new List<BattleUnitData> { foes[SnesBattle.Dice(0, foes.Count - 1)] };
            var at = new Il2CppReferenceArray<BattleUnitData>(foes.Count);
            for (int i = 0; i < foes.Count; i++) at[i] = foes[i];
            var to = foes.Count > 1 ? BattleActData.TargetType.AllEnemy : BattleActData.TargetType.SingleEnemy;
            if (PrKit.Master.Get<Command>(SnesBattle.Number(step, "command")) is not Command command) return null;
            int content = SnesBattle.Number(step, "item");
            var ability = PrKit.Master.Get<Ability>(content > 0 ? command.AbilityId : SnesBattle.Number(step, "ability", command.AbilityId));
            Il2CppSystem.Collections.Generic.List<Ability> abilities = null;
            if (ability != null) { abilities = new Il2CppSystem.Collections.Generic.List<Ability>(); abilities.Add(ability); }
            SnesBattle.Tell(() => $"{Harness.Who(who)} acts by the battle's list: command {command.Id} {(content > 0 ? $"item {content}" : $"ability {ability?.Id}")} on {foes.Count}");
            if (content <= 0)
            {
                if (ability == null) return null;
                Pay(hero, ability);
                return new BattleActData(who, at, command, abilities, BattleActData.ActType.Normal, to, BattleActData.ArmType.Right);
            }
            had.TryAdd(content, Count(content));
            new OwnedItemClient().AddOwnedItem(content, 1);
            var items = new Il2CppSystem.Collections.Generic.List<OwnedItemData>();
            items.Add(UserDataManager.Instance().SearchOwnedItem(content));
            return new BattleActData(who, at, command, abilities, items, BattleActData.ActType.Normal, to, BattleActData.UseType.Item);
        }

        // the MP the game will take for it, given beforehand
        static void Pay(OwnedCharacterData hero, Ability ability)
        {
            if (hero?.Parameter == null) return;
            power.TryAdd(hero.Id, hero.Parameter.CurrentMP);
            hero.Parameter.CurrentMP += ability.UseValue;
        }
    }
}
#endif
