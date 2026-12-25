using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Data;
using Last.Data.Master;
using Last.Defaine.Master;
using ForcedMissPolicy = System.Func<Last.Data.CharacterParameterBase, Last.Data.CharacterParameterBase, Last.Data.Master.Condition, bool, bool?>;
using AttemptObserver = System.Action<Last.Data.CharacterParameterBase, Last.Data.CharacterParameterBase, Last.Data.Master.Condition, int, string>;
using ChangeObserver = System.Action<Last.Battle.BattleUnitData, Last.Data.CharacterParameterBase, Last.Data.Master.Condition, int, int, int, int>;

namespace PrKit.Ff6
{
    // How one condition fared in a status attempt. The values are ints so source-built copies of the kit share one dispatcher.
    public static class StatusOutcome
    {
        public const int Landed = 0, AlreadyPresent = 1, ForcedMiss = 2, Resisted = 3, RolledOut = 4, Redirected = 5;

        public static string Name(int outcome) => outcome switch
        {
            Landed => "landed", AlreadyPresent => "already present", ForcedMiss => "forced miss",
            Resisted => "resisted", RolledOut => "rolled out", Redirected => "redirected", _ => "outcome " + outcome,
        };
    }

    // The native boundary that changed a unit's condition list. Unknown means a change found by the per-frame sweep.
    public static class StatusReason
    {
        public const int Unknown = 0, Attempt = 1, Cure = 2, Forced = 3, Triggered = 4, NaturalEnd = 5, BattleEnd = 6;

        public static string Name(int reason) => reason switch
        {
            Unknown => "unknown", Attempt => "attempt", Cure => "cure", Forced => "forced", Triggered => "triggered",
            NaturalEnd => "natural end", BattleEnd => "battle end", _ => "reason " + reason,
        };
    }

    public readonly record struct StatusCheck(CharacterParameterBase Attacker, CharacterParameterBase Target,
        Condition Condition, bool NativeForced);

    public readonly record struct StatusAttempt(CharacterParameterBase Attacker, CharacterParameterBase Target,
        Condition Condition, int Outcome, string ForcedBy)
    {
        public bool Landed => Outcome == StatusOutcome.Landed;
    }

    // Before and After count copies of the condition in the list. Detail is the until type for Triggered and NaturalEnd.
    public readonly record struct StatusChange(BattleUnitData Unit, CharacterParameterBase Parameter, Condition Condition,
        int Before, int After, int Reason, int Detail)
    {
        public bool Entered => Before == 0 && After > 0;
        public bool Left => Before > 0 && After == 0;
    }

    public static class StatusChanges
    {
        public const string Native = "native", Unregistered = "unregistered";

        // Whether a status can't touch the target: the engine's own test (its resistance table answers 1). Forced adds
        // (BattleConditionController.InterruptAddCondition) skip that test, so a caller that means to respect immunity
        // asks here first.
        public static bool Immune(CharacterParameterBase target, Last.Defaine.ConditionType type)
        {
            var resisted = target?.ConfirmedResistanceCondtionList();
            if (resisted == null) return false;
            foreach (var row in resisted)
                if (row.Value == 1 && Master.Get<Condition>(row.Key)?.ConditionType == (int)type) return true;
            return false;
        }
        const string Key = "pr.ff6.status-changes.v1";
        static readonly HashSet<(string Kind, Delegate Caller)> registered = new HashSet<(string, Delegate)>();

        // FF6's forced-miss check (AddConditionFunctionSerial.CheckForceMissCondition) after earlier prefixes.
        // Return null to abstain, true to force a miss, or false to clear a native forced miss. The highest
        // priority decision wins, and a forced miss wins at equal priority. Every policy sees the same native value.
        public static bool RegisterForcedMiss(Harmony h, string name, Func<StatusCheck, bool?> decide, int priority = 0)
        {
            if (decide == null) throw new ArgumentNullException(nameof(decide));
            ForcedMissPolicy shared = (attacker, target, condition, native) => decide(new StatusCheck(attacker, target, condition, native));
            return Subscribe(h, "forced-miss:" + (string.IsNullOrEmpty(name) ? decide.Method.Name : name), priority, shared, decide);
        }

