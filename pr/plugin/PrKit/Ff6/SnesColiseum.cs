using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using Last.Data.Master;
using Last.Management;
using Last.UI;

namespace PrKit.Ff6
{
    // A mod's Coliseum (the SNES's 256 matches at DF/B600, 4 bytes per wagered item: opponent, ?,
    // reward, reward hidden) for any FF6 mod. The PR builds its table in code
    // (Serial.FF6.Management.ColosseumInfomationData, by wager content id); its GetMonsterId /
    // GetRewardItemId / IsRewardNameUnknown answer from the mod's rows instead. The rows come from
    // the kit's tools/seed_info.coliseum: [wager content, vanilla party, vanilla reward, party (0:
    // none), reward, hidden, monster] (PR monster = SNES enemy + 1), keyed here by wager content.
    // A match whose monster has no Coliseum party (party 0) fights the game's own party for that
    // wager with its monster swapped for the mod's (restored on the next lookup).
    // The recruitment match (SNES C3/AEA3: wagering item $29 while event bit $1EF is set fights an
    // opponent who joins the party afterwards) stays the game's: the PR's GetMonsterId answers a
    // fixed party instead of its table for BlowBladeContentId while scenario flag beforScenarioId
    // is set and afterScenarioId clear. While the game gives that answer, the mod's row keeps
    // only its prize and hidden flag (KeepRecruitmentMatch).
    // Off unless a mod supplies its wager table and applies it.
    public sealed class SnesColiseumMod
    {
        public string Name = "kit";
        public Func<bool> On = () => true;
        // wager content id -> [vanilla party, vanilla reward, party, reward, hidden, monster]
        public Func<int, int[]> Match = _ => null;
        // The PR pays a monster's drop instead of consulting the displayed reward table.
        public bool OverridePrizeDrop;
        public bool KeepWagerOnLoss;
        // When supplied, show the native reward name as the wager cursor moves.
        public Func<int, string, string> FormatPreview;
        // The game's recruitment match wins over the mod's row for its wager while it is open.
        public bool KeepRecruitmentMatch = true;
        // Wagering the recruitment row's prize also opens the recruitment match while no
        // recruitment wager is owned, and pays that prize back (for saves that won the prize from
        // an ordinary match on the recruitment wager before KeepRecruitmentMatch).
        public bool RecruitWithPrize;
        // When supplied, the wager list (ColosseumControllerBase.CreateSelectItemList) shows only the
        // items this accepts (by content id): a mod whose menu leaves some items out (BNW's C3/FF44
        // skips the wagers whose prize is its blank item) keeps them out of the PR's list too.
        public Func<int, bool> Wagerable;
        // When supplied, whether the party may run from a match (call SnesColiseum.Update each battle frame). The
        // remaster always lets it, and keeps the wager; the SNES game never does (C2/5BEF).
        public Func<bool> CanRun;
    }

    public static class SnesColiseum
    {
        static SnesColiseumMod mod;
        [ThreadStatic] static int retainedWager;
        static Func<bool> manualControl;
        static Func<int, int?> prizeForWager;
        static readonly System.Reflection.MethodInfo RewardName = AccessTools.Method(
            typeof(ColosseumControllerBase), "GetRewardItemName");
        public static int MatchParty;          // the last match's party ("Win A Coliseum Match")
        public static string Last = "";        // tests: the game's own answer and the mod's
        public static string LastDrop = "";
        public static int GameMonster, GameReward;
        public static int Hooked;

        // rows as seed_info.coliseum writes them -> wager content id -> the rest
        public static Dictionary<int, int[]> Table(IEnumerable<int[]> rows)
        {
            var d = new Dictionary<int, int[]>();
            foreach (var r in rows ?? Enumerable.Empty<int[]>())
                if (r != null && r.Length >= 7) d[r[0]] = r.Skip(1).ToArray();
            return d;
        }

