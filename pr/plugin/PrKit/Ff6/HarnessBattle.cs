using System;
using System.Collections.Generic;
using System.Linq;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Data.Master;
using Last.Defaine;
using Last.Management;

namespace PrKit.Ff6
{
    // Battle probes over the harness for any FF6 mod (2026-11-25, first for the mod's unclear readme rows): a test sets a
    // battle up and has any fighter act, then reads the result, without menus. A plugin opts in with Register().
    //   units                          every fighter: p0-p3 / e0-eN, name, HP/MaxHP, MP, conditions
    //   unithp <unit> <hp> [mp]         set HP (and MP); 0 HP alone doesn't KO (use cond <unit> +UnableFight)
    //   cond <unit> +<type>|-<type>    add or remove a condition (ConditionType name or number) through the
    //                                  battle's own BattleConditionController (InterruptAdd/RemoveCondition)
    //   act <unit> <command> <ability> <target>   queue an act: a PR command id, a PR ability id (0: the command's
    //                                  own AbilityId), a target unit or allp / alle. A party member's act goes as an
    //                                  interrupting counter, a monster's as a Normal act: BC's finding (BcJunctionActs,
    //                                  bc-selftest-4: a party member's Normal or plain interrupt acts never landed).
    //   endfight                       every enemy dies the game's way (the kit's AI host: SnesAiHost.KillAllForTest)
    //   giveespers [all|<content id>..]   magicite into the inventory (memory only; content type 9), e.g. to see
    //                                  a mod's Magicite list in a test
    //   equip <party 0-3|cN> <content id> [equip slot 1-6]   wear an item (given first if needed; memory only)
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
            Harness.Register("act", Act, "act <unit> <command> <ability|0> <unit|allp|alle> [turn]: queue an act (a party member's as a counter, or with turn as a turn's)");
            // the AI host's test kill (the mod's AiFights has the same): every enemy dies the game's way, so a scripted story
            // fight the kit's enemyhp 1 can't finish (an invincible part, a flee script) still ends (story_bosses.py)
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

        static BattleUnitData Unit(string s)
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
            if (a.Length > 2 && int.TryParse(a[2], out int mp)) p.CurrentMP = mp;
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
            int charId = -1;
            if (a[0].StartsWith("c") && int.TryParse(a[0].Substring(1), out int status))
            {
                foreach (var o in udm.OwnedCharacterList) if (o != null && o.characterStatusId == status) { charId = o.Id; break; }
            }
            else if (int.TryParse(a[0], out int idx))
            {
                var party = udm.GetPartyMemberData();
                if (party != null && idx >= 0 && idx < party.Count && party[idx] != null) charId = party[idx].Id;
            }
            Last.Data.User.OwnedCharacterData m = null;
            foreach (var o in udm.OwnedCharacterList) if (o != null && o.Id == charId) { m = o; break; }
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

        static string Act(string[] a)
        {
            if (a.Length < 4 || !int.TryParse(a[1], out int command) || !int.TryParse(a[2], out int ability))
                return "error: act <unit> <command> <ability|0> <unit|allp|alle>";
            var who = Unit(a[0]);
            var targets = a[3] == "allp" ? Players() : a[3] == "alle" ? Enemies() : new List<BattleUnitData> { Unit(a[3]) };
            if (who == null || targets.Count == 0 || targets.Any(t => t == null)) return "error: no such unit";
            var bm = BattlePlugManager.Instance();
            var mm = MasterManager.Instance;
            var cmd = mm?.GetData<Command>(command);
            if (bm == null || cmd == null) return $"error: no command {command}";
            var ab = mm.GetData<Ability>(ability > 0 ? ability : cmd.AbilityId);
            if (ab == null) return $"error: no ability {ability}";
            var abilities = new Il2CppSystem.Collections.Generic.List<Ability>();
            abilities.Add(ab);
            var arr = new Il2CppReferenceArray<BattleUnitData>(targets.Count);
            for (int i = 0; i < targets.Count; i++) arr[i] = targets[i];
            bool party = who.TryCast<BattlePlayerData>() != null;
            bool foes = party != (targets[0].TryCast<BattlePlayerData>() != null);
            var tt = targets.Count > 1 ? (foes ? BattleActData.TargetType.AllEnemy : BattleActData.TargetType.AllMember)
                                       : (foes ? BattleActData.TargetType.SingleEnemy : BattleActData.TargetType.SingleMember);
            var act = new BattleActData(who, arr, cmd, abilities,
                party ? BattleActData.ActType.Interrupt : BattleActData.ActType.Normal, tt,
                BattleActData.ArmType.Right, (BattleActData.ActAbilityType)0, 1, false);
            // "turn": not marked as a counter, so the target's counter conditions see it as a hit of a turn (a hit by
            // a counterattack matches none on the SNES: the AI host's CounterRules; the mod's Soul Train "if hit by Suplex")
            bool turn = a.Length > 4 && a[4] == "turn";
            act.isCounter = party && !turn;
            bm.BattleActExection.SetBattleActData(act);
            return $"queued: {Name(who)} command {command} ability {ab.Id} on {string.Join(", ", targets.Select(Name))}{(turn ? " (a turn's act)" : "")}";
        }
    }
}
