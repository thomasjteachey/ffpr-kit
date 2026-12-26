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
    //   units                          every fighter: p0-p3 / e0-eN, name, HP/MaxHP, MP, conditions
    //   unithp <unit> <hp> [mp]         set HP (and MP); 0 HP alone doesn't KO (use cond <unit> +UnableFight)
    //   cond <unit> +<type>|-<type>    add or remove a condition (ConditionType name or number) through the
    //                                  battle's own BattleConditionController (InterruptAdd/RemoveCondition)
    //   act <unit> <command> <ability> <target>   queue an act: a PR command id, a PR ability id (0: the command's
    //                                  own AbilityId, or item:CONTENT), a target unit or allp / alle. A party member's act goes as an
    //                                  interrupting counter, a monster's as a Normal act: a randomizer mod's finding (its junction acts,
    //                                  a self-test: a party member's Normal or plain interrupt acts never landed).
    //   finishfight [hp]               enemies at <hp> (1), the party revived, cured of what stops acting, HP full; enemy evasion 0
    //   endfight                       every enemy dies the game's way (the kit's AI host: SnesAiHost.KillAllForTest)
    //   giveespers [all|<content id>..]   magicite into the inventory (memory only; content type 9), e.g. to see
    //                                  a mod's Magicite list in a test
    //   equip <party 0-3|cN> <content id> [equip slot 1-6]   wear an item (given first if needed; memory only)
    //   menucast <party 0-3|cN> <ability> <party 0-3|cN|all>   cast a spell they know as the field menu does (teach it with storyteach)
    // Units: p<n> = the n-th party member (GetPlayerUnits order, dead ones included), e<n> = the n-th monster.
    public static class HarnessBattle
    {
        static double lastAiTimer = -1;   // aitimer's last reading
        static bool registered;

        public static void Register()
        {
            if (registered) return;
            registered = true;
            Harness.Register("units", _ => Units(), "units: every fighter in the battle (p0.. party, e0.. monsters): HP, MP, conditions");
            Harness.Register("unithp", UnitHp, "unithp <unit> <hp> [mp]: set a fighter's HP (and MP); units p0.. / e0..");
            Harness.Register("cond", Cond, "cond <unit> +<ConditionType>|-<ConditionType>: add or remove a condition (name or number)");
            Harness.Register("finishfight", FinishFight, "finishfight [hp]: a battle test's end: every enemy left at <hp> (1) and the party fit to finish them (KO and the statuses that stop a member acting removed, HP full)");
            Harness.Register("act", Act, "act <unit> <command> <ability|0|item:CONTENT> <unit|allp|alle> [turn] [while-active] [confirm]: queue an act");
            Harness.Register("battlefocus", _ => $"battle focus: {Name(Last.UI.BattleUIManager.Instance?.GetSelectedTarget())}",
                "battlefocus: the player currently choosing a command");
            Harness.Register("battleitem", BattleItem, "battleitem open [command]|pick <content>|target <unit>: drive the native Item menu callbacks (open 14: Tools)");
            // the AI host's test kill (a mod's own AI fight tests may have the same): every enemy dies the game's way, so a scripted story
            // fight the kit's enemyhp 1 can't finish (an invincible part, a flee script) still ends (story_bosses.py)
            HarnessSwdTech.Register();   // swdtech <1-8>: a Bushido technique's charge against the mod's SNES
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
            Harness.Register("partyheal", _ => PartyHeal(), "partyheal: every party member back to full HP, KO and Petrify removed (a long idle test fight the monsters would otherwise end)");
            Harness.Register("giveespers", GiveEspers, "giveespers [all|<content id>..]: magicite into the inventory (memory only)");
            Harness.Register("equip", Equip, "equip <party 0-3|cN> <content id> [equip slot 1-6, default 5 (relic 1)]: give the item if needed and equip it (memory only)");
            Harness.Register("menucast", MenuCast, "menucast <party 0-3|cN> <ability> <party 0-3|cN|all>: cast a known spell the way the field menu does; HP, MP and conditions before and after");
            Harness.Register("ticks", Ticks, "ticks [clear]: the kit's SNES status clock this run: Regen/Sap/Poison ticks per fighter (count, gaps in s)");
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

        static List<BattleUnitData> Players()
        {
            var l = new List<BattleUnitData>();
            var b = BattlePlugManager.Instance();
            if (b == null || !b.IsBattle()) return l;
            foreach (var u in b.GetPlayerUnits()) if (u != null) l.Add(u);
            return l;
        }

        static List<BattleUnitData> Enemies()
        {
            var l = new List<BattleUnitData>();
            var b = BattlePlugManager.Instance();
            if (b == null || !b.IsBattle()) return l;
            foreach (var u in b.GetEnemyUnits()) if (u != null) l.Add(u);
            return l;
        }

        internal static BattleUnitData Unit(string s)
        {
            if (string.IsNullOrEmpty(s) || s.Length < 2 || !int.TryParse(s.Substring(1), out int i)) return null;
            var l = s[0] == 'p' ? Players() : s[0] == 'e' ? Enemies() : null;
            return l != null && i >= 0 && i < l.Count ? l[i] : null;
        }

        public static string Name(BattleUnitData u)
        {
            try
            {
                var p = u?.TryCast<BattlePlayerData>();
                if (p != null) return p.ownedCharacterData?.Name ?? "?";
                var e = u?.TryCast<BattleEnemyData>();
                var id = e?.GetMonster()?.Id;
                return id != null ? "monster " + id : "?";
            }
            catch { return "?"; }
        }

        static string Describe(string tag, BattleUnitData u)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            if (p == null) return tag + " ?";
            var conds = u.BattleUnitDataInfo.GetConfirmedConditionType();
            var names = new List<string>();
            if (conds != null) foreach (var c in conds) names.Add(c.ToString());
            return $"{tag} {Name(u)} HP {p.CurrentHP}/{p.ConfirmedMaxHp()} MP {p.CurrentMP} [{string.Join(" ", names)}]";
        }

        static string Units()
        {
            var ps = Players();
            if (ps.Count == 0) return "error: not in battle";
            var lines = ps.Select((u, i) => Describe("p" + i, u)).ToList();
            lines.AddRange(Enemies().Select((u, i) => Describe("e" + i, u)));
            return string.Join(" | ", lines);
        }

        static string UnitHp(string[] a)
        {
            var u = a.Length > 1 ? Unit(a[0]) : null;
            if (u == null || !int.TryParse(a[1], out int hp)) return "error: unithp <unit> <hp> [mp]";
            var p = u.BattleUnitDataInfo.Parameter;
            // past a fighter's max (a test monster kept alive): the max goes up with it
            if (hp > p.ConfirmedMaxHp()) p.BaseMaxHp = Math.Max(p.BaseMaxHp, hp);
            p.CurrentHP = hp;
            if (a.Length > 2 && int.TryParse(a[2], out int mp))
            {
                if (mp > p.ConfirmedMaxMp()) p.BaseMaxMp = Math.Max(p.BaseMaxMp, mp);
                p.CurrentMP = mp;
            }
            return Describe(a[0], u);
        }

        // a long idle test fight (nobody acts, the monsters' turns are what's tested): the party kept standing
        static string PartyHeal()
        {
            var cc = BattlePlugManager.Instance()?.BattleConditionController;
            if (cc == null) return "error: no battle";
            int n = 0;
            foreach (var u in Players())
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

        static bool ParseCondition(string s, out ConditionType t)
        {
            if (int.TryParse(s, out int n)) { t = (ConditionType)n; return true; }
            return Enum.TryParse(s, true, out t);
        }

        // finishfight [hp]: a sweep's judgment, after the monsters' own turns were tested: every enemy left at <hp> (1) and
        // the party able to finish them: KO'd members back up, the statuses that stop a member acting or aiming removed,
        // HP full. Monsters that confuse or KO the whole party (Confusion on all, the members then beat each other) left
        // the test fight running with nobody able to land the last hit.
        static readonly ConditionType[] Disabling =
        {
            ConditionType.UnableFight, ConditionType.Mineralization, ConditionType.SlowlyMineralization, ConditionType.Confusion,
            ConditionType.Bersak, ConditionType.Sleep, ConditionType.Paralysis, ConditionType.Stop, ConditionType.Kappa,
            ConditionType.Frog, ConditionType.Pig, ConditionType.Zombie, ConditionType.Blind, ConditionType.Doom, ConditionType.Manipulate,
        };

        const int GiveUpAfter = 15;
        static IntPtr finishBattle;
        static int finishCalls;

        static string FinishFight(string[] a)
        {
            int hp = a.Length > 0 && int.TryParse(a[0], out int h) && h >= 1 ? h : 1;
            var bm = BattlePlugManager.Instance();
            var cc = bm?.BattleConditionController;
            if (bm == null || cc == null || !bm.IsBattle()) return "error: not in battle";
            int enemies = 0, fit = 0;
            var foes = bm.GetEnemyUnits();
            if (foes != null)
                foreach (var e in foes)
                {
                    var p = e?.BattleUnitDataInfo?.Parameter;
                    if (p == null || p.CurrentHP <= 0) continue;
                    p.CurrentHP = Math.Min(hp, p.ConfirmedMaxHp());
                    // a monster that dodges every blow (evasion 255: its real-game answer is magic, which an auto party
                    // doesn't cast) still takes the last hit
                    if (p.BaseEvasionRate > 0) p.BaseEvasionRate = 0;
                    enemies++;
                }
            var party = bm.GetPlayerUnits();
            if (party != null)
                foreach (var u in party)
                {
                    var p = u?.BattleUnitDataInfo?.Parameter;
                    if (p == null) continue;
                    var has = new HashSet<ConditionType>();
                    if (p.CurrentConditionList != null) foreach (var c in p.CurrentConditionList) if (c != null) has.Add((ConditionType)c.ConditionType);
                    bool changed = false;
                    foreach (var t in Disabling) if (has.Contains(t)) { cc.InterruptRemoveCondition(u, t); changed = true; }
                    if (p.CurrentHP < p.ConfirmedMaxHp()) { p.CurrentHP = p.ConfirmedMaxHp(); changed = true; }
                    if (changed) fit++;
                }
            // the party had its chance (an auto party may only Defend, or the monsters keep confusing it): after
            // GiveUpAfter calls in one battle with enemies still up, they die the game's way (the endfight path)
            IntPtr key = foes != null && foes.Length > 0 && foes[0] != null ? foes[0].Pointer : IntPtr.Zero;
            if (key != finishBattle) { finishBattle = key; finishCalls = 0; }
            if (enemies > 0 && ++finishCalls > GiveUpAfter)
                return $"finishfight: the party landed no last hit in {GiveUpAfter} calls: " + SnesAiHost.KillAllForTest("finishfight");
            return $"finishfight: {enemies} enemies at {hp} HP, {fit} party members made fit to fight";
        }

        static string Cond(string[] a)
        {
            var u = a.Length > 1 ? Unit(a[0]) : null;
            if (u == null || a[1].Length < 2 || (a[1][0] != '+' && a[1][0] != '-') || !ParseCondition(a[1].Substring(1), out var t))
                return "error: cond <unit> +<ConditionType>|-<ConditionType>";
            var cc = BattlePlugManager.Instance()?.BattleConditionController;
            if (cc == null) return "error: no condition controller";
            if (a[1][0] == '+') cc.InterruptAddCondition(u, t);
            else cc.InterruptRemoveCondition(u, t);
            return Describe(a[0], u);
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

        // a character by place in the party (0-3) or by status id (cN)
        static OwnedCharacterData Member(string who)
        {
            var udm = UserDataManager.Instance();
            if (udm?.OwnedCharacterList == null) return null;
            int charId = -1;
            if (who.StartsWith("c") && int.TryParse(who.Substring(1), out int status))
            {
                foreach (var o in udm.OwnedCharacterList) if (o != null && o.characterStatusId == status) return o;
            }
            else if (int.TryParse(who, out int idx))
            {
                var party = udm.GetPartyMemberData();
                if (party != null && idx >= 0 && idx < party.Count && party[idx] != null) charId = party[idx].Id;
            }
            foreach (var o in udm.OwnedCharacterList) if (o != null && o.Id == charId) return o;
            return null;
        }

        static string MenuCast(string[] a)
        {
            if (a.Length < 3 || !int.TryParse(a[1], out int ability)) return "error: menucast <party 0-3|cN> <ability> <party 0-3|cN|all>";
            var by = Member(a[0]);
            var on = (a[2] == "all" ? new[] { "0", "1", "2", "3" } : new[] { a[2] }).Select(Member).Where(m => m != null).ToList();
            if (by == null || on.Count == 0) return $"error: no character {(by == null ? a[0] : a[2])}";
            var client = new OwnedCharacterClient();
            bool all = on.Count > 1;
            string before = State(by, on);
            bool can = on.Any(m => client.IsUseAbility(ability, by.Id, m.Id, all));
            bool cast = can && client.UseAbility(by.Id, ability, new Il2CppStructArray<int>(on.Select(m => m.Id).ToArray()));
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

        // equip <party index 0-3 | cN (character status id N)> <content id> [equip slot 1-6]: a test wears an item (a
        // relic's worn statuses, say) without the menus. Gives it first if the inventory has none. The equip menu's own
        // path (SetEquip), then UpdateEquipParameter, which rebuilds the parameter's Equip* lists (a plain EquipmentData
        // write leaves them empty). Memory only, like every test change.
        static string Equip(string[] a)
        {
            if (a.Length < 2 || !int.TryParse(a[1], out int content)) return "error: equip <party 0-3|cN> <content id> [equip slot 1-6]";
            int es = a.Length > 2 && int.TryParse(a[2], out int e) && e >= 1 && e <= 6 ? e : 5;
            var udm = UserDataManager.Instance();
            if (udm?.OwnedCharacterList == null) return "error: load a save first";
            var m = Member(a[0]);
            if (m == null) return $"error: no character {a[0]}";
            var item = udm.SearchOwnedItem(content);
            if (item == null) { new OwnedItemClient().AddOwnedItem(content, 1); item = udm.SearchOwnedItem(content); }
            if (item == null) return $"error: content {content} not in the inventory after giving it";
            var key = (EquipSlotType)es;
            new OwnedCharacterClient().SetEquip(m.Id, key, item, false, false);
            m.UpdateEquipParameter();
            var eq = m.EquipmentData;
            bool worn = eq != null && eq.ContainsKey(key) && eq[key] != null && eq[key].ContentId == content;
            return $"equip: {m.Name} (status {m.characterStatusId}) {(worn ? "wears" : "did NOT get")} content {content} in equip slot {es}";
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
                var actor = Unit(args[1]);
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
                return $"battleitem: item target {Name(actor)}";
            }
            return "error: battleitem open|pick <content>|target <unit>";
        }

        static string Act(string[] a)
        {
            const string usage = "error: act <unit> <command> <ability|0|item:CONTENT> <unit|allp|alle> [turn] [while-active] [confirm]";
            if (a.Length < 4 || !int.TryParse(a[1], out int command)) return usage;
            bool useItem = a[2].StartsWith("item:", StringComparison.OrdinalIgnoreCase);
            if (!int.TryParse(a[2].AsSpan(useItem ? 5 : 0), out int selection)) return usage;
            var who = Unit(a[0]);
            var targets = a[3] == "allp" ? Players() : a[3] == "alle" ? Enemies() : new List<BattleUnitData> { Unit(a[3]) };
            if (a.Skip(4).Contains("while-active") &&
                (who?.BattleUnitDataInfo?.Parameter?.CurrentHP is not > 0 ||
                 !targets.Any(t => t?.BattleUnitDataInfo?.Parameter?.CurrentHP > 0)))
                return "act: attacker or target no longer active";
            if (who == null || targets.Count == 0 || targets.Any(t => t == null)) return "error: no such unit";
            var bm = BattlePlugManager.Instance();
            var mm = MasterManager.Instance;
            var cmd = mm?.GetData<Command>(command);
            if (bm == null || cmd == null) return $"error: no command {command}";
            var arr = new Il2CppReferenceArray<BattleUnitData>(targets.Count);
            for (int i = 0; i < targets.Count; i++) arr[i] = targets[i];
            bool party = who.TryCast<BattlePlayerData>() != null;
            var menu = Last.UI.BattleUIManager.Instance;
            bool confirm = a.Skip(4).Contains("confirm");
            if (confirm && (!party || menu?.GetSelectedTarget()?.Pointer != who.Pointer))
                return "error: confirm requires the actor's battle command menu";
            bool foes = party != (targets[0].TryCast<BattlePlayerData>() != null);
            var tt = targets.Count > 1 ? (foes ? BattleActData.TargetType.AllEnemy : BattleActData.TargetType.AllMember)
                                       : (foes ? BattleActData.TargetType.SingleEnemy : BattleActData.TargetType.SingleMember);
            var actType = party && !confirm ? BattleActData.ActType.Interrupt : BattleActData.ActType.Normal;
            BattleActData act;
            string action;
            if (useItem)
            {
                var inventory = UserDataManager.Instance();
                var item = confirm
                    ? inventory?.GetOwnedItemsClone()?.ToArray().FirstOrDefault(row => row?.ContentId == selection)
                    : inventory?.SearchOwnedItem(selection);
                if (item == null) return $"error: no owned item {selection}";
                var items = new Il2CppSystem.Collections.Generic.List<OwnedItemData>();
                items.Add(item);
                Il2CppSystem.Collections.Generic.List<Ability> abilities = null;
                if (cmd.AbilityId > 0)
                {
                    var commandAbility = mm.GetData<Ability>(cmd.AbilityId);
                    if (commandAbility == null) return $"error: no command ability {cmd.AbilityId}";
                    abilities = new Il2CppSystem.Collections.Generic.List<Ability>();
                    abilities.Add(commandAbility);
                }
                act = new BattleActData(who, arr, cmd, abilities, items, actType, tt, BattleActData.UseType.Item);
                int level = who.BattleUnitDataInfo?.Parameter?.ConfirmedLevel() ?? 0;
                action = item.Weapon == null ? $"item {selection}" : $"item {selection} (level {level}, weapon attack {item.Weapon.Attack})";
            }
            else
            {
                var ab = mm.GetData<Ability>(selection > 0 ? selection : cmd.AbilityId);
                if (ab == null) return $"error: no ability {selection}";
                var abilities = new Il2CppSystem.Collections.Generic.List<Ability>();
                abilities.Add(ab);
                act = new BattleActData(who, arr, cmd, abilities, actType, tt,
                    BattleActData.ArmType.Right, (BattleActData.ActAbilityType)0, 1, false);
                action = $"ability {ab.Id}";
            }
            // "turn": not marked as a counter, so the target's counter conditions see it as a hit of a turn (a hit by
            // a counterattack matches none on the SNES: the AI host's CounterRules; a mod's Soul Train "if hit by Suplex")
            bool turn = a.Length > 4 && a[4] == "turn";
            act.isCounter = party && !turn && !confirm;
            if (confirm)
            {
                var selected = new Il2CppSystem.Collections.Generic.List<BattleActData>();
                selected.Add(act);
                menu.OnCommandSelected(selected);
            }
            else bm.BattleActExection.SetBattleActData(act);
            return $"queued: {Name(who)} command {command} {action} on {string.Join(", ", targets.Select(Name))}{(turn ? " (a turn's act)" : "")}";
        }
    }
}