        public static void Apply(Harmony h, SnesColiseumMod m)
        {
            mod = m;
            if (m == null) return;
            var t = typeof(Serial.FF6.Management.ColosseumInfomationData);
            var hooks = new HookGroup(h, typeof(SnesColiseum), "coliseum");
            foreach (var (name, post) in new[] { ("GetMonsterId", nameof(Monster_Postfix)), ("GetRewardItemId", nameof(Reward_Postfix)),
                                                 ("IsRewardNameUnknown", nameof(Hidden_Postfix)) })
                hooks.Add(t, name, postfix: post);
            if (m.OverridePrizeDrop)
                hooks.Add(typeof(BattleItemDropPlug), "LotGilIndividualDropItem", postfix: nameof(Drop_Postfix));
            if (m.KeepWagerOnLoss)
            {
                hooks.Add(typeof(BattleController), "ResultStateMove", prefix: nameof(BeginResult), finalizer: nameof(EndResult));
                hooks.Add(typeof(OwnedItemClient), "RemoveOwnedItem", prefix: nameof(RemoveWager), args: new[] { typeof(int), typeof(int) });
            }
            if (m.FormatPreview != null)
                hooks.Add(typeof(ColosseumControllerBase), "SetDescriptionText", postfix: nameof(Preview_Postfix));
            if (m.Wagerable != null)
                hooks.Add(typeof(ColosseumControllerBase), "CreateSelectItemList", postfix: nameof(WagerList_Postfix));
            var report = hooks.Apply();
            Hooked = report.Installed;
            Kit.Info($"[{m.Name}] coliseum: {report.Installed} of {(3 + (m.OverridePrizeDrop ? 1 : 0) + (m.KeepWagerOnLoss ? 2 : 0) + (m.FormatPreview != null ? 1 : 0) + (m.Wagerable != null ? 1 : 0))} hooks installed");
        }

        // CanRun's answer, for the match being fought. A match the game itself won't let you run from stays so.
        public static void Update()
        {
            if (mod?.CanRun == null) return;
            try
            {
                var battle = BattlePlugManager.Instance();
                if (battle == null || !battle.IsBattleEscapable || !battle.IsBattle() || !battle.IsColosseumBattle()
                    || mod.On() != true || mod.CanRun()) return;
                battle.IsBattleEscapable = false;
                Kit.Info($"[{mod.Name}] coliseum: no running from this match");
            }
            catch (Exception e) { Hooks.WarnOnce("coliseum-run", e); }
        }

        public static string LastWagerList = "";   // tests: what the last wager list left out

        // The mod's menu leaves these items out: drop them from the game's list before it is shown.
        public static void WagerList_Postfix(Il2CppSystem.Collections.Generic.List<ItemListContentData> __result)
        {
            try
            {
                if (mod?.On() != true || mod.Wagerable == null || __result == null) return;
                var dropped = new List<int>();
                for (int i = __result.Count - 1; i >= 0; i--)
                {
                    var item = __result[i];
                    if (item == null || mod.Wagerable(item.contentId)) continue;
                    dropped.Add(item.contentId);
                    __result.RemoveAt(i);
                }
                LastWagerList = $"kept {__result.Count}, left out {dropped.Count}" +
                                (dropped.Count > 0 ? $" [{string.Join(",", dropped.Take(12))}]" : "");
            }
            catch (Exception e) { Hooks.WarnOnce("coliseum-wager-list", e); }
        }

        public static void Preview_Postfix(ColosseumControllerBase __instance, int index,
            Il2CppSystem.Collections.Generic.List<ItemListContentData> list, UnityEngine.UI.Text text, bool isParameter)
        {
            try
            {
                if (mod?.On() != true || isParameter || text == null || list == null || index < 0 || index >= list.Count)
                    return;
                var wager = list[index];
                if (wager == null || Match(wager.contentId) == null) return;
                var reward = RewardName?.Invoke(__instance, new object[] { wager }) as string ?? "";
                var icon = IconTextUtility.Parse(reward);
                if (!string.IsNullOrEmpty(icon)) reward = reward.Replace(icon, "");
                var preview = mod.FormatPreview?.Invoke(wager.contentId, reward.Trim());
                if (!string.IsNullOrEmpty(preview)) text.text = $"{preview}\n{text.text}";
            }
            catch (Exception e) { Hooks.WarnOnce("coliseum-reward-preview", e); }
        }

        // A changed wager pays the mod's listed reward, rather than the monster's ordinary drop.
        public static void Drop_Postfix(BattleItemDropPlug __instance)
        {
            if (!Hooks.IsA<BattleItemDropPlug>(__instance)) return;
            try
            {
                var battle = BattlePlugManager.Instance();
                if (battle == null || !battle.IsColosseumBattle()) return;
                int wager = battle.ColosseumBetItemId;
                var match = Match(wager);
                if (match == null) return;
                var list = __instance.dropItemList;
                if (list == null)
                {
                    list = new Il2CppSystem.Collections.Generic.List<DropItemData>();
                    __instance.dropItemList = list;
                }
                var game = string.Join(",", Enumerable.Range(0, list.Count)
                    .Select(i => list[i] == null ? "-" : $"{list[i].ContentId}x{list[i].DropValue}"));
                list.Clear();
                if (match[3] > 0) list.Add(new DropItemData(match[3], 1));
                LastDrop = $"wager {wager}: drop game [{game}] -> {match[3]}";
                Kit.Info($"[{mod.Name}] coliseum {LastDrop}");
            }
            catch (Exception e) { Hooks.WarnOnce("coliseum-drop", e); }
        }

