using System;
using System.Collections.Generic;
using System.Linq;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Management;

namespace PrKit.Ff6
{
    // Battle probes over the harness for any FF6 mod (2026-11-25, first for a mod's unclear readme rows): a test sets a
    // battle up and has any fighter act, then reads the result, without menus. A plugin opts in with Register().
    //   (units, unithp, cond, act, equip, finishfight, stats, setstat, partyheal: PrKit.HarnessUnits and PrKit.BattleProbes, registered with these)
    //   skillhits <ability> [n]        how often the ability would hit each monster by the game's own hit check (n tries, 10;
    //                                  nothing applied, no animation): who a skill always misses, many monsters in seconds
    //   endfight                       every enemy dies the game's way (the kit's AI host: SnesAiHost.KillAllForTest)
    //   giveespers [all|<content id>..]   magicite into the inventory (memory only; content type 9), e.g. to see
    //                                  a mod's Magicite list in a test
    //   menucast <party 0-3|cN> <ability> <party 0-3|cN|all>   cast a spell they know as the field menu does (teach it with storyteach)
    // Units: p<n> = the n-th party member (GetPlayerUnits order, dead ones included), e<n> = the n-th monster.
    public static class HarnessBattle
    {
        internal static BattleUnitData Unit(string s) => HarnessUnits.Unit(s);
        public static string Name(BattleUnitData u) => HarnessUnits.Name(u);

        static double lastAiTimer = -1;   // aitimer's last reading
        static bool registered;

        public static void Register()
        {
            if (registered) return;
            registered = true;
            BattleProbes.Register();   // units, unithp, cond, act, equip, finishfight, stats, setstat, partyheal
            HarnessUnits.KillAll = () => SnesAiHost.KillAllForTest("finishfight");
            Harness.Register("battlefocus", _ => $"battle focus: {HarnessUnits.Name(Last.UI.BattleUIManager.Instance?.GetSelectedTarget())}",
                "battlefocus: the player currently choosing a command");
            Harness.Register("battleitem", BattleItem, "battleitem open [command]|pick <content>|target <unit>: drive the native Item menu callbacks (open 14: Tools)");
            // the AI host's test kill (a mod's own AI fight tests may have the same): every enemy dies the game's way, so a scripted story
            // fight the kit's enemyhp 1 can't finish (an invincible part, a flee script) still ends (story_bosses.py)
            Harness.Register("skillhits", SkillHits, "skillhits <ability> [n]: how often it would hit each monster here by the game's own hit check (nothing applied)");
            HarnessHits.Register();   // hits on: each hit's inputs in the log
            HarnessSwdTech.Register();   // swdtech <1-8>: a Bushido technique's charge against the mod's SNES
            HarnessStory.Register();   // (its `answer` in every mod: another plugin's older copy answered for one that had none)
            Harness.Register("endfight", _ => SnesAiHost.KillAllForTest("endfight"), "endfight: every enemy left dies the game's way");
            Harness.Register("bodies", _ => SnesAiHost.BodiesForTest(), "bodies: each monster's sprite as drawn: renderers, fade, material alpha/dissolve/tint, position");
            Harness.Register("aitimer", _ =>
                             {
                                 double s = SnesAiHost.BattleTimerSeconds;
                                 if (s < 0) return "no AI fight";
                                 string since = lastAiTimer < 0 ? "first reading" : $"{s - lastAiTimer:+0.00;-0.00} s since the last reading";
                                 lastAiTimer = s;
                                 return $"ai battle timer {s:0.00} s = {(int)(s * 60.0988 / 16)} ticks ({since})";
                             },
                             "aitimer: the AI scripts' battle timer (FC 16 reads ticks / 2), seconds of battle time, and its change since the last aitimer");
            Harness.Register("giveespers", GiveEspers, "giveespers [all|<content id>..]: magicite into the inventory (memory only)");
            Harness.Register("menucast", MenuCast, "menucast <party 0-3|cN> <ability> <party 0-3|cN|all>: cast a known spell the way the field menu does; HP, MP and conditions before and after");
            Harness.Register("ticks", Ticks, "ticks [clear]: the kit's SNES status clock this run: Regen/Sap/Poison ticks per fighter (count, gaps in s)");
        }