        // One report per condition considered by AddConditionFunction.Calc or AddConditionMultiFunction.Calc.
        public static bool ObserveAttempts(Harmony h, Action<StatusAttempt> observer)
        {
            if (observer == null) throw new ArgumentNullException(nameof(observer));
            AttemptObserver shared = (attacker, target, condition, outcome, by) =>
                observer(new StatusAttempt(attacker, target, condition, outcome, by));
            return Subscribe(h, "attempt", 0, shared, observer);
        }

        // Changes to a battle unit's CurrentConditionList, reported when the native boundary that made them returns.
        public static bool Observe(Harmony h, Action<StatusChange> observer)
        {
            if (observer == null) throw new ArgumentNullException(nameof(observer));
            ChangeObserver shared = (unit, parameter, condition, before, after, reason, detail) =>
                observer(new StatusChange(unit, parameter, condition, before, after, reason, detail));
            return Subscribe(h, "change", 0, shared, observer);
        }

        static bool Subscribe(Harmony h, string kind, int priority, Delegate shared, Delegate caller)
        {
            if (h == null) throw new ArgumentNullException(nameof(h));
            if (!Game.Is(PrGame.FF6)) return false;
            var domain = AppDomain.CurrentDomain;
            lock (domain)
            {
                if (registered.Contains((kind, caller))) return true;
                if (domain.GetData(Key) is not Func<Harmony, string, int, Delegate, bool> subscribe)
                {
                    subscribe = Engine.Subscribe;
                    domain.SetData(Key, subscribe);
                }
                if (!subscribe(h, kind, priority, shared)) return false;
                registered.Add((kind, caller));
                return true;
            }
        }

        // The installed copy's state. Only the copy that first published the subscription delegate uses it.
        static class Engine
        {
            internal static readonly List<(int Priority, string Name, ForcedMissPolicy Decide)> Policies = new List<(int, string, ForcedMissPolicy)>();
            internal static readonly List<AttemptObserver> Attempts = new List<AttemptObserver>();
            internal static readonly List<ChangeObserver> Changes = new List<ChangeObserver>();
            static bool? missHooks, attemptHooks, changeHooks;