        // ResultStateMove bills the wager on both outcomes. Preserve the wager ID for other
        // Coliseum result behavior, and skip only the inventory debit in the loss transition.
        static void BeginResult(out int __state)
        {
            __state = retainedWager;
            var battle = BattlePlugManager.Instance();
            retainedWager = mod?.On() == true && battle?.BattleEndJugment?.GetEndJugment() == BattleEndJugment.ResultType.Lose && battle.IsColosseumBattle()
                ? battle.ColosseumBetItemId : 0;
        }

        static void EndResult(int __state) => retainedWager = __state;

        static bool RemoveWager(int contentId, int count)
        {
            if (retainedWager <= 0 || retainedWager != contentId || count != 1) return true;
            retainedWager = 0;
            Kit.Info($"[coliseum] kept wager {contentId} on a loss");
            return false;
        }

        // The FF6 player controller asks the passive provider for its default selector after
        // checking forced conditions and the Auto setting. Use the normal player selector for
        // a Coliseum fighter while keeping the arena state available to the native result code.
        public static void ApplyManualControl(Harmony h, Func<bool> enabled)
        {
            manualControl = enabled;
            Hooks.Patch(h, typeof(Serial.FF6.Management.PassiveContentProvider), "GetActSelectByPassive",
                typeof(SnesColiseum), postfix: nameof(SelectPlayerCommands));
            RegisterHarness();
        }

        public static void RegisterHarness()
        {
            Harness.Register("coliseumstate", HarnessState,
                "coliseumstate [content ids]: native wager screen, battle flag and inventory counts");
            Harness.Register("coliseumfocus", FocusWager, "coliseumfocus <content id>: put an owned wager first in the test menu");
        }

        static string FocusWager(string[] args)
        {
            var window = ColosseumWindowManager.Instance;
            var controller = window?.controller?.TryCast<Last.UI.KeyInput.ColosseumController>();
            var contents = controller?.contentDataList;
            if (args.Length != 1 || !int.TryParse(args[0], out int wager) || window?.IsOpen != true ||
                controller?.colosseumState != ColosseumControllerBase.ColosseumState.ItemSelect || contents == null)
                return "error: coliseumfocus needs the keyboard wager screen and an item content id";

            for (int i = 0; i < contents.Count; i++)
            {
                var item = contents[i];
                if (item?.contentId != wager) continue;
                // The scroll view only creates the visible objects. Keep the test on the first
                // row so the real cursor and confirm handler use the same list entry.
                contents.RemoveAt(i);
                contents.Insert(0, item);
                var select = AccessTools.Method(typeof(Last.UI.KeyInput.ColosseumController), "SelectContent");
                select.Invoke(controller, new object[] { 0, (CustomScrollView.WithinRangeType)0 });
                return $"coliseumfocus: {wager} placed first";
            }
            return $"error: no wager {wager} in the arena's item list";
        }

        public static void SelectPlayerCommands(ref ActSelect __result)
        {
            if (manualControl?.Invoke() != true || __result?.TryCast<ActSelectColosseum>() == null) return;
            __result = new ActSelectPlayer();
            Hooks.NoteOnce("manual-coliseum", () => "Coliseum control: native command selection enabled");
        }

        // The menu previews the table's reward. The win uses the opponent's drop list, which
        // has to carry the wager's prize when a mod changes the match.
        public static void ApplyPrize(Harmony h, Func<int, int?> prize)
        {
            prizeForWager = prize;
            Hooks.Patch(h, typeof(BattleItemDropPlug), "LotGilIndividualDropItem", typeof(SnesColiseum),
                postfix: nameof(SetPrizeDrop));
        }

        public static void SetPrizeDrop(BattleItemDropPlug __instance)
        {
            try
            {
                var battle = BattlePlugManager.Instance();
                if (battle == null || !battle.IsColosseumBattle()) return;
                int? content = prizeForWager?.Invoke(battle.ColosseumBetItemId);
                if (!content.HasValue) return;

                var prize = content.Value > 0 ? new DropItemData(content.Value, 1) : null;
                var drops = __instance.dropItemList ??= new Il2CppSystem.Collections.Generic.List<DropItemData>();
                drops.Clear();
                if (prize != null) drops.Add(prize);
            }
            catch (Exception e) { Hooks.WarnOnce("coliseum-prize-drop", e); }
        }

