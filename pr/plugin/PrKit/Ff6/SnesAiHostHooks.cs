using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Interpreter;

namespace PrKit.Ff6
{
    // SnesAiHost, part 2: the hooks. A monster's PR script is a shim (tools/port_ai.py shim_script) whose
    // rows carry markers: LoopAct [MarkTurn] (its turn), CounterAct [MarkCounter] (after a hit),
    // FinalAttackAct [MarkFinal] (its death). When the PR's interpreter is about to run such a row for real
    // (its flag set, the turn's row: the checks BattleAI.LoopAct/CounterAct/FinalAttackAct make), the host
    // runs the monster's SNES script and rewrites the row's operands to what it does, then lets the PR's
    // own instruction queue it (its bookkeeping, act types, waits and battle lines stay the game's): the
    // marker stays first with weight 0 (LoopAct queues it 0 times; CounterAct/FinalAttackAct never pick a
    // weight-0 entry), the abilities follow with their counts (LoopAct can't hold one id twice), the
    // lines go in sValues (LoopAct files them for every ability it queues; ExecMsg shows them). An idle
    // turn is the PR's own "nothing" (696). Targets: CreateActData, first, takes each queued act's
    // targets from the plan. Variable/switch changes and timers apply at once.
    public static partial class SnesAiHost
    {
        public const int MarkTurn = 7680, MarkCounter = 7681, MarkFinal = 7682, EraseAll = 735;
        static int battleSerial, fightSerial = -1;
        public static int Turns, Counters, Finals;     // for self-tests and the log
        public static string LastTurn = "", LastCounter = "", LastFinal = "";

        // PR "received command" (the AI's ForAiType) -> SNES battle command (ai_compile SNES_CMD_TO_PR)
        // what hit a monster, as the SNES command its counter script tests (FC 01): the PR command of the act
        // that hit it (command.csv), else its ability's type (ability.csv type_id). Not the controller's
        // GetRecevieForAiTypeId: that's chanting.csv's coarse for_ai_type_id (1 physical, 2 magic, 3, 4 other),
        // which read every Steal, Mug, Blitz... as Fight and Fight as nothing (QA 2026-11-28: a mod's Merchant
        // never saw Locke's Steal, so no disguise)
        static readonly Dictionary<int, int> PrCommandToSnes = new Dictionary<int, int>
        {
            { 1, 0x00 }, { 3, 0x01 }, { 7, 0x02 }, { 8, 0x03 }, { 9, 0x04 }, { 10, 0x05 }, { 11, 0x06 }, { 12, 0x07 },
            { 13, 0x08 }, { 14, 0x09 }, { 15, 0x0A }, { 16, 0x0B }, { 17, 0x0C }, { 18, 0x0D }, { 19, 0x0E }, { 20, 0x0F },
            { 23, 0x10 }, { 24, 0x11 }, { 25, 0x12 }, { 22, 0x13 }, { 5, 0x14 }, { 2, 0x15 }, { 30, 0x16 }, { 31, 0x17 },
            { 21, 0x18 }, { 27, 0x1A }, { 28, 0x1B }, { 29, 0x1C }, { 26, 0x1D },
        };
        static readonly Dictionary<int, int> PrAbilityTypeToSnes = new Dictionary<int, int>
        {
            { 4, 0x00 }, { 1, 0x02 }, { 2, 0x02 }, { 605, 0x03 }, { 606, 0x04 }, { 607, 0x05 }, { 608, 0x06 }, { 601, 0x07 },
            { 609, 0x08 }, { 623, 0x09 }, { 602, 0x0A }, { 610, 0x0B }, { 504, 0x0C }, { 611, 0x0D }, { 612, 0x0E },
            { 613, 0x0F }, { 615, 0x11 }, { 616, 0x12 }, { 7, 0x14 }, { 5, 0x15 }, { 15, 0x16 }, { 614, 0x18 }, { 9, 0x19 },
            { 617, 0x1A }, { 618, 0x1B }, { 619, 0x1C },
        };
        const int SummonType = 9;   // an esper's ability (the PR summons through Magic): SNES Summon 19

        internal static int SnesCommandOf(int prCommand, int abilityType)
        {
            if (PrCommandToSnes.TryGetValue(prCommand, out int cmd))
                return cmd == 0x02 && abilityType == SummonType ? 0x19 : cmd;
            return PrAbilityTypeToSnes.TryGetValue(abilityType, out cmd) ? cmd : 0xFF;
        }

        public static void AbilityAiType_Postfix(Last.Data.Master.Ability ability, ref int __result)
        {
            if (ability == null || Mod?.Active != true) return;
            var classifications = D?.AbilityAiTypes;
            if (classifications != null)
            {
                if (classifications.TryGetValue(ability.Id, out int type)) __result = type;
                return;
            }
            if (__result == (int)Last.Defaine.Master.ForAiType.Physical && IsRecoveryOnly(ability))
                __result = OtherAiType;
        }

        // chanting.csv uses 4 for abilities outside the physical, magic, and summon categories.
        const int OtherAiType = 4;

        static bool IsRecoveryOnly(Last.Data.Master.Ability ability)
        {
            var group = Master.Get<Last.Data.Master.FunctionGroup>(ability.BattleFunctionGroupId);
            if (group == null) return false;
            const int recover = (int)Last.Defaine.Master.FunctionType.Recovery;
            int first = group.Function1Id, second = group.Function2Id, third = group.Function3Id;
            return (first == recover || second == recover || third == recover)
                && first is 0 or recover && second is 0 or recover && third is 0 or recover;
        }

        static int AbilityType(int ability)
        {
            if (ability <= 0) return -1;
            try { return PrKit.Master.Get<Last.Data.Master.Ability>(ability)?.TypeId ?? -1; } catch { return -1; }
        }
        // PR attribute -> SNES element bit (ai_compile ELEM_ATTR: bit i = attribute ElemAttr[i])
        static readonly int[] ElemAttr = { 1, 2, 3, 6, 8, 7, 4, 5 };

        static System.Reflection.MethodInfo getAse, updateConditionHp;

        static bool hooksIn;

        public static void Patch(Harmony h, SnesAiMod mod)
        {
            if (mod != null) Mods.Add(mod);
            if (hooksIn) return;   // a second mod: the hooks are in (Mod picks the one that runs)
            hooksIn = true;
            if (Game.Require(PrGame.FF6))
                Hooks.Patch(h, typeof(Last.Systems.AbilityUtility), "GetForAiType", typeof(SnesAiHost),
                    postfix: nameof(AbilityAiType_Postfix));
            var t = typeof(Last.Interpreter.Instructions.BattleAI);
            foreach (var (name, pre, post) in new[] { ("LoopAct", nameof(LoopAct_Prefix), null), ("CounterAct", nameof(CounterAct_Prefix), nameof(CounterAct_Postfix)), ("FinalAttackAct", nameof(FinalAttackAct_Prefix), nameof(FinalAttackAct_Postfix)) })
            {
                var m = AccessTools.Method(t, name);
                if (m == null) throw new MissingMethodException("BattleAI." + name);
                h.Patch(m, prefix: new HarmonyMethod(typeof(SnesAiHost), pre),
                    postfix: post != null ? new HarmonyMethod(typeof(SnesAiHost), post) : null);
            }
            getAse = AccessTools.Method(t, "GetActSelectEnemy") ?? throw new MissingMethodException("BattleAI.GetActSelectEnemy");
            // test runs: a note the first time any monster's AI pass runs (every pass starts with SyncAI)
            var sync = AccessTools.Method(t, "SyncAI");
            if (sync != null) h.Patch(sync, prefix: new HarmonyMethod(typeof(SnesAiHost), nameof(SyncAI_Prefix)));
            var cad = AccessTools.Method(typeof(ActSelectEnemy), "CreateActData") ?? throw new MissingMethodException("ActSelectEnemy.CreateActData");
            h.Patch(cad, prefix: new HarmonyMethod(typeof(SnesAiHost), nameof(CreateActData_Prefix)) { priority = Priority.First },
                postfix: new HarmonyMethod(typeof(SnesAiHost), nameof(CaptureActLines_Postfix)));
            PatchTargets(h);   // a planned act keeps its script's targets (SnesAiTargets.cs)
            PatchPossession(h);   // the possession ends with its script's victim (SnesAiHostOwnCasts.cs)
            var vm = AccessTools.Method(t, "ViewMes");
            if (vm != null) h.Patch(vm,
                prefix: new HarmonyMethod(typeof(SnesAiHost), nameof(ViewMes_Prefix)),
                postfix: new HarmonyMethod(typeof(SnesAiHost), nameof(ViewMes_Postfix)),
                finalizer: new HarmonyMethod(typeof(SnesAiHost), nameof(ViewMes_Finalizer)));
            var create = AccessTools.Method(typeof(InstantiateManager), "Create");
            if (create != null) h.Patch(create, postfix: new HarmonyMethod(typeof(SnesAiHost), nameof(Create_Postfix)));
            var clearEnemies = AccessTools.Method(typeof(BattleStatusControlInfo), "ClearEnemy");
            if (clearEnemies != null) h.Patch(clearEnemies, postfix: new HarmonyMethod(typeof(SnesAiHost), nameof(ClearEnemy_Postfix)));
            // what hits a monster (a mod's counter rules: was it a counterattack, did it take MP): the act as it starts
            BattleActCreation.Observe(h, ObserveAct);
            Ai.EnemyTurnLimit.Lift(h, _ => Active);   // a turn's second act isn't one too many
            var actEnd = AccessTools.Method(typeof(BattleProgressATB), "ActExectionEndDelegate",
                new[] { typeof(BattleUnitData), typeof(bool) });
            if (actEnd != null) h.Patch(actEnd, postfix: new HarmonyMethod(typeof(SnesAiHost), nameof(FinishScriptedAction)));
            // a mod's bosses: HP loss doesn't kill them, their script does (BattleConditionController.UpdateConditionHp
            // is where the PR turns 0 HP into death; it keeps monsters with its own "can't die" flag at 1 HP)
            updateConditionHp = AccessTools.Method(typeof(BattleConditionController), "UpdateConditionHp");
            if (updateConditionHp != null)
                h.Patch(updateConditionHp, prefix: new HarmonyMethod(typeof(SnesAiHost), nameof(UpdateConditionHp_Prefix)));
            StatusTickHooks.RegisterRegen(h, ScriptedDeathRegen, priority: int.MaxValue);
            EventSystemCalls.RegisterExact(h, SoulSaverCheck, SkipRevivalWhileErasing);
            EnemyLives.Provide(LivesLeft);   // a display's extra-lives count (SnesAiHostLives.cs)
            Log(": monsters' turns, counters and deaths run their SNES scripts" + (mod.Data != null ? $" ({mod.Data.Rules.Name} rules)" : ""));
        }

        public static int AiPasses, ActsSeen;   // self-tests: every AI pass (SyncAI) and act (CreateActFunction) seen

        public static void SyncAI_Prefix(BattleAICore __0)
        {
            AiPasses++;
            if (Verbose) Hooks.NoteOnce("ai-sync", () => $"[{Tag}] enemy AI: first AI pass seen (SyncAI; row marker {Marker(__0)})");
        }

        static int battleParty;   // the party InstantiateManager.Create made the battle from

