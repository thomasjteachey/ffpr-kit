#if FF4_BUILD || FF5_BUILD || FF6_BUILD
using System;
using System.Collections.Generic;
using System.Linq;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Management;

namespace PrKit
{
    // Battle probes over the harness for any of the games (FF VI's own ones: Ff6/HarnessBattle, which registers these too):
    // a test sets a battle up and has any fighter act, then reads the result, without menus.
    //   units                          every fighter: p0-p3 / e0-eN, name, HP/MaxHP, MP, conditions
    //   unithp <unit> <hp> [mp]         set HP (and MP); 0 HP alone doesn't KO (use cond <unit> +UnableFight)
    //   cond <unit> +<type>|-<type>    add or remove a condition (ConditionType name or number) through the
    //                                  battle's own BattleConditionController (InterruptAdd/RemoveCondition)
    //   act <unit> <command> <ability> <target>   queue an act: a PR command id, a PR ability id (0: the command's
    //                                  own AbilityId, or item:CONTENT), a target unit or allp / alle. A party member's act goes as an
    //                                  interrupting counter, a monster's as a Normal act: a randomizer mod's finding (its junction acts,
    //                                  a self-test: a party member's Normal or plain interrupt acts never landed).
    //   equip <party 0-4|cN> <content id> [equip slot 1-6]   wear an item (given first if needed; memory only)
    //   finishfight [hp]               enemies at <hp> (1), the party revived, cured of what stops acting, HP full; enemy evasion 0
    // Units: p<n> = the n-th party member (GetPlayerUnits order, dead ones included), e<n> = the n-th monster,
    // c<n> = the member with that character status id, wherever the formation puts them.
    public static class HarnessUnits
    {
        static bool registered;
#if FF4_BUILD
        const string Actor = "<unit|menu>";
        const string MenuHelp = " (menu: confirm the current actor's turn)";
#else
        const string Actor = "<unit>";
        const string MenuHelp = "";
#endif
        const string ActUsage = "act " + Actor + " <command> <ability|0|item:CONTENT> <unit|allp|alle> [turn] [while-active] [confirm|normal|chosen] [left]";
        // how every enemy left dies when the party cannot finish them
#if FF6_BUILD
        internal static Func<string> KillAll;       // the AI host's own (Ff6/HarnessBattle sets it)
#else
        internal static Func<string> KillAll = Harness.EndFight;
#endif

        public static void Register()
        {
            if (registered) return;
            registered = true;
            Harness.Register("units", _ => Units(), "units: every fighter in the battle (p0.. party, e0.. monsters): HP, MP, conditions");
            Harness.Register("unithp", UnitHp, "unithp <unit> <hp> [mp]: set a fighter's HP (and MP); units p0.. / e0..");
            Harness.Register("cond", Cond, "cond <unit> +<ConditionType>|-<ConditionType>: add or remove a condition (name or number)");
            Harness.Register("act", Act, ActUsage + ": queue an act (left: a Fight's strike with the left hand)" + MenuHelp);
            Harness.Register("equip", Equip, "equip <party 0-4|cN> <content id> [equip slot 1-6, default 5 (relic 1)]: give the item if needed and equip it (memory only)");
            Harness.Register("finishfight", FinishFight, "finishfight [hp]: a battle test's end: every enemy left at <hp> (1) and the party fit to finish them (KO and the statuses that stop a member acting removed, HP full)");
        }

        internal static List<BattleUnitData> Players()
        {
            var l = new List<BattleUnitData>();
            var b = BattlePlugManager.Instance();
            if (b == null || !b.IsBattle()) return l;
            foreach (var u in b.GetPlayerUnits()) if (u != null) l.Add(u);
            return l;
        }

        internal static List<BattleUnitData> Enemies()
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
            if (s[0] == 'c') return Players().Find(u => u.TryCast<BattlePlayerData>()?.ownedCharacterData?.characterStatusId == i);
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

        static List<ConditionType> Conditions(BattleUnitData u)
        {
            var o = new List<ConditionType>();
#if FF6_BUILD   // what counts, its gear's included; the other games keep one list, the fighter's own
            var conds = u?.BattleUnitDataInfo?.GetConfirmedConditionType();
            if (conds != null) foreach (var c in conds) o.Add(c);
#else
            var conds = u?.BattleUnitDataInfo?.Parameter?.CurrentConditionList;
            if (conds != null) foreach (var c in conds) if (c != null) o.Add((ConditionType)c.ConditionType);
#endif
            return o;
        }

        internal static string Describe(string tag, BattleUnitData u)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            if (p == null) return tag + " ?";
            var names = Conditions(u).Select(c => c.ToString());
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

        static bool HasCondition(BattleUnitData u, ConditionType t) => Conditions(u).Contains(t);

        static bool ParseCondition(string s, out ConditionType t)
        {
            if (int.TryParse(s, out int n)) { t = (ConditionType)n; return true; }
            return Enum.TryParse(s, true, out t);
        }

