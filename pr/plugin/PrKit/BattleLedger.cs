using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.CompilerServices;
using BepInEx.Configuration;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using Last.Data.Master;
using Last.Systems;
using UnityEngine;
using Outcome = Last.Battle.BattleEndJugment.ResultType;

namespace PrKit
{
    // What happened in the last battles, kept in memory for a bug report (BugReport.cs puts it in the zip): a ring of
    // the newest rows (Capacity), one per action started and one per resolved hit, with the ability's power and
    // accuracy as the master data has them, the number the game showed, and the target's HP and statuses around it.
    // a mod's damage log found a multi-hit skill whose extra hits had 19 times the power; this is the same record for
    // every mod on the kit, in any Pixel Remaster (Last.* types only).
    //
    // No new game hooks: it listens to the kit's own events.
    //   BattleLifecycle       a battle began / ended, its monster party
    //   BattleActionEvents    an action started executing (attacker, command, abilities, targets), MP spent
    //   DamagePopups          each damage / healing / miss number: one hit on one target, with its hit type and the
    //                         function (and so the action) it came from
    // The game works an action's results out before it shows their numbers, so a hit row's tgt_hp_after is the
    // target's HP when the number appeared, and tgt_hp_before its HP when the action started (for a hit outside an
    // action, such as a poison tick, its HP at the unit's previous row). The hits of one action on one target
    // therefore share both. Statuses are compared the same way: st_added / st_removed on the first row after the
    // change, or on a "status" row written when the next action starts if no hit showed it.
    //
    // FeatureHost binds, starts and ticks it. A plugin without one calls Bind(Config) and Start(harmony) at load and
    // Update() every frame. Every plugin compiles its own copy of the kit; the first to start owns the ledger for the
    // process and the others reach it through the AppDomain, so a mod's notes arrive whichever plugin owns it.
    //
    // Config, in any kit plugin's file ([Kit]): BattleLedger = false turns it off; BattleLedgerCsv = true also
    // appends every row to BepInEx/battle_ledger.csv (off by default: nothing is written per hit).
    // Harness: `ledger [rows] | clear | note <key> <value> | record <kind> <text>`.
    //
    // A mod's own data:
    //   BattleLedger.Column("mod_factor");                    // once: its own CSV column instead of the notes cell
    //   BattleLedger.NoteNext(target, "mod_factor", "1.5");   // at calculation time: onto the next hit row on target
    //   BattleLedger.Note("proc", "Wind Slash");              // onto the newest row
    //   BattleLedger.Record("morph", "Terra reverted");       // a row of the mod's own
    public static class BattleLedger
    {
        public const int Capacity = 4000;
        public const string CsvFile = "battle_ledger.csv";
        const long CsvMaxBytes = 16L * 1024 * 1024;
        const int PendingGroups = 8;

        const string ServiceKey = "prkit.battle-ledger.v1";
        const string OffKey = "prkit.battle-ledger.off";
        const string CsvKey = "prkit.battle-ledger.csv";
        const string ColumnsKey = "prkit.battle-ledger.columns";

        static Func<string, object[], object> service;
        static bool started, owner, on, csvOn;
        static LedgerRing ring;

        // --- config and start ------------------------------------------------------------------------------------

        // Every plugin's config has the two keys; one that turns the ledger off, or the file on, decides for the process.
        public static void Bind(ConfigFile config)
        {
            if (config == null) return;
            bool enabled = config.Bind("Kit", "BattleLedger", true,
                "Keep the last few thousand battle actions and hits in memory for a bug report (BugReportKey). " +
                "Nothing is written to disk unless BattleLedgerCsv is on.").Value;
            bool csv = config.Bind("Kit", "BattleLedgerCsv", false,
                "Also append every battle ledger row to BepInEx/" + CsvFile + " as it happens.").Value;
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                if (!enabled) d.SetData(OffKey, true);
                if (csv) d.SetData(CsvKey, true);
            }
        }