        // the battle goes on while skillhits asks: what the monsters did to the one who asks (Blind, a KO) goes first
        static void CleanCaster(BattlePlugManager battle, BattleUnitData caster)
        {
            var p = caster?.BattleUnitDataInfo?.Parameter;
            if (p?.CurrentConditionList == null) return;
            var has = new List<ConditionType>();
            foreach (var c in p.CurrentConditionList) if (c != null) has.Add((ConditionType)c.ConditionType);
            foreach (var t in has) battle.BattleConditionController?.InterruptRemoveCondition(caster, t);
            p.CurrentHP = p.ConfirmedMaxHp();
        }

        static string SkillHits(string[] a)
        {
            if (a.Length < 1 || !int.TryParse(a[0], out int id)) return "error: skillhits <ability> [n]";
            int n = a.Length > 1 && int.TryParse(a[1], out int k) && k > 0 ? Math.Min(k, 100) : 10;
            var battle = BattlePlugManager.Instance();
            if (battle == null || !battle.IsBattle()) return "error: not in battle";
            var ability = MasterManager.Instance?.GetData<Ability>(id);
            var command = MasterManager.Instance?.GetData<Command>(SnesSuplex.BlitzCommand);
            var players = battle.GetPlayerUnits();
            var enemies = battle.GetEnemyUnits();
            if (ability == null || command == null || players == null || players.Count == 0 || enemies == null) return $"error: no ability {id}, or nobody to use it";
            CleanCaster(battle, players[0]);
            var said = new List<string>();
            var seen = new HashSet<int>();
            for (int i = 0; i < enemies.Count; i++)
            {
                int monster = enemies[i]?.TryCast<BattleEnemyData>()?.GetMonster()?.Id ?? 0;
                if (monster <= 0 || !seen.Add(monster)) continue;
                var why = new SortedDictionary<string, int>();
                int hits;
                try { hits = SnesSuplex.Tries(players[0], enemies[i], command, ability, n, why); }
                catch (Exception e) { said.Add($"monster {monster} can't be asked twice ({e.Message.Split('\n')[0]})"); continue; }     // (a Throw: it notes who throws)
                why.Remove("Non", out int elsewhere);   // (an ability that picks its target at random aimed at another monster)
                said.Add($"monster {monster} {hits}/{n - elsewhere} ({string.Join(", ", why.Select(x => $"{x.Key} {x.Value}"))})");
            }
            string answer = $"skillhits {id}: {(said.Count > 0 ? string.Join(", ", said) : "no monster")}";
            Kit.Info("[hits] " + answer);
            return answer;
        }

        // the SNES status clock's record (SnesStatusTicks.Log, kept in test runs): per fighter and kind
        static string Ticks(string[] a)
        {
            if (a.Length > 0 && a[0] == "clear") { SnesStatusTicks.Log.Clear(); return "ticks cleared"; }
            if (!SnesStatusTicks.Active) return "error: the SNES status clock is off for this mod";
            var lines = new List<string>();
            foreach (var g in SnesStatusTicks.Log.Where(x => x.Kind == "Regen" || x.Kind == "Sap" || x.Kind == "Poison")
                                                 .GroupBy(x => (x.Slot, x.Kind)).OrderBy(g => g.Key.Slot))
            {
                var ts = g.Select(x => (double)x.Time).ToList();
                var gaps = ts.Zip(ts.Skip(1), (p, q) => q - p).ToList();
                string who = g.Key.Slot < SnesStatusClock.PartySlots ? "p" + g.Key.Slot : "e" + (g.Key.Slot - SnesStatusClock.PartySlots);
                lines.Add(gaps.Count == 0 ? $"{who} {g.Key.Kind} {ts.Count}"
                    : $"{who} {g.Key.Kind} {ts.Count}: mean {gaps.Average():0.000} s [{gaps.Min():0.000}-{gaps.Max():0.000}]");
            }
            // each fighter's clock (R/S/P = a Regen/Sap/Poison tick waiting for the game's update) and how many
            // updates of the game's Regen/Sap functions ran for it (none: the status has no running function)
            var clocks = new List<string>();
            for (int i = 0; i < SnesStatusClock.Fighters; i++)
            {
                var u = SnesStatusTicks.Slot(i);
                var c = SnesStatusTicks.Find(u);
                if (u == null || c == null) continue;
                string who = i < SnesStatusClock.PartySlots ? "p" + i : "e" + (i - SnesStatusClock.PartySlots);
                SnesStatusTicks.Updates.TryGetValue((u.Pointer, "Regen"), out int ru);
                SnesStatusTicks.Updates.TryGetValue((u.Pointer, "Sap"), out int su);
                clocks.Add($"{who} {SnesStatusTicks.Read(u)} due {(c.DueRegen ? "R" : "")}{(c.DueSap ? "S" : "")}{(c.DuePoison ? "P" : "")} updates R{ru} S{su}");
            }
            string clock = $"clock: battle time {SnesStatusTicks.BattleTime:0.0} s, steps {SnesStatusTicks.Steps}; " + string.Join("; ", clocks);
            return (lines.Count == 0 ? "no ticks yet" : string.Join(" | ", lines)) + " || " + clock;
        }