        static string Cond(string[] a)
        {
            var u = a.Length > 1 ? Unit(a[0]) : null;
            if (u == null || a[1].Length < 2 || (a[1][0] != '+' && a[1][0] != '-') || !ParseCondition(a[1].Substring(1), out var t))
                return "error: cond <unit> +<ConditionType>|-<ConditionType>";
            var cc = BattlePlugManager.Instance()?.BattleConditionController;
            if (cc == null) return "error: no condition controller";
            if (a[1][0] == '+') cc.InterruptAddCondition(u, t);
            // the engine's removal looks the condition up and throws when the unit doesn't have it
            else if (HasCondition(u, t)) cc.InterruptRemoveCondition(u, t);
            return Describe(a[0], u);
        }

        // a character by place in the party (0-3) or by status id (cN)
        internal static OwnedCharacterData Member(string who)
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
#if FF6_BUILD
                var party = udm.GetPartyMemberData();
#else
                var party = HarnessFixture.Party();
#endif
                if (party != null && idx >= 0 && idx < party.Count && party[idx] != null) charId = party[idx].Id;
            }
            foreach (var o in udm.OwnedCharacterList) if (o != null && o.Id == charId) return o;
            return null;
        }

        // equip <party index 0-3 | cN (character status id N)> <content id> [equip slot 1-6]: a test wears an item (a
        // relic's worn statuses, say) without the menus. Gives it first if the inventory has none. The equip menu's own
        // path (SetEquip), then UpdateEquipParameter, which rebuilds the parameter's Equip* lists (a plain EquipmentData
        // write leaves them empty). Memory only, like every test change.
        static string Equip(string[] a)
        {
            if (a.Length < 2 || !int.TryParse(a[1], out int content)) return "error: equip <party 0-4|cN> <content id> [equip slot 1-6]";
            int es = a.Length > 2 && int.TryParse(a[2], out int e) && e >= 1 && e <= 6 ? e : 5;
            var udm = UserDataManager.Instance();
            if (udm?.OwnedCharacterList == null) return "error: load a save first";
            var m = Member(a[0]);
            if (m == null) return $"error: no character {a[0]}";
            var item = udm.SearchOwnedItem(content);
            if (item == null) { new OwnedItemClient().AddOwnedItem(content, 1); item = udm.SearchOwnedItem(content); }
            if (item == null) return $"error: content {content} not in the inventory after giving it";
            var key = (EquipSlotType)es;
            var hand = es == 1 ? EquipSlotType.Slot2 : EquipSlotType.Slot1;
            bool Holds() => m.EquipmentData != null && m.EquipmentData.ContainsKey(hand) && m.EquipmentData[hand]?.Weapon is { TypeId: not 2 };   // (2: bare)
            bool two = es <= 2 && Holds();
#if FF6_BUILD
            new OwnedCharacterClient().SetEquip(m.Id, key, item, false, false);
#else
            new OwnedCharacterClient().SetEquip(m.Id, key, item);
#endif
            m.UpdateEquipParameter();
            var eq = m.EquipmentData;
            // (SetEquip takes the first weapon off when a second goes in, unless the character may hold two)
            string emptied = two && !Holds() ? "; the OTHER hand is empty now: two weapons need a Genji Glove (equip <who> 308 5) first" : "";
            bool worn = eq != null && eq.ContainsKey(key) && eq[key] != null && eq[key].ContentId == content;
            return $"equip: {m.Name} (status {m.characterStatusId}) {(worn ? "wears" : "did NOT get")} content {content} in equip slot {es}{emptied}";
        }

        // finishfight [hp]: a sweep's judgment, after the monsters' own turns were tested: every enemy left at <hp> (1) and
        // the party able to finish them: KO'd members back up, the statuses that stop a member acting or aiming removed,
        // HP full. Monsters that confuse or KO the whole party (Confusion on all, the members then beat each other) left
        // the test fight running with nobody able to land the last hit.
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
                    if (Harness.MakeFit(cc, u)) fit++;
                }
            // the party had its chance (an auto party may only Defend, or the monsters keep confusing it): after
            // GiveUpAfter calls in one battle with enemies still up, they die the game's way (the endfight path)
            IntPtr key = foes != null && foes.Length > 0 && foes[0] != null ? foes[0].Pointer : IntPtr.Zero;
            if (key != finishBattle) { finishBattle = key; finishCalls = 0; }
            if (enemies > 0 && ++finishCalls > GiveUpAfter)
                return $"finishfight: the party landed no last hit in {GiveUpAfter} calls: " + KillAll?.Invoke();
            return $"finishfight: {enemies} enemies at {hp} HP, {fit} party members made fit to fight";
        }

        internal static string Act(string[] a)
        {
            const string usage = "error: " + ActUsage;
            if (a.Length < 4 || !int.TryParse(a[1], out int command)) return usage;
            bool useItem = a[2].StartsWith("item:", StringComparison.OrdinalIgnoreCase);
            if (!int.TryParse(a[2].AsSpan(useItem ? 5 : 0), out int selection)) return usage;
            var menu = Last.UI.BattleUIManager.Instance;
            bool confirm = a.Skip(4).Contains("confirm");
#if FF4_BUILD
            bool current = a[0] == "menu";
            if (current && !confirm) return "error: menu requires confirm";
            // If the last command won, there is no next menu in this battle.
            // Report the victory before the next fight can take this input.
            if (current && a.Skip(4).Contains("while-active") &&
                BattlePlugManager.Instance()?.BattleEndJugment?.GetEndJugment() == BattleEndJugment.ResultType.Win)
                return "act: battle won";
            BattleUnitData who = current ? menu?.GetSelectedTarget() : Unit(a[0]);
            var window = current ? menu?.controller?.TryCast<Last.UI.KeyInput.BattleMenuController>() : null;
            if (current && (who == null || window == null || window.IsPause || window.IsSpecialHelpPause || window.IsAuto))
                return "act: waiting for the next command menu";
#else
            var who = Unit(a[0]);
#endif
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
            if (confirm && (!party || menu?.GetSelectedTarget()?.Pointer != who.Pointer))
                return "error: confirm requires the actor's battle command menu";
            bool foes = party != (targets[0].TryCast<BattlePlayerData>() != null);
            var tt = targets.Count > 1 ? (foes ? BattleActData.TargetType.AllEnemy : BattleActData.TargetType.AllMember)
                                       : (foes ? BattleActData.TargetType.SingleEnemy : BattleActData.TargetType.SingleMember);
            // "normal": in the queue the menu's acts go to (a pair's skill and the like refuse to follow an interrupting act)
            // "chosen": handed on as the battle menu does it, with what only a choice starts: the partner of a pair's skill
            // joins in (PairConditionFunction.ActDecisionUpdate), the casting time runs, the item leaves the bag
            bool chosen = party && a.Skip(4).Contains("chosen");
            var actType = party && !confirm && !chosen && !a.Skip(4).Contains("normal") ? BattleActData.ActType.Interrupt : BattleActData.ActType.Normal;
            BattleActData act;
            string action;
            if (useItem)
            {
                var inventory = UserDataManager.Instance();
                var item = confirm
#if FF4_BUILD
                    // Share the command menu's stack. Separate field inventory
                    // copies let auto battle repeat an already spent item.
                    ? bm.FixedStatusInfo?.GetItemData()?.ToArray().FirstOrDefault(row => row?.ContentId == selection && row.Count > 0)
#else
                    ? inventory?.GetOwnedItemsClone()?.ToArray().FirstOrDefault(row => row?.ContentId == selection)
#endif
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
#if FF4_BUILD || FF6_BUILD
                act = new BattleActData(who, arr, cmd, abilities, items, actType, tt, BattleActData.UseType.Item);
#else
                act = new BattleActData(who, arr, cmd, items, actType, tt);
#endif
#if FF5_BUILD
                // (this constructor adds the Item command's own ability, which does nothing, and the game only looks
                // at an act's item when it has no ability)
                if (command == 2) { act.abilityList?.Clear(); act.ChangeUseType(BattleActData.UseType.Item); }
#endif
                int level = who.BattleUnitDataInfo?.Parameter?.ConfirmedLevel() ?? 0;
                action = item.Weapon == null ? $"item {selection}" : $"item {selection} (level {level}, weapon attack {item.Weapon.Attack})";
            }
            else
            {
                var ab = mm.GetData<Ability>(selection > 0 ? selection : cmd.AbilityId);
                if (ab == null) return $"error: no ability {selection}";
                var abilities = new Il2CppSystem.Collections.Generic.List<Ability>();
                abilities.Add(ab);
                bool left = a.Skip(4).Contains("left");
                var arm = left ? BattleActData.ArmType.Left : BattleActData.ArmType.Right;
#if FF6_BUILD
                act = new BattleActData(who, arr, cmd, abilities, actType, tt, arm, (BattleActData.ActAbilityType)0, 1, false);
#else
                act = new BattleActData(who, arr, cmd, abilities, actType, tt, arm);
#endif
                action = $"ability {ab.Id}{(left ? " (left hand)" : "")}";
            }
            // "turn": not marked as a counter, so the target's counter conditions see it as a hit of a turn (a hit by
            // a counterattack matches none on the SNES: the AI host's CounterRules; a mod's Soul Train "if hit by Suplex")
            bool turn = a.Length > 4 && a[4] == "turn";
#if !FF4_BUILD    // (FF IV's acts have no such mark)
            act.isCounter = party && !turn && !confirm && !chosen;
#endif
            if (confirm)
            {
                var selected = new Il2CppSystem.Collections.Generic.List<BattleActData>();
                selected.Add(act);
#if FF4_BUILD
                // As in SnesAuto, finish the command window so the next actor can choose.
                if (window != null) window._CommandSelectingInit_b__73_0(selected);
                else menu.OnCommandSelected(selected);
#else
                menu.OnCommandSelected(selected);
#endif
            }
            else if (chosen) new BattlePlayController().ActDecisionDelegate(act);   // the controller has no state of its own
            else bm.BattleActExection.SetBattleActData(act);
            return $"queued: {Name(who)} command {command} {action} on {string.Join(", ", targets.Select(Name))}{(turn ? " (a turn's act)" : "")}";
        }
    }
}
#endif