            internal static bool Subscribe(Harmony h, string kind, int priority, Delegate d)
            {
                if (kind.StartsWith("forced-miss:", StringComparison.Ordinal) && d is ForcedMissPolicy policy)
                {
                    if (!Install(ref missHooks, h, "FF6 status forced miss", g =>
                        g.Add(typeof(Serial.FF6.Battle.AddConditionFunctionSerial), "CheckForceMissCondition",
                              postfix: nameof(Hooks_.DecideMiss), priority: Priority.First))) return false;
                    int index = Policies.FindIndex(p => p.Priority < priority);
                    Policies.Insert(index < 0 ? Policies.Count : index, (priority, kind.Substring(12), policy));
                    return true;
                }
                if (kind == "attempt" && d is AttemptObserver attempt)
                {
                    var calc = new[] { typeof(CharacterParameterBase), typeof(CharacterParameterBase), typeof(Ability), typeof(Last.Data.User.OwnedItemData) };
                    if (!Install(ref attemptHooks, h, "FF6 status attempts", g => g
                        .Add(typeof(AddConditionFunction), "Calc", prefix: nameof(Hooks_.CalcStart), postfix: nameof(Hooks_.CalcSingleEnd), args: calc)
                        .Add(typeof(AddConditionMultiFunction), "Calc", prefix: nameof(Hooks_.CalcStart), postfix: nameof(Hooks_.CalcMultiEnd), args: calc)
                        .Add(typeof(CharacterParameterBase), "IsAddable", postfix: nameof(Hooks_.AfterAddable))
                        .Add(typeof(Serial.FF6.Battle.AddConditionFunctionSerial), "CheckForceMissCondition",
                             postfix: nameof(Hooks_.AfterMiss), priority: Priority.Last)
                        .Add(typeof(AddConditionFunction), "ResistanceConditionList", postfix: nameof(Hooks_.AfterResistance))
                        .Add(typeof(AddConditionMultiFunction), "ResistanceConditionList", postfix: nameof(Hooks_.AfterResistance))))
                        return false;
                    Attempts.Add(attempt);
                    return true;
                }
                if (kind == "change" && d is ChangeObserver change)
                {
                    var unitType = new[] { typeof(BattleUnitData), typeof(Last.Defaine.ConditionType) };
                    var unitId = new[] { typeof(BattleUnitData), typeof(int) };
                    if (!Install(ref changeHooks, h, "FF6 status changes", g => g
                        .Add(typeof(AddConditionFunction), "UpdateParameter", prefix: nameof(Hooks_.ApplyStart), postfix: nameof(Hooks_.ScopeEnd))
                        .Add(typeof(AddConditionMultiFunction), "UpdateParameter", prefix: nameof(Hooks_.ApplyStart), postfix: nameof(Hooks_.ScopeEnd))
                        .Add(typeof(RecoveryConditionFunction), "UpdateParameter", prefix: nameof(Hooks_.CureStart), postfix: nameof(Hooks_.ScopeEnd))
                        .Add(typeof(RecoveryConditionMultiFunction), "UpdateParameter", prefix: nameof(Hooks_.CureStart), postfix: nameof(Hooks_.ScopeEnd))
                        .Add(typeof(BattleConditionController), "InterruptAddCondition", prefix: nameof(Hooks_.ForcedStart), postfix: nameof(Hooks_.ScopeEnd), args: unitType)
                        .Add(typeof(BattleConditionController), "InterruptAddCondition", prefix: nameof(Hooks_.ForcedStart), postfix: nameof(Hooks_.ScopeEnd), args: unitId)
                        .Add(typeof(BattleConditionController), "InterruptRemoveCondition", prefix: nameof(Hooks_.ForcedStart), postfix: nameof(Hooks_.ScopeEnd), args: unitType)
                        .Add(typeof(BattleConditionController), "InterruptRemoveCondition", prefix: nameof(Hooks_.ForcedStart), postfix: nameof(Hooks_.ScopeEnd), args: unitId)
                        .Add(typeof(BattleConditionController), "Recovery", prefix: nameof(Hooks_.TriggeredStart), postfix: nameof(Hooks_.ScopeEnd))
                        .Add(typeof(BattleConditionFunction), "Recovery", prefix: nameof(Hooks_.FunctionRecoveryStart), postfix: nameof(Hooks_.ScopeEnd))
                        .Add(typeof(BattleConditionFunction), "NaturalRemove", prefix: nameof(Hooks_.NaturalStart), postfix: nameof(Hooks_.ScopeEnd))
                        .Add(typeof(BattleConditionController), "BattleEndRecoveryCondition", prefix: nameof(Hooks_.BattleEndStart), postfix: nameof(Hooks_.BattleEndDone))
                        .Add(typeof(BattleConditionController), "Init", postfix: nameof(Hooks_.Reset))
                        .Add(typeof(BattleConditionController), "Update", postfix: nameof(Hooks_.Sweep))))
                        return false;
                    Changes.Add(change);
                    return true;
                }
                return false;
            }

            static bool Install(ref bool? done, Harmony h, string name, Action<HookGroup> add)
            {
                if (done.HasValue) return done.Value;
                var group = new HookGroup(h, typeof(Hooks_), name);
                add(group);
                done = group.Apply().Success;
                return done.Value;
            }
        }

        // --- forced misses and attempt outcomes -------------------------------------------------------------------

        sealed class Considered
        {
            public Condition Condition;
            public int Outcome = -1;      // -1: passed IsAddable, the forced-miss check and resistance so far
            public string ForcedBy;
        }

        sealed class Attempt
        {
            public FunctionBase Function;
            public CharacterParameterBase Attacker, Target;
            public readonly List<Considered> Conditions = new List<Considered>();
            public Considered Current;
        }

        static readonly List<Attempt> attempts = new List<Attempt>();
        static string decidedBy;          // the winning name for the last forced-miss check, or Native
        static bool decidedForced;

        static Attempt Active(CharacterParameterBase target) =>
            attempts.Count > 0 && target != null && attempts[attempts.Count - 1].Target?.Pointer == target.Pointer
                ? attempts[attempts.Count - 1] : null;

        static bool SameCondition(Condition a, Condition b) => a != null && b != null && (a.Pointer == b.Pointer || a.Id == b.Id);

        static void Report(Attempt a)
        {
            if (Engine.Attempts.Count == 0) return;
            foreach (var c in a.Conditions)
                foreach (var observer in Engine.Attempts.ToArray())
                {
                    try { observer(a.Attacker, a.Target, c.Condition, c.Outcome, c.ForcedBy); }
                    catch (Exception e) { Hooks.WarnOnce("StatusChanges.Attempt." + observer.Method.Name, e); }
                }
        }