        static string HarnessState(string[] args)
        {
            var window = ColosseumWindowManager.Instance;
            var controller = window?.controller;
            var battle = BattlePlugManager.Instance();
            var state = new List<string> {
                $"coliseum: window {(window?.IsOpen == true ? "open" : "closed")}",
                $"arena {battle?.IsBattle() == true && battle.IsColosseumBattle()}",
            };
            if (controller != null && window.IsOpen)
            {
                var wares = new List<int>();
                if (controller.contentDataList != null)
                    foreach (var item in controller.contentDataList)
                        if (item != null && wares.Count < 12) wares.Add(item.contentId);
                int selected = controller.GetSelectItemId();
                state.Add($"{controller.colosseumState}, wager {selected}, items [{string.Join(",", wares)}]" +
                          $" of {controller.contentDataList?.Count ?? 0}");
                if (!string.IsNullOrEmpty(LastWagerList)) state.Add($"wager list {LastWagerList}");
                // what the game will fight for the selected wager (its own lookup, through the mod's table)
                if (selected > 0 && GameData() is { } data)
                    state.Add($"fights party {data.GetMonsterId(selected)}");
            }
            int recruit = RecruitmentParty(out int recruitWager);
            state.Add($"recruitment wager {recruitWager} party {recruit}");
            var inventory = UserDataManager.Instance();
            var listed = new HashSet<int>();
            if (controller?.contentDataList != null && window.IsOpen)
                foreach (var item in controller.contentDataList)
                    if (item != null) listed.Add(item.contentId);
            var asked = new List<int>();
            foreach (var arg in args)
                if (int.TryParse(arg, out int content))
                {
                    asked.Add(content);
                    state.Add($"content {content} count {inventory?.SearchOwnedItem(content)?.Count ?? 0}");
                }
            // which of those the open wager list shows (a mod's Wagerable leaves some out)
            if (window?.IsOpen == true && asked.Count > 0)
                state.Add($"listed [{string.Join(",", asked.Where(listed.Contains))}] unlisted [{string.Join(",", asked.Where(c => !listed.Contains(c)))}]");
            return string.Join("; ", state);
        }

        // The mod's row for a wager, with the game's recruitment match in it while that is open.
        static int[] Match(int wager)
        {
            if (mod == null || !mod.On()) return null;
            var m = mod.Match(wager);
            if (m == null || !mod.KeepRecruitmentMatch) return m;
            int party = RecruitmentParty(out int recruitWager);
            if (party <= 0) return m;
            if (wager == recruitWager) return new[] { m[0], m[1], party, m[3], m[4], m[5] };
            if (mod.RecruitWithPrize && mod.Match(recruitWager) is int[] r && r[3] == wager &&
                (UserDataManager.Instance()?.SearchOwnedItem(recruitWager)?.Count ?? 0) == 0)
                return new[] { m[0], m[1], party, wager, m[4], m[5] };
            return m;
        }

        [ThreadStatic] static bool askingGame;

        static Serial.FF6.Management.ColosseumInfomationData GameData() =>
            Serial.ProviderManager.Instance?.ColosseumInfomationProvider?.serialData?
                .TryCast<Serial.FF6.Management.ColosseumInfomationData>();

        // The party the game fights for its recruitment wager right now, or 0 while it fights its
        // table's (the recruitment closed, or not yet open).
        public static int RecruitmentParty(out int wager)
        {
            wager = 0;
            var data = GameData();
            if (data == null) return 0;
            wager = data.BlowBladeContentId;
            int game;
            askingGame = true;
            try { game = data.GetMonsterId(wager); }
            finally { askingGame = false; }
            var table = data.monsterList;
            int plain = table != null && table.ContainsKey(wager) ? table[wager] : 0;
            return game > 0 && game != plain ? game : 0;
        }

        // Whether this wager fights the game's recruitment match now.
        public static bool Recruiting(int wager)
        {
            var m = Match(wager);
            return m != null && m[2] > 0 && m[2] == RecruitmentParty(out _);
        }

        static int Get(MonsterParty p, int slot) => slot switch
        {
            1 => p.Monster1, 2 => p.Monster2, 3 => p.Monster3, 4 => p.Monster4, 5 => p.Monster5, 6 => p.Monster6, _ => 0,
        };