        // a long idle test fight (nobody acts, the monsters' turns are what's tested): the party kept standing
        static string PartyHeal()
        {
            var cc = BattlePlugManager.Instance()?.BattleConditionController;
            if (cc == null) return "error: no battle";
            int n = 0;
            foreach (var u in HarnessUnits.Players())
            {
                var p = u?.BattleUnitDataInfo?.Parameter;
                if (p == null) continue;
                bool fixedOne = false;
                var has = new HashSet<ConditionType>();
                if (p.CurrentConditionList != null) foreach (var c in p.CurrentConditionList) if (c != null) has.Add((ConditionType)c.ConditionType);
                foreach (var t in new[] { ConditionType.UnableFight, ConditionType.Mineralization })
                    if (has.Contains(t)) { cc.InterruptRemoveCondition(u, t); fixedOne = true; }
                if (p.CurrentHP < p.ConfirmedMaxHp()) { p.CurrentHP = p.ConfirmedMaxHp(); fixedOne = true; }
                if (fixedOne) n++;
            }
            return $"partyheal: {n} healed";
        }

        const int MagiciteType = 9;   // content.csv type_id of the 27 espers

        static string GiveEspers(string[] a)
        {
            var udm = UserDataManager.Instance();
            var mm = MasterManager.Instance;
            if (udm?.OwnedMagicStoneList == null || mm == null) return "error: load a save first";
            var want = new HashSet<int>();
            foreach (var s in a) if (int.TryParse(s, out int id)) want.Add(id);
            var items = new OwnedItemClient();
            int n = 0;
            foreach (var ct in mm.GetList<Content>().Values)
            {
                if (ct == null || ct.TypeId != MagiciteType || (want.Count > 0 && !want.Contains(ct.Id))) continue;
                if (udm.OwnedMagicStoneList.Contains(ct.Id)) continue;
                items.AddMagicStone(ct.Id);
                if (!udm.OwnedMagicStoneList.Contains(ct.Id)) udm.OwnedMagicStoneList.Add(ct.Id);
                n++;
            }
            return $"giveespers: {n} added, {udm.OwnedMagicStoneList.Count} owned";
        }

