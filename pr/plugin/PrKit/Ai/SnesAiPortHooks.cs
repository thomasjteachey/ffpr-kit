using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Interpreter;

namespace PrKit.Ai
{
    // The PR side of SnesAiPort: Last.* only, the same in every game.
    //  - A turn: the shim's Act row asks the dialect and queues its act the way the PR's Act does (the act-select
    //    controller's normal act, the row's turn counter moved on), several the way its LoopAct does.
    //  - A counter: the CounterAct row is rewritten to the dialect's act and the PR's CounterAct queues it; several are
    //    queued one by one, as several rows would. A fall: the FinalAttackAct row, the same way.
    //  - The acts' targets are the plan's (the act-select's act data, taken in its prefix).
    public static class SnesAiPortHooks
    {
        public static bool Verbose;
        public static int Turns, Counters, Falls, Passes, Taken;
        public static string LastTurn = "none", LastCounter = "none", LastFall = "none";

        static MethodInfo getAse, setNormal, setLoop, setCounter, setFinal;     // setLoop: null in a game without one
        static SnesAiBattle battle;
        static int battleSerial, fightSerial = -1;
        static readonly Dictionary<IntPtr, Queue<SnesAiAct>> planned = new Dictionary<IntPtr, Queue<SnesAiAct>>();

        static void Log(string s) => Kit.Info("[snesai] " + s);