        public static void Start(Harmony harmony)
        {
            if (started || harmony == null) return;
            started = true;
            Install(harmony);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Install(Harmony harmony)
        {
#if !PRKIT_PORTS
            // FF I-III builds: not compiled against their battle types yet, so nothing records there
            started = false;
#else
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                if (d.GetData(ServiceKey) is Func<string, object[], object> other) { service = other; return; }
                if (d.GetData(OffKey) != null) { Kit.Info("[ledger] off in the config ([Kit] BattleLedger)"); started = false; return; }
                ring = new LedgerRing(Capacity);
                owner = on = true;
                service = Serve;
                d.SetData(ServiceKey, service);
            }
            bool acts = false, popups = false;
            try { acts = BattleActionEvents.Observe(harmony, OnAct, OnMp); }
            catch (Exception e) { Kit.Warn($"[ledger] action events: {e.Message}"); }
            try { popups = DamagePopups.Observe(harmony, OnPopup).Success; }
            catch (Exception e) { Kit.Warn($"[ledger] damage popups: {e.Message}"); }
            BattleLifecycle.Entered += OnEntered;
            BattleLifecycle.FormationReady += OnFormation;
            BattleLifecycle.Exited += OnExited;
            Harness.Register("ledger", Command, "ledger [rows] | clear | note <key> <value> | record <kind> <text>: the battle " +
                                                "ledger's newest rows as CSV (BattleLedger)");
            ReadFlags();
            Kit.Info($"[ledger] on in {Kit.ModName}: the last {Capacity} rows in memory (actions {(acts ? "seen" : "NOT hooked")}, " +
                     $"hits {(popups ? "seen" : "NOT hooked")}; file {(csvOn ? "BepInEx/" + CsvFile : "off")})");
#endif
        }

        // Every frame, from the plugin's runner (FeatureHost.Update does it).
        public static void Update()
        {
#if PRKIT_PORTS
            if (owner) Tick();
#endif
        }

#if PRKIT_PORTS
        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Tick()
        {
            try
            {
                BattleLifecycle.Update();
                if (battle != 0 && on) Sample();
                if (Time.frameCount % 120 == 0) ReadFlags();
                if (csvOn) WriteCsv();
            }
            catch (Exception e) { Hooks.WarnOnce("BattleLedger.Update", e); }
        }

        // a plugin loaded after the owner may still turn the ledger off or the file on
        static void ReadFlags()
        {
            var d = AppDomain.CurrentDomain;
            on = d.GetData(OffKey) == null;
            if (!csvFailed) csvOn = on && d.GetData(CsvKey) != null;
        }
#endif

        // --- what mods call (any copy of the kit) --------------------------------------------------------------------

        static Func<string, object[], object> Service()
        {
            if (service != null) return service;
            try { return service = AppDomain.CurrentDomain.GetData(ServiceKey) as Func<string, object[], object>; }
            catch (Exception) { return null; }
        }

        static object Call(string op, params object[] args)
        {
            try { return Service()?.Invoke(op, args); }
            catch (Exception e) { Hooks.WarnOnce("BattleLedger." + op, e); return null; }
        }

        // a ledger is recording in this process
        public static bool Running => Call("on") is bool b && b;

        // rows recorded this session (the ring keeps the newest Capacity)
        public static long Total => Call("total") is long n ? n : 0;

        // A note key that gets a CSV column of its own (other notes share the "notes" cell). Call at load.
        public static void Column(string name)
        {
            if (string.IsNullOrWhiteSpace(name)) return;
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                if (d.GetData(ColumnsKey) is not List<string> columns) d.SetData(ColumnsKey, columns = new List<string>());
                if (!columns.Contains(name) && Array.IndexOf(LedgerCsv.FixedColumns, name) < 0 && name != LedgerCsv.NotesColumn)
                    columns.Add(name);
            }
        }

        public static string[] Columns()
        {
            var d = AppDomain.CurrentDomain;
            lock (d) return d.GetData(ColumnsKey) is List<string> columns ? columns.ToArray() : Array.Empty<string>();
        }

        // onto the newest row
        public static void Note(string key, string value) => Call("note", key, value);

        // Onto the next hit row on this target: for values known when a hit is calculated, before its number shows.
        // A key noted twice for one target starts the notes of that target's following hit.
        public static void NoteNext(BattleUnitData target, string key, string value)
        {
            if (target != null) Call("notenext", target.Pointer, key, value);
        }

        // A row of the mod's own; notes as key, value, key, value...
        public static void Record(string kind, string text, params string[] notes) => Call("record", kind, text, notes);

        // the newest rows as CSV text, or null when no ledger runs
        public static string Csv(int max = int.MaxValue) => Call("csv", max) as string;