        static string MenuCast(string[] a)
        {
            if (a.Length < 3 || !int.TryParse(a[1], out int ability)) return "error: menucast <party 0-3|cN> <ability> <party 0-3|cN|all>";
            var by = HarnessUnits.Member(a[0]);
            var on = (a[2] == "all" ? new[] { "0", "1", "2", "3" } : new[] { a[2] }).Select(HarnessUnits.Member).Where(m => m != null).ToList();
            if (by == null || on.Count == 0) return $"error: no character {(by == null ? a[0] : a[2])}";
            var client = new OwnedCharacterClient();
            bool all = on.Count > 1;
            string before = State(by, on);
            bool can = on.Any(m => client.IsUseAbility(ability, by.Id, m.Id, all));
            bool cast = can && client.UseAbilityByValue(by.Id, ability, new Il2CppStructArray<int>(on.Select(m => m.Id).ToArray()), all);
            return $"menucast: {by.Name} casts ability {ability} on {string.Join(", ", on.Select(m => m.Name))}: usable {can}, cast {cast}; " +
                   $"before {before}; after {State(by, on)}";

            static string State(OwnedCharacterData by, IEnumerable<OwnedCharacterData> on)
            {
                var text = new List<string> { $"MP {by.Parameter?.CurrentMP}" };
                foreach (var m in on)
                {
                    var names = new List<string>();
                    var list = m.Parameter?.CurrentConditionList;
                    if (list != null) foreach (var c in list) if (c != null) names.Add(((ConditionType)c.ConditionType).ToString());
                    text.Add($"{m.Name} HP {m.Parameter?.CurrentHP} [{string.Join(" ", names)}]");
                }
                return string.Join(", ", text);
            }
        }

        static string BattleItem(string[] args)
        {
            var menu = Last.UI.BattleUIManager.Instance;
            var controller = menu?.controller?.TryCast<Last.UI.KeyInput.BattleMenuController>()?.infomationController;
            if (controller == null || menu.GetSelectedTarget() == null)
                return "error: the keyboard battle command menu has no actor";
            if (args.Length >= 1 && args.Length <= 2 && args[0] == "open")
            {
                // Item (3) by default; another item-list command by id (Tools 14, Throw)
                int id = 3;
                if (args.Length == 2 && !int.TryParse(args[1], out id)) return "error: battleitem open [command id]";
                var command = MasterManager.Instance.GetData<Command>(id);
                if (command == null) return $"error: no command {id}";
                // the list reads the command picked in the command menu (Tools' list needs it)
                var picked = controller.commandSelectController;
                if (picked != null) picked.SelectedCommand = command;
                controller.OnCommandSelect(command);
                return $"battleitem: opened command {id}";
            }
            if (args.Length == 2 && args[0] == "pick" && int.TryParse(args[1], out int content))
            {
                var items = controller.itemSelectController;
                var item = items?.dataList?.ToArray().FirstOrDefault(row => row?.ContentId == content);
                if (items?.OnSelected == null || item == null || items.selectedBattlePlayerData == null ||
                    !items.IsSelectableItem(items.selectedBattlePlayerData.BattleUnitDataInfo.Parameter, item))
                    return $"error: item {content} cannot be selected";
                // as the menu's own confirm: the target selection takes its item from this list
                var chosen = new Il2CppSystem.Collections.Generic.List<Last.Data.User.OwnedItemData>();
                chosen.Add(item);
                items.SelectedItemDataList = chosen;
                items.OnSelected.Invoke(item);
                return $"battleitem: selected content {content}";
            }
            if (args.Length == 2 && args[0] == "target")
            {
                var actor = HarnessUnits.Unit(args[1]);
                var target = controller.targetSelectController;
                // a consumable aims as the item it is; a piece of equipment that casts aims as its spell
                if (actor == null || target?.OnTargetSelect == null || (target.TargetItem == null && target.TargetAbility == null))
                    return $"error: no active item target selection (item {target?.TargetItem?.ContentId ?? 0}, spell {target?.TargetAbility?.Id ?? 0}, " +
                           $"{(target?.OnTargetSelect == null ? "nothing" : "an act")} waiting for a target)";
                var list = new Il2CppSystem.Collections.Generic.List<BattleUnitData>();
                list.Add(actor);
                var type = actor.TryCast<BattlePlayerData>() != null
                    ? BattleActData.TargetType.SingleMember : BattleActData.TargetType.SingleEnemy;
                target.OnTargetSelect.Invoke(list.Cast<Il2CppSystem.Collections.Generic.IEnumerable<BattleUnitData>>(), type);
                return $"battleitem: item target {HarnessUnits.Name(actor)}";
            }
            return "error: battleitem open|pick <content>|target <unit>";
        }

    }
}