        // --- list changes ---------------------------------------------------------------------------------------

        sealed class Track
        {
            public BattleUnitData Unit;
            public CharacterParameterBase Parameter;
            public int[] Ids = Array.Empty<int>();
            public readonly Dictionary<int, Condition> Conditions = new Dictionary<int, Condition>();
        }

        sealed class Scope
        {
            public CharacterParameterBase Parameter;
            public BattleUnitData Unit;
            public int Depth, Reason, Detail;
        }

        static readonly Dictionary<IntPtr, Track> tracked = new Dictionary<IntPtr, Track>();
        static readonly Dictionary<IntPtr, Scope> scopes = new Dictionary<IntPtr, Scope>();
        static int battleEndDepth;

        static bool InBattle()
        {
            var b = BattlePlugManager.Instance();
            return b != null && b.IsBattle();
        }

        static IntPtr Enter(CharacterParameterBase p, BattleUnitData unit, int reason, int detail)
        {
            if (p == null || Engine.Changes.Count == 0 || battleEndDepth > 0 || !InBattle()) return IntPtr.Zero;
            var key = p.Pointer;
            if (scopes.TryGetValue(key, out var s)) { s.Depth++; return key; }
            Sync(p, unit, StatusReason.Unknown, 0);
            scopes[key] = new Scope { Parameter = p, Unit = unit, Depth = 1, Reason = reason, Detail = detail };
            return key;
        }

        static void Leave(IntPtr key)
        {
            if (key == IntPtr.Zero || !scopes.TryGetValue(key, out var s) || --s.Depth > 0) return;
            scopes.Remove(key);
            Sync(s.Parameter, s.Unit, s.Reason, s.Detail);
        }

        static bool Same(Il2CppSystem.Collections.Generic.List<Condition> list, int[] ids)
        {
            int n = list?.Count ?? 0;
            if (n != ids.Length) return false;
            for (int i = 0; i < n; i++)
                if ((list[i]?.Id ?? 0) != ids[i]) return false;
            return true;
        }

        static void Sync(CharacterParameterBase p, BattleUnitData unit, int reason, int detail)
        {
            var list = p.CurrentConditionList;
            if (!tracked.TryGetValue(p.Pointer, out var t))
            {
                t = new Track { Parameter = p, Unit = unit };
                tracked[p.Pointer] = t;
                Capture(t, list);
                return;                   // the first sight is the baseline: statuses from the battle's start
            }
            if (unit != null) t.Unit = unit;
            if (Same(list, t.Ids)) return;
            var before = Count(t.Ids);
            Capture(t, list);
            var after = Count(t.Ids);
            t.Unit ??= UnitOf(p);
            var changes = new List<(Condition, int, int)>();
            foreach (var kv in before)
                if (!after.TryGetValue(kv.Key, out int n) || n < kv.Value)
                    changes.Add((t.Conditions.TryGetValue(kv.Key, out var c) ? c : null, kv.Value, after.TryGetValue(kv.Key, out n) ? n : 0));
            foreach (var kv in after)
                if (!before.TryGetValue(kv.Key, out int n) || n < kv.Value)
                    changes.Add((t.Conditions[kv.Key], before.TryGetValue(kv.Key, out n) ? n : 0, kv.Value));
            foreach (var (c, b, a) in changes)
                foreach (var observer in Engine.Changes.ToArray())
                {
                    try { observer(t.Unit, p, c, b, a, reason, detail); }
                    catch (Exception e) { Hooks.WarnOnce("StatusChanges.Change." + observer.Method.Name, e); }
                }
        }

        static void Capture(Track t, Il2CppSystem.Collections.Generic.List<Condition> list)
        {
            int n = list?.Count ?? 0;
            var ids = new int[n];
            for (int i = 0; i < n; i++)
            {
                var c = list[i];
                ids[i] = c?.Id ?? 0;
                if (c != null) t.Conditions[c.Id] = c;
            }
            t.Ids = ids;
        }

        static Dictionary<int, int> Count(int[] ids)
        {
            var d = new Dictionary<int, int>();
            foreach (int id in ids)
                if (id != 0) d[id] = d.TryGetValue(id, out int n) ? n + 1 : 1;
            return d;
        }

        static BattleUnitData UnitOf(CharacterParameterBase p)
        {
            try { return BattleUtility.GetUnitData(p); }
            catch { return null; }
        }