#if PRKIT_PORTS
        static object Serve(string op, object[] a)
        {
            switch (op)
            {
                case "on": return on;
                case "total": return ring.Total;
                case "count": return ring.Count;
                case "csv": return LedgerCsv.Text(ring.Snapshot(a.Length > 0 && a[0] is int max ? max : int.MaxValue), Columns());
                case "note":
                    if (on) ring.Last?.Note(a[0] as string, a[1] as string);
                    return null;
                case "notenext":
                    if (on && a[0] is IntPtr target) AddPending(target, a[1] as string, a[2] as string);
                    return null;
                case "record":
                    if (!on) return null;
                    var row = NewRow(string.IsNullOrEmpty(a[0] as string) ? "note" : (string)a[0]);
                    row.Text = a[1] as string ?? "";
                    if (a.Length > 2 && a[2] is string[] notes)
                        for (int i = 0; i + 1 < notes.Length; i += 2) row.Note(notes[i], notes[i + 1]);
                    ring.Add(row);
                    return null;
                default: return null;
            }
        }

        // --- the battle's own events ---------------------------------------------------------------------------------

        // One unit as the ledger last saw it. The game applies an action's results before the action starts to play
        // (BattleActExection.InitActionState finds the target's HP already changed: seen in game, FF VI), so "HP
        // before" can't be read at the action's start. It is sampled instead: Hp is read once a frame, Before is
        // what it was before its newest change, and Moved says no row has shown that change yet.
        sealed class Seen
        {
            public BattleUnitData Unit;
            public int Hp, Before, ActBefore;
            public bool Moved;
            public int[] Conditions = NoConditions;
        }

        static readonly int[] NoConditions = new int[0];
        static readonly Dictionary<IntPtr, Seen> units = new Dictionary<IntPtr, Seen>();
        static readonly Dictionary<IntPtr, List<Dictionary<string, string>>> pending =
            new Dictionary<IntPtr, List<Dictionary<string, string>>>();
        static readonly Dictionary<int, string> monsterNames = new Dictionary<int, string>();
        static readonly Dictionary<int, string> conditionNames = new Dictionary<int, string>();
        static readonly HashSet<IntPtr> actTargets = new HashSet<IntPtr>();
        static int battles, battle;
        static int? party;
        static BattleActData act;
        static IntPtr actPointer, mpAct;
        static int mpSpent;
        static LedgerEntry actRow;

        static LedgerEntry NewRow(string kind)
        {
            if (battle != 0 && party == null)
            {
                try { party = PartyId(BattleLifecycle.Current); }
                catch (Exception) { }
            }
            return new LedgerEntry { Time = DateTime.Now, Frame = UnityEngine.Time.frameCount, Battle = battle, Party = party, Kind = kind };
        }

        static void Forget()
        {
            units.Clear();
            pending.Clear();
            actTargets.Clear();
            act = null;
            actRow = null;
            actPointer = mpAct = IntPtr.Zero;
        }

        static void OnEntered(BattlePlugManager manager)
        {
            Forget();
            battle = ++battles;
            party = null;
        }

        static void OnFormation(BattlePlugManager manager)
        {
            if (!on) return;
            try
            {
                var row = NewRow("battle");
                row.Result = "start";
                var names = new List<string>();
                foreach (var unit in manager.GetPlayerUnits() ?? new BattlePlayerData[0]) names.Add(Describe(unit));
                string players = string.Join(", ", names);
                names.Clear();
                foreach (var unit in manager.GetEnemyUnits() ?? new BattleEnemyData[0]) names.Add(Describe(unit));
                row.Text = $"party: {players}; enemies: {string.Join(", ", names)}";
                ring.Add(row);
                Look(manager, report: false);
            }
            catch (Exception e) { Hooks.WarnOnce("BattleLedger.Formation", e); }
        }

        static void OnExited(Outcome outcome)
        {
            try
            {
                if (on)
                {
                    var row = NewRow("battle");
                    row.Result = "end";
                    row.Text = outcome.ToString();
                    ring.Add(row);
                }
            }
            catch (Exception e) { Hooks.WarnOnce("BattleLedger.Exit", e); }
            Forget();
            battle = 0;
            party = null;
        }

        static void OnAct(BattleActData started)
        {
            if (!on || started == null) return;
            try
            {
                // the units as the action finds them: status changes since the last look get rows of their own, and
                // each unit's HP before this action is kept for its hits (the HP before a change no row has shown
                // yet, which is this action's own result when the game applied it already; else the HP now)
                Look(BattlePlugManager.Instance(), report: true);
                act = started;
                actPointer = started.Pointer;
                actTargets.Clear();
                var row = NewRow("act");
                FillAct(row, started);
                var targets = started.TargetUnitDatas;
                BattleUnitData only = null;
                int count = 0;
                var names = new List<string>();
                if (targets != null)
                    foreach (var target in targets)
                    {
                        if (target == null) continue;
                        actTargets.Add(target.Pointer);
                        only = target;
                        count++;
                        names.Add(Describe(target));
                    }
                if (count == 1)
                {
                    Who(only, out row.TgtSide, out row.TgtId, out row.TgtSlot, out row.Tgt);
                    if (units.TryGetValue(only.Pointer, out var seen)) row.HpBefore = seen.ActBefore;
                    row.HpMax = only.BattleUnitDataInfo?.Parameter?.ConfirmedMaxHp();
                }
                else row.Text = $"targets: {string.Join(", ", names)}";
                if (mpAct == actPointer && mpSpent > 0) row.Note("mp_spent", mpSpent.ToString());
                mpAct = IntPtr.Zero;
                actRow = ring.Add(row);
            }
            catch (Exception e) { Hooks.WarnOnce("BattleLedger.Act", e); }
        }

        // the MP an action cost: before or after the action's own row, whichever the game does first
        static void OnMp(BattleActData spender, int spent)
        {
            if (!on || spender == null) return;
            try
            {
                if (spender.Pointer == actPointer && actRow != null) actRow.Note("mp_spent", spent.ToString());
                else { mpAct = spender.Pointer; mpSpent = spent; }
            }
            catch (Exception e) { Hooks.WarnOnce("BattleLedger.Mp", e); }
        }

        static void OnPopup(DamagePopup popup)
        {
            if (!on) return;
            try
            {
                var target = popup.Target;
                if (target == null) return;
                var pointer = target.Pointer;
                var row = NewRow("hit");

                // whose hit: the popup's own function says (a weapon proc and a counter have their own), else the
                // action that is executing when this unit is one of its targets
                BattleActData source = null;
                try { source = BattleActionEvents.SourceOf(popup); }
                catch (Exception) { }
                if (source != null) row.Source = "function";
                else if (act != null && actTargets.Contains(pointer)) { source = act; row.Source = "act"; }
                bool running = source != null && source.Pointer == actPointer;
                if (running && actRow != null) CopyAct(actRow, row);
                else if (source != null) FillAct(row, source);

                Who(target, out row.TgtSide, out row.TgtId, out row.TgtSlot, out row.Tgt);
                row.Value = popup.Value;
                row.ValueKind = popup.Kind == DamagePopupKind.HpOrUnknown ? "hp" : "mp";
                row.HitType = popup.SourceHit?.ToString() ?? "";
                row.Result = popup.IsMiss ? "miss" : popup.IsRecovery ? "heal" : popup.SourceHit == HitType.Critical ? "crit" : "hit";

                var parameter = target.BattleUnitDataInfo?.Parameter;
                if (parameter != null)
                {
                    int hp = parameter.CurrentHP;
                    var conditions = Conditions(parameter);
                    row.HpAfter = hp;
                    row.HpMax = parameter.ConfirmedMaxHp();
                    if (units.TryGetValue(pointer, out var seen))
                    {
                        Sampled(seen, hp);
                        // the running action's hits share the HP it started from; any other hit (a status tick, a
                        // counter's own function) has the HP before the change this number shows
                        row.HpBefore = running ? seen.ActBefore : seen.Moved ? seen.Before : hp;
                        Difference(seen.Conditions, conditions, out row.StAdded, out row.StRemoved);
                    }
                    else units[pointer] = seen = new Seen { Unit = target, Hp = hp, Before = hp, ActBefore = hp };
                    seen.Moved = false;
                    seen.Conditions = conditions;
                }
                TakePending(pointer, row);
                ring.Add(row);
            }
            catch (Exception e) { Hooks.WarnOnce("BattleLedger.Hit", e); }
        }

        // --- reading the game ------------------------------------------------------------------------------------

        static void FillAct(LedgerEntry row, BattleActData data)
        {
            Who(data.AttackUnitData, out row.AtkSide, out row.AtkId, out row.AtkSlot, out row.Atk);
            row.Command = data.Command?.Id;
            var abilities = data.abilityList;
            if (abilities != null && abilities.Count > 0)
            {
                Ability first = null;
                var ids = new List<string>();
                foreach (var ability in abilities)
                {
                    if (ability == null) continue;
                    first ??= ability;
                    ids.Add(ability.Id.ToString());
                }
                if (first != null)
                {
                    row.Ability = first.Id;
                    row.AbilityType = first.TypeId;
                    row.Element = first.AttributeId;
                    row.Power = first.StandardValue;
                    row.Accuracy = first.AccuracyRate;
                    row.Hits = first.AttackCount;
                }
                if (ids.Count > 1) row.Note("abilities", string.Join(" ", ids));
            }
            var items = data.itemList;
            if (items != null && items.Count > 0) row.Item = items[0]?.ContentId;
            row.Flags = ActFlags(data);
        }

        static string ActFlags(BattleActData data)
        {
            var flags = new List<string>();
            try
            {
                if (data.IsUsedItem) flags.Add("item");
#if FF6_BUILD   // FF VI's own act flags (the other games' BattleActData has no such fields)
                if (data.IsAutoBattleAct) flags.Add("auto");
                if (data.isCounter) flags.Add("counter");
                if (data.isThrowItemAct) flags.Add("throw");
                if (data.isCopiedAct) flags.Add("copied");
                if (data.isQuick) flags.Add("quick");
#endif
            }
            catch (Exception e) { Hooks.WarnOnce("BattleLedger.Flags", e); }
            return string.Join(" ", flags);
        }

        static void CopyAct(LedgerEntry from, LedgerEntry to)
        {
            to.AtkSide = from.AtkSide; to.AtkId = from.AtkId; to.AtkSlot = from.AtkSlot; to.Atk = from.Atk;
            to.Command = from.Command; to.Ability = from.Ability; to.AbilityType = from.AbilityType; to.Element = from.Element;
            to.Power = from.Power; to.Accuracy = from.Accuracy; to.Hits = from.Hits; to.Item = from.Item; to.Flags = from.Flags;
            if (from.Notes != null && from.Notes.TryGetValue("abilities", out var abilities)) to.Note("abilities", abilities);
        }

        static void Who(BattleUnitData unit, out string side, out int? id, out int? slot, out string name)
        {
            side = name = "";
            id = slot = null;
            if (unit == null) return;
            var enemy = unit.TryCast<BattleEnemyData>();
            if (enemy != null)
            {
                side = "E";
                slot = enemy.UniqueId;
                var monster = enemy.MonsterMaster;
                if (monster == null) return;
                id = monster.Id;
                if (!monsterNames.TryGetValue(monster.Id, out name))
                {
                    string key = monster.MesIdName;
                    monsterNames[monster.Id] = name = (string.IsNullOrEmpty(key) ? null : GameText.Get(key)) ?? "";
                }
                return;
            }
            side = "P";
            var character = unit.GetOwnedCharacterData();
            if (character == null) return;
            id = character.Id;
            name = character.Name ?? "";
        }

        static string Describe(BattleUnitData unit)
        {
            if (unit == null) return "-";
            Who(unit, out string side, out int? id, out int? slot, out string name);
            string hp = "";
            var parameter = unit.BattleUnitDataInfo?.Parameter;
            if (parameter != null) hp = $" {parameter.CurrentHP}/{parameter.ConfirmedMaxHp()}";
            return side == "E" ? $"monster {id} {name} #{slot}{hp}".Replace("  ", " ") : $"{name} ({id}){hp}";
        }

        static int[] Conditions(CharacterParameterBase parameter)
        {
            var list = parameter.CurrentConditionList;
            int n = list?.Count ?? 0;
            if (n == 0) return NoConditions;
            var types = new int[n];
            for (int i = 0; i < n; i++) types[i] = list[i]?.ConditionType ?? 0;
            Array.Sort(types);
            return types;
        }

        static string ConditionName(int type)
        {
            if (!conditionNames.TryGetValue(type, out var name))
                conditionNames[type] = name = Enum.IsDefined(typeof(Last.Defaine.ConditionType), type)
                    ? ((Last.Defaine.ConditionType)type).ToString() : type.ToString();
            return name;
        }

        // sorted lists: what `now` has that `before` hasn't, and the other way round
        static void Difference(int[] before, int[] now, out string added, out string removed)
        {
            added = removed = "";
            if (before.Length == now.Length)
            {
                bool same = true;
                for (int i = 0; i < now.Length && same; i++) same = before[i] == now[i];
                if (same) return;
            }
            List<string> plus = null, minus = null;
            foreach (int type in now) if (Array.IndexOf(before, type) < 0) (plus ??= new List<string>()).Add(ConditionName(type));
            foreach (int type in before) if (Array.IndexOf(now, type) < 0) (minus ??= new List<string>()).Add(ConditionName(type));
            if (plus != null) added = string.Join(" ", plus);
            if (minus != null) removed = string.Join(" ", minus);
        }

        // Every unit's HP and statuses as they are now. With report, a unit seen before whose statuses changed
        // since gets a "status" row: a change no hit row showed (a status-only spell, a timer that ran out).
        static void Look(BattlePlugManager manager, bool report)
        {
            if (manager == null) return;
            var players = manager.GetPlayerUnits();
            if (players != null) foreach (var unit in players) Look(unit, report);
            var enemies = manager.GetEnemyUnits();
            if (enemies != null) foreach (var unit in enemies) Look(unit, report);
        }

        static void Look(BattleUnitData unit, bool report)
        {
            var parameter = unit?.BattleUnitDataInfo?.Parameter;
            if (parameter == null) return;
            var conditions = Conditions(parameter);
            int hp = parameter.CurrentHP;
            if (!units.TryGetValue(unit.Pointer, out var seen))
                units[unit.Pointer] = seen = new Seen { Unit = unit, Hp = hp, Before = hp };
            else if (report)
            {
                Difference(seen.Conditions, conditions, out string added, out string removed);
                if (added.Length > 0 || removed.Length > 0)
                {
                    var row = NewRow("status");
                    Who(unit, out row.TgtSide, out row.TgtId, out row.TgtSlot, out row.Tgt);
                    row.StAdded = added;
                    row.StRemoved = removed;
                    row.HpAfter = hp;
                    row.HpMax = parameter.ConfirmedMaxHp();
                    ring.Add(row);
                }
            }
            Sampled(seen, hp);
            seen.ActBefore = seen.Moved ? seen.Before : hp;
            seen.Moved = false;
            seen.Conditions = conditions;
        }

        static void Sampled(Seen seen, int hp)
        {
            if (hp == seen.Hp) return;
            seen.Before = seen.Hp;
            seen.Hp = hp;
            seen.Moved = true;
        }

        // Once a frame during a battle: the HP of the units already seen (new ones join at the next action). A unit
        // that can't be read any more is dropped from the sampling, not asked again every frame.
        static void Sample()
        {
            foreach (var seen in units.Values)
            {
                if (seen.Unit == null) continue;
                try
                {
                    var parameter = seen.Unit.BattleUnitDataInfo?.Parameter;
                    if (parameter != null) Sampled(seen, parameter.CurrentHP);
                }
                catch (Exception e)
                {
                    seen.Unit = null;
                    Hooks.WarnOnce("BattleLedger.Sample", e);
                }
            }
        }

        // The formation the battle was built from. BattlePlugManager.MonsterParty stays unset in random encounters;
        // the battle's own enemy data has it.
        internal static int? PartyId(BattlePlugManager manager)
        {
            if (manager == null) return null;
            int? id = manager.InstantiateManager?.battleEnemyInstanceData?.monsterParty?.Id;
            if (id == null || id <= 0) id = manager.MonsterParty?.Id;
            return id > 0 ? id : null;
        }

        // --- a mod's notes waiting for their hit -------------------------------------------------------------------

        static void AddPending(IntPtr target, string key, string value)
        {
            if (string.IsNullOrEmpty(key) || battle == 0) return;
            if (!pending.TryGetValue(target, out var groups)) pending[target] = groups = new List<Dictionary<string, string>>();
            if (groups.Count == 0 || groups[groups.Count - 1].ContainsKey(key))
            {
                if (groups.Count >= PendingGroups) groups.RemoveAt(0);
                groups.Add(new Dictionary<string, string>());
            }
            groups[groups.Count - 1][key] = value ?? "";
        }

        static void TakePending(IntPtr target, LedgerEntry row)
        {
            if (!pending.TryGetValue(target, out var groups) || groups.Count == 0) return;
            foreach (var kv in groups[0]) row.Note(kv.Key, kv.Value);
            groups.RemoveAt(0);
        }

        // --- the optional file -------------------------------------------------------------------------------------

        static StreamWriter csvFile;
        static string[] csvColumns;
        static long csvWritten;
        static bool csvFailed;

        // Rows reach the file a frame after they were made, so notes added in their own frame are in it.
        static void WriteCsv()
        {
            if (ring.Total == csvWritten) return;
            var rows = ring.Since(csvWritten);
            int n = rows.Length, frame = UnityEngine.Time.frameCount;
            while (n > 0 && rows[n - 1].Frame >= frame) n--;
            if (n == 0) return;
            try
            {
                if (csvFile == null) OpenCsv();
                for (int i = 0; i < n; i++) csvFile.WriteLine(LedgerCsv.Row(rows[i], csvColumns));
                csvFile.Flush();
                csvWritten = rows[n - 1].Seq;
            }
            catch (Exception e)
            {
                csvFailed = true;
                csvOn = false;
                Kit.Warn($"[ledger] BepInEx/{CsvFile} can't be written, the file is off for this session: {e.Message}");
            }
        }

        static void OpenCsv()
        {
            string path = Path.Combine(Game.BepInExDir, CsvFile);
            csvColumns = Columns();
            string header = LedgerCsv.Header(csvColumns);
            // a file with other columns (another version, another mod's), or a very long one: kept aside
            if (File.Exists(path))
            {
                string first;
                using (var reader = new StreamReader(path)) first = reader.ReadLine();
                if (first != header || new FileInfo(path).Length > CsvMaxBytes)
                    File.Move(path, Path.Combine(Game.BepInExDir, $"battle_ledger_{DateTime.Now:yyyyMMdd_HHmmss}.csv"));
            }
            bool fresh = !File.Exists(path);
            csvFile = new StreamWriter(path, append: true);
            if (fresh) csvFile.WriteLine(header);
            Kit.Info($"[ledger] writing rows to {path}");
        }

        // --- harness -----------------------------------------------------------------------------------------------

        static string Command(string[] a)
        {
            string sub = a.Length > 0 ? a[0].ToLowerInvariant() : "";
            switch (sub)
            {
                case "clear":
                    ring.Clear();
                    return "ledger: cleared";
                case "note":
                    if (a.Length < 3) return "usage: ledger note <key> <value>";
                    Note(a[1], string.Join(" ", a, 2, a.Length - 2));
                    return $"ledger: noted on row {ring.Last?.Seq}";
                case "record":
                    if (a.Length < 2) return "usage: ledger record <kind> <text>";
                    Record(a[1], a.Length > 2 ? string.Join(" ", a, 2, a.Length - 2) : "");
                    return $"ledger: row {ring.Last?.Seq}";
            }
            int rows = int.TryParse(sub, out int asked) ? Math.Max(0, asked) : 5;
            var newest = ring.Snapshot(rows);
            var lines = new List<string>
            {
                $"ledger: {(on ? "on" : "off")}, {ring.Count} rows kept of {ring.Total} (battle {battle}, party {party}, " +
                $"file {(csvOn ? "on" : "off")})",
            };
            if (newest.Length > 0) lines.Add(LedgerCsv.Header(Columns()));
            foreach (var row in newest) lines.Add(LedgerCsv.Row(row, Columns()));
            return string.Join(" \\n ", lines);
        }
#endif
    }
}