        public static void Create_Postfix(int __0)
        {
            battleSerial++;
            battleParty = __0;
            // plans and kept targets are keyed by unit and act addresses, which a new battle's units and acts
            // reuse: none of the last battle's may reach this one (SnesAiTargets.cs)
            planned.Clear();
            victims.Clear();
            actLines.Clear();
            ClearKept();
        }

        // Native party changes clear the live roster before populating its replacement.
        public static void ClearEnemy_Postfix() => Current = null;

        public static void ViewMes_Prefix(BattleAICore __0, out double? __state)
        {
            __state = null;
            if (!Active || __0 == null) return;
            try
            {
                var staged = BattlePlugManager.Instance()?.BattleActExection?.InStagingBattleActData;
                if (staged != null && actLines.TryGetValue(staged.Pointer, out var entry) &&
                    Owner(Controller(__0))?.Pointer == staged.AttackUnitData?.Pointer)
                {
                    actLines.Remove(staged.Pointer);
                    FileLines(__0, Staging(), entry.Lines);
                }
                var op = __0?.op;
                var ints = op?.iValues;
                var times = op?.rValues;
                if (times?.Length > 0 && D?.ConfirmLines.Count > 0 &&
                    __0.msgExecuteInfos != null && __0.msgExecuteInfos.TryGetValue(Staging(), out var keys) &&
                    keys != null && __0.msgIndex >= 0 && __0.msgIndex < keys.Length &&
                    D.ConfirmLines.Contains(keys[__0.msgIndex]))
                {
                    // A zero message duration waits for confirmation, as the SNES dialogue does.
                    __state = times[0];
                    times[0] = 0;
                }
                if (ints == null || ints.Length != 1 || op.rValues?.Length != 1) return;
                var data = D;
                var enemy = Owner(Controller(__0));
                int prId = enemy?.GetMonster()?.Id ?? 0;
                if (data == null || prId == 0) return;
                int snesId = SnesIdFor(data, prId);
                if (!data.Plugin.Contains(snesId)) return;

                // Older generated ExecMsg rows had one integer. ViewMes fills in the key and sets
                // the first integer, then calls Message.Msg, which also reads the second integer.
                // With messages enabled, the short array throws and ViewMes retries next frame.
                op.iValues = new Il2CppStructArray<int>(new[] { ints[0], 0 });
                Hooks.NoteOnce("enemy-ai-msg-operands", () => $"[{Tag}] enemy AI: repaired legacy battle message operands");
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-msg-operands", e); }
        }

        // A finalizer, so the script keeps its message duration even when ViewMes throws.
        public static void ViewMes_Finalizer(BattleAICore __0, double? __state)
        {
            try
            {
                if (__state is double seconds && __0?.op?.rValues?.Length > 0)
                    __0.op.rValues[0] = seconds;
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-viewmes-duration", e); }
        }

        // Self-tests: what ViewMes hands to the message window.
        public static void ViewMes_Postfix(BattleAICore __0, int __result)
        {
            try
            {
                var sv = __0?.op?.sValues;
                string k = sv != null && sv.Length > 0 ? sv[0] : "";
                // ViewMes runs again while the window shows the line: count it once per turn; and the
                // instruction keeps the last key it showed, so only when the staged act's lines hold it
                if (string.IsNullOrEmpty(k) || !FiledKeys.Contains(k) || (k == LastLine && shownAtTurn == Turns)) return;
                var dic = __0.msgExecuteInfos;
                int st = Staging();
                if (dic == null || !dic.ContainsKey(st) || dic[st] == null || !dic[st].Contains(k)) return;
                LastLine = k;
                shownAtTurn = Turns;
                LinesShown++;
                if (LinesSeen.Count < 200) LinesSeen.Add(k);
                if (Verbose) Log($": battle line {k} shown");
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-viewmes", e); }
        }

        static int Staging()
        {
            try { return BattlePlugManager.Instance()?.BattleActExection?.GetStagingAbilityId() ?? -1; } catch { return -2; }
        }

        // battle lines: the keys this host filed, and which of them the battle's message pass showed
        static readonly HashSet<string> FiledKeys = new HashSet<string>();
        public static int LinesQueued, LinesShown;
        public static readonly List<string> LinesSeen = new List<string>();
        static string LastLine = "";
        static int shownAtTurn = -1;

        static void Filed(List<string> lines)
        {
            if (lines.Count == 0) return;
            FiledKeys.UnionWith(lines);
            LinesQueued += lines.Count;
        }

        static bool Active => Mod != null && Mod.Active;

        static int Marker(BattleAICore bc)
        {
            var iv = bc?.op?.iValues;
            return iv != null && iv.Length > 0 ? iv[0] : 0;
        }

        // the planned targets of the acts a row is about to queue, by the unit that acts (in order)
        static readonly Dictionary<IntPtr, Queue<(int ability, Il2CppReferenceArray<BattleUnitData> targets, List<string> lines)>> planned =
            new Dictionary<IntPtr, Queue<(int, Il2CppReferenceArray<BattleUnitData>, List<string>)>>();
        static readonly Dictionary<IntPtr, (BattleActData Act, List<string> Lines)> actLines =
            new Dictionary<IntPtr, (BattleActData, List<string>)>();

        // the row's operands: the marker (weight 0), then the plan's abilities with their counts, the lines
        static void Rewrite(BattleAICore bc, int marker, List<(int ability, Il2CppReferenceArray<BattleUnitData> targets)> q, List<string> lines, bool counts)
        {
            var ids = new List<int> { marker };
            var weights = new List<double> { 0 };
            foreach (var (ab, _) in q)
            {
                int at = ids.IndexOf(ab, 1);
                if (at > 0 && counts) weights[at] += 1;
                else if (at < 0) { ids.Add(ab); weights.Add(counts ? 1 : 100); }
            }
            var op = bc.op;
            op.iValues = new Il2CppStructArray<int>(ids.ToArray());
            op.rValues = new Il2CppStructArray<double>(weights.ToArray());
            op.sValues = new Il2CppStringArray(lines.ToArray());
            Filed(lines);
        }

        static void Plan(BattleUnitData me, List<(int ability, Il2CppReferenceArray<BattleUnitData> targets)> q,
            List<string> lines = null, List<int> lineEnds = null)
        {
            if (me == null) return;
            var queue = new Queue<(int, Il2CppReferenceArray<BattleUnitData>, List<string>)>();
            bool partition = lines != null && q.Count > 0 && q.Count == lineEnds?.Count &&
                             lineEnds[q.Count - 1] <= lines.Count;
            int start = 0;
            for (int i = 0; i < q.Count; i++)
            {
                var (ability, targets) = q[i];
                List<string> forAct = null;
                if (lines != null)
                {
                    int end = partition && i < q.Count - 1 ? lineEnds[i] : lines.Count;
                    forAct = lines.GetRange(start, end - start);
                    start = end;
                }
                if (targets != null || forAct != null) queue.Enqueue((ability, targets, forAct));
            }
            planned[me.Pointer] = queue;
        }

        // first of the CreateActData prefixes: the act's targets from the plan (a mod's own prefixes, such as
        // a mod's ability scaling, run after this)
        public static void CreateActData_Prefix(ActSelectEnemy __instance, ref int __0, ref Il2CppReferenceArray<BattleUnitData> __1,
            out List<string> __state)
        {
            __state = null;
            try
            {
                var me = __instance?.BattleUnitData;
                if (me == null || !planned.TryGetValue(me.Pointer, out var queue) || queue.Count == 0) return;
                if (queue.Peek().ability != __0)
                {
                    if (Verbose) Log($": CreateActData ability {__0}, plan waits for {queue.Peek().ability}: the PR's own targets");
                    return;
                }
                var act = queue.Dequeue();
                __state = act.lines;
                if (act.targets == null) return;
                __1 = act.targets;
                plannedTargets = __1;   // SnesAiTargets.cs: the act keeps these
                if (Verbose) Log($": CreateActData ability {__0}: the plan's {__1?.Length ?? 0} target(s)");
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-targets", e); }
        }

        public static void CaptureActLines_Postfix(BattleActData __result, List<string> __state)
        {
            if (__result != null && __state != null) actLines[__result.Pointer] = (__result, __state);
        }

        static ActSelectEnemyController Controller(BattleAICore bc) =>
            (getAse?.Invoke(null, new object[] { bc }) as Il2CppInterop.Runtime.InteropTypes.Il2CppObjectBase)?.TryCast<ActSelectEnemyController>();

        // A native battle event can replace the party without starting a new battle. Its new enemies
        // reuse the previous party's IDs, so load their slots and scripts from the replacement party.
        static Fight EnsureFight()
        {
            if (Current != null && fightSerial == battleSerial) return Current;
            var bm = BattlePlugManager.Instance();
            int party = bm?.InstantiateManager?.battleEnemyInstanceData?.monsterParty?.Id ?? battleParty;
            var d = D;
            // (a fight that ended in the middle of somebody's words left some unsaid: they aren't this fight's to wait for)
            LinesShown = LinesQueued;
            var f = new Fight();
            fightSerial = battleSerial;
            Current = f;
            try
            {
                int src = Mod?.PartySource(party) ?? party;
                f.Formation = d != null && d.Formations.TryGetValue(src, out int form) ? form : -1;
                // the cells' SNES slots: the battle's own party (its layout), else its look source's
                f.CellSlots = d != null && (d.PartySlots.TryGetValue(party, out var cs) || d.PartySlots.TryGetValue(src, out cs)) ? cs : null;
                f.Members = d != null && (d.PartyMembers.TryGetValue(party, out var pm) || d.PartyMembers.TryGetValue(src, out pm)) ? pm : null;
                // a fight whose PR routine decides who is on screen: its conditions say who's out, not the formation
                f.PrEntrances = f.Members != null && f.Members.Any(m => m != null && d.PrEntrances.Contains(m[0]));
                if (f.Members != null && !f.PrEntrances)
                    for (int s = 0; s < f.Members.Length; s++)
                        if (f.Members[s] != null && f.Members[s][2] == 0) f.Hidden.Add(s);   // hidden from the start (shown by its script)
                if (d != null && f.Formation < 0 && d.Formations.TryGetValue(party, out int form2)) f.Formation = form2;
                var enemies = new List<BattleEnemyData>();
                foreach (var e in bm.GetEnemyUnits())
                {
                    var ed = e?.TryCast<BattleEnemyData>();
                    if (ed != null) enemies.Add(ed);
                }
                foreach (var ed in enemies.OrderBy(x => x.UniqueId)) Join(f, ed);
                LoadEventBits(f);
                Log($": party {party} (formation {f.Formation}): " +
                    string.Join(", ", f.Slot.Select(kv => $"slot {kv.Value} = monster {f.SnesId[kv.Key]} (unique {kv.Key})")) +
                    (Verbose ? "; PR scripts " + string.Join(", ", enemies.Select(e => $"{e.GetMonster()?.Id}:{e.GetMonster()?.ScriptId}")) : ""));
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-fight", e); }
            return f;
        }

        static void Join(Fight f, BattleEnemyData ed)
        {
            if (f.RetiredWaveUnits.Contains(ed.Pointer) || f.Slot.ContainsKey(ed.UniqueId)) return;
            // the SNES slot of its cell (uniqueId = the party's cell 1-9), else the first free one
            int slot = f.CellSlots != null && ed.UniqueId > 0 && ed.UniqueId < f.CellSlots.Length ? f.CellSlots[ed.UniqueId] : -1;
            if (slot < 0 || f.Slot.ContainsValue(slot))
            {
                slot = -1;
                for (int s = 0; s < 6; s++) if (!f.Slot.ContainsValue(s)) { slot = s; break; }
            }
            if (slot < 0) return;
            var d = D;
            int id = SnesIdFor(d, ed.GetMonster()?.Id ?? 0);
            f.Slot[ed.UniqueId] = slot;
            f.SnesId[ed.UniqueId] = id;
            if (d != null && d.Scripts.TryGetValue(id, out var script)) f.Monsters[ed.UniqueId] = SnesAiMonster.FromScript(script, d.Rules);
        }

        static int SnesIdFor(SnesAiData data, int monsterId) =>
            data != null && data.Copies.TryGetValue(monsterId, out int original) ? original : monsterId - 1;

        // the monster this core runs for (its unit's act-select controller is the core's)
        static BattleEnemyData Owner(ActSelectEnemyController c)
        {
            if (c == null) return null;
            var all = BattlePlugManager.Instance()?.GetEnemyUnits();
            if (all == null) return null;
            foreach (var e in all)
            {
                var ctrl = e?.BattleUnitDataInfo?.ActSelectController;
                if (ctrl != null && ctrl.Pointer == c.Pointer) return e;
            }
            return null;
        }

        static int UnitIndex(BattleUnitData x, BattleUnitData[] units)
        {
            if (x == null) return -1;
            for (int i = 0; i < 10; i++) if (units[i] != null && units[i].Pointer == x.Pointer) return i;
            return -1;
        }

        // battle lines: the PR's own lines (its keys: the game's text in the player's language), else the
        // data's text under keys of the mod's own; shown with the act
        static string[] LineKeys(int message)
        {
            var d = D;
            if (d == null) return Array.Empty<string>();
            if (d.MessageKeys.TryGetValue(message, out var pr) && pr.Length > 0) return pr;
            if (!d.Messages.TryGetValue(message, out var lines) || lines.Length == 0) return Array.Empty<string>();
            var keys = new string[lines.Length];
            for (int i = 0; i < lines.Length; i++)
            {
                keys[i] = $"{Tag.ToUpperInvariant()}_BTL_{message:X2}_{i}";
                Mod.SetText(keys[i], lines[i]);
            }
            return keys;
        }

        // the interpreter's actions -> (ability, targets) acts and battle lines; everything else applied now
        static List<(int ability, Il2CppReferenceArray<BattleUnitData> targets)> Plan(Fight f, SnesAiMonster m, int snesId, int slot,
            List<SnesAiAction> acts, BattleUnitData[] units, List<string> lines, List<SnesAiAction> entries,
            List<int> lineEnds = null)
        {
            var q = new List<(int, Il2CppReferenceArray<BattleUnitData>)>();
            // once a battle event the PR's battle script plays (a mode it reads) starts its scene, the turn's later
            // attacks aren't queued: the scene takes the fight from there (a mod's Vargas: F7 07 then Gale Cut in one
            // turn; the PR's Mash-joins scene already blows the party away, and the queued Gale Cut hung the battle)
            bool prScene = false, formationDeath = false, partyCrosses = false;
            int formationChangeAt = -1;   // how many entries its script gave before its formation change
            int attacksBeforeEnd = 0;
            int exited = 0;
            List<SnesAiAction> afterAttack = null;
            var animations = new HashSet<int>();
            var owner = units[4 + slot]?.TryCast<BattleEnemyData>();
            Dictionary<int, int> attackExits = null;
            if (lineEnds != null && owner != null) D?.AttackExits.TryGetValue(snesId, out attackExits);
            foreach (var a in SnesAi.LastOwnCasts(acts, attack => ActsOnUser(Mod.AbilityFor(snesId, attack))))
            {
                if (prScene && (a.Op == SnesAiOp.Attack || a.Op == SnesAiOp.Item || a.Op == SnesAiOp.Throw || a.Op == SnesAiOp.Command || a.Op == SnesAiOp.Animation))
                {
                    if (Verbose) Log($": monster {snesId}: {a} dropped (after a PR-played battle event)");
                    continue;
                }
                int priorActs = q.Count;
                switch (a.Op)
                {
                    case SnesAiOp.Attack:
                        {
                            int ab = Mod.AbilityFor(snesId, a.Attack);
                            if (ab <= 0) break;
                            afterAttack = null;
                            int targets = a.Targets & ~exited;
                            if (targets == 0 && a.Targets != 0)
                                targets = SnesAi.DefaultTargets(new View(f, units), 4 + slot, a.Attack, m.Rules) & ~exited;
                            q.Add((ab, ActsOnUser(ab) ? OwnTarget(units[4 + slot], targets, units) : TargetsOf(targets, units)));
                            if (attackExits != null && attackExits.TryGetValue(a.Attack, out int exitSlots))
                            {
                                exited |= exitSlots << 8;
                                afterAttack = new List<SnesAiAction>
                                {
                                    new SnesAiAction { Op = SnesAiOp.EntryExit, B1 = 0x04, B2 = 1, B3 = exitSlots }
                                };
                                f.EntriesAfterAttack[(owner.UniqueId, ab)] = afterAttack;
                            }
                            break;
                        }
                    case SnesAiOp.Item:      // F6 00: uses an item (the item's own effect, as Square ported Harvester's Hi-Potion)
                    case SnesAiOp.Throw:     // F6 01: throws a weapon (a hit with its power: Square's 740-756)
                    case SnesAiOp.Command:   // F4: Steal 693, Jump 1391, GP Rain 694 (Capture: Steal)
                        {
                            var d = D;
                            var map = a.Op == SnesAiOp.Item ? d?.ItemUse : a.Op == SnesAiOp.Throw ? d?.Throws : d?.Commands;
                            int key = a.Op == SnesAiOp.Command ? a.Command : a.Attack;
                            if (map != null && map.TryGetValue(key, out int ab) && ab > 0) q.Add((ab, TargetsOf(a.Targets, units)));
                            else if (Seen.Add($"{a.Op}:{key}:{snesId}")) Log($": monster {snesId}: {a} has no PR ability");
                            break;
                        }
                    case SnesAiOp.ChangeVar:
                    case SnesAiOp.ChangeSwitch:
                        ApplyVars(f, m, a);
                        break;
                    case SnesAiOp.Misc:
                        int prev = entries.Count;
                        ApplyMisc(f, slot, a, units[4 + slot], entries, units);
                        if (entries.Count > prev && entries[prev].Op == SnesAiOp.Misc)
                        {
                            q.RemoveAll(x => animations.Contains(x.Item1));   // one act may close the fight: its attack
                            attacksBeforeEnd = q.Count;
                        }
                        break;
                    case SnesAiOp.BattleEvent:
                        BattleEvent(f, snesId, a.B1, units[4 + slot], units);
                        if (D != null && D.EventModes.TryGetValue(snesId, out var evModes) && evModes.ContainsKey(a.B1)) prScene = true;
                        // an event with only talk the PR has no scene for: its lines, as the monster's battle lines
                        else if (D != null && D.EventLines.TryGetValue(snesId, out var evLines) && evLines.TryGetValue(a.B1, out var talk))
                        {
                            lines.AddRange(talk);
                            if (Verbose) Log($": monster {snesId}: battle event {a.B1:x2} -> {talk.Length} line(s) ({string.Join(", ", talk)})");
                        }
                        break;
                    case SnesAiOp.Message:
                        lines.AddRange(LineKeys(a.B1));
                        break;
                    case SnesAiOp.EntryExit:
                        (afterAttack ?? entries).Add(a);
                        break;
                    case SnesAiOp.Animation:
                        if (a.B1 == SnesAi.AnimationPartyRunsPast) partyCrosses = true;   // part of the formation change after it
                        else if (Animate(f, owner, slot, a) is int shown && shown > 0)
                        {
                            animations.Add(shown);
                            q.Add((shown, new Il2CppReferenceArray<BattleUnitData>(new BattleUnitData[] { owner })));
                        }
                        break;
                    case SnesAiOp.ChangeBattle when QueueFormationChange(f, a, units[4 + slot]?.TryCast<BattleEnemyData>(), partyCrosses):
                        formationChangeAt = entries.Count;
                        break;
                    case SnesAiOp.ChangeBattle when D != null && D.FormationDeaths.Contains(snesId):
                        // F2: a formation change the fight's PR battle routine stages after this monster's death
                        // (a mod's Intangir rising as Intangir Z: party 453's sc_b_2000, KingBehemahInBattle, brings
                        // in its second unit). The monster dies the game's way, and the death's own hides are left
                        // to that routine
                        formationDeath = true;
                        var dying = units[4 + slot]?.TryCast<BattleEnemyData>();
                        if (dying != null) f.PendingKill.Add(dying.UniqueId);
                        if (Verbose) Log($": monster {snesId}: formation change {a.B2 | (a.B3 & 0x7F) << 8:x3} -> it dies the game's way (the PR's routine stages the next one)");
                        break;
                    default:
                        if (Seen.Add($"{a.Op}:{snesId}")) Log($": monster {snesId}: {a} not done yet");
                        break;
                }
                if (priorActs < q.Count) lineEnds?.Add(lines.Count);
            }
            if (formationChangeAt >= 0)
            {
                StageFormationChange(f, entries, formationChangeAt);
                entries.Clear();   // the new wave supplies its own initial visibility
            }
            else if (D?.FormationFinalOnly.Contains(snesId) == true &&
                units[4 + slot]?.TryCast<BattleEnemyData>() is BattleEnemyData defeated && f.AtZero.ContainsKey(defeated.UniqueId))
            {
                // A native-turn monster still needs every source death counted, even if the PR raised no final attack.
                f.Erased.Add(defeated.UniqueId);
                f.PendingKill.Add(defeated.UniqueId);
            }
            if (formationDeath)
            {
                int hides = entries.RemoveAll(x => x.B2 != 0 && x.B2 != 2);
                if (Verbose && hides > 0) Log($": monster {snesId}: {hides} hide/kill entries left to the PR's routine (formation change)");
            }
            // a hybrid fight: a battle event the PR's battle script plays (the mode it reads was just set)
            // takes the scene from there, entries and the battle's end included; a monster whose fight the
            // PR's script ends keeps only its other entries
            var data = D;
            if (data != null && entries.Count > 0)
            {
                bool scene = data.EventModes.TryGetValue(snesId, out var modes) && acts.Any(x => x.Op == SnesAiOp.BattleEvent && modes.ContainsKey(x.B1));
                int before = entries.Count;
                if (scene) entries.Clear();
                else
                {
                    if (data.PrEnds.Contains(snesId)) entries.RemoveAll(x => (x.B2 == 1 || x.B2 == 5) && x.B3 == 0xFF);
                    // the fight's PR routine decides who is on screen: only "everyone dies like a boss" stays, and a
                    // member the PR's party doesn't list being brought in (the mod's own: a mod's Shemp in the Dream
                    // Stooges' fight, which the PR's routine knows nothing of; QA 2026-11-21)
                    if (data.PrEntrances.Contains(snesId)) entries.RemoveAll(x => !((x.B2 == 1 || x.B2 == 5) && x.B3 == 0xFF) && !BringsUnlisted(f, x));
                }
                if (Verbose && entries.Count != before) Log($": monster {snesId}: {before - entries.Count} entries/ends left to the PR's battle script");
            }
            if (entries.RemoveAll(x => x.Op == SnesAiOp.Misc) > 0)
            {
                // (asked again while its words still show: the wait goes on from the first time, or it would never be over)
                if (!f.EndBattleRequested) f.EndBattleAt = f.Clock;
                f.EndBattleRequested = true;
                entries.Clear();
                if (attacksBeforeEnd == 1 && units[4 + slot] != null)
                {
                    // FB 02/09 may follow one final action, such as a move that blows the party away.
                    q.RemoveRange(1, q.Count - 1);
                    f.EndingActUser = units[4 + slot].Pointer;
                    f.EndingActAbility = q[0].Item1;
                    f.EndingActUntil = f.Clock + 15;
                    f.EndingActStarted = false;
                    Hold(f, BattlePlugManager.Instance(), 16);
                }
                else q.Clear();
            }
            // ...and none of the turn's battle lines: the scene holds the message window, and the AI's ViewMes showing
            // a line then threw every frame (Last.Interpreter.ErrorFactorBase in Message.Msg: the Deck's log, 11-23)
            if (prScene && lines.Count > 0)
            {
                if (Verbose) Log($": monster {snesId}: {lines.Count} battle line(s) dropped (after a PR-played battle event)");
                lines.Clear();
            }
            return q;
        }

        // an entry (F5 mode 0 restore / 2 show) for slots whose members the PR's party doesn't list (the data's
        // party_members: [SNES id, cell, shown at start, listed])
        static bool BringsUnlisted(Fight f, SnesAiAction x)
        {
            if (x.B2 != 0 && x.B2 != 2 || f.Members == null) return false;
            int mask = x.B3 & 0x3F;
            if (mask == 0) return false;
            for (int s = 0; s < 6; s++)
            {
                if ((mask >> s & 1) == 0) continue;
                var m = s < f.Members.Length ? f.Members[s] : null;
                if (m == null || m.Length < 4 || m[3] != 0) return false;
            }
            return true;
        }

        // a monster dying at 0 HP (its script's FB 0B 07) whose script brings others in: the SNES keeps the battle from
        // ending meanwhile, as Final does for a death's entries (a mod's Larry bringing Shemp in after the other two;
        // without it the fight was won as he died). Before ApplyEntries: a restore with nothing to create lifts it.
        static void HoldForDeathEntries(Fight f, int uid, List<SnesAiAction> entries)
        {
            if (f.PendingKill.Contains(uid) && entries.Any(e => e.B2 == 0 || e.B2 == 2))
                Hold(f, BattlePlugManager.Instance(), 15);
        }

        static string Show(List<(int ability, Il2CppReferenceArray<BattleUnitData> targets)> q) =>
            string.Join(", ", q.Select(x => $"{x.ability}" + (x.targets == null ? "" : $"->{x.targets.Length}")));

        // ---- a turn ---------------------------------------------------------------------------------------
        public static bool LoopAct_Prefix(BattleAICore __0, ref int __result)
        {
            if (Verbose) Hooks.NoteOnce("ai-LoopAct_Prefix", () => $"[{Tag}] enemy AI: first LoopAct row seen (marker {Marker(__0)}, host on {Active})");
            if (!Active || Marker(__0) != MarkTurn) return true;
            try
            {
                var c = Controller(__0);
                // only the pass where the row really acts (BattleAI.LoopAct: the normal flag, its turn)
                if (c != null && c.IsReadyActNormal() && c.GetActTurn() == __0.turnCounter && Turn(__0, c))
                {
                    __0.turnCounter = __0.turnCounter + 1;   // the next row, as Act/LoopAct move on
                    __result = 0;
                    return false;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-turn", e); }
            return true;   // the PR's LoopAct queues what the row now holds
        }

        // the lines an act shows, filed under its ability as the PR's Act does with a row's keys (always, so
        // a line filed for an earlier act of the same ability never shows again: ViewMes reads the act's)
        static void FileLines(BattleAICore bc, int ability, List<string> lines)
        {
            var dic = bc.msgExecuteInfos;
            if (dic == null) return;
            var arr = new Il2CppStringArray(lines.ToArray());
            if (dic.ContainsKey(ability)) dic[ability] = arr; else dic.Add(ability, arr);
            Filed(lines);
        }

        // true: the host handled the turn; false: the row holds several acts for the PR's LoopAct.
        static bool Turn(BattleAICore bc, ActSelectEnemyController c)
        {
            var f = EnsureFight();
            var me = Owner(c);
            var q = new List<(int, Il2CppReferenceArray<BattleUnitData>)>();
            var lines = new List<string>();
            var acts = new List<SnesAiAction>();
            var lineEnds = new List<int>();
            int snesId = -1, slot = 0;
            if (me != null)
            {
                Join(f, me);
                var units = Units();
                int uid = me.UniqueId;
                slot = f.Slot.TryGetValue(uid, out int s) ? s : 0;
                snesId = f.SnesId.TryGetValue(uid, out int sid) ? sid : -1;
                // a boss (from a mod) held at 0 HP whose death script hasn't run yet (no counter pass came: HP lost to Sap or
                // poison, or the turn came first): a mod runs it the moment HP hits 0 (DeathCounterFix), before any
                // turn of its own, so it runs here first; a death it decides takes the turn (the user's Deck,
                // 2026-11-29: Dadaluma "speeds up", his Slim Jim, then died)
                if (f.AtZero.ContainsKey(uid) && !f.ZeroCountered.Contains(uid) && f.Monsters.ContainsKey(uid))
                {
                    f.ZeroCountered.Add(uid);
                    try { DeathScript(f, me, false); }
                    catch (Exception e) { Hooks.WarnOnce("enemy-ai-turn-death-script", e); }
                }
                if (Doomed(f, uid))
                {
                    if (Verbose) Log($" turn: monster {snesId} slot {slot} is dying: an idle turn");
                }
                else if (f.Monsters.TryGetValue(uid, out var m) && !f.Hidden.Contains(slot))
                {
                    acts = SnesAi.RunMain(m, 4 + slot, new View(f, units));
                    if (D.OpeningEvents.TryGetValue(snesId, out var opening) && SnesAi.HasEvent(acts, opening))
                    {
                        // the PR's battle script played this turn as the fight began: only its variables are left of it
                        if (Verbose) Log($": monster {snesId}: its opening turn was the PR's; the next one now");
                        foreach (var a in acts.Where(x => x.Op == SnesAiOp.ChangeVar || x.Op == SnesAiOp.ChangeSwitch)) ApplyVars(f, m, a);
                        acts = SnesAi.RunMain(m, 4 + slot, new View(f, units));
                    }
                    var entries = new List<SnesAiAction>();
                    q = Plan(f, m, snesId, slot, acts, units, lines, entries, lineEnds);
                    if (f.Next?.Source == uid) f.Next.Lines += lines.Count;
                    if (EraseAllIn(entries)) q.Insert(0, (EraseAll, null));
                    else
                    {
                        ApplyEntries(f, slot, snesId, entries);
                        if (entries.Count > 0 && AllGone(f)) q.Insert(0, (EraseAll, null));
                    }
                    // a boss held at 0 HP whose own turn ends the battle (a mod's Ifrit and Shiva: "HP <= 0: end
                    // the battle", FB 02): the erase-all goes through its death as its final attack, as the
                    // counter path does (a held unit's erase-all as a normal act stages and never finishes, and
                    // a fight like theirs only ends by its monsters' final attack: the PR's win check skips them)
                    if (q.Count > 0 && q[0].Item1 == EraseAll && f.AtZero.ContainsKey(uid))
                    {
                        EraseThroughDeath(f, me, false);   // its own turn being chosen: nothing of its waits
                        q.Clear();
                    }
                }
            }
            if (me != null && TakeForcedCast(out var forced)) { q.Clear(); q.Add(forced); lines.Clear(); }   // test only (aicast)
            // Keep the native scheduler attached to a preloaded or temporarily hidden member.
            // Only HiddenTurns runs a retreating member's script. Neither case needs an idle action.
            bool waitingAtZero = me != null && f.AtZero.ContainsKey(me.UniqueId) && D?.ZeroWait.Contains(snesId) == true;
            bool hiddenWithCore = me != null && f.Hidden.Contains(slot) && f.HiddenKeepingCore.Contains(me.UniqueId) &&
                                  (f.HiddenByScript.Contains(slot) || D?.PreloadedParties.Contains(battleParty) == true);
            if (q.Count == 0 && lines.Count == 0 && (waitingAtZero || hiddenWithCore) &&
                c.ActSelect?.TryCast<ActSelectEnemy>() is ActSelectEnemy selector)
            {
                DropWaitingActs(me);
                BattlePlugManager.Instance()?.BattleProgress?.TryCast<BattleProgressATB>()?.ChangeATBGaugeByUnitData(me, 0);
                selector.isReadyActNormal = false;
                c.SetActTurn(bc.turnCounter + 1);
                Turns++;
                LastTurn = $"monster {snesId} slot {slot}: {(hiddenWithCore ? "hidden" : "waiting at 0 HP")}";
                if (Verbose) Log(" turn: " + LastTurn);
                return true;
            }
            if (q.Count == 0) q.Add((Nothing, IdleTarget(me)));   // an idle turn: the PR's own "nothing"
            Turns++;
            LastTurn = $"monster {snesId} slot {slot}: {string.Join("; ", acts)} => {Show(q)}";
            if (Verbose) Log(" turn: " + LastTurn);
            else if (f.Hidden.Count > 0 && hiddenTurnLines < 60)
            {
                // a fight with a member out of sight: its turns logged in players' games too (a session's first 60),
                // so a member that never comes back can be read from a player's log
                hiddenTurnLines++;
                var v = new View(f, Units());
                Log($" turn (hidden slots {string.Join(",", f.Hidden)}; in battle {v.MonstersInBattleMask():x2}, alive {v.MonstersAliveMask():x2}; " +
                    $"battle timer {f.BattleTime:0.0} s): " + LastTurn);
            }
            if (q.Count == 1)
            {
                // planned too, so the act keeps the script's targets (SnesAiTargets.cs): a mod's Chaser's Hyper Beam
                // (status-only Berserk, aimed at a party member by FC 09 44) went at Chaser itself, the PR's own
                // pick for a status ability (the user's Deck, 2026-11-29)
                Plan(me, q);
                c.SetActAbilityNormal(q[0].Item1, q[0].Item2, null);
                FileLines(bc, q[0].Item1, lines);
                return true;
            }
            // LoopAct copies its message list onto every ability. Attach each batch to its
            // own queued act so later abilities don't restart the turn's dialogue.
            Rewrite(bc, MarkTurn, q, new List<string>(), true);
            Plan(me, q, lines.Count > 0 ? lines : null, lineEnds);
            return false;
        }

        // An idle act's "nothing" aims at its monster itself (the PR's pick), but the game's act set-up throws on an
        // untargetable self-target (2026-12-12: a NullReference in BattleActExection.InitPrepareState): the idle act of a
        // monster hidden with its AI core kept, or one whose script made it untargetable in plain sight (FB 07: Air Force
        // launching its bit), aims at a party member instead.
        static Il2CppReferenceArray<BattleUnitData> IdleTarget(BattleUnitData me)
        {
            if (me == null || !HasCondition(me, NotTargetingCondition)) return null;
            foreach (var u in Units())
            {
                if (u?.TryCast<BattlePlayerData>() == null) continue;
                var p = u.BattleUnitDataInfo?.Parameter;
                if (p == null || p.CurrentHP <= 0 || HasCondition(u, NotTargetingCondition)) continue;
                return new Il2CppReferenceArray<BattleUnitData>(new[] { u });
            }
            return null;
        }

        // ---- what hit it ----------------------------------------------------------------------------------
        // the act that's starting: whether it's a counterattack (e.g. those never set off counters) and the
        // monsters' MP before it (MP damage: a mod's FC 05 xx 02)
        static IntPtr actUser;
        static bool actCounter;
        static int actCommand, actAbility, actItem = 0xFF;
        static int actsNoted;
        static readonly Dictionary<int, int> mpBefore = new Dictionary<int, int>();

        static void ObserveAct(BattleActData battleActData)
        {
            if (!Active || battleActData == null) return;
            ActsSeen++;
            actItem = 0xFF;
            try
            {
                actUser = battleActData.AttackUnitData?.Pointer ?? IntPtr.Zero;
                actCounter = battleActData.isCounter;
                actCommand = battleActData.Command?.Id ?? 0;
                var list = battleActData.abilityList;
                var fight = Current;
                if (fight != null && D?.ZeroHpPlayerMoves.Count > 0 && list?.Count == 1)
                    ResolveHeldBossMove(fight, battleActData, list);
                actAbility = list != null && list.Count > 0 && list[0] != null ? list[0].Id : 0;
                if (fight != null && fight.EndBattleRequested && fight.EndingActUser == actUser &&
                    fight.EndingActAbility == actAbility)
                    fight.EndingActStarted = true;
                if (battleActData.CurrentUseType == BattleActData.UseType.Item)
                {
                    var items = battleActData.itemList;
                    int content = items != null && items.Count > 0 ? items[0]?.ContentId ?? 0 : 0;
                    if (content > 0 && D?.Items is int[] itemMap)
                    {
                        int slot = Array.IndexOf(itemMap, content);
                        if (slot >= 0) actItem = slot;
                    }
                }
                // test runs: the first monster acts as the game makes them (a shim's marker here = its row wasn't answered)
                var by = battleActData.AttackUnitData?.TryCast<BattleEnemyData>();
                if (Verbose && by != null && actsNoted < 40)
                {
                    actsNoted++;
                    var ids = new List<int>();
                    if (battleActData.abilityList != null) foreach (var a in battleActData.abilityList) if (a != null) ids.Add(a.Id);
                    var tg = new List<string>();
                    var tu = battleActData.TargetUnitDatas;
                    if (tu != null) foreach (var u in tu)
                        {
                            var te = u?.TryCast<BattleEnemyData>();
                            if (u != null) tg.Add(te != null ? $"monster {te.GetMonster()?.Id}" : "party");
                        }
                    Log($": act by monster {by.GetMonster()?.Id} (unique {by.UniqueId}): abilities [{string.Join(" ", ids)}] on [{string.Join(", ", tg)}]{(battleActData.isCounter ? ", a counter" : "")}");
                }
                mpBefore.Clear();
                var bm = BattlePlugManager.Instance();
                if (bm == null) return;
                foreach (var e in bm.GetEnemyUnits())
                {
                    var p = e?.BattleUnitDataInfo?.Parameter;
                    if (p != null) mpBefore[e.UniqueId] = p.CurrentMP;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-act", e); }
        }

        static void ResolveHeldBossMove(Fight fight, BattleActData act, Il2CppSystem.Collections.Generic.List<Last.Data.Master.Ability> abilities)
        {
            if (act.AttackUnitData?.TryCast<BattlePlayerData>() == null || abilities[0] == null) return;
            var targets = act.TargetUnitDatas;
            if (targets == null || targets.Length != 1 || targets[0]?.TryCast<BattleEnemyData>() is not BattleEnemyData enemy) return;
            int uid = enemy.UniqueId;
            if (!fight.AtZero.ContainsKey(uid) || !fight.SnesId.TryGetValue(uid, out int id) ||
                !D.ZeroHpPlayerMoves.TryGetValue(id, out var moves) || !moves.TryGetValue(abilities[0].Id, out int attack) ||
                !fight.Slot.TryGetValue(uid, out int slot) || !fight.Monsters.TryGetValue(uid, out var monster))
                return;
            var move = Master.Get<Last.Data.Master.Ability>(Mod.AbilityFor(id, attack));
            if (move == null) return;
            var units = Units();
            int who = UnitIndex(act.AttackUnitData, units);
            if (who < 0) return;
            // The command is already committed. The source guarantees this hit, so run its finishing
            // counter before the native effect loader can leave the held boss waiting for a hit callback.
            fight.Retal[slot] = fight.PrevAttacker[slot] = fight.RetalCmdUnit[slot] = who;
            fight.RetalCmd[slot] = SnesCommandOf(act.Command?.Id ?? 0, move.TypeId);
            fight.RetalAtk[slot] = attack;
            fight.RetalItm[slot] = 0xFF;
            fight.RetalElemUnit[slot] = -1;
            fight.RetalElem[slot] = fight.RetalFlags[slot] = 0;
            var response = SnesAi.RunCounter(monster, 4 + slot, CounterView(fight, units, slot, true), false);
            if (!D.EventModes.TryGetValue(id, out var events) ||
                !response.Any(action => action.Op == SnesAiOp.BattleEvent && events.ContainsKey(action.B1))) return;
            Plan(fight, monster, id, slot, response, units, new List<string>(), new List<SnesAiAction>());
            fight.ScriptedPlayerFinish = act.Pointer;
            if (Verbose) Log($": monster {id} held at 0 HP: committed player ability {abilities[0].Id} as SNES attack {attack:x2}");
        }

        // a mod's $327D for a hit: $80 a counterattack, $02 MP damage, $01 melee (physical and row-respecting:
        // Fight / Capture, a monster's Battle; ranged weapons aren't told apart)
        static int HitFlags(BattleEnemyData me, BattleUnitData attacker, int cmd, int attack)
        {
            int flags = 0;
            if (actCounter && attacker != null && attacker.Pointer == actUser) flags |= 0x80;
            var p = me?.BattleUnitDataInfo?.Parameter;
            if (p != null && mpBefore.TryGetValue(me.UniqueId, out int mp) && p.CurrentMP < mp) flags |= 0x02;
            // melee (a mod's AttkBackup, c3 C3F577): physical and respecting the row. A Fight or Capture with
            // only long-range weapons (weapon.csv back_flag: no back-row halving) doesn't respect it: a ranged
            // hit never sets off a melee-only counter (FC 05 xx 01)
            if ((cmd == 0x00 || cmd == 0x06 || attack == 0xEE) && !LongRangeOnly(attacker)) flags |= 0x01;
            return flags;
        }

        // a party member whose every equipped weapon is long-range (bare hands and any short weapon respect the row)
        static bool LongRangeOnly(BattleUnitData attacker)
        {
            var c = attacker?.TryCast<BattlePlayerData>()?.GetOwnedCharacterData();
            if (c?.EquipmentData == null) return false;
            int weapons = 0;
            foreach (var kv in c.EquipmentData)
            {
                var w = kv.Value?.Weapon;
                if (w == null) continue;
                weapons++;
                if (w.BackFlag == 0) return false;
            }
            return weapons > 0;
        }

        // ---- a counter --------------------------------------------------------------------------------------
        public static bool CounterAct_Prefix(BattleAICore __0, ref int __result)
        {
            if (Verbose) Hooks.NoteOnce("ai-CounterAct_Prefix", () => $"[{Tag}] enemy AI: first CounterAct row seen (marker {Marker(__0)}, host on {Active})");
            if (!Active || Marker(__0) != MarkCounter) return true;
            try
            {
                var c = Controller(__0);
                if (c == null || !c.IsReadyActCounter()) return true;
                if (Counter(__0, c)) return true;   // the PR's CounterAct queues it (at the attacker unless self-targeted)
                __result = 0;
                return false;                        // no counterattack (its variables changed all the same)
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-counter", e); return true; }
        }

        static bool Unresponsive(BattleUnitData me) =>
            HasCondition(me, 7) || HasCondition(me, 12) || HasCondition(me, 410) || HasCondition(me, 603) || HasCondition(me, 17) || HasCondition(me, 630);

        static int ReadRetaliation(Fight f, int slot, BattleUnitData[] units, BattleEnemyData me,
            ActSelectEnemyController c, BattleUnitData attacker)
        {
            int who = UnitIndex(attacker, units);
            f.Retal[slot] = who;
            f.PrevAttacker[slot] = who;
            f.RetalCmdUnit[slot] = who;
            int received = c.GetRecevieAbilityId();
            // the act that just hit, when it's the attacker's (it carries its command); else the received ability's type
            bool thisAct = attacker != null && attacker.Pointer == actUser;
            f.RetalCmd[slot] = thisAct ? SnesCommandOf(actCommand, AbilityType(actAbility > 0 ? actAbility : received))
                                       : SnesCommandOf(0, AbilityType(received));
            f.RetalAtk[slot] = SnesAttackOf(received);
            f.RetalItm[slot] = thisAct ? actItem : 0xFF;
            int elem = 0;
            var attrs = c.GetReceiveAttributeIds();
            if (attrs != null)
                foreach (var a in attrs)
                {
                    int bit = Array.IndexOf(ElemAttr, a);
                    if (bit >= 0) elem |= 1 << bit;
                }
            f.RetalElemUnit[slot] = elem != 0 ? who : -1;
            f.RetalElem[slot] = elem;
            f.RetalFlags[slot] = HitFlags(me, attacker, f.RetalCmd[slot], f.RetalAtk[slot]);
            return who;
        }

        static View CounterView(Fight f, BattleUnitData[] units, int slot, bool held)
        {
            // Source death predicates see this slot as dead while the native core waits for its replacement.
            return new View(f, units, held && D.FormationChanges.ContainsKey(f.Formation) ? slot : -1);
        }

        static bool Counter(BattleAICore bc, ActSelectEnemyController c)
        {
            var f = EnsureFight();
            var me = Owner(c);
            if (me == null || IsDead(me)) return false;
            Join(f, me);
            var units = Units();
            int uid = me.UniqueId, slot = f.Slot.TryGetValue(uid, out int s) ? s : 0, snesId = f.SnesId.TryGetValue(uid, out int sid) ? sid : -1;
            if (!f.Monsters.TryGetValue(uid, out var m)) return false;
            if (f.Hidden.Contains(slot)) return false;   // out of the battle (an attack already on its way hit it)
            if (f.ErasingAll)
            {
                if (Verbose) Log($" counter: monster {snesId} slot {slot}: everyone is dying like a boss: no counter");
                return false;
            }
            int who = ReadRetaliation(f, slot, units, me, c, c.GetAttackUnitData() ?? c.GetRecevieUser());
            // Run the forced death counter once per drop to 0 HP. Scripted finishes that wait at 0 HP
            // still need counters from subsequent hits (Vargas only finishes when Sabin lands Pummel).
            bool atZero = f.AtZero.ContainsKey(uid);
            if (atZero && !f.ZeroCountered.Add(uid) && (who < 0 || !D.ZeroWait.Contains(snesId))) return false;
            var acts = SnesAi.RunCounter(m, 4 + slot, CounterView(f, units, slot, atZero), !atZero && Unresponsive(me));
            var lines = new List<string>();
            var entries = new List<SnesAiAction>();
            var q = Plan(f, m, snesId, slot, acts, units, lines, entries);
            if (EraseAllIn(entries)) q.Insert(0, (EraseAll, null));
            else
            {
                if (atZero) HoldForDeathEntries(f, uid, entries);
                ApplyEntries(f, slot, snesId, entries);
                if (entries.Count > 0 && AllGone(f)) q.Insert(0, (EraseAll, null));
            }
            Counters++;
            LastCounter = $"monster {snesId} slot {slot} hit by unit {who} (cmd {f.RetalCmd[slot]:x2}, attack {f.RetalAtk[slot]:x2}, elements {f.RetalElem[slot]:x2}" +
                          (f.RetalItm[slot] != 0xFF ? $", item {f.RetalItm[slot]:x2}" : "") +
                          (f.RetalFlags[slot] != 0 ? $", flags {f.RetalFlags[slot]:x2}" : "") + (atZero ? ", at 0 HP" : "") + $"): {string.Join("; ", acts)} => {Show(q)}";
            if (Verbose) Log(" counter: " + LastCounter);
            if (atZero && q.Count > 0 && q[0].ability == EraseAll) return EraseAfterLines(f, bc, MarkCounter, me, lines);
            // a counter with only a battle line (a mod's Soul Train hit by Suplex: "ACHIEVEMENT UNLOCKED / SUPLEXED A
            // TRAIN", F3 0E): the line rides on the PR's idle act, as an idle turn's does (it was dropped). Not in a
            // fight whose PR battle routine plays scenes (an event mode, its own end or entrances, a 0-HP wait: Ultros
            // at the Lete River, Vargas, Chadarnook): its routine holds the message window there
            var dd = D;
            bool prRoutine = dd == null || dd.EventModes.ContainsKey(snesId) || dd.PrEnds.Contains(snesId) ||
                             dd.PrEntrances.Contains(snesId) || dd.ZeroWait.Contains(snesId);
            // A 0-HP counter that brings monsters in (the SNES's hand-off to a next phase) keeps its lines too.
            bool bringsIn = f.Next?.Source == uid || entries.Any(x => x.Op == SnesAiOp.EntryExit && (x.B2 == 0 || x.B2 == 2));
            if (q.Count == 0 && lines.Count > 0 && (!atZero || bringsIn) && !prRoutine) q.Add((Nothing, IdleTarget(me)));
            if (atZero) EndHeldForFormation(f, me, snesId);
            if (q.Count == 0) return false;
            if (f.Next?.Source == uid) f.Next.Lines += lines.Count;
            var first = new List<(int, Il2CppReferenceArray<BattleUnitData>)> { q[0] };
            Rewrite(bc, MarkCounter, first, lines, false);
            Plan(me, q);
            KeepFollowUps(bc, me, q);
            return true;
        }

        // A counter or death script can queue several acts (a dragon's Polarity then Special, Kaiser's elemental
        // counter then Battle, MagiMaster's Elixir then Wallchange): the SNES performs them all. The PR's
        // CounterAct / FinalAttackAct queue one pick from the row, so the row holds the first and the rest are
        // queued after it, in order, through the same call (SetActAbilityCounter / SetActAbilityFinalAttack),
        // their targets from the plan (CreateActData_Prefix).
        static readonly Dictionary<IntPtr, (BattleUnitData me, List<(int ability, Il2CppReferenceArray<BattleUnitData> targets)> rest)> followUps =
            new Dictionary<IntPtr, (BattleUnitData, List<(int, Il2CppReferenceArray<BattleUnitData>)>)>();

        static void KeepFollowUps(BattleAICore bc, BattleUnitData me, List<(int ability, Il2CppReferenceArray<BattleUnitData> targets)> q)
        {
            var rest = q.Skip(1).Where(x => x.ability > 0 && x.ability != Nothing && x.ability != EraseAll).ToList();
            if (rest.Count > 0) followUps[bc.Pointer] = (me, rest);
            else followUps.Remove(bc.Pointer);
        }

        public static void CounterAct_Postfix(BattleAICore __0) => QueueFollowUps(__0, false);
        public static void FinalAttackAct_Postfix(BattleAICore __0) => QueueFollowUps(__0, true);

        static void QueueFollowUps(BattleAICore bc, bool final)
        {
            try
            {
                if (bc == null || !followUps.TryGetValue(bc.Pointer, out var f)) return;
                followUps.Remove(bc.Pointer);
                // a counter: the PR queued the first only with the monster above 0 HP (CounterAct: CurrentHP < 1 queues nothing)
                if (!final && (f.me?.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0) < 1) return;
                var c = Controller(bc);
                if (c == null) return;
                foreach (var (ab, targets) in f.rest)
                {
                    if (final) c.SetActAbilityFinalAttack(ab, targets);
                    else c.SetActAbilityCounter(ab, targets);
                }
                if (Verbose) Log($" {(final ? "death" : "counter")}: {f.rest.Count} more act(s) queued after the first: {string.Join(" ", f.rest.Select(x => x.ability))}");
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-followups", e); }
        }

        // PR ability -> SNES attack index (the data's map; Battle/Fight -> EE)
        static int SnesAttackOf(int ability)
        {
            var d = D;
            if (d == null || ability <= 0) return 0xFF;
            if (ability == 1) return 0xEE;
            int i = Array.IndexOf(d.Attacks, ability);
            return i >= 0 ? i : 0xFF;
        }

        // ---- a death --------------------------------------------------------------------------------------
        public static bool FinalAttackAct_Prefix(BattleAICore __0, ref int __result)
        {
            if (Verbose) Hooks.NoteOnce("ai-FinalAttackAct_Prefix", () => $"[{Tag}] enemy AI: first FinalAttackAct row seen (marker {Marker(__0)}, host on {Active})");
            if (!Active || Marker(__0) != MarkFinal) return true;
            try
            {
                var c = Controller(__0);
                if (c == null || !c.IsReadyActFinalAttack()) return true;
                if (Final(__0, c)) return true;     // the PR's FinalAttackAct queues it
                __result = 0;
                return false;                       // just dies
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-final", e); return true; }
        }

        static bool Final(BattleAICore bc, ActSelectEnemyController c)
        {
            var f = EnsureFight();
            var me = Owner(c);
            if (me == null) return false;
            Join(f, me);
            var units = Units();
            int uid = me.UniqueId, slot = f.Slot.TryGetValue(uid, out int s) ? s : 0, snesId = f.SnesId.TryGetValue(uid, out int sid) ? sid : -1;
            if (!f.Monsters.TryGetValue(uid, out var m)) return false;
            if (D.FormationFinalOnly.Contains(snesId) && !D.FormationChanges.ContainsKey(f.Formation)) return false;
            if (f.Erased.Contains(uid)) return false;   // "everyone dies like a boss" killed it: no death script
            // a boss (from a mod) held at 0 HP: the PR raises its final-attack flag at 0 HP, but it isn't dying: its
            // counter script runs as it would alive at 0 HP ("if HP <= 0": an extra life, everyone dies like a
            // boss, FB 0B 07), whatever state it's in (found in game 2026-11-19: run as a dying monster, the
            // Guardian's six lives never ran and it sat at 1 HP)
            if (f.EraseOnDeath.Remove(uid))
            {
                // its script ended in "everyone dies like a boss" at 0 HP: the PR's erase-all as its final attack
                Finals++;
                f.EraseAllAt = f.Clock + 12;   // the erase-all plays; anyone still standing after that dies
                LastFinal = $"monster {snesId} slot {slot}: everyone dies like a boss (its script at 0 HP) => {EraseAll}";
                if (Verbose) Log(" death: " + LastFinal);
                var erase = new List<(int, Il2CppReferenceArray<BattleUnitData>)> { (EraseAll, null) };
                Rewrite(bc, MarkFinal, erase, f.EraseLines.Remove(uid, out var said) ? said : new List<string>(), false);
                Plan(me, erase);
                return true;
            }
            if (f.ErasingAll) return false;   // dies with everyone else: no death script of its own
            bool held = f.AtZero.ContainsKey(uid);
            if (held)
            {
                // Hits at 1 HP can be routed through the PR's final-attack pass. A boss waiting for a
                // specific hit must see its actual attacker and ability even after its first 0 HP pass.
                int who = D.ZeroWait.Contains(snesId) && c.IsPrevHit()
                    ? ReadRetaliation(f, slot, units, me, c, c.GetRecevieUser()) : -1;
                if (!f.ZeroCountered.Add(uid) && who < 0) return false;
            }
            var acts = SnesAi.RunCounter(m, 4 + slot, CounterView(f, units, slot, held), !held);
            var lines = new List<string>();
            var entries = new List<SnesAiAction>();
            var q = Plan(f, m, snesId, slot, acts, units, lines, entries);
            // "everyone leaves/dies like a boss" (F5 xx 01/05 FF): the PR's erase-all, which ends the fight
            if (held && EraseAllIn(entries)) return EraseAfterLines(f, bc, MarkFinal, me, lines);
            if (EraseAllIn(entries))
            {
                q.Insert(0, (EraseAll, null));
                if (f.Next == null)
                {
                    StandStill(f, me);
                    f.EraseAllAt = f.Clock + 12;   // anyone still standing after the erase-all dies
                }
            }
            else if (held)
            {
                ApplyEntries(f, slot, snesId, entries);   // alive: now (a restore refills it)
                if (entries.Count > 0 && AllGone(f)) q.Insert(0, (EraseAll, null));
            }
            else if (entries.Count > 0)
            {
                f.Deferred.Add((me, slot, snesId, entries, f.Clock + 2));   // after its death animation
                // a death that brings others in (Chaser's Trappers, a Flan's halves): the SNES keeps the
                // battle from ending meanwhile (its own F5 mode 4, or the shown monsters counting at once)
                if (entries.Any(e => e.B2 == 0 || e.B2 == 2 || e.B2 == 4)) Hold(f, BattlePlugManager.Instance(), 15);
            }
            Finals++;
            LastFinal = $"monster {snesId} slot {slot}{(held ? " (held at 0 HP)" : "")}: {string.Join("; ", acts)} => {Show(q)}";
            if (Verbose) Log(" death: " + LastFinal);
            if (held)
            {
                if (f.Next?.Source == uid)
                {
                    // the hand-off to another formation keeps its lines too: they ride on the PR's idle act
                    if (q.Count == 0 && lines.Count > 0) q.Add((Nothing, IdleTarget(me)));
                    if (q.Count > 0) f.Next.Lines += lines.Count;
                }
                EndHeldForFormation(f, me, snesId);
            }
            if (q.Count == 0) return false;
            var first = new List<(int, Il2CppReferenceArray<BattleUnitData>)> { q[0] };
            Rewrite(bc, MarkFinal, first, lines, false);
            Plan(me, q);
            KeepFollowUps(bc, me, q);
            return true;
        }

        // ---- a mod's bosses at 0 HP ---------------------------------------------------------------------------
        // The PR kills a unit at 0 HP in UpdateConditionHp. A monster the rules say dies only through its
        // script (a mod's boss flag) is held at 1 HP instead, at 0 for its scripts, until its counter script
        // restores it (an extra life: F5 mode 0), ends the fight (F5 xx xx FF), or kills it (FB 0B 07).
        public static bool UpdateConditionHp_Prefix(BattleUnitData __0)
        {
            try
            {
                var d = D;
                // FB 01: an invincible unit takes no damage (the SNES zeroes it): what the hit took goes back
                var fi = Current;
                if (Active && fi != null && __0 != null && fi.Invincible.TryGetValue(__0.Pointer, out int keep))
                {
                    var pi = __0.BattleUnitDataInfo?.Parameter;
                    if (pi != null && pi.CurrentHP < keep) pi.CurrentHP = keep;
                }
                if (!Active || d == null || d.BossDeath.Count == 0 && d.FormationChanges.Count == 0 ||
                    __0?.BattleUnitDataInfo?.Parameter?.CurrentHP > 0) return true;
                return !HoldScriptedDeath(__0?.TryCast<BattleEnemyData>());
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-zero-hp", e); return true; }
        }

        // Poison and Sap can reach 0 HP before the native condition check. Route those losses through
        // the same script state so a tick on the placeholder 1 HP cannot raise a second death.
        internal static bool HoldScriptedDeath(BattleEnemyData ed)
        {
            var d = D;
            var p = ed?.BattleUnitDataInfo?.Parameter;
            if (!Active || d == null || p == null || p.CurrentHP > 0) return false;
            int id = SnesIdFor(d, ed.GetMonster()?.Id ?? 0);
            if (!d.Plugin.Contains(id) || !d.BossDeath.Contains(id) && d.FormationChanges.Count == 0) return false;
            var f = EnsureFight();
            if (!d.BossDeath.Contains(id) && !HoldsFormationDeath(f, id)) return false;
            Join(f, ed);
            int uid = ed.UniqueId;
            if (f.Dying.Contains(uid) || !f.SnesId.TryGetValue(uid, out int slotId) || slotId != id || !f.Monsters.ContainsKey(uid)) return false;
            if (f.ErasingAll && !f.AtZero.ContainsKey(uid)) return false;   // everyone is dying like a boss: it just dies
            p.CurrentHP = 1;
            // A script that hid its unit (F5) owns when it returns, including any timer while hidden.
            if (f.Slot.TryGetValue(uid, out int hs) && f.HiddenByScript.Contains(hs)) return true;
            if (!f.AtZero.ContainsKey(uid))
            {
                f.AtZero[uid] = f.ZeroClock;
                f.ZeroCountered.Remove(uid);
                f.ZeroForced.Remove(uid);
                f.ZeroDropped.Remove(uid);
                if (Verbose) Log($": monster {id} (unique {uid}) at 0 HP: its script decides");
            }
            return true;
        }

        // The native 1 HP is a placeholder while the SNES death counter runs. Regen cannot revive it.
        static int? ScriptedDeathRegen(BattleUnitData unit, int native)
        {
            return Active && Current is Fight f && unit?.TryCast<BattleEnemyData>() is BattleEnemyData enemy &&
                f.AtZero.ContainsKey(enemy.UniqueId) ? 0 : null;
        }

        internal static bool RaiseFinalAttack(BattleEnemyData ed)
        {
            var c = ed?.BattleUnitDataInfo?.ActSelectController?.TryCast<ActSelectEnemyController>();
            if (c == null) return false;
            if (!c.IsReadyActFinalAttack())
                c.ActSelectFinalAttack(new Il2CppReferenceArray<BattleUnitData>(0), ed, global::Last.Systems.HitType.Hit, null, null);
            return c.IsReadyActFinalAttack();
        }

        // the game's own death for a monster its script killed (FB 0B 07), or one held at 0 HP for too long
        // raiseFinal: its final attack raised at 0 HP, before the game's death (the death's act rides on it)
        static void Kill(Fight f, BattleEnemyData ed, string why, bool raiseFinal = false)
        {
            var p = ed?.BattleUnitDataInfo?.Parameter;
            if (p == null) return;
            f.Dying.Add(ed.UniqueId);
            f.AtZero.Remove(ed.UniqueId);
            p.CurrentHP = 0;
            bool raised = false;
            if (raiseFinal)
            {
                try { raised = RaiseFinalAttack(ed); }
                catch (Exception e) { Hooks.WarnOnce("enemy-ai-kill-final", e); }
            }
            try
            {
                var ctrl = BattlePlugManager.Instance()?.BattleConditionController;
                if (ctrl != null && updateConditionHp != null) updateConditionHp.Invoke(ctrl, new object[] { ed });
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-kill", e); }
            if (Verbose) Log($": unique {ed.UniqueId} dies ({why}){(raiseFinal ? (raised ? ", final attack raised" : ", final attack NOT raised") : "")}");
        }

        // a held enemy's counter section run by the host (no AI pass asked for it): variables, entries
        // (a restore) at once, its first act (an attack, or everyone dying like a boss) queued as a counter
        static void DeathScript(Fight f, BattleEnemyData ed, bool dropActs = true)
        {
            int uid = ed.UniqueId;
            if (!f.Monsters.TryGetValue(uid, out var m)) return;
            int slot = f.Slot.TryGetValue(uid, out int s) ? s : 0, snesId = f.SnesId.TryGetValue(uid, out int sid) ? sid : -1;
            var units = Units();
            var acts = SnesAi.RunCounter(m, 4 + slot, CounterView(f, units, slot, true), false);
            var lines = new List<string>();
            var entries = new List<SnesAiAction>();
            var q = Plan(f, m, snesId, slot, acts, units, lines, entries);
            if (EraseAllIn(entries)) q.Insert(0, (EraseAll, null));
            else
            {
                HoldForDeathEntries(f, uid, entries);
                ApplyEntries(f, slot, snesId, entries);
                if (entries.Count > 0 && AllGone(f)) q.Insert(0, (EraseAll, null));
            }
            Counters++;
            LastCounter = $"monster {snesId} slot {slot} at 0 HP, run by the host: {string.Join("; ", acts)} => {Show(q)}";
            if (Verbose) Log(" counter: " + LastCounter);
            EndHeldForFormation(f, ed, snesId);
            // its acts aren't queued (an act queued outside an AI pass never finishes: 2026-11-19); everyone
            // dying like a boss goes through its death (the erase-all as its final attack)
            if (q.Count > 0 && q[0].ability == EraseAll) EraseThroughDeath(f, ed, dropActs, lines, raiseFinal: true);
        }

        // A held boss's "everyone dies like a boss": the PR's erase-all, queued as a counter by a living
        // monster, stages and never finishes (in game 2026-11-19, the Guardian's sixth death); as a final
        // attack it works (a mod's compiled bosses, a mod's deaths). So the boss dies the game's way next frame
        // and its final-attack pass queues the erase-all.
        // lines: what its script showed with the erase-all (a boss's last words at 0 HP), shown with the death's
        // final attack
        // raiseFinal: its kill raises the final attack itself. Only for a death script the host ran (no game pass under
        // way): raised while the game's counter pass for the killing hit was still choosing, the final attack never
        // played and that hit's act never finished, so the fight hung (2026-12-13).
        static void EraseThroughDeath(Fight f, BattleEnemyData ed, bool dropActs = true, List<string> lines = null, bool raiseFinal = false)
        {
            if (ed == null) return;
            if (lines != null && lines.Count > 0) f.EraseLines[ed.UniqueId] = new List<string>(lines);
            f.EraseOnDeath.Add(ed.UniqueId);
            if (raiseFinal) f.RaiseFinalOnKill.Add(ed.UniqueId);
            f.PendingKill.Add(ed.UniqueId);
            if (dropActs) DropWaitingActs(ed);
            StandStill(f, ed);
        }

        // The SNES kills every monster in this one action: the others' waiting turns go now, and nothing of
        // theirs runs until they die with it (ErasingAll: idle turns, no counters, no death scripts).
        static void StandStill(Fight f, BattleEnemyData dying)
        {
            if (f.ErasingAll) return;
            f.ErasingAll = true;
            try
            {
                var bm = BattlePlugManager.Instance();
                if (bm != null)
                foreach (var e in bm.GetEnemyUnits())
                {
                    var other = e?.TryCast<BattleEnemyData>();
                    if (other != null && other.UniqueId != dying.UniqueId && !IsDead(f, other)) DropWaitingActs(other);
                }
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-erase-drop", e); }
            if (Verbose) Log($": unique {dying.UniqueId}: everyone dies like a boss: the other monsters stand still");
        }

        // The PR's battle script brings both Soul Savers back a second after both are down, and doesn't ask whether
        // Wrexsoul's death took them: on a slow machine they stood up again before the win was counted, and the fight
        // went on without him (2026-12-27).
        const string SoulSaverCheck = "ソウルセイバーチェック";
        static int? SkipRevivalWhileErasing(Last.Interpreter.MainCore _) => Active && Current?.ErasingAll == true ? 0 : null;

        // A boss held at 0 HP whose script ends in everyone dying like a boss, with lines before it (a mod's last
        // boss of a dungeon hit by the one command that beats it: its parting words, then the fight ends). Its own
        // final attack came already, when it was first held at 0 HP, so its death raises none to carry them: they
        // ride on this pass's idle act, and its death waits until they've shown (20 s at most).
        static bool EraseAfterLines(Fight f, BattleAICore bc, int marker, BattleEnemyData me, List<string> lines)
        {
            EraseThroughDeath(f, me);
            if (me == null || lines.Count == 0) return false;
            f.LinesBeforeDeath[me.UniqueId] = f.Clock + 20;
            var idle = new List<(int, Il2CppReferenceArray<BattleUnitData>)> { (Nothing, IdleTarget(me)) };
            Rewrite(bc, marker, idle, lines, false);
            Plan(me, idle);
            return true;
        }

        // dies next frame (its script said so, or the game's death is under way): no turn of its own any more
        static bool Doomed(Fight f, int uid) => f.ErasingAll || f.PendingKill.Contains(uid) || f.EraseOnDeath.Contains(uid) || f.Dying.Contains(uid);

        // A mod boss just held at 0 HP, or one its script just doomed, loses the turn it already had waiting, as the
        // game's own death would drop it (BattleUtility.RemoveActReady: the waiting stack, its chant, its gauge; the
        // act playing now and final attacks stay). The death itself comes later (ZeroHpChecks), and without this
        // the waiting act played first (the user's Deck, 2026-11-29: Dadaluma's Slim Jim, "Dadaluma speeds up",
        // then he died).
        static void DropWaitingActs(BattleEnemyData ed)
        {
            try
            {
                int waiting = 0;
                var stack = BattlePlugManager.Instance()?.BattleActExection?.BattleActDataStack;
                if (stack != null)
                    foreach (var a in stack)
                        if (a?.AttackUnitData != null && a.AttackUnitData.Pointer == ed.Pointer) waiting++;
                if (BattleUtility.IsActReady(ed)) BattleUtility.RemoveActReady(ed, true, false, false);   // its gauge too
                else if (waiting > 0) BattlePlugManager.Instance().BattleActExection.RemoveAct(ed, true);
                else return;
                if (Verbose) Log($": unique {ed.UniqueId} at 0 HP or dying: its waiting turn dropped ({waiting} queued)");
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-drop-acts", e); }
        }

        // tests: a monster brought to 0 HP and the game's own death check on it (what a killing hit ends in)
        public static string KnockOut(BattleEnemyData ed)
        {
            var p = ed?.BattleUnitDataInfo?.Parameter;
            var ctrl = BattlePlugManager.Instance()?.BattleConditionController;
            if (p == null || ctrl == null || updateConditionHp == null) return "no unit / condition controller";
            p.CurrentHP = 0;
            updateConditionHp.Invoke(ctrl, new object[] { ed });
            return $"unique {ed.UniqueId}: HP {p.CurrentHP}" + (Current != null && Current.AtZero.ContainsKey(ed.UniqueId) ? " (held at 0 for its script)" : "");
        }

        // tests: every enemy still standing dies the game's way, held bosses too (a test fight that doesn't
        // end by itself, so a run can go on to the next formation)
        public static string KillAllForTest(string why)
        {
            var bm = BattlePlugManager.Instance();
            if (bm == null || !bm.IsBattle()) return "not in battle";
            var f = EnsureFight();
            // The battle's end waits half a second: the game judged it over as soon as the last HP hit 0, before it
            // booked the deaths (its reward list, BattleAddExpPlug.expeditionMonsters), so a rewards check after
            // `endfight` saw EXP 0 and no one defeated (seen in a QA run: the result logged before "dies (endfight)").
            // Any longer hold (F5 mode 4, a death bringing others in) ends with it: RunDeferred lets go at HoldUntil.
            Hold(f, bm, 0);
            f.HoldUntil = f.Clock + 0.5;
            int n = 0;
            foreach (var e in bm.GetEnemyUnits())
            {
                var ed = e?.TryCast<BattleEnemyData>();
                var p = ed?.BattleUnitDataInfo?.Parameter;
                if (ed == null || p == null || (p.CurrentHP <= 0 && !f.AtZero.ContainsKey(ed.UniqueId))) continue;
                f.Erased.Add(ed.UniqueId);   // no death script of its own
                // a boss the PR's battle script ends the fight for (Ultros on the raft): the win check skips him while
                // he has this condition, and without his script nothing else would end it
                if (HasCondition(ed, CombatIneffective)) Lift(bm.EventCommand, ed, CombatIneffective);
                f.Hidden.Remove(f.Slot.TryGetValue(ed.UniqueId, out int s) ? s : -1);
                Kill(f, ed, why);
                n++;
            }
            return $"{n} enemies killed ({why}; the battle may end in 0.5 s)";
        }

        // held too long (a script that never handles 0 HP, or no counter came): a mod would wait for good; a
        // stuck fight is worse, so after a minute of unpaused time (ZeroClock) the game's death takes over
        const double ZeroHpLimit = 60;

        public static void FinishScriptedAction(BattleUnitData __0)
        {
            var fight = Current;
            if (fight == null || __0 == null) return;
            if (fight.EndingActStarted && __0.Pointer == fight.EndingActUser)
                fight.EndingActUntil = 0;
            if (fight.EntriesAfterAttack.Count > 0 && __0.Pointer == actUser &&
                __0.TryCast<BattleEnemyData>() is BattleEnemyData enemy &&
                fight.EntriesAfterAttack.Remove((enemy.UniqueId, actAbility), out var entries) &&
                !fight.ErasingAll && fight.Slot.TryGetValue(enemy.UniqueId, out int slot) &&
                fight.SnesId.TryGetValue(enemy.UniqueId, out int snesId))
                ApplyEntries(fight, slot, snesId, entries);
        }

        static void ZeroHpChecks(Fight f)
        {
            if (f.ScriptedPlayerFinish == IntPtr.Zero && !f.EndBattleRequested && f.AtZero.Count == 0 &&
                f.PendingKill.Count == 0 && f.EraseAllAt <= 0) return;
            var bm = BattlePlugManager.Instance();
            if (bm == null) return;
            if (f.ScriptedPlayerFinish != IntPtr.Zero &&
                bm.BattleEndJugment?.GetEndJugment() == BattleEndJugment.ResultType.ForcedOnSave)
            {
                // The scene has already awarded the result. The native transition waits for the current act,
                // which may still be loading an effect for the hit the SNES counter has already resolved.
                var execution = bm.BattleActExection;
                if (execution?.InStagingBattleActData?.Pointer == f.ScriptedPlayerFinish)
                    execution.Clear();
                f.ScriptedPlayerFinish = IntPtr.Zero;
            }
            if (f.EndBattleRequested)
            {
                if (f.Clock < f.EndingActUntil) return;
                // the turn's battle lines first (a boss's parting words ride on its idle act), for 20 s at most
                if (LinesShown < LinesQueued && f.Clock - f.EndBattleAt < 20) return;
                // FB 02/09 end the encounter. Passing this through an animated F5 final attack can
                // strand the battle if the native counter module never schedules that final attack.
                f.EndBattleRequested = false;
                f.EndingActUser = IntPtr.Zero;
                f.EndingActAbility = 0;
                f.EndingActUntil = 0;
                f.EndingActStarted = false;
                f.EraseAllAt = 0;
                Hold(f, bm, 0);
                f.HoldUntil = f.Clock + 0.5;   // let the native deaths register before judging victory
                foreach (var e in bm.GetEnemyUnits())
                {
                    var ed = e?.TryCast<BattleEnemyData>();
                    if (ed == null || IsDead(f, ed)) continue;
                    f.Erased.Add(ed.UniqueId);
                    Kill(f, ed, "script ended the battle");
                }
                if (Verbose) Log(": script ended the battle (FB 02/09)");
                return;
            }
            // "everyone dies like a boss" whose erase-all never came: the boss's own death may raise no final
            // attack (the PR raised it at 0 HP already, while the boss was held: a party's killing hit), and
            // then the rest stood there for good (the user's Deck, 2026-11-20: a mod's Whelk, the head dead,
            // the shell idling). Each one left dies the game's own way.
            if (f.EraseAllAt > 0 && f.Clock >= f.EraseAllAt)
            {
                f.EraseAllAt = 0;
                foreach (var e in bm.GetEnemyUnits())
                {
                    var ed = e?.TryCast<BattleEnemyData>();
                    var p = ed?.BattleUnitDataInfo?.Parameter;
                    // Zero HP alone can be provisional during a hit. A scripted boss can
                    // return to 1 HP before the game commits its death.
                    if (ed == null || p == null || HasCondition(ed, 5) || f.Dying.Contains(ed.UniqueId)) continue;
                    f.Erased.Add(ed.UniqueId);
                    Log($": unique {ed.UniqueId} dies: everyone dies like a boss (no erase-all came)");
                    Kill(f, ed, "everyone dies like a boss");
                }
            }
            foreach (var e in bm.GetEnemyUnits())
            {
                var ed = e?.TryCast<BattleEnemyData>();
                if (ed == null) continue;
                if (f.PendingKill.Contains(ed.UniqueId) && f.LinesBeforeDeath.TryGetValue(ed.UniqueId, out double until))
                {
                    if (LinesShown < LinesQueued && f.Clock < until) continue;   // its last words first
                    f.LinesBeforeDeath.Remove(ed.UniqueId);
                }
                if (f.PendingKill.Remove(ed.UniqueId))
                {
                    bool erase = f.EraseOnDeath.Contains(ed.UniqueId);
                    // the erase-all rides on its death's final attack, which the game raises from a hit's damage: a
                    // kill with no hit (its counter pass ran its script a second after the hit) raised none, so the rest
                    // died plainly and the fight ended without its death animation (2026-12-13). Raised at 0 HP here,
                    // when the host ran that script (EraseThroughDeath's raiseFinal).
                    bool raise = erase && f.RaiseFinalOnKill.Remove(ed.UniqueId);
                    Kill(f, ed, erase ? "its script at 0 HP: everyone dies like a boss" : "its script: FB 0B 07", raiseFinal: raise);
                    if (erase) f.EraseAllAt = Math.Max(f.EraseAllAt, f.Clock + 2);   // the erase-all, as its final attack
                    continue;
                }
                if (!f.AtZero.TryGetValue(ed.UniqueId, out double since)) continue;
                if (f.Next?.Source == ed.UniqueId) continue;
                var p = ed.BattleUnitDataInfo?.Parameter;
                if (p == null) continue;
                if (p.CurrentHP > 1) { f.AtZero.Remove(ed.UniqueId); continue; }   // healed
                // the turn it had waiting when the hit took it to 0 HP: a mod runs its death script first (at once,
                // as a counter), so that turn never comes if the script kills it; here the script may wait seconds
                // for a counter pass the game doesn't raise for a killing hit (in game 2026-11-29), and the waiting
                // turn played meanwhile (the user's Deck: Dadaluma's Slim Jim, "Dadaluma speeds up", then he died).
                // The frame after the hit (the hit's act still playing), the waiting turn goes, its gauge with it.
                if (f.ZeroDropped.Add(ed.UniqueId)) DropWaitingActs(ed);
                // no counter or final-attack pass ran its death script (HP lost to poison or a counterattack, a
                // sleeping boss, or the PR no longer raising those flags for it): a mod still runs it
                // (c2.asm DeathCounterFix), so the host runs it here and queues its act as a counter
                if (!f.ZeroCountered.Contains(ed.UniqueId) && !f.ZeroForced.Contains(ed.UniqueId) && f.ZeroClock - since > 1.0)
                {
                    // first the game's own counter pass (the act it queues plays out right): its counter
                    // count reset (the PR stops a monster's counters at a maximum) and its ready flag raised
                    f.ZeroForced.Add(ed.UniqueId);
                    try
                    {
                        var c = ed.BattleUnitDataInfo?.ActSelectController?.TryCast<ActSelectEnemyController>();
                        c?.ResetCounterCount();
                        var ase = c?.ActSelect?.TryCast<ActSelectEnemy>();
                        if (ase != null) ase.isReadyActCounter = true;
                        if (Verbose) Log($": unique {ed.UniqueId} at 0 HP without a counter: its counter pass asked for");
                    }
                    catch (Exception ex) { Hooks.WarnOnce("enemy-ai-force-counter", ex); }
                }
                else if (!f.ZeroCountered.Contains(ed.UniqueId) && f.ZeroClock - since > 3.0)
                {
                    f.ZeroCountered.Add(ed.UniqueId);
                    try { DeathScript(f, ed); }
                    catch (Exception ex) { Hooks.WarnOnce("enemy-ai-death-script", ex); }
                }
                bool waits = f.SnesId.TryGetValue(ed.UniqueId, out int zid) && D?.ZeroWait.Contains(zid) == true;
                // FB 07 can intentionally leave a unit at 0 HP until another unit re-enables it.
                if (f.ZeroClock - since > ZeroHpLimit && !waits && !HasCondition(ed, NotTargeting))
                    Kill(f, ed, "held at 0 HP for a minute");
            }
        }
    }
}