        static void SweepAll(int reason)
        {
            var b = BattlePlugManager.Instance();
            if (b == null || !b.IsBattle()) return;
            foreach (var u in b.GetPlayerUnits()) SweepUnit(u, reason);
            foreach (var u in b.GetEnemyUnits()) SweepUnit(u, reason);
        }

        static void SweepUnit(BattleUnitData u, int reason)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            if (p != null && !scopes.ContainsKey(p.Pointer)) Sync(p, u, reason, 0);
        }

        // Harmony callbacks. Public for Harmony; not part of the kit's API.
        public static class Hooks_
        {
            public static void DecideMiss(CharacterParameterBase __0, CharacterParameterBase __1, Condition __2, ref bool __result)
            {
                bool native = __result;
                decidedForced = native;
                decidedBy = native ? Native : null;
                if (__2 == null || Engine.Policies.Count == 0) return;
                int winner = 0;
                bool? decision = null;
                string by = null;
                foreach (var (priority, name, decide) in Engine.Policies.ToArray())
                {
                    if (decision.HasValue && priority < winner) break;
                    if (decision == true) break;          // nothing at this priority can override a forced miss
                    try
                    {
                        var answer = decide(__0, __1, __2, native);
                        if (!answer.HasValue) continue;
                        if (decision == null || answer == true) { decision = answer; by = name; }
                        winner = priority;
                    }
                    catch (Exception e) { Hooks.WarnOnce("StatusChanges.ForcedMiss." + name, e); }
                }
                if (!decision.HasValue) return;
                __result = decision.Value;
                decidedForced = decision.Value;
                decidedBy = decision.Value ? (native ? Native + "+" + by : by) : null;
            }

            public static void CalcStart(FunctionBase __instance, CharacterParameterBase __0, CharacterParameterBase __1)
            {
                try { attempts.Add(new Attempt { Function = __instance, Attacker = __0, Target = __1 }); }
                catch (Exception e) { Hooks.WarnOnce("StatusChanges.CalcStart", e); }
            }

            public static void AfterAddable(CharacterParameterBase __instance, Condition __0, bool __result)
            {
                var a = Active(__instance);
                if (a == null || __0 == null) return;
                var c = new Considered { Condition = __0, Outcome = __result ? -1 : StatusOutcome.AlreadyPresent };
                a.Conditions.Add(c);
                a.Current = __result ? c : null;
            }

            public static void AfterMiss(CharacterParameterBase __1, Condition __2, bool __result)
            {
                var a = Active(__1);
                var c = a?.Current;
                if (c == null || !SameCondition(c.Condition, __2)) return;
                if (!__result) return;
                c.Outcome = StatusOutcome.ForcedMiss;
                // a forced miss set by a postfix outside the dispatcher has no registered name
                c.ForcedBy = decidedForced ? decidedBy : Unregistered;
                a.Current = null;
            }

            public static void AfterResistance(CharacterParameterBase __0, Il2CppSystem.Collections.Generic.Dictionary<int, int> __result)
            {
                var a = Active(__0);
                var c = a?.Current;
                if (c == null || __result == null) return;
                if (__result.TryGetValue(c.Condition.Id, out int r) && r == 1) { c.Outcome = StatusOutcome.Resisted; a.Current = null; }
            }

            public static void CalcSingleEnd(AddConditionFunction __instance)
            {
                var a = Finish(__instance);
                if (a == null) return;
                try
                {
                    bool hit = __instance.calcResult?.GetHitType() != Last.Systems.HitType.Miss;
                    if (a.Conditions.Count == 0 && __instance.overrideFunctionToUndead)
                        a.Conditions.Add(new Considered
                        {
                            Condition = MasterManager.Instance?.GetData<Condition>(__instance.Value1),
                            Outcome = StatusOutcome.Redirected,
                        });
                    foreach (var c in a.Conditions)
                        if (c.Outcome < 0) c.Outcome = hit ? StatusOutcome.Landed : StatusOutcome.RolledOut;
                    Report(a);
                }
                catch (Exception e) { Hooks.WarnOnce("StatusChanges.CalcSingle", e); }
            }