        static void Set(MonsterParty p, int slot, int monster)
        {
            switch (slot)
            {
                case 1: p.Monster1 = monster; break;
                case 2: p.Monster2 = monster; break;
                case 3: p.Monster3 = monster; break;
                case 4: p.Monster4 = monster; break;
                case 5: p.Monster5 = monster; break;
                case 6: p.Monster6 = monster; break;
            }
        }

        // Coliseum parties retargeted to another monster: party -> (slot, original monster)
        static readonly Dictionary<int, (int Slot, int Monster)> retargeted = new Dictionary<int, (int, int)>();

        static void Retarget(int partyId, int monster)
        {
            var p = MasterManager.Instance.GetData<MonsterParty>(partyId);
            if (p == null) return;
            if (!retargeted.TryGetValue(partyId, out var orig))
            {
                int slot = Enumerable.Range(1, 6).FirstOrDefault(i => Get(p, i) > 0);
                if (slot == 0) return;
                orig = (slot, Get(p, slot));
                retargeted[partyId] = orig;
            }
            Set(p, orig.Slot, monster);
        }

        static void Restore(int partyId)
        {
            if (!retargeted.TryGetValue(partyId, out var orig)) return;
            var p = MasterManager.Instance.GetData<MonsterParty>(partyId);
            if (p != null) Set(p, orig.Slot, orig.Monster);
            retargeted.Remove(partyId);
        }

        public static void Monster_Postfix(int selectItemContentId, ref int __result)
        {
            if (askingGame) return;   // RecruitmentParty: the game's own answer
            try
            {
                var m = Match(selectItemContentId);
                if (m == null) return;
                GameMonster = __result;
                if (m[2] > 0)
                {
                    Restore(m[2]);
                    Last = $"wager {selectItemContentId}: party game {__result} (vanilla table {m[0]}) -> {m[2]}";
                    __result = m[2];
                }
                else if (m[5] > 0)
                {
                    // no Coliseum copy of the mod's opponent: the game's party for this wager fights it
                    Retarget(__result, m[5]);
                    Last = $"wager {selectItemContentId}: party game {__result} (vanilla table {m[0]}) keeps, monster -> {m[5]}";
                }
            }
            catch (Exception e) { Hooks.WarnOnce("coliseum-monster", e); }
            finally { MatchParty = __result; }
        }

        public static void Reward_Postfix(int selectItemContentId, ref int __result)
        {
            try
            {
                var m = Match(selectItemContentId);
                if (m == null) return;
                GameReward = __result;
                Last += $"; reward game {__result} (vanilla table {m[1]}) -> {m[3]}";
                __result = m[3];
            }
            catch (Exception e) { Hooks.WarnOnce("coliseum-reward", e); }
        }

        public static void Hidden_Postfix(int selectItemContentId, ref bool __result)
        {
            try
            {
                var m = Match(selectItemContentId);
                if (m != null) __result = m[4] != 0;
            }
            catch (Exception e) { Hooks.WarnOnce("coliseum-hidden", e); }
        }

        // Self-test (a harness or probe run): the game's own lookups for up to n wagers against the
        // mod's rows. Returns null when all agree, else what differs.
        public static string Check(IEnumerable<int> wagers, int n = 30)
        {
            if (mod == null) return "not applied";
            var data = new Serial.FF6.Management.ColosseumInfomationData();
            int ours = 0, seen = 0, same = 0;
            var bad = new List<string>();
            foreach (var w in wagers.Take(n))
            {
                var m = Match(w);
                if (m == null) continue;
                seen++;
                int mon = data.GetMonsterId(w), rew = data.GetRewardItemId(w);
                bool hid = data.IsRewardNameUnknown(w);
                bool fights = true;
                if (m[2] == 0 && m[5] > 0)
                {
                    var p = MasterManager.Instance.GetData<MonsterParty>(mon);
                    fights = p != null && Enumerable.Range(1, 6).Any(i => Get(p, i) == m[5]);
                }
                if ((m[2] > 0 ? mon == m[2] : fights) && rew == m[3] && hid == (m[4] != 0)) ours++;
                else bad.Add($"{w}: party {mon} reward {rew} hidden {hid} (want {m[2]}/{m[5]}, {m[3]}, {m[4]})");
                if (GameMonster == m[0] && GameReward == m[1]) same++;
            }
            Kit.Info($"[{mod.Name}] coliseum self-test: {ours} of {seen} wagers answered from the mod's table; the game's own matched the vanilla table {same} of {seen}");
            return seen > 0 && ours == seen ? null : string.Join("; ", bad.Take(5));
        }
    }
}
