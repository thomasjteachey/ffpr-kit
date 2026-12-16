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
    // The PR side of SnesAiPort: Last.* only, the same in every game. A turn: the marked Act row asks the dialect and
    // queues its first act the way the PR's Act does (the act-select controller's normal act, the row's turn counter
    // moved on); a counter: the marked CounterAct row is rewritten to the dialect's act and the PR's CounterAct queues
    // it. The act's targets are the plan's (the act-select's act data, taken in its prefix).
    public static class SnesAiPortHooks
    {
        public static bool Verbose;
        public static int Turns, Counters, Passes;
        public static string LastTurn = "none", LastCounter = "none";

        static MethodInfo getAse, setNormal;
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
            h.Patch(AccessTools.Method(t, "CounterAct") ?? throw new MissingMethodException("BattleAI.CounterAct"),
                prefix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(CounterAct_Prefix)));
            var sync = AccessTools.Method(t, "SyncAI");
            if (sync != null) h.Patch(sync, prefix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(SyncAI_Prefix)));
            var create = AccessTools.Method(typeof(InstantiateManager), "Create");
            if (create != null) h.Patch(create, postfix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(Create_Postfix)));
            // the act's targets: whichever of the act-select's act builders this game has
            // (overloads: the one taking the ability id and the target array)
            var builder = typeof(ActSelectEnemy).GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                .Where(m => m.Name == "CreateActData" || m.Name == "SetActData")
                .Where(m =>
                {
                    var ps = m.GetParameters();
                    return ps.Length >= 2 && ps[0].ParameterType == typeof(int) && ps[1].ParameterType == typeof(Il2CppReferenceArray<BattleUnitData>);
                })
                .OrderBy(m => m.Name == "CreateActData" ? 0 : 1).ThenBy(m => m.GetParameters().Length).FirstOrDefault();
            if (builder != null)
                h.Patch(builder, prefix: new HarmonyMethod(typeof(SnesAiPortHooks), nameof(ActData_Prefix)) { priority = Priority.First });
            else Log("no act-data builder to hook: the PR picks the targets");
        }

        public static void SyncAI_Prefix() => Passes++;

        public static void Create_Postfix(int __0)
        {
            battleSerial++;
            planned.Clear();
            party = __0;
        }
        static int party;

        // a monster the port gave a SNES script (the dialect's ties): its shim rows are the host's
        static bool Ours(BattleAICore bc, out ActSelectEnemyController c, out BattleEnemyData me)
        {
            me = null;
            c = SnesAiPort.Dialect == null || !CombatRules.Snes ? null : Controller(bc);   // PR rules: the PR's own AI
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
                    Fill(u);
                }
                int next = b.Monsters.Any() ? b.Monsters.Max(x => x.Slot) + 1 : 0;
                foreach (var e in bm.GetEnemyUnits().ToArray().OrderBy(x => x?.UniqueId ?? 0))
                {
                    var ed = e?.TryCast<BattleEnemyData>();
                    if (ed == null) continue;
                    seen.Add(ed.Pointer);
                    var u = b.Units.FirstOrDefault(x => x.Pr != null && x.Pr.Pointer == ed.Pointer);
                    if (u == null) b.Units.Add(u = new SnesAiUnit { Party = false, Pr = ed, Slot = next++, Cell = ed.UniqueId, PrId = ed.GetMonster()?.Id ?? 0 });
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

        static void FileLines(BattleAICore bc, int ability, List<string> lines)
        {
            var dic = bc.msgExecuteInfos;
            if (dic == null) return;
            var arr = new Il2CppStringArray(lines.ToArray());
            if (dic.ContainsKey(ability)) dic[ability] = arr; else dic.Add(ability, arr);
        }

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
                var plan = SnesAiPort.Dialect.Turn(b, self) ?? new SnesAiPlan();
                Turns++;
                LastTurn = $"{self}: {plan}";
                if (Verbose) Log("turn " + LastTurn);
                if (plan.Acts.Count == 0) return true;   // the row's own operands (the shim's idle act)
                var act = plan.Acts[0];
                var targets = Targets(act);
                var q = new Queue<SnesAiAct>();
                if (targets != null) q.Enqueue(act);
                planned[me.Pointer] = q;
                var ps = setNormal.GetParameters();
                var args = new object[ps.Length];
                args[0] = act.Ability;
                args[1] = targets;
                setNormal.Invoke(c, args);
                FileLines(__0, act.Ability, plan.Lines);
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
                var hit = new SnesAiHit
                {
                    Attacker = UnitOf(b, c.GetRecevieUser()),
                    Ability = c.GetRecevieAbilityId(),
                    Item = c.GetRecevieItemId(),
                    Damaged = c.IsDamaged(),
                };
                b.Counters++;
                var plan = SnesAiPort.Dialect.Counter(b, self, hit);
                Counters++;
                LastCounter = $"{self} hit by {hit.Attacker?.ToString() ?? "?"} (ability {hit.Ability}, item {hit.Item}): {plan?.ToString() ?? "none"}";
                if (Verbose) Log("counter " + LastCounter);
                if (plan == null || plan.Acts.Count == 0) { __result = 0; return false; }
                var act = plan.Acts[0];
                var op = __0.op;
                op.iValues = new Il2CppStructArray<int>(new[] { act.Ability });
                op.rValues = new Il2CppStructArray<double>(new[] { 100.0 });
                op.sValues = new Il2CppStringArray(plan.Lines.ToArray());
                var targets = Targets(act);
                if (targets != null) planned[me.Pointer] = new Queue<SnesAiAct>(new[] { act });
                return true;   // the PR's CounterAct queues the rewritten row
            }
            catch (Exception e) { Hooks.WarnOnce("snesai-counter", e); return true; }
        }

        // the act's targets from the plan (first prefix: a plugin's own run after)
        public static void ActData_Prefix(ActSelectEnemy __instance, ref int __0, ref Il2CppReferenceArray<BattleUnitData> __1)
        {
            try
            {
                if (planned.Count == 0) return;
                var me = __instance?.BattleUnitData;
                if (me == null || !planned.TryGetValue(me.Pointer, out var q) || q.Count == 0 || q.Peek().Ability != __0) return;
                var t = Targets(q.Dequeue());
                if (t != null) __1 = t;
            }
            catch (Exception e) { Hooks.WarnOnce("snesai-targets", e); }
        }
    }
}