            public static void CalcMultiEnd(AddConditionMultiFunction __instance)
            {
                var a = Finish(__instance);
                if (a == null) return;
                try
                {
                    var kept = __instance.addConditions;
                    foreach (var c in a.Conditions)
                    {
                        if (c.Outcome >= 0) continue;
                        bool landed = false;
                        if (kept != null)
                            for (int i = 0; i < kept.Count && !landed; i++) landed = SameCondition(kept[i], c.Condition);
                        c.Outcome = landed ? StatusOutcome.Landed : StatusOutcome.RolledOut;
                    }
                    Report(a);
                }
                catch (Exception e) { Hooks.WarnOnce("StatusChanges.CalcMulti", e); }
            }

            static Attempt Finish(FunctionBase f)
            {
                for (int i = attempts.Count - 1; i >= 0; i--)
                {
                    if (attempts[i].Function?.Pointer != f?.Pointer) continue;
                    var a = attempts[i];
                    attempts.RemoveRange(i, attempts.Count - i);
                    return a;
                }
                return null;
            }

            public static void ApplyStart(FunctionBase __instance, out IntPtr __state) =>
                __state = Guard(() => Enter(__instance?.target, null, StatusReason.Attempt, 0));

            public static void CureStart(FunctionBase __instance, out IntPtr __state) =>
                __state = Guard(() => Enter(__instance?.target, null, StatusReason.Cure, 0));

            public static void ForcedStart(BattleUnitData __0, out IntPtr __state) =>
                __state = Guard(() => Enter(__0?.BattleUnitDataInfo?.Parameter, __0, StatusReason.Forced, 0));

            public static void TriggeredStart(BattleUnitData __0, ConditionUntilType __1, out IntPtr __state) =>
                __state = Guard(() => Enter(__0?.BattleUnitDataInfo?.Parameter, __0, StatusReason.Triggered, (int)__1));

            public static void FunctionRecoveryStart(BattleConditionFunction __instance, ConditionUntilType __0, out IntPtr __state) =>
                __state = Guard(() => Enter(__instance?.BattleUnitData?.BattleUnitDataInfo?.Parameter, __instance?.BattleUnitData,
                                            StatusReason.Triggered, (int)__0));

            // UpdateCondtitonRecovery ends a hit-limited condition through NaturalRemove: until type 9 (hit or time)
            // as soon as NumberOfExecutions is above zero, until type 8 once it reaches the ability's count. A
            // removal with hits on record is the hit's doing; anything else is the timer or roll running out.
            public static void NaturalStart(BattleConditionFunction __instance, out IntPtr __state) =>
                __state = Guard(() =>
                {
                    int until = __instance?.condition?.UntilType ?? 0;
                    bool hit = (until == 8 || until == 9) && __instance.NumberOfExecutions > 0;
                    return Enter(__instance?.BattleUnitData?.BattleUnitDataInfo?.Parameter, __instance?.BattleUnitData,
                                 hit ? StatusReason.Triggered : StatusReason.NaturalEnd, until);
                });

            public static void ScopeEnd(IntPtr __state)
            {
                try { Leave(__state); }
                catch (Exception e) { Hooks.WarnOnce("StatusChanges.ScopeEnd", e); }
            }

            public static void BattleEndStart()
            {
                try
                {
                    if (Engine.Changes.Count == 0) return;
                    if (battleEndDepth == 0) SweepAll(StatusReason.Unknown);
                    battleEndDepth++;
                }
                catch (Exception e) { Hooks.WarnOnce("StatusChanges.BattleEndStart", e); }
            }

            public static void BattleEndDone()
            {
                try
                {
                    if (battleEndDepth == 0 || --battleEndDepth > 0) return;
                    SweepAll(StatusReason.BattleEnd);
                }
                catch (Exception e) { Hooks.WarnOnce("StatusChanges.BattleEnd", e); }
            }

            public static void Reset()
            {
                tracked.Clear();
                scopes.Clear();
                attempts.Clear();
                battleEndDepth = 0;
            }

            public static void Sweep()
            {
                try
                {
                    if (Engine.Changes.Count > 0 && battleEndDepth == 0 && scopes.Count == 0) SweepAll(StatusReason.Unknown);
                }
                catch (Exception e) { Hooks.WarnOnce("StatusChanges.Sweep", e); }
            }

            static IntPtr Guard(Func<IntPtr> enter)
            {
                try { return enter(); }
                catch (Exception e) { Hooks.WarnOnce("StatusChanges.Enter", e); return IntPtr.Zero; }
            }
        }
    }
}