        public static void Patch(Harmony h)
        {
            var t = typeof(Last.Interpreter.Instructions.BattleAI);
            getAse = AccessTools.Method(t, "GetActSelectEnemy") ?? throw new MissingMethodException("BattleAI.GetActSelectEnemy");
            setNormal = AccessTools.Method(typeof(ActSelectEnemyController), "SetActAbilityNormal")
                        ?? throw new MissingMethodException("ActSelectEnemyController.SetActAbilityNormal");
            h.Patch(AccessTools.Method(t, "Act") ?? throw new MissingMethodException("BattleAI.Act"),
                prefix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(Act_Prefix)));
            setLoop = AccessTools.Method(typeof(ActSelectEnemyController), "SetActAbilityLoopAttack");
            setCounter = AccessTools.Method(typeof(ActSelectEnemyController), "SetActAbilityCounter");
            setFinal = AccessTools.Method(typeof(ActSelectEnemyController), "SetActAbilityFinalAttack");
            h.Patch(AccessTools.Method(t, "CounterAct") ?? throw new MissingMethodException("BattleAI.CounterAct"),
                prefix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(CounterAct_Prefix)));
            if (SnesAiPort.Dialect is ISnesAiShim)
            {
                h.Patch(AccessTools.Method(t, "FinalAttackAct") ?? throw new MissingMethodException("BattleAI.FinalAttackAct"),
                    prefix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(FinalAttackAct_Prefix)));
                h.Patch(AccessTools.PropertyGetter(typeof(Last.Data.Master.Monster), "ScriptId") ?? throw new MissingMethodException("Monster.get_ScriptId"),
                    postfix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(ScriptId_Postfix)));
            }
            var sync = AccessTools.Method(t, "SyncAI");
            if (sync != null) h.Patch(sync, prefix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(SyncAI_Prefix)));
            var create = AccessTools.Method(typeof(InstantiateManager), "Create");
            if (create != null) h.Patch(create, prefix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(Create_Prefix)),
                                        postfix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(Create_Postfix)));
            // the act's targets: whichever of the act-select's act builders this game has
            // (those that take the ability id and the target array: CreateActData, or every SetActData, as a counter has its own)
            var builders = typeof(ActSelectEnemy).GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                .Where(m => m.Name == "CreateActData" || m.Name == "SetActData")
                .Where(m =>
                {
                    var ps = m.GetParameters();
                    return ps.Length >= 2 && ps[0].ParameterType == typeof(int) && ps[1].ParameterType == typeof(Il2CppReferenceArray<BattleUnitData>);
                })
                .OrderBy(m => m.Name == "CreateActData" ? 0 : 1).ThenBy(m => m.GetParameters().Length).ToList();
            foreach (var builder in builders.Take(builders.FirstOrDefault()?.Name == "SetActData" ? builders.Count : 1))
                h.Patch(builder, prefix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(ActData_Prefix)) { priority = Priority.First });
            if (builders.Count == 0) Log("no act-data builder to hook: the PR picks the targets");
            // a turn that goes on (SnesAiPlan.Again): the gauge the game empties at an act's end is full again
            var end = AccessTools.Method(typeof(BattleProgressATB), "ActExectionEndDelegate", new[] { typeof(BattleUnitData) });
            if (end != null) h.Patch(end, postfix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(ActEnd_Postfix)));
            else Log("no act end to hook: a turn's further acts come one gauge apart");
            if (!EnemyTurnLimit.Lift(h, m => Snes && m.GetMonster() is { } mon && SnesAiPort.Dialect?.Runs(mon.Id) == true))
                Log("no turn limit to lift: the PR throws a monster's further acts away");
        }

        public static void SyncAI_Prefix() => Passes++;

        // (before: Create itself loads the scripts of the battle's first monsters)
        public static void Create_Prefix()
        {
            fightSnes = CombatRules.Snes;
            standIns.Clear();
            cores.Clear();
        }

        public static void Create_Postfix(int __0)
        {
            battleSerial++;
            planned.Clear();
            goesOn.Clear();
            party = __0;
        }
        static int party;
        static bool fightSnes;      // the rules when this battle was made, before its monsters' scripts load
        static readonly HashSet<int> standIns = new HashSet<int>();     // the monsters that loaded the shim in this battle
        static readonly HashSet<int> cores = new HashSet<int>();        // the scripts that had a turn in it

        // whether the SNES scripts run now: with a shim the battle's own choice, as its scripts are loaded once
        static bool Snes => SnesAiPort.Dialect is ISnesAiShim ? fightSnes : CombatRules.Snes;

        // a monster of the port's loads the shim's script under the SNES rules (ISnesAiShim)
        public static void ScriptId_Postfix(Last.Data.Master.Monster __instance, ref int __result)
        {
            try
            {
                if (SnesAiPort.Dialect is ISnesAiShim shim && fightSnes && SnesAiPort.Dialect.Runs(__instance.Id))
                {
                    __result = shim.Shim;
                    standIns.Add(__instance.Id);
                }
            }
            catch (Exception e) { Hooks.WarnOnce("snesai-script", e); }
        }

        static readonly HashSet<IntPtr> goesOn = new HashSet<IntPtr>();
        const float FullGauge = 100f;

        public static void ActEnd_Postfix(BattleProgressATB __instance, BattleUnitData __0)
        {
            try { if (__0 != null && goesOn.Remove(__0.Pointer)) __instance.ChangeATBGaugeByUnitData(__0, FullGauge); }
            catch (Exception e) { Hooks.WarnOnce("snesai-again", e); }
        }

        // what a plan does beside its act
        static void Beside(SnesAiPlan plan, BattleUnitData me, bool turn)
        {
            foreach (var change in plan.Changes)
            {
                try { SnesAiPort.Changer?.Invoke(me, change); }
                catch (Exception e) { Hooks.WarnOnce("snesai-change-" + change.What, e); }
            }
            if (plan.Song == 0) Last.Management.AudioManager.Instance?.Stop(Last.Management.BgmChannel.Primary, 0.5f);
            else if (plan.Song > 0) Last.Management.AudioManager.Instance?.PlayBgm(plan.Song);
            if (!turn) return;
            if (plan.Again) goesOn.Add(me.Pointer); else goesOn.Remove(me.Pointer);
        }

        // a monster the port gave a SNES script (the dialect's ties): its shim rows are the host's
        static bool Ours(BattleAICore bc, out ActSelectEnemyController c, out BattleEnemyData me)
        {
            me = null;
            c = SnesAiPort.Dialect == null || !Snes ? null : Controller(bc);   // PR rules: the PR's own AI
            if (c == null) return false;
            me = Owner(c);
            var id = me?.GetMonster()?.Id ?? 0;
            return id != 0 && SnesAiPort.Dialect.Runs(id);
        }

        static ActSelectEnemyController Controller(BattleAICore bc) =>
            (getAse?.Invoke(null, new object[] { bc }) as Il2CppInterop.Runtime.InteropTypes.Il2CppObjectBase)?.TryCast<ActSelectEnemyController>();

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

        // ---- the battle as units ----------------------------------------------------------------------------
        static SnesAiBattle Battle()
        {
            if (battle == null || fightSerial != battleSerial)
            {
                fightSerial = battleSerial;
                var bm = BattlePlugManager.Instance();
                battle = new SnesAiBattle
                {
                    Party = bm?.InstantiateManager?.battleEnemyInstanceData?.monsterParty?.Id ?? party,
                    PrMap = Last.Management.UserDataManager.Instance()?.CurrentMapId ?? 0,
                };
                Refresh(battle);
                try { SnesAiPort.Dialect.Start(battle); }
                catch (Exception e) { Hooks.WarnOnce("snesai-start", e); }
                Log($"battle: party {battle.Party}: " + string.Join(", ", battle.Monsters.Select(u => $"slot {u.Slot} = monster {u.PrId} (cell {u.Cell})")));
            }
            else Refresh(battle);
            return battle;
        }

        static void Refresh(SnesAiBattle b)
        {
            var bm = BattlePlugManager.Instance();
            if (bm == null) return;
            var seen = new HashSet<IntPtr>();
            try
            {
                foreach (var p in bm.GetPlayerUnits())
                {
                    var pd = p?.TryCast<BattlePlayerData>();
                    if (pd == null) continue;
                    seen.Add(pd.Pointer);
                    var u = b.Units.FirstOrDefault(x => x.Pr != null && x.Pr.Pointer == pd.Pointer);
                    if (u == null) b.Units.Add(u = new SnesAiUnit { Party = true, Pr = pd });
                    u.Slot = pd.corpsIndex;
                    u.PrId = pd.ownedCharacterData?.characterStatusId ?? 0;
                    u.BackRow = pd.corps?.Id == Last.Defaine.User.CorpsId.Back;
                    Fill(u);
                }
                int next = b.Monsters.Any() ? b.Monsters.Max(x => x.Slot) + 1 : 0;
                foreach (var e in bm.GetEnemyUnits().ToArray().OrderBy(x => x?.UniqueId ?? 0))
                {
                    var ed = e?.TryCast<BattleEnemyData>();
                    if (ed == null) continue;
                    seen.Add(ed.Pointer);
                    var u = b.Units.FirstOrDefault(x => x.Pr != null && x.Pr.Pointer == ed.Pointer);
                    if (u == null) b.Units.Add(u = new SnesAiUnit { Party = false, Pr = ed, Slot = next++, Cell = ed.UniqueId });
                    u.PrId = ed.GetMonster()?.Id ?? u.PrId;     // a form it takes is another monster
                    Fill(u);
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("snesai-units", ex); }
            foreach (var u in b.Units) if (u.Pr == null || !seen.Contains(u.Pr.Pointer)) { u.Present = false; u.Alive = false; }
        }

        static void Fill(SnesAiUnit u)
        {
            var p = u.Pr?.BattleUnitDataInfo?.Parameter;
            u.Conditions.Clear();
            if (p == null) { u.Alive = u.Present = false; return; }
            var list = p.CurrentConditionList;
            if (list != null) foreach (var c in list) if (c != null) u.Conditions.Add((int)c.ConditionType);
            u.Hp = p.CurrentHP;
            u.MaxHp = p.ConfirmedMaxHp();
            u.Mp = p.CurrentMP;
            u.Level = p.ConfirmedLevel();
            // UnableFight (5) and Mineralization (11): out, as the games' own AIs read them
            u.Alive = u.Hp > 0 && !u.Has(5) && !u.Has(11);
            u.Present = true;
        }

        static SnesAiUnit UnitOf(SnesAiBattle b, BattleUnitData x) =>
            x == null ? null : b.Units.FirstOrDefault(u => u.Pr != null && u.Pr.Pointer == x.Pointer);

        static Il2CppReferenceArray<BattleUnitData> Targets(SnesAiAct a)
        {
            if (a?.Targets == null || a.Targets.Count == 0) return null;
            var l = a.Targets.Where(t => t.Pr != null).Select(t => t.Pr).ToArray();
            return l.Length == 0 ? null : new Il2CppReferenceArray<BattleUnitData>(l);
        }

        // the PR shows an act's lines by its ability
        static void FileLines(BattleAICore bc, SnesAiPlan plan)
        {
            var dic = bc.msgExecuteInfos;
            if (dic == null) return;
            foreach (var g in plan.Acts.Select((a, k) => (a.Ability, Lines: plan.LinesOf(k))).GroupBy(x => x.Ability))
            {
                var arr = new Il2CppStringArray(g.SelectMany(x => x.Lines).ToArray());
                if (dic.ContainsKey(g.Key)) dic[g.Key] = arr; else dic.Add(g.Key, arr);
            }
        }

        // a plan's acts by one of the act-select controller's setters, with their targets and lines
        static void Queue(BattleAICore bc, ActSelectEnemyController c, BattleEnemyData me, SnesAiPlan plan, MethodInfo set)
        {
            planned[me.Pointer] = new Queue<SnesAiAct>(plan.Acts);
            foreach (var act in plan.Acts)
            {
                var args = new object[set.GetParameters().Length];
                args[0] = act.Ability;
                args[1] = Targets(act);
                set.Invoke(c, args);
            }
            FileLines(bc, plan);
        }

        static SnesAiHit HitOn(SnesAiBattle b, ActSelectEnemyController c) => new SnesAiHit
        {
            Attacker = UnitOf(b, c.GetRecevieUser()),
            Ability = c.GetRecevieAbilityId(),
            Item = c.GetRecevieItemId(),
            Elements = SnesAiPort.Dialect.ReadsHitElements ? c.GetReceiveAttributeIds()?.ToArray()?.ToArray() : null,
            Damaged = c.IsDamaged(),
        };

        // ---- a turn ------------------------------------------------------------------------------------------
        public static bool Act_Prefix(BattleAICore __0, ref int __result)
        {
            try
            {
                if (!Ours(__0, out var c, out var me)) return true;
                if (!c.IsReadyActNormal() || c.GetActTurn() != __0.turnCounter) return true;
                var b = Battle();
                var self = UnitOf(b, me);
                if (self == null) return true;
                b.Turns++;
                if (cores.Add(__0.coreID) && SnesAiPort.Dialect is ISnesAiShim && !standIns.Contains(self.PrId))
                    Log($"error: {self} runs the remaster's script under the SNES rules");
                var plan = SnesAiPort.Dialect.Turn(b, self) ?? new SnesAiPlan();
                Turns++;
                LastTurn = $"{self}: {plan}";
                if (Verbose) Log("turn " + LastTurn);
                Beside(plan, me, true);
                if (plan.Acts.Count == 0) return true;   // the row's own operands (the shim's idle act)
                if (setLoop == null && plan.Acts.Count > 1) plan.Acts.RemoveRange(1, plan.Acts.Count - 1);
                Queue(__0, c, me, plan, plan.Acts.Count > 1 ? setLoop : setNormal);
                __0.turnCounter = __0.turnCounter + 1;
                __result = 0;
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("snesai-turn", e); }
            return true;
        }

        // ---- a counter ---------------------------------------------------------------------------------------
        public static bool CounterAct_Prefix(BattleAICore __0, ref int __result)
        {
            try
            {
                if (!Ours(__0, out var c, out var me)) return true;
                if (!c.IsReadyActCounter()) return true;
                var b = Battle();
                var self = UnitOf(b, me);
                if (self == null || !self.Alive) { __result = 0; return false; }
                var hit = HitOn(b, c);
                b.Counters++;
                var plan = SnesAiPort.Dialect.Counter(b, self, hit);
                Counters++;
                LastCounter = $"{self} hit by {hit.Attacker?.ToString() ?? "?"} (ability {hit.Ability}, item {hit.Item}): {plan?.ToString() ?? "none"}";
                if (Verbose) Log("counter " + LastCounter);
                if (plan == null || plan.Acts.Count == 0) { __result = 0; return false; }
                Beside(plan, me, false);
                if (plan.Acts.Count > 1) { Queue(__0, c, me, plan, setCounter); __result = 0; return false; }
                var act = plan.Acts[0];
                var op = __0.op;
                op.iValues = new Il2CppStructArray<int>(new[] { act.Ability });
                op.rValues = new Il2CppStructArray<double>(new[] { 100.0 });
                op.sValues = new Il2CppStringArray(plan.LinesOf(0).ToArray());
                var targets = Targets(act);
                if (targets != null) planned[me.Pointer] = new Queue<SnesAiAct>(new[] { act });
                return true;   // the PR's CounterAct queues the rewritten row
            }
            catch (Exception e) { Hooks.WarnOnce("snesai-counter", e); return true; }
        }

        // ---- its fall ----------------------------------------------------------------------------------------
        public static bool FinalAttackAct_Prefix(BattleAICore __0, ref int __result)
        {
            try
            {
                if (!Ours(__0, out var c, out var me)) return true;
                if (!c.IsReadyActFinalAttack()) return true;
                __result = 0;
                var b = Battle();
                var self = UnitOf(b, me);
                if (self == null || self.Hp > 0) return false;
                var hit = HitOn(b, c);
                var plan = SnesAiPort.Dialect.Counter(b, self, hit);
                Falls++;
                LastFall = $"{self} felled by {hit.Attacker?.ToString() ?? "?"} (ability {hit.Ability}, item {hit.Item}): {plan?.ToString() ?? "none"}";
                if (Verbose) Log("fall " + LastFall);
                if (plan != null && plan.Acts.Count > 0) Queue(__0, c, me, plan, setFinal);
            }
            catch (Exception e) { Hooks.WarnOnce("snesai-fall", e); }
            return false;
        }

        // the act's targets from the plan (first prefix: a plugin's own run after); the game takes a planned act here
        public static void ActData_Prefix(ActSelectEnemy __instance, ref int __0, ref Il2CppReferenceArray<BattleUnitData> __1)
        {
            try
            {
                if (planned.Count == 0) return;
                var me = __instance?.BattleUnitData;
                if (me == null || !planned.TryGetValue(me.Pointer, out var q) || q.Count == 0) return;
                string who = Verbose ? battle?.Units.FirstOrDefault(u => u.Pr != null && u.Pr.Pointer == me.Pointer)?.ToString() : null;
                if (q.Peek().Ability != __0)
                {
                    if (Verbose) Log($"act {who}: {__0}, not planned");
                    return;
                }
                var act = q.Dequeue();
                Taken++;
                if (Verbose) Log($"act {who}: {act}");
                var t = Targets(act);
                if (t != null) __1 = t;
            }
            catch (Exception e) { Hooks.WarnOnce("snesai-targets", e); }
        }
    }
}
